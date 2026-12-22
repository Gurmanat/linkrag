"""Smoke tests (no Postgres/Redis/Gemini/Firebase needed).
Assumes package `app` (app.main:app, app.routers.{links,rag}); adjust imports if different."""
import os
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

os.environ.setdefault("GEMINI_API_KEY", "test")
os.environ.setdefault("IP_SALT", "test-salt")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://u:p@localhost:5432/test")

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from redis.exceptions import RedisError
from sqlalchemy.exc import IntegrityError

import app.auth as auth
import app.rate_limit as rl
import app.routers.links as links
import app.routers.rag as rag
from app.auth import Principal
from app.config import settings
from app.db import get_db
from app.main import app

GUEST = {"X-Guest-Mode": "true"}
real_embed = rag._embed


class FakeRedis:
    def __init__(self):
        self.kv, self.ttls = {}, {}

    def get(self, k): return self.kv.get(k)
    def set(self, k, v, ex=None): self.kv[k] = v
    def delete(self, k): self.kv.pop(k, None)
    def expire(self, k, s): self.ttls[k] = s
    def ttl(self, k): return self.ttls.get(k, -1)

    def incr(self, k):
        self.kv[k] = int(self.kv.get(k, 0)) + 1
        return self.kv[k]


class FakeSliding:
    """Python twin of the Lua sliding window."""

    def __init__(self): self.z = {}

    def __call__(self, keys, args):
        k, (now, w, lim, _m) = keys[0], args
        q = [t for t in self.z.get(k, []) if t > now - w]
        if len(q) >= lim:
            self.z[k] = q
            return [0, q[0] + w - now]
        self.z[k] = q + [now]
        return [1, 0]


@pytest.fixture
def env(monkeypatch):
    redis = FakeRedis()
    monkeypatch.setattr(rl, "_sliding", FakeSliding())
    monkeypatch.setattr(rl, "r", redis)
    monkeypatch.setattr(links, "r", redis)
    monkeypatch.setattr(settings, "guest_enabled", True)
    db = MagicMock()
    db.scalar.return_value = None
    db.execute.return_value.all.return_value = []
    db.refresh.side_effect = lambda o: setattr(o, "created_at", datetime.now(timezone.utc))
    app.dependency_overrides[get_db] = lambda: db
    gem = MagicMock()
    monkeypatch.setattr(rag, "gem", gem)
    monkeypatch.setattr(rag, "_embed", lambda texts, task: [[0.0] * 768 for _ in texts])
    yield SimpleNamespace(db=db, gem=gem, redis=redis, c=TestClient(app))
    app.dependency_overrides.clear()


# ---------- Base62 / alias ----------
def test_base62_code():
    codes = {links._code() for _ in range(200)}
    assert all(len(c) == 7 and set(c) <= set(links.B62) for c in codes)
    assert len(codes) > 190


@pytest.mark.parametrize(
    "alias,status",
    [("my-link_1", 201), ("ab", 422), ("x" * 33, 422), ("bad/char", 422), ("sp ace", 422),
     ("héllo", 422), ("Docs", 400), ("HEALTH", 400)],
)
def test_alias_validation(env, alias, status):
    r = env.c.post("/links", json={"url": "https://example.com", "alias": alias}, headers=GUEST)
    assert r.status_code == status
    if status == 400:
        assert r.json()["detail"] == "alias_reserved"


def test_alias_conflict_409(env):
    env.db.commit.side_effect = IntegrityError("x", {}, Exception())
    r = env.c.post("/links", json={"url": "https://example.com", "alias": "taken-1"}, headers=GUEST)
    assert r.status_code == 409 and r.json()["detail"] == "alias_taken"


@pytest.mark.parametrize("code", ["nope123", "a" * 40, "bad%20x"])
def test_missing_code_404(env, code):
    assert env.c.get(f"/{code}", follow_redirects=False).status_code == 404


def test_corrupt_cache_falls_back_to_db(env):
    env.redis.kv["l:abc1234"] = "garbage"
    assert env.c.get("/abc1234", follow_redirects=False).status_code == 404


# ---------- SSRF ----------
def _dns(monkeypatch, mapping):
    def fake(host, port, type=0):
        return [(2, 1, 6, "", (ip, port)) for ip in mapping.get(host, [host])]

    monkeypatch.setattr(rag.socket, "getaddrinfo", fake)


@pytest.mark.parametrize(
    "url",
    ["http://127.0.0.1/", "http://localhost/", "http://[::1]/", "http://169.254.169.254/latest/meta-data",
     "http://10.0.0.5/", "http://192.168.1.1/", "http://0.0.0.0/", "http://[::ffff:127.0.0.1]/",
     "http://rebind.test/", "ftp://example.com/", "file:///etc/passwd", "gopher://example.com/",
     "http://example.com:8080/", "http://example.com:22/", "http://u:p@example.com/"],
)
def test_ssrf_rejected(monkeypatch, url):
    _dns(monkeypatch, {"localhost": ["127.0.0.1"], "rebind.test": ["93.184.216.34", "10.0.0.1"]})
    stream = MagicMock()
    monkeypatch.setattr(rag.httpx, "stream", stream)
    with pytest.raises(HTTPException) as e:
        rag._fetch(url)
    assert e.value.status_code == 400 and e.value.detail in {"invalid_url", "ssrf_blocked"}
    stream.assert_not_called()


def test_ssrf_redirect_revalidated(monkeypatch):
    _dns(monkeypatch, {"public.test": ["93.184.216.34"]})

    class Resp:
        status_code = 302
        headers = {"location": "http://169.254.169.254/"}

    class CM:
        def __enter__(self): return Resp()
        def __exit__(self, *a): return False

    monkeypatch.setattr(rag.httpx, "stream", lambda *a, **k: CM())
    with pytest.raises(HTTPException) as e:
        rag._fetch("http://public.test/")
    assert e.value.detail == "ssrf_blocked"


def test_ingest_endpoint_blocks_private(env, monkeypatch):
    _dns(monkeypatch, {})
    r = env.c.post("/rag/ingest", files={"url": (None, "http://169.254.169.254/")}, headers=GUEST)
    assert r.status_code == 400 and r.json()["detail"] == "ssrf_blocked"


# ---------- upload caps ----------
def test_ingest_oversize_and_non_pdf(env):
    big = b"%PDF" + b"0" * (settings.max_bytes + 1)
    r = env.c.post("/rag/ingest", files={"file": ("a.pdf", big, "application/pdf")}, headers=GUEST)
    assert r.status_code == 413
    r = env.c.post("/rag/ingest", files={"file": ("a.txt", b"hello", "text/plain")}, headers=GUEST)
    assert r.status_code == 415


def test_garbage_pdf_422():
    with pytest.raises(HTTPException) as e:
        rag._pdf(b"%PDF-1.4 garbage")
    assert e.value.status_code == 422


# ---------- rate limiting ----------
def test_guest_query_rate_limit_429(env):
    codes = [env.c.post("/rag/query", json={"question": "hi"}, headers=GUEST).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]
    r = env.c.post("/rag/query", json={"question": "hi"}, headers=GUEST)
    assert r.json()["detail"] == "rate_limited" and int(r.headers["Retry-After"]) >= 1


def test_guest_daily_quota(env):
    dep, g = rl.rate_limit("t", 100, 100, daily_guest=2), Principal("guest:abc", True)
    dep(g), dep(g)
    with pytest.raises(HTTPException) as e:
        dep(g)
    assert e.value.status_code == 429 and e.value.detail == "daily_quota"
    assert int(e.value.headers["Retry-After"]) >= 1


def test_redis_down_fails_closed_503(env, monkeypatch):
    def boom(**kw): raise RedisError("down")

    monkeypatch.setattr(rl, "_sliding", boom)
    r = env.c.post("/links", json={"url": "https://example.com"}, headers=GUEST)
    assert r.status_code == 503 and "Retry-After" in r.headers


# ---------- auth (Firebase mocked) ----------
def test_auth_modes(env, monkeypatch):
    def verify(t):
        if t != "good":
            raise ValueError("bad")
        return {"uid": "u1"}

    monkeypatch.setattr(auth, "_init", lambda: None)
    monkeypatch.setattr(auth.fb_auth, "verify_id_token", verify)
    assert env.c.get("/links").json()["detail"] == "missing_credentials"
    r = env.c.get("/links", headers={"Authorization": "Bearer bad"})
    assert r.status_code == 401 and r.json()["detail"] == "invalid_token"
    assert env.c.get("/links", headers={"Authorization": "Bearer good"}).status_code == 200
    monkeypatch.setattr(settings, "guest_enabled", False)
    r = env.c.get("/links", headers=GUEST)
    assert r.status_code == 403 and r.json()["detail"] == "guest_disabled"


# ---------- RAG empty paths ----------
def test_rag_empty_context_fallback(env):
    r = env.c.post("/rag/query", json={"question": "anything"}, headers=GUEST)
    assert r.status_code == 200
    assert r.json() == {"answer": "not found in source", "citations": []}
    env.gem.models.generate_content.assert_not_called()


def test_rag_blank_question_422(env):
    assert env.c.post("/rag/query", json={"question": "   "}, headers=GUEST).status_code == 422


def test_embed_zero_vectors_guard(monkeypatch):
    gem = MagicMock()
    gem.models.embed_content.return_value = SimpleNamespace(embeddings=[])
    monkeypatch.setattr(rag, "gem", gem)
    assert real_embed([], "RETRIEVAL_QUERY") == []
    with pytest.raises(HTTPException) as e:
        real_embed(["x"], "RETRIEVAL_QUERY")
    assert e.value.status_code == 502
    assert list(rag._chunks("   \n ")) == []

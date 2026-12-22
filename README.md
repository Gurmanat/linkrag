# LinkRAG

URL shortener + Redis rate limiter + PDF/URL RAG Q&A. See `docs/SRS.md` for requirements.

## Architecture

Diagram source: [`docs/architecture.drawio`](docs/architecture.drawio). Everything below was derived from the files under `backend/app/`, `frontend/src/`, `docker-compose.yml` and `.env.example` as they exist on disk.

### Component map

| Component | File | Responsibility |
|---|---|---|
| App entry | `backend/app/main.py` | FastAPI app; lifespan runs `init_db()`; CORS (`CORS_ORIGINS`, exposes `Retry-After`); static `GET /health`; router order `links.router` → `rag.router` → `links.redirect` (catch-all `/{code}` last) |
| Settings | `backend/app/config.py` | `pydantic-settings`; reads `.env` / `../.env`; unknown keys ignored |
| DB / Redis | `backend/app/db.py` | SQLAlchemy engine (`pool_pre_ping`), `SessionLocal`, shared `redis_client`, `register_vector` on connect, `init_db()` = `CREATE EXTENSION vector` + `create_all` |
| Models | `backend/app/models.py` | Tables `links`, `clicks`, `documents`, `chunks` (`vector(EMBED_DIM)`, HNSW cosine index) + Pydantic request/response schemas |
| Auth | `backend/app/auth.py` | `get_principal`: Firebase ID token via Admin SDK, or `X-Guest-Mode: true` (gated by `GUEST_ENABLED`) → `guest:<sha256(salt+ip)[:16]>` |
| Rate limit | `backend/app/rate_limit.py` | `rate_limit(scope, user, guest, window, daily_guest)` dependency: auth + Lua sliding window (Redis ZSET) + optional guest daily counter |
| Links | `backend/app/routers/links.py` | Create / list / delete links; `GET /{code}` 307 redirect with Redis cache-aside; click log in a background task |
| RAG | `backend/app/routers/rag.py` | SSRF-safe URL fetch, PDF/HTML extraction, chunking, Gemini embeddings, pgvector retrieval, grounded answer + citations |
| Frontend | `frontend/src/App.tsx`, `api.ts` | Single page: Guest/Account toggle, shortener + analytics table, ingest + chat with citations; Firebase JS SDK sign-in (Google popup) |
| Infra | `docker-compose.yml` | `db` (`pgvector/pgvector:pg16`, :5432, `pg_isready` healthcheck) and `redis` (`redis:7-alpine`, :6379, no healthcheck). Backend and frontend are **not** containerised; they run on the host (backend :8000 per run command, Vite :5173 per CORS default) |

### Request flows

**Auth / guest scoping (every API route except redirect)**
1. `rate_limit(...)` depends on `get_principal`.
2. `Authorization: Bearer` → `verify_id_token` → owner = Firebase `uid`; failure → 401 `invalid_token`.
3. Else `X-Guest-Mode: true` → 403 `guest_disabled` if off, otherwise owner = salted IP hash.
4. Else 401 `missing_credentials`. All reads/writes filter on `owner_id`.

**Link creation** — `POST /links`
1. Scope `link_create` (30/min user, 5/min guest).
2. Reject reserved aliases (400 `alias_reserved`).
3. Insert; alias → one attempt (409 `alias_taken`), otherwise up to 5 random 7-char Base62 codes (409 `code_collision`). No cache write on create.

**Redirect** — `GET /{code}` (no auth, no rate limit)
1. `len(code) > 32` → 404.
2. Redis `GET l:{code}`; on hit parse `"{id}|{url}"`.
3. On miss: DB lookup (404 `link_not_found`), then `SET l:{code} EX 3600`.
4. Background task inserts a `clicks` row (referrer ≤512 chars, UA sha256[:16]).
5. `307` to the stored URL.

**List / delete** — `GET /links` (scope `link_read`, 120/20) joins clicks for count + last click, limit 200. `DELETE /links/{code}` (shares the `link_create` bucket) is owner-scoped, deletes the row, then `DEL l:{code}`.

**Ingestion** — `POST /rag/ingest`
1. Scope `ingest` (10/min user, 2/min guest, 5/day guest). Exactly one of `file` / `url`.
2. File: read ≤ `MAX_BYTES`, must start with `%PDF`. URL: `_fetch` (below).
3. Extract: PDF per page (page metadata) or HTML by h1–h3 sections (section metadata) or `text/plain`.
4. Chunk 1000 chars / 150 overlap; none → 422 `no_text`; > `MAX_CHUNKS` → 413 `too_large`.
5. Embed in batches of 100 (`RETRIEVAL_DOCUMENT`, `EMBED_DIM` dims); then insert `documents` + `chunks` in one commit.

**RAG query** — `POST /rag/query`
1. Scope `query` (30/min user, 3/min guest, 20/day guest).
2. If `doc_id` given, verify ownership (404 `doc_not_found`).
3. Embed question (`RETRIEVAL_QUERY`); SQL: join documents, `WHERE chunks.owner_id = uid [AND doc_id]`, `ORDER BY cosine_distance LIMIT top_k` (1–10, default 5).
4. Drop rows with distance > `MAX_DISTANCE` (applied in Python after the SQL limit). None left → `not found in source` without calling the LLM.
5. `generate_content` (temp 0) with sources wrapped as `<source n="i">` and a system instruction to answer only from them and cite `[n]`.
6. Empty reply or reply starting with `not found in source` → `not found in source`. Otherwise citations = `[n]` found in the answer (all retrieved chunks if none parsed).

### Diagram (Mermaid)

```mermaid
flowchart LR
  B[React SPA] -- Bearer / X-Guest-Mode --> A[FastAPI]
  B -- sign-in --> F[Firebase Auth]
  A --> AU[auth.py] -- verify_id_token --> F
  A --> RL[rate_limit.py] --> R[(Redis)]
  A --> L[links router] --> R
  L --> P[(Postgres + pgvector)]
  A --> G[rag router] --> P
  G -- embed / generate --> M[Gemini API]
  G -- SSRF-checked GET --> W[Public web]
```

### Failure and hardening behaviour present in code

- **Redirect with Redis down:** `RedisError` on cache get/set/delete is swallowed in `links.py`; redirects fall back to the DB.
- **Rate limiter with Redis down:** Redis errors are *not* caught in `rate_limit.py`, so the request fails with an unhandled 500 (effectively fail-closed, not a deliberate 429/503).
- **Limiter details:** atomic Lua script; `Retry-After` on 429 (`rate_limited`, `daily_quota`); guest daily counter expires after 24 h.
- **Guest gating:** `GUEST_ENABLED=false` → 403; guests have lower per-minute limits and daily caps on ingest and query.
- **Input validation:** Pydantic: `http/https` URL only, alias regex `[A-Za-z0-9_-]{3,32}` plus reserved list, question length 1–1000, `top_k` 1–10; ingest requires exactly one of file/url; PDF magic-byte check; encrypted/unparseable PDF → 422 `unreadable_pdf`; unsupported content type → 415.
- **SSRF (URL ingest):** scheme/port allowlist (80/443), no userinfo, every resolved IP must be globally routable (IPv4-mapped IPv6 unwrapped), connection pinned to the validated IP with Host + SNI preserved, redirects re-validated (max 3 hops), 10 s timeout, size cap while streaming.
- **Size limits:** `MAX_BYTES` (5 MB) for uploads and fetches; `MAX_CHUNKS` (300) per document.
- **Gemini failures:** embedding or generation exceptions are logged and returned as 502 `gemini_error`.
- **Grounding:** distance threshold, "not found" short-circuit, untrusted-source system prompt.
- **Privacy:** no raw IP or UA stored; guest id is a salted hash; only Firebase `uid` is kept.
- **Click logging:** failures from a deleted link (`IntegrityError`) are ignored; other errors surface only in the background task log.
- **DB startup:** `register_vector` failure on the very first connection is swallowed and the pool is disposed after `CREATE EXTENSION`.

### Gaps and unknowns (not in the repo)

- **No tests:** `backend/tests/test_smoke.py` and `scripts/load_check.py` do not exist, so no edge case or failure mode is verified by tests or load checks.
- **Corrupt cache entries are not handled:** `hit.split("|", 1)` and `int(lid)` in the redirect are unguarded; a malformed `l:{code}` value would cause a 500 instead of a DB fallback.
- **Embedding result checks are missing:** no check that the number of returned vectors equals the number of chunks (`zip` would silently truncate) or that dimensions equal `EMBED_DIM`.
- **Health:** `/health` is static and checks neither Postgres nor Redis; the `redis` compose service has no healthcheck; no app service/Dockerfile in compose.
- **No migrations:** schema is created with `create_all` at startup; no Alembic.
- **Redirect is unauthenticated and unthrottled.**
- **Distance threshold is applied after `LIMIT top_k`.**
- **No cleanup:** no guest-data purge, no document list/delete endpoints, no link expiry; no background workers or queues exist.
- **Frontend:** no Vite config, `index.html` or `main.tsx` in the repo (supplied by the setup commands); the Firebase config comes from `VITE_*` vars; no retry/backoff on 429 (error text only); document list is client state only and is lost on reload.
- **`.env.example` vs `Settings`:** `EMBED_*`, `GEN_MODEL`, `MAX_*` settings exist in code but are not listed in `.env.example` (defaults apply).
- **Not verified at runtime:** the code has not been executed in this environment (no running Postgres, Redis, Firebase or Gemini).


To start everytime or run locally you can use 
# Window 1
cd C:\Users\HP\Downloads\linkrag-fixed\linkrag
docker compose up -d
cd backend
.venv\Scripts\python -m uvicorn app.main:app --reload

# Window 2
cd C:\Users\HP\Downloads\linkrag-fixed\linkrag\frontend
npm run dev
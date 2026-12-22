# Interview Notes

## Postgres + pgvector vs separate vector DB
- One datastore: doc + chunks inserted in one transaction (no dual-write / orphan vectors).
- Pre-filtering is plain SQL (`WHERE owner_id = ? AND doc_id = ?`) + joins; tenant isolation is a normal predicate.
- One backup, one connection pool, one thing to run; fine up to low millions of vectors.
- Trade-offs: HNSW + selective filters can lose recall (use pgvector ≥0.8 `hnsw.iterative_scan`, or filter-first for small tenants); `vector` HNSW capped at 2000 dims → use `output_dimensionality=768` instead of 3072.
- Migrate to a dedicated engine when: >10M vectors, heavy QPS isolation needs, or hybrid/sharded search.

## Cache-aside vs write-through (redirects)
- Read-heavy, write-rare → cache-aside: only hot links occupy memory; Redis outage falls back to DB.
- Miss path: DB read → `SET l:{code} "{id}|{url}" EX 3600`; delete invalidates the key.
- Write-through would warm new links but caches never-clicked ones and adds dual-write failure handling.
- Links are immutable, so staleness risk = delete only (explicit invalidate + 1 h TTL as backstop).
- Click logging is off the hot path (background task, single INSERT = atomic).

## Firebase ID token verification
- Client signs in → gets RS256 JWT (1 h life); sends `Authorization: Bearer`.
- `verify_id_token` checks: signature vs Google public certs (cached by `Cache-Control`), `iss = https://securetoken.google.com/<project>`, `aud = project id`, `exp/iat`, non-empty `sub`.
- Server is stateless; `uid` is the owner key. Never trust client-sent user ids.
- Revocation not checked by default (`check_revoked=True` costs an extra call); short token life bounds exposure.
- Guest header is not auth: anyone can send it → strict quotas keyed by salted IP hash, toggle via `GUEST_ENABLED`.

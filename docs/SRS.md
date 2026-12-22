# LinkRAG — SRS

## Scope
- URL shortener with click analytics, Redis sliding-window rate limiting, and grounded Q&A over user-supplied PDFs / public URLs.
- Single FastAPI service + Postgres (pgvector) + Redis; React/Vite single-page UI.

## Personas
- **Guest Demo**: no login, sends `X-Guest-Mode: true`; identity = salted hash of IP; strict per-minute + daily quotas.
- **Auth User**: Firebase ID token (`Authorization: Bearer`); identity = Firebase `uid`; all data owner-scoped.

## Functional Requirements
- FR1: Create short link (random Base62, 7 chars) or custom alias (`[A-Za-z0-9_-]{3,32}`); http/https targets only.
- FR2: `GET /{code}` → 307 redirect; Redis cache-aside; click logged (ts, referrer, UA hash) off the request path.
- FR3: List / delete own links; list shows click count + last click.
- FR4: Ingest PDF upload or public URL → chunk (1000 chars, 150 overlap) with page/section metadata → `gemini-embedding-001` (768-d) → pgvector.
- FR5: Query: embed question → top-k cosine search pre-filtered by `owner_id` (+ optional `doc_id`) → grounded answer with `[n]` citations, or `not found in source`.
- FR6: Rate limit per user/scope (Redis sliding window) → 429 + `Retry-After`.
- FR7: Guest mode can be disabled via `GUEST_ENABLED=false`.

## Non-Functional Requirements
- **Latency**: p95 redirect < 50 ms server-side on cache hit, < 150 ms on miss; click insert runs in a background task.
- **SSRF protection** (URL ingest): http/https only, ports 80/443, no userinfo; resolve DNS and require every IP be globally routable; connect to the validated IP (Host + SNI preserved) to defeat DNS rebinding; redirects re-validated (max 3); 10 s timeout; 5 MB cap.
- **PII minimal**: no raw IP or UA stored (UA → sha256 truncated to 16 hex); referrer truncated to 512; guest id = salted IP hash; Firebase `uid` only (no email/name stored).
- **Prompt-injection hygiene**: retrieved text passed as untrusted `<source>` data; model told to ignore instructions inside.
- **Limits** (per 60 s window): link create 30 user / 5 guest; link read 120 / 20; ingest 10 / 2 (+5/day guest); query 30 / 3 (+20/day guest).
- **Availability**: Redis outage degrades redirects to DB lookup (limiter fails closed with 500).

## DB Schema
- `links(id PK, code UNIQUE, url, owner_id IDX, created_at)`
- `clicks(id PK, link_id FK→links ON DELETE CASCADE IDX, ts, referrer NULL, ua_hash NULL)`
- `documents(id PK, owner_id IDX, source, kind, created_at)`
- `chunks(id PK, doc_id FK→documents ON DELETE CASCADE IDX, owner_id IDX, content, page NULL, section NULL, embedding vector(768))` + HNSW `vector_cosine_ops` index.

## API Routes
- `POST /links` `{url, alias?}` → 201 `Link`
- `GET /links` → `Link[]` (owner-scoped; includes `clicks`, `last_click_at`)
- `DELETE /links/{code}` → 204
- `GET /{code}` → 307
- `POST /rag/ingest` multipart (`file` xor `url`) → 201 `{doc_id, source, chunks}`
- `POST /rag/query` `{question, doc_id?, top_k?}` → `{answer, citations[{n, doc_id, source, page, section, snippet}]}`
- `GET /health`

## Error Codes (`{"detail": "<code>"}`)
- 400 `invalid_url`, `ssrf_blocked`, `alias_reserved`, `provide_file_or_url`, `too_many_redirects`
- 401 `missing_credentials`, `invalid_token`
- 403 `guest_disabled`
- 404 `link_not_found`, `doc_not_found`
- 409 `alias_taken`, `code_collision`
- 413 `file_too_large`, `too_large`
- 415 `pdf_only`, `unsupported_content`
- 422 validation errors, `no_text`, `unreadable_pdf`
- 429 `rate_limited`, `daily_quota` (always with `Retry-After`)
- 502 `fetch_failed`, `gemini_error`

## Out of Scope
- Kafka / message queues, microservices, billing, SSO/OAuth providers beyond Firebase, link expiry/editing, custom domains, OCR for scanned PDFs, guest data purge job, doc list/delete endpoints, hybrid (BM25) search, streaming answers.

# EvalGate — Security Architecture & Controls

**Core Mandate (per [AGENTS.md](./AGENTS.md)):** Never hardcode API keys, expose credentials to browser bundles, allow SSRF into internal/cloud metadata infrastructure, or write unredacted secrets into logs or PostgreSQL traces.

---

## 1. Salted SHA-256 API Key Management

### 1.1 Key Format & Generation (`backend/app/core/security.py`)
- **Token Format:** `eg_live_<prefix8>_<secret43>` (`API_KEY_MIN_LENGTH = 24`, `API_KEY_MAX_LENGTH = 256`)
  - `prefix`: `"eg_live_" + secrets.token_hex(4)` (16 chars max, stored plaintext in `api_keys.key_prefix` for O(1) lookup and display in audit logs).
  - `secret`: `secrets.token_urlsafe(32)` (256 bits of CSPRNG entropy).
- **Per-Key Hashing:**
  - Generate `key_salt = os.urandom(16)` (16-byte random salt unique to each row).
  - Compute `key_hash = hashlib.sha256(key_salt + full_raw_key.encode("utf-8")).hexdigest()`.
  - Store **only** `(key_prefix, key_salt, key_hash)` in `api_keys`; return `full_raw_key` exactly once upon creation.

### 1.2 Verification, Scoping & Revocation
1. Parse `Authorization: Bearer <token>` (or `X-API-Key: <token>`). Reject malformed or oversized tokens immediately with `401 UNAUTHORIZED`.
2. Query candidate rows `WHERE key_prefix = :prefix AND revoked_at IS NULL` and verify expiration (`expires_at IS NULL OR expires_at > now()`).
3. Compute `candidate_hash = hashlib.sha256(row.key_salt + raw_key_bytes).hexdigest()` and verify using constant-time `hmac.compare_digest(candidate_hash, row.key_hash)`.
4. Enforce `isinstance(matched.scopes, list)` and verify required scope (`projects:read`, `projects:write`, `runs:read`, `runs:write`, `suites:read`, `suites:write`, `policy:read`, `policy:write`); missing scope returns `403 INSUFFICIENT_SCOPE`.
   - **Operator vs. Project-Scoped Keys (`20261220_0002`):** Rows with `project_id IS NULL` are workspace-wide operator keys (`OPERATOR_SCOPES`, able to list/create projects and switch via `X-EvalGate-Project` or `?project=`). Rows with a non-null `project_id` are single-project CI keys (`PROJECT_SCOPES`) strictly pinned to that project; cross-project lookups return `404` (anti-enumeration).
5. Revocation sets `revoked_at = now()`, immediately blocking future requests across all worker/API instances.

---

## 2. Authentication Boundary, Next.js BFF Guards & Anti-Enumeration

- **Next.js BFF Secret Isolation (`frontend/src/lib/bff/config.ts`, `frontend/src/lib/api-server.ts`):**
  - Enforces `assertServerOnly()` at runtime so BFF helpers cannot execute in browser bundles. Browser clients never receive `EVALGATE_API_KEY`, `EVALGATE_DASHBOARD_SECRET`, provider keys, or `GITHUB_TOKEN`.
  - Server fetches enforce `AbortSignal.timeout(15_000)`, `Cache-Control: no-store`, `redirect: "manual"` (rejecting upstream `3xx` responses with `502 UPSTREAM_ERROR`), an explicit upstream `Content-Type` allowlist (`application/json`, `application/problem+json`, `text/plain`), and `redactSecrets()` across error/response bodies without leaking env var names.
- **Operator Auth & Read Protection (`guardRead`, `/api/auth/*`, `/login`):**
  - `POST /api/auth/login` verifies passphrases via constant-time SHA-256 + `crypto.timingSafeEqual` against `EVALGATE_DASHBOARD_SECRET`, enforces CSRF + Redis rate limiting (`10 req / 60s`), and mints HTTP-only `evalgate_session` (`SameSite=Lax`, `Secure` in prod/HTTPS). `POST /api/auth/logout` clears it; `GET /api/auth/session` reports session status.
  - `guardRead()` protects every `GET /api/*` route (`projects`, `providers/status`, `runs`, `runs/[id]`, `runs/[id]/stream`, `suites/[slug]/cases`, `suites/[slug]/versions`, `policies`) and SSR fetches: always required (`401` / redirect to `/login`) when `NODE_ENV === "production"`, and optional during local dev when `EVALGATE_DASHBOARD_SECRET` is unset or `EVALGATE_ALLOW_DEMO_MUTATIONS=true`.
- **Next.js BFF Mutating Endpoint Protection (`POST /api/runs`, `POST /api/projects`, `POST /api/projects/active`, `POST /api/suites/[slug]/cases`, `POST /api/suites/[slug]/import`, `PUT /api/policies`):**
  1. **Origin / CSRF Validation (`frontend/src/lib/bff/guards.ts`):** Rejects `Sec-Fetch-Site: cross-site` and requires `Origin` or `Referer` to strictly match `FRONTEND_BASE_URL` (`403 FORBIDDEN`; empty/invalid `Origin` headers fail closed without `Referer` fallback).
  2. **Operator Session Cookie:** Validates an HMAC-SHA256 HTTP-only `SameSite=Lax` cookie (`evalgate_session`, `Secure` when `NODE_ENV === "production"` or HTTPS) using `crypto.timingSafeEqual`, requiring a non-empty, non-placeholder `EVALGATE_DASHBOARD_SECRET` and valid `sub`/`exp` claims. `EVALGATE_ALLOW_DEMO_MUTATIONS` defaults to `false` in `.env.example` and `frontend/.env.example` and is ignored whenever `NODE_ENV === "production"`.
  3. **Sliding-Window Per-IP Rate Limiting (`frontend/src/lib/bff/redis-rate-limit.ts`):** Uses an atomic Redis ZSET + Lua script keyed by `net.isIP()`-validated client IP (`extractClientIp` ignores `x-forwarded-for` / `x-real-ip` unless `EVALGATE_TRUST_PROXY=true`, preferring the rightmost valid `x-forwarded-for` hop): `10 req / 60s` on `POST /api/runs` and `POST /api/auth/login`, and `30 req / 60s` on suite/policy/project writes. Fails closed (`503 DEPENDENCY_UNAVAILABLE`) if Redis is unavailable in production, with a bounded in-memory fallback for non-production local dev.
  4. **Streaming Payload Caps (`readBoundedRequestBody`):** Mutating BFF routes cap request bodies prior to buffering (`64 KiB` on `/api/runs` & `/api/policies`, `128 KiB` on `/api/suites/[slug]/cases`, `1 MiB` on `/api/suites/[slug]/import`), returning `413 PAYLOAD_TOO_LARGE`.
- **Path Traversal, Input Bounds & SSE Teardown:**
  - Dynamic `[id]` and `[slug]` parameters pass `isValidResourceId()` (`frontend/src/lib/path-safety.ts`) and `resolveSafeUpstreamUrl()` (rejecting `.`, `..`, `%2e%2e`, backslashes, and control chars with `400 BAD_REQUEST` or `notFound()`).
  - Backend JSONL import (`backend/app/api/v1/suites.py`) streams bodies with a `1 MiB` limit (`413 PAYLOAD_TOO_LARGE`), `500`-line limit, `64 KiB` `jsonSchema` cap, and Pydantic field length limits on `CreateTestCaseRequest` and `CreateEvalRunRequest` (`commitSha`/`model` path-segment sanitization).
  - `GET /api/v1/runs` bounds search query `q` (`max_length=120`) and escapes `ILIKE` `%`/`_` wildcards (`escape="\\"`).
  - `GET /api/runs/[id]/stream` uses a `ReadableStream` passthrough with `AbortController` teardown on client disconnect/cancel and pre-aborted `499` short-circuiting.
- **Anti-Enumeration Rule (`404` over `403`):** Resource lookups (`GET /api/v1/runs/{id}`, `GET /api/v1/suites/{slug}/cases`, etc.) scope SQL `WHERE` clauses to authenticated `project_id`, returning `404` (`RUN_NOT_FOUND`, `PROJECT_NOT_FOUND`, `SUITE_NOT_FOUND`) for missing or cross-project IDs.

---

## 3. CORS & HTTP Security Headers

- **Strict CORS Policy (`FastAPI CORSMiddleware` + `backend/app/core/config.py`):**
  - `allow_origins`: Explicit allowlist loaded from `CORS_ALLOW_ORIGINS` (`["http://localhost:3000"]` locally); Pydantic validator rejects `"*"` wildcards and rejects localhost origins when `ENVIRONMENT=production` (`allow_credentials=False`).
  - `allow_methods`: `["GET", "POST", "PUT", "DELETE", "OPTIONS"]`
  - `allow_headers`: `["Authorization", "Content-Type", "X-API-Key", "X-Request-Id", "X-EvalGate-Project"]`
  - `expose_headers`: `["X-Request-Id"]`
- **API & UI Security Headers + Disabled Prod OpenAPI:**
  - FastAPI disables `/docs`, `/redoc`, and `/openapi.json` whenever `ENVIRONMENT=production`.
  - FastAPI middleware (`backend/app/main.py`) validates/sanitizes `X-Request-Id` (`^[A-Za-z0-9._-]{1,64}$`) and emits `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, `Content-Security-Policy`, and conditional `Strict-Transport-Security: max-age=31536000; includeSubDomains` in production.
  - Next.js (`frontend/next.config.ts`) disables `X-Powered-By` (`poweredByHeader: false`) and sets `Content-Security-Policy`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, `Permissions-Policy: camera=(), microphone=(), geolocation=()`, and conditional production HSTS on `/:path*`.

---

## 4. Environment Variable, Container & Secret Hygiene

| Variable | Classification | Handling Rule |
| :--- | :--- | :--- |
| `DATABASE_URL` | `SecretStr` | Loaded via Pydantic `BaseSettings`; `normalize_async_database_url` rewrites `postgres://` and `postgresql://` to `postgresql+asyncpg://`. Never printed or logged unredacted. |
| `REDIS_URL` | `SecretStr` | Loaded via Pydantic `BaseSettings`; credentials redacted in logs and error payloads. |
| `EVALGATE_API_KEY` | `SecretStr` | Used by CI runners (`${{ secrets.EVALGATE_API_KEY }}`) and Next.js server BFF only. |
| `GEMINI_API_KEY` / `OPENAI_API_KEY` | `SecretStr` | Loaded from root `.env`; passed strictly in outbound LLM provider headers inside worker memory. Never echoed by `/api/v1/providers/status`. |
| `EVALGATE_JUDGE_MODEL` | `str = "gemini-3.5-flash-lite"` | Model ID validated by `_SAFE_GEMINI_MODEL_RE` for Stage 3 rubric grading. |
| `OPENAI_API_KEY` / `OPENAI_COMPATIBLE_API_KEY` | `SecretStr` | Origin-bound: `OpenAICompatibleProvider` attaches `Authorization: Bearer` **only** when the normalized target origin strictly matches `effective_openai_base_url`. Never forwarded to custom caller-supplied origins. |
| `EVALGATE_TRUST_PROXY` | `bool = false` | Controls whether BFF `extractClientIp()` trusts `x-forwarded-for` / `x-real-ip` for rate limiting. |
| `EVALGATE_PROJECT_SLUG` | `str` | Optional strict `owner/repo` header selector propagated as `X-EvalGate-Project` by the BFF and `.github/scripts/evalgate_gate.py`. |
| `GITHUB_TOKEN` | `SecretStr` | Scoped strictly to `pull_requests: write` and `statuses: write`. When unset locally, GitHub sync cleanly executes in `dry_run` mode. |
| `EVALGATE_DASHBOARD_SECRET` | `SecretStr` | Signs HTTP-only operator session cookies (`openssl rand -hex 32`); defaults empty (fail-closed) in `.env.example` and `frontend/.env.example`. |
| `EVALGATE_ALLOW_DEMO_MUTATIONS` | `bool = false` | Defaults to `false` in `.env.example` and `frontend/.env.example`. Set `true` only for local unauthenticated dev UI writes; always ignored when `NODE_ENV=production`. |
| `FRONTEND_BASE_URL` | `str` | Canonical UI origin validated as `http:`/`https:` without credentials for CORS, BFF `Origin` checks, and PR deep links (`http://localhost:3000` locally). |
| `ALLOW_INSECURE_TARGET_HTTP` | `bool = false` | Non-prod HTTP opt-in for target URLs; always forced `false` when `ENVIRONMENT=production`. |
| `EVALGATE_ALLOW_LOCAL_TARGETS` | `bool = false` | Non-prod loopback-only opt-in (`127.0.0.1` / `localhost` / `::1`) for local Ollama/vLLM/HTTP targets. Cloud metadata IPs (`169.254.169.254`, `fd00:ec2::254`) remain blocked, DNS rebinding to non-loopback fails closed, and flag is forcibly `false` when `ENVIRONMENT=production`. |
| `EVALGATE_CLI_ALLOW_LOCALHOST` | `bool = false` | Opt-in flag in `.github/scripts/evalgate_gate.py` for local CLI testing against `127.0.0.1`. Unconditionally ignored/forced `false` when `GITHUB_ACTIONS=true`. |

- **Container & Compose Hardening (`docker-compose.yml`, `backend/Dockerfile`, `backend/.dockerignore`):**
  - `docker-compose.yml` binds published ports strictly to `127.0.0.1` (`5433`, `6379`, and optional `app`-profile `8000`) and sets `security_opt: [no-new-privileges:true]`.
  - `backend/Dockerfile` runs a multi-stage `python:3.12-slim` image as unprivileged `USER 10001:10001` (`uid=10001(evalgate) gid=10001(evalgate)`, verified live via `docker compose --profile app exec`) with read-only `root:evalgate` permissions and container `HEALTHCHECK` supporting both `uvicorn /healthz` and `arq` Redis `PING`.
  - `.env` and `frontend/.env.local` remain gitignored; only `.env.example` and `frontend/.env.example` with safe fail-closed defaults are committed.

---

## 5. SSRF Guardrails & Provider / CI Hardening

### 5.1 HTTP Endpoint Mode (`backend/app/core/ssrf.py`, `backend/app/providers/http_endpoint.py`)
When an evaluation supplies a `targetUrl` (validated on `POST /api/v1/runs` regardless of provider and again inside the worker before connecting):
1. **URL Structure & Scheme Allowlist:**
   - Rejects control characters, missing hostname, embedded credentials (`https://user:pass@host`), URL fragments, and schemes other than `https` (`http` rejected unless `ALLOW_INSECURE_TARGET_HTTP=true`).
2. **Pre-Connect DNS Resolution & IP Blocklist:**
   - Resolves `socket.getaddrinfo(hostname, port, type=SOCK_STREAM)` and checks every returned IP (`is_blocked_ip`):
     - Loopback (`127.0.0.0/8`, `::1/128`), Private / RFC 1918 (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `fc00::/7`), Site-Local (`fec0::/10`), and any non-global address (`not addr.is_global`)
     - Link-Local & Cloud Metadata (`169.254.0.0/16` including `169.254.169.254`, `fe80::/10`, `fd00:ec2::254`)
     - CGNAT (`100.64.0.0/10`), Unspecified (`0.0.0.0/8`, `::/128`), Multicast (`224.0.0.0/4`, `ff00::/8`), Reserved, and IPv4-mapped IPv6 (`::ffff:0:0/96` unwrapped and checked identically).
3. **DNS Rebinding Protection (Connection Pinning):**
   - Connects directly to the validated resolved IP while preserving `Host` and TLS `sni_hostname` SNI verification.
4. **Redirect, Timeout & Resource Caps:**
   - `follow_redirects=False` across `HttpEndpointProvider` (`.stream()`), `GeminiProvider`, `OpenAICompatibleProvider`, and `github_reporter`.
   - `connect=5.0s`, `read=25.0s` timeouts, `1 MiB` (`1_048_576` bytes) max response cap, and `8 KiB` bounded error body reading (`_read_error_excerpt`).

### 5.2 GitHub Actions PR Gate Hardening (`.github/workflows/evalgate-pr-gate.yml`, `.github/scripts/evalgate_gate.py`)
- **Minimal Permissions & SHA-Pinned Actions:** Workflows restrict `permissions` to minimal scopes (`contents: read` for CI; `contents: read`, `pull-requests: write`, `statuses: write` for PR Gate); pin `actions/checkout`, `actions/setup-python`, and `actions/setup-node` to full 40-char Node 24 commit SHAs (`v6.1.0`, `v6.3.0`, `v6.5.0`); set `persist-credentials: false`; enforce step/job `timeout-minutes`; and pass all GitHub context values exclusively through `env:` (zero `${{ ... }}` interpolation inside `run:`).
- **Hardened Python Stdlib Runner:** Uses an explicit `urllib.request.OpenerDirector` (`HTTPHandler`, TLS-verified `HTTPSHandler`, `_NoRedirectHandler` blocking 3xx, no `FileHandler`), fails closed on DNS `OSError`, enforces URL & SSRF IP/DNS checks on `EVALGATE_API_URL`, `FRONTEND_BASE_URL` (requiring `https` public hosts unless local `EVALGATE_CLI_ALLOW_LOCALHOST=true`, which is forcibly ignored when `GITHUB_ACTIONS=true`), and public-HTTPS `TARGET_URL` (`ALLOW_INSECURE_TARGET_HTTP` forced `false` when `GITHUB_ACTIONS=true`), validates optional `EVALGATE_PROJECT_SLUG` (`owner/repo`) and `run_id` (`^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$` + `quote(..., safe="")`), caps responses at `1 MiB` and `$GITHUB_STEP_SUMMARY` at `900_000` bytes, redacts secrets in logs, and sanitizes PR strings.

---

## 6. Secret Redaction & ReDoS Protection

- **Synchronous Redaction (`backend/app/core/redaction.py`):** Runs inside `structlog` (after `structlog.processors.format_exc_info` so exception tracebacks are scrubbed too), `error_json_response` (scrubbing both `message` and `details` via `redact_value`), provider error paths, and worker persistence before writing `eval_results` or `eval_runs` to PostgreSQL.
- **Pre-Persistence Error Bounding (`sanitize_provider_error()`):** Runs `redact_secrets()` *before* collapsing whitespace and slicing to `MAX_PROVIDER_ERROR_LENGTH = 512`, preventing secrets straddling the truncation boundary from leaking partial prefixes into `eval_results.provider_error`.
- **ReDoS Prevention (`backend/app/services/graders.py`):** Uses an O(n) `_extract_markdown_fence()` parser instead of backtracking regexes for markdown fence validation.

### Redacted Patterns (unified across Python backend, Next.js BFF, and PR Gate CLI — replaced with `[REDACTED]`)
- `Authorization:\s*Bearer\s+[A-Za-z0-9._\-]+` and standalone `Bearer\s+[A-Za-z0-9._\-]{12,}` (case-insensitive)
- `Authorization:\s*Basic\s+[A-Za-z0-9+/=._\-]+` and standalone `Basic\s+[A-Za-z0-9+/=]{16,}` (case-insensitive)
- `x-api-key` and `x-goog-api-key` headers/key-value pairs (case-insensitive)
- Query parameters: `?key=`, `?api_key=`, `?apiKey=`, `?token=`, `&access_token=`
- Google / Gemini API keys: `AIza[0-9A-Za-z_\-]{20,}`
- OpenAI / provider keys: `sk-[A-Za-z0-9_\-]{20,}`
- GitHub tokens: `(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9_]{20,}`, `github_pat_[A-Za-z0-9_]{20,}`
- EvalGate API keys: `eg_live_[A-Za-z0-9_\-]+`
- PEM Private Key blocks/headers: `-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----...`
- Embedded URL credentials (`http(s)://`, `postgres(ql)(+asyncpg)://`, `redis(s)://`, including empty-username URLs like `redis://:pass@host`)

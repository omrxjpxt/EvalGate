# EvalGate — Security Architecture & Controls

**Core Mandate (per [AGENTS.md](./AGENTS.md)):** Never hardcode API keys, expose credentials to browser bundles, allow SSRF into internal/cloud metadata infrastructure, or write unredacted secrets into logs or PostgreSQL traces.

---

## 1. Salted SHA-256 API Key Management

### 1.1 Key Format & Generation
- **Token Format:** `eg_live_<prefix8>_<secret43>`
  - `prefix`: `"eg_live_" + secrets.token_hex(4)` (16 chars max, stored plaintext in `api_keys.key_prefix` for O(1) lookup and display in UI/audit logs).
  - `secret`: `secrets.token_urlsafe(32)` (256 bits of CSPRNG entropy).
- **Per-Key Hashing:**
  - Generate `key_salt = os.urandom(16)` (16-byte random salt unique to each row).
  - Compute `key_hash = hashlib.sha256(key_salt + full_raw_key.encode("utf-8")).hexdigest()`.
  - Store **only** `(key_prefix, key_salt, key_hash)` in `api_keys`; return `full_raw_key` exactly once upon creation.

### 1.2 Verification, Scoping & Revocation
1. Parse `Authorization: Bearer <token>` (or `X-API-Key: <token>`). Reject malformed format immediately with `401 UNAUTHORIZED`.
2. Query candidate rows `WHERE key_prefix = :prefix AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at > now())`.
3. Compute `candidate_hash = hashlib.sha256(row.key_salt + raw_key_bytes).hexdigest()` and verify using constant-time `hmac.compare_digest(candidate_hash, row.key_hash)`.
4. Verify required scope (`runs:read`, `runs:write`, `suites:write`, `policy:write`); missing scope returns `403 INSUFFICIENT_SCOPE`.
5. Revocation sets `revoked_at = now()`, immediately blocking future requests across all worker/API instances.

---

## 2. Authentication Boundary, Next.js BFF Mutating Guards & Anti-Enumeration

- **Next.js BFF Secret Isolation:** Browser clients never receive `EVALGATE_API_KEY`, `GEMINI_API_KEY`, `OPENAI_API_KEY`, or `GITHUB_TOKEN`. Server Components and Next.js server Route Handlers inject `process.env.EVALGATE_API_KEY` strictly on the server (never `NEXT_PUBLIC_*`).
- **Next.js BFF Mutating Endpoint Protection (`POST /api/runs`, `POST /api/suites/*`, `PUT /api/policy`):**
  1. **Origin / CSRF Validation:** Mutating Route Handlers verify `Origin` / `Referer` strictly matches `FRONTEND_BASE_URL` (returning `403` on cross-site origins).
  2. **Operator Session Cookie:** Production mutating routes require a valid HMAC-signed HTTP-only `SameSite=Lax` operator session cookie verified against `EVALGATE_DASHBOARD_SECRET`. Local single-user development supports an explicit `EVALGATE_ALLOW_DEMO_MUTATIONS=true` opt-in (blocked/ignored when `NODE_ENV=production`).
  3. **Per-IP Rate Limiting:** BFF routes apply a Redis sliding-window limiter (e.g., `10 runs / min / IP`) before calling FastAPI to prevent unauthenticated LLM spend abuse.
- **Anti-Enumeration Rule (`404` over `403`):** Any resource lookup (`GET /api/v1/runs/{id}`, `GET /api/v1/suites/{slug}/cases`, etc.) scopes the SQL `WHERE` clause to the authenticated `project_id`. If the ID belongs to another project or does not exist, the API returns `404 RUN_NOT_FOUND` (never `403`) to prevent cross-project ID probing.

---

## 3. CORS & HTTP Security Headers

- **Strict CORS Policy (`FastAPI CORSMiddleware`):**
  - `allow_origins`: Explicit allowlist loaded from `CORS_ALLOW_ORIGINS` (e.g., `["http://localhost:3000"]` locally, exact dashboard domain in production). Never `"*"` alongside `allow_credentials=True`.
  - `allow_methods`: `["GET", "POST", "PUT", "DELETE", "OPTIONS"]`
  - `allow_headers`: `["Authorization", "Content-Type", "X-API-Key", "X-Request-Id"]`
  - `expose_headers`: `["X-Request-Id"]`
- **API & UI Headers:** Emit `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`.

---

## 4. Environment Variable & Secret Hygiene

| Variable | Classification | Handling Rule |
| :--- | :--- | :--- |
| `DATABASE_URL` | `SecretStr` | Loaded via Pydantic `BaseSettings`; never printed in startup banners or error payloads. |
| `REDIS_URL` | `SecretStr` | Loaded via Pydantic `BaseSettings`; password stripped in diagnostics. |
| `EVALGATE_API_KEY` | `SecretStr` | Used by CI runners (`${{ secrets.EVALGATE_API_KEY }}`) and Next.js SSR BFF only. |
| `GEMINI_API_KEY` / `OPENAI_API_KEY` | `SecretStr` | Passed strictly in outbound LLM provider headers inside worker memory. |
| `GITHUB_TOKEN` / App Private Key | `SecretStr` | Scoped strictly to `pull_requests: write` and `statuses: write`. When unset locally, GitHub sync cleanly executes in `dry_run` mode. |
| `EVALGATE_DASHBOARD_SECRET` | `SecretStr` | Signs HTTP-only operator session cookies for Next.js BFF mutating routes. |
| `EVALGATE_ALLOW_DEMO_MUTATIONS` | `bool = false` | Enables unauthenticated local dashboard writes strictly in non-production environments. |
| `FRONTEND_BASE_URL` | `str` | Canonical UI origin used for CORS, BFF `Origin` checks, and PR deep links (`http://localhost:3000` locally). |
| `ALLOW_INSECURE_TARGET_HTTP` | `bool = false` | Controls whether non-HTTPS `targetUrl` is permitted outside local dev; private/loopback IP blocks remain enforced by default. |

Repository rules: `.env` files remain gitignored; only `.env.example` with empty placeholder keys is committed.

---

## 5. SSRF Guardrails for HTTP Endpoint Mode (`HttpEndpointProvider`)

When an evaluation supplies a candidate `targetUrl` (evaluating a developer's staging/PR endpoint), both `POST /api/v1/runs` admission validation **and** the ARQ worker execution layer enforce defense-in-depth checks:

1. **URL Structure & Scheme Allowlist:**
   - Reject missing hostname, embedded credentials (`https://user:pass@host`), IP literals in production unless explicitly permitted, and schemes other than `https` (`http` rejected unless `ALLOW_INSECURE_TARGET_HTTP=true`).
2. **Pre-Connect DNS Resolution & IP Blocklist:**
   - Resolve `socket.getaddrinfo(hostname, port, type=SOCK_STREAM)` and convert every address via Python `ipaddress.ip_address`.
   - Reject (`422 VALIDATION_ERROR` at API submission, immediate case failure at worker runtime) if **any** resolved address falls inside:
     - Loopback (`127.0.0.0/8`, `::1/128`)
     - Private / RFC 1918 (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `fc00::/7`)
     - Link-Local & Cloud Metadata (`169.254.0.0/16` including AWS/GCP/Azure `169.254.169.254`, `fe80::/10`)
     - CGNAT (`100.64.0.0/10`), Unspecified (`0.0.0.0/8`, `::/128`), Multicast (`224.0.0.0/4`, `ff00::/8`), or IPv4-mapped IPv6 (`::ffff:0:0/96` unwrapped and checked identically).
3. **DNS Rebinding Protection (Connection Pinning):**
   - Connect directly to the already-validated resolved IP (`httpx` custom transport / socket connect override while preserving TLS `server_hostname` SNI verification) so an attacker DNS record with `TTL=0` cannot swap to `169.254.169.254` between validation and TCP connect.
4. **Redirect & Resource Caps:**
   - `follow_redirects=False` (prevent 302 redirects to internal URLs).
   - Strict `connect=5.0s`, `read=25.0s` timeouts and `1 MiB` max response body cap.

---

## 6. Secret Redaction Before Logging & DB Persistence

A synchronous deterministic sanitizer `redact_secrets(text: str) -> str` runs inside both:
1. Structured application log processors (`structlog`), **and**
2. Worker persistence pipelines immediately prior to writing `eval_results.output`, `judge_rationale`, or error diagnostics into PostgreSQL (`eval_runs.rule_violations`, `eval_results`).

### Redacted Patterns (replaced with `[REDACTED]`)
- `Authorization:\s*Bearer\s+[A-Za-z0-9._-]+`
- Google / Gemini API keys: `AIza[0-9A-Za-z_-]{30,}`
- OpenAI / provider keys: `sk-[A-Za-z0-9_-]{20,}`
- GitHub tokens: `(ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9_]{20,}`, `github_pat_[A-Za-z0-9_]{20,}`
- EvalGate API keys: `eg_live_[A-Za-z0-9_-]+`
- Database connection credentials in URLs: `(postgres(?:ql)?|redis)://[^:\s]+:[^@\s]+@` -> `\1://[REDACTED]@`

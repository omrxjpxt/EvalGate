# EvalGate

**Automated PR-level LLM evaluation, baseline diff inspection, and fail-closed merge gates.**  
Catch Draft 2020-12 JSON Schema breakage, ungrounded file citations, p95 latency spikes, provider outages, and cost regressions before code reaches `main`.

[![CI](https://github.com/omrxjpxt/EvalGate/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/omrxjpxt/EvalGate/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-1d1d1f?style=flat-square)](./LICENSE)
![Next.js 15](https://img.shields.io/badge/Next.js-15-000000?style=flat-square&logo=nextdotjs)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688?style=flat-square&logo=fastapi&logoColor=white)
![PostgreSQL 16](https://img.shields.io/badge/PostgreSQL-16-4169E1?style=flat-square&logo=postgresql&logoColor=white)
![Redis + ARQ](https://img.shields.io/badge/Redis_%2B_ARQ-Async_Worker-DC382D?style=flat-square&logo=redis&logoColor=white)
![Tailwind CSS](https://img.shields.io/badge/Tailwind_CSS-3.4-06B6D4?style=flat-square&logo=tailwindcss&logoColor=white)
![Tests: 87 pytest + 10 frontend](https://img.shields.io/badge/tests-87_pytest_%2B_10_node-1f8a3b?style=flat-square)

> **4 Dashboard Surfaces:** **Runs Explorer** (`/`) · **Side-by-Side Diff Inspector** (`/runs/[id]`) · **Versioned Golden Suites** (`/suites`) · **Gate Policy & Live PR Preview** (`/policies`)

---

## Dashboard Preview

### Runs Explorer (`/`)
![EvalGate Runs Explorer showing project switcher, pass/fail verdicts, schema error badges, and selected run inspector](docs/screenshots/runs-explorer.png)  
*Runs Explorer on the built-in `acme/codebase-ai` sandbox workspace (10 seeded runs) showing the top-bar Project Switcher, pass/fail verdicts, `schema err` telemetry, outcome barcode, and sticky run inspector.*

### Live Gemini Side-by-Side Diff Inspector (`/runs/[id]`)
![EvalGate Diff Inspector showing a live zero-mock Gemini 3.5 Flash-Lite baseline vs candidate run with LLM Judge badges](docs/screenshots/diff-inspector-live-gemini.png)  
*Live, zero-mock Gemini run (`gemini-3.5-flash-lite`, `baseline-v1` vs `candidate-v2`) on `omrxjpxt/evalgate-live-gemini`: real API latency (`2543ms` → `1658ms`), real token cost deltas (`\$0.0003` → `\$0.0002`), Draft 2020-12 JSON Schema validation, structured JSON diffing, and green `LLM Judge` provenance badges—not mocked data.*

### Versioned Golden Test Suites (`/suites`) & Gate Policy (`/policies`)

| Versioned Golden Suites (`/suites`) | Gate Policy & Live PR Preview (`/policies`) |
| :---: | :---: |
| ![EvalGate Test Suites with version selector and Draft 2020-12 JSON Schema inspector](docs/screenshots/test-suites.png) | ![EvalGate Gate Policy thresholds and rendered GitHub PR comment preview](docs/screenshots/gate-policy.png) |
| *Semver snapshots (`v2.2`–`v2.4`), category filters, Draft 2020-12 JSON Schema inspector, and single/JSONL import drawer.* | *Fail-closed merge thresholds paired with a real-time Rendered / Markdown GitHub PR comment preview.* |

---

## Architecture

```mermaid
flowchart LR
  BR["Browser Dashboard (/frontend)"] -->|"App Router + EventSource"| BFF["Next.js 15 BFF (/api/*)\nOrigin/Cookie Guard · Redis Sliding Window · SSE"]
  CI["GitHub Actions PR Gate\n(.github/scripts/evalgate_gate.py)"] -->|"Bearer CI Key (POST /api/v1/runs)"| API
  BFF -->|"Server-side EVALGATE_API_KEY"| API["FastAPI API (/backend)"]
  API -->|"Async SQLAlchemy 2.0"| PG[("PostgreSQL 16\n(127.0.0.1:5433)")]
  API -->|"Enqueue run_evaluation + Pub/Sub"| RD[("Redis 7\n(127.0.0.1:6379)")]
  RD -->|"Dequeue + Heartbeats"| WK["ARQ Worker Pool\n3-Stage Grader · 429 Pacing · 60s Reaper"]
  WK -->|"Gemini · OpenAI-Compat · Mock\nSSRF-Pinned HTTP Target"| PRV["LLM / Target Providers"]
  WK -->|"Persist eval_results + judge_source + provider_error"| PG
  WK -->|"Sticky <!-- evalgate:report --> + statuses/{sha}"| GH["GitHub REST API (or dry_run)"]
```

---

## Core Capabilities

- **Multi-Project Workspaces & Scoped Keys:**
  - Switch projects from the top-bar **Project Switcher** across all 4 routes and viewports (`acme/codebase-ai` is clearly marked `Sandbox` inside the dropdown only). URL `?project=` parameters are validated by `frontend/src/middleware.ts` and propagated across SSR, client mutations, and PR comment links so every surface stays in sync.
  - List projects efficiently via PostgreSQL `DISTINCT ON (project_id)` in `GET /api/v1/projects`.
  - Create new projects via **`+ New project`** (`POST /api/v1/projects`), which provisions an empty `v1.0` suite, default gate policy, and a one-time **project-scoped CI key** (`eg_live_...`, salted SHA-256 hash stored only).
  - Mint workspace-wide **operator keys** (`api_keys.project_id IS NULL`) via `python -m app.db.seed --issue-key`, or single-project CI keys bound to `acme/codebase-ai` via `--project-key`.
- **4 Execution Providers (`GET /api/v1/providers/status`):**
  1. **`gemini` (Live Google Gemini REST API):** Active catalog — `gemini-3.5-flash-lite` (default, \$0.30/\$2.50 per 1M), `gemini-helium` (\$1.50/\$7.50), `gemini-3.8-flash` (\$0.75/\$3.75), and `gemini-4-hydrogen` (\$1.50/\$7.50) — plus custom model ID input (e.g., `gemini-4-neon`, `gemini-4-carbon`). Skips internal thinking parts, counts `candidatesTokenCount + thoughtsTokenCount`, paces runs sequentially (`Semaphore(1)`), and honors bounded `429` `Retry-After` backoff (capped at `30s`).
  2. **`openai-compatible`:** Standard `/v1/chat/completions` adapter for OpenAI, Groq, OpenRouter, Ollama, or vLLM gateways (SSRF-pinned; local loopback requires non-production `EVALGATE_ALLOW_LOCAL_TARGETS=true`).
  3. **`http-endpoint`:** SSRF-pinned HTTP evaluator for staging/preview agent or RAG endpoints.
  4. **`mock-deterministic`:** Zero-network deterministic provider for offline dev/CI, explicitly tagged with a neutral **`MOCK`** badge across the UI and PR Gate summaries.
- **Generic `Prompt / Config Variant` Tracking:** Free-text variant field in the **Run eval** modal (optional, defaults to `"default"`) supporting non-RAG apps (agents, classifiers, extractors) while keeping `chunking` backwards-compatible on the API and DB (`configVariant` accepted as an alias on `POST /api/v1/runs`).
- **3-Stage Grading Pipeline & Judge Provenance (`app/services/graders.py`):**
  1. **Stage 1 — Draft 2020-12 JSON Schema Validator** with O(n) markdown-fence rejection, `FORMAT_CHECKER`, top-level array support, `NaN`/`Infinity` rejection, and `$` root diagnostics.
  2. **Stage 2 — Grounded Citation & Fact Checker** verifying cited repository file paths (`src/`, `lib/`, `app/`, etc.) and expected-fact coverage with word-boundary matching.
  3. **Stage 3 — LLM-as-Judge Rubric Scorer (`EVALGATE_JUDGE_MODEL`, default `gemini-3.5-flash-lite`)** returning a 1.0–5.0 score and concise rationale inside untrusted-output delimiters with fence/thinking-part unwrapping, non-finite/`bool` score rejection, and single `429` retry. Falls back cleanly to deterministic heuristic scoring when unconfigured or failing, persisting explicit **`judge_source`** (`"llm"` vs `"heuristic"`) rendered as **`LLM Judge`** / **`Heuristic`** badges in Diff Inspector.
- **Granular, Redacted Provider Error Telemetry:** Transport/auth/timeout/429 failures persist a bounded (`<= 512` chars), pre-redacted `provider_error` on `eval_results` with `schema_valid=true` and `schema_errors=[]`, keeping endpoint/key outages unmistakably separate from model JSON Schema regressions.
- **Race-Safe Superseding, Resume & Reaper (`app/worker/tasks.py`):** Force-pushes cancel older `RUNNING` PR jobs (`CANCELLED`), per-case retries (`MAX_CASE_TRIES = 4`) resume idempotently (`ON CONFLICT DO NOTHING`), and a 60s ARQ cron (`reap_stale_runs`) fail-closes jobs whose heartbeat expires after 5 minutes.

---

## Security & Reliability Highlights

- **Salted SHA-256 API Keys & Anti-Enumeration:** Tokens (`eg_live_<prefix>_<secret>`) use 16-byte CSPRNG salts and constant-time `hmac.compare_digest` verification. Operator keys carry `projects:read`/`projects:write` in addition to project scopes; cross-project lookups return `404` rather than `403`.
- **SSRF Connection Pinning & Origin-Bound Credentials (`app/core/ssrf.py`, `app/providers/openai_compatible.py`):** Blocks loopback, RFC 1918, link-local/cloud metadata (`169.254.169.254`, `fd00:ec2::254`), site-local (`fec0::/10`), CGNAT (`100.64.0.0/10`), non-global, and unwrapped IPv4-mapped IPv6 targets; pins TCP connections to validated IPs; disables redirects (`follow_redirects=False`); and caps responses at `1 MiB` (`8 KiB` on errors). Server-held `OPENAI_API_KEY` is attached **only** when the target origin strictly matches `effective_openai_base_url`. Local Ollama/vLLM loopback access requires `EVALGATE_ALLOW_LOCAL_TARGETS=true` and is forcibly disabled when `ENVIRONMENT=production`.
- **Synchronous Unified Secret Redaction:** `sanitize_provider_error()` runs `redact_secrets()` *before* collapsing whitespace and bounding length across Python, Next.js BFF, and the PR Gate CLI (scrubbing Bearer/Basic/`x-api-key`/`x-goog-api-key` headers, query params, `AIza`, `sk-`, GitHub tokens, `eg_live_`, PEM keys, and URL/Postgres/Redis DSN credentials).
- **Hardened Next.js 15 BFF & Operator Auth (`frontend/src/lib/bff/`):** Server-only secret isolation (`assertServerOnly()`), `guardRead()` session enforcement on all `GET /api/*` routes and SSR fetches in production (`/login`, `/api/auth/{login,logout,session}`), `Origin`/`Referer` + `Sec-Fetch-Site` CSRF validation, timing-safe HMAC operator session cookies (`EVALGATE_ALLOW_DEMO_MUTATIONS=false` default, ignored in production), atomic Redis ZSET sliding-window per-IP rate limiting (`EVALGATE_TRUST_PROXY=false` default), `redirect: "manual"`, path-traversal checks (`isValidResourceId`), streaming body caps (`413`), CSP/HSTS headers, and disabled `/docs` in production.
- **Container & SHA-Pinned CI Defaults:** [`backend/Dockerfile`](backend/Dockerfile) runs deterministic multi-stage `python:3.12-slim` (no `apt-get upgrade`) as non-root `uid=10001:10001` (`evalgate`). [`docker-compose.yml`](docker-compose.yml) binds ports strictly to `127.0.0.1` with `no-new-privileges:true` and runs a one-shot `backend-migrate` service (`alembic upgrade head`) before `backend-api` and `backend-worker` start. GitHub Actions workflows pin every action to a full 40-char Node 24 commit SHA.

---

## Local Quickstart (Root `.env` + Optional Zero-Key Mode)

Backend services (`uvicorn` and `arq`) load environment variables from the **repository-root `.env`** (`env_file=(".env", "<repo_root>/.env")` — **not** `backend/.env`). Leave `GEMINI_API_KEY` empty to run completely offline with `mock-deterministic`, or set it in root `.env` for live Gemini runs and Stage 2 `LLM Judge` grading.

### 1. Configure Root `.env` and Start PostgreSQL 16 (`5433`) & Redis 7 (`6379`)
```bash
cp .env.example .env
# Optional: set GEMINI_API_KEY and/or EVALGATE_JUDGE_MODEL (default: gemini-3.5-flash-lite) in .env
docker compose up -d
```

### 2. Migrate Schema, Seed `acme/codebase-ai`, and Configure `frontend/.env.local`
```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

alembic upgrade head
python -m app.db.seed --issue-key   # mints an operator/workspace key for the dashboard
# (or add --project-key to mint a single-project CI key bound to acme/codebase-ai)
```
Copy `frontend/.env.example` to `frontend/.env.local`, paste the minted `eg_live_...` key into `EVALGATE_API_KEY`, and set `EVALGATE_ALLOW_DEMO_MUTATIONS=true` for local unauthenticated dashboard writes (`false` by default in production):
```bash
cd ..
cp frontend/.env.example frontend/.env.local
# In frontend/.env.local, set:
#   EVALGATE_API_KEY=<key printed above>
#   EVALGATE_ALLOW_DEMO_MUTATIONS=true
```

### 3. Boot FastAPI (`8000`), ARQ Worker, and Next.js Dashboard (`3000`)
```bash
# Terminal 1 — FastAPI backend (port 8000)
cd backend && .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000

# Terminal 2 — ARQ async worker + 60s reaper cron
cd backend && .venv/bin/arq app.worker.settings.WorkerSettings

# Terminal 3 — Next.js 15 dashboard + BFF (port 3000)
cd frontend && npm install && npm run dev
```
**Optional containerized backend (`--profile app`):** After setting `EVALGATE_API_KEY` (and optional `GEMINI_API_KEY` / `EVALGATE_JUDGE_MODEL`) in root `.env`, run:
```bash
docker compose --profile app up -d --wait
```
One-shot `backend-migrate` runs `alembic upgrade head` automatically before `backend-api` and `backend-worker` start as non-root `uid=10001(evalgate)`, with `/healthz` and `/readyz` returning HTTP `200`.

---

## PR Gate CLI (`.github/scripts/evalgate_gate.py`)

[`.github/workflows/evalgate-pr-gate.yml`](.github/workflows/evalgate-pr-gate.yml) executes the zero-dependency Python stdlib runner [`.github/scripts/evalgate_gate.py`](.github/scripts/evalgate_gate.py), which triggers `POST /api/v1/runs`, polls to terminal verdict (`PASS` → exit `0`, `FAIL` → exit `1`, `CANCELLED` → exit `0`), writes a sanitized Markdown summary to `$GITHUB_STEP_SUMMARY` (capped at `900_000` bytes), and displays `Provider / Model / Variant`, `MOCK` tags, and `Provider Errors`.

For local CLI testing against `http://127.0.0.1:8000`, set `EVALGATE_CLI_ALLOW_LOCALHOST=true` (default `false`, **unconditionally forced `false` when `GITHUB_ACTIONS=true`** so production CI SSRF rules remain locked to HTTPS public hosts):
```bash
EVALGATE_CLI_ALLOW_LOCALHOST=true \
EVALGATE_API_URL=http://127.0.0.1:8000 \
FRONTEND_BASE_URL=http://localhost:3000 \
EVALGATE_API_KEY="<project-scoped eg_live_ key>" \
EVALGATE_PROJECT_SLUG="acme/codebase-ai" \
SUITE_NAME="codebase-ai-core" \
PROVIDER="mock-deterministic" \
MODEL="mock-deterministic" \
CONFIG_VARIANT="cli-check-v1" \
BRANCH="main" \
COMMIT_SHA="abc1234" \
GITHUB_STEP_SUMMARY=/tmp/evalgate-step-summary.md \
python3 .github/scripts/evalgate_gate.py
```

---

## Environment Variables (`.env.example`)

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `DATABASE_URL` | `postgresql+asyncpg://...localhost:5433/evalgate` | Async PostgreSQL 16 DSN |
| `REDIS_URL` | `redis://localhost:6379/0` | Redis 7 URL (ARQ queue, SSE Pub/Sub, BFF rate limit) |
| `ENVIRONMENT` | `development` | Forces strict SSRF defaults when `production` |
| `CORS_ALLOW_ORIGINS` | `["http://localhost:3000"]` | Explicit origin allowlist (wildcards rejected) |
| `FRONTEND_BASE_URL` | `http://localhost:3000` | Canonical UI origin for CSRF checks & PR deep links |
| `EVALGATE_API_KEY` | *(empty)* | Backend/BFF/CI `eg_live_...` API key (fail-closed) |
| `EVALGATE_DASHBOARD_SECRET` | *(empty)* | HMAC secret for operator session cookie (fail-closed) |
| `EVALGATE_ALLOW_DEMO_MUTATIONS` | `false` | Local non-prod UI write opt-in (ignored in production) |
| `DEFAULT_PROJECT_SLUG` | `acme/codebase-ai` | Fallback active project when no cookie/header is set |
| `EVALGATE_TRUST_PROXY` | `false` | Trust `x-forwarded-for` / `x-real-ip` in BFF rate limiting (enable only behind a reverse proxy) |
| `EVALGATE_PROJECT_SLUG` | *(empty)* | Optional strict `owner/repo` header selector (`X-EvalGate-Project`) for BFF and PR Gate CLI |
| `GEMINI_API_KEY` | *(empty)* | Enables live Gemini generation & Stage 3 LLM Judge |
| `EVALGATE_JUDGE_MODEL` | `gemini-3.5-flash-lite` | Gemini model used by Stage 3 rubric judge |
| `OPENAI_API_KEY` / `OPENAI_COMPATIBLE_API_KEY` | *(empty)* | Credentials for `openai-compatible` provider |
| `OPENAI_BASE_URL` / `OPENAI_COMPATIBLE_BASE_URL` | `https://api.openai.com/v1` | Endpoint base URL (OpenAI, Groq, OpenRouter, Ollama, vLLM) |
| `OPENAI_COMPATIBLE_DEFAULT_MODEL` | `gpt-4o-mini` | Default model shown for `openai-compatible` |
| `GITHUB_TOKEN` | *(empty)* | Enables live PR comments/statuses (`dry_run` when unset) |
| `ALLOW_INSECURE_TARGET_HTTP` | `false` | Non-prod HTTP opt-in for target URLs (forced `false` in prod) |
| `EVALGATE_ALLOW_LOCAL_TARGETS` | `false` | Non-prod loopback opt-in for Ollama/vLLM/local targets (forced `false` in prod) |
| `CASE_CONCURRENCY` | `5` | Max concurrent cases per run (Gemini forced to `1` for free-tier RPM pacing) |
| `LOG_LEVEL` | `INFO` | Structured `structlog` level |

---

## Verification Commands

```bash
# Backend lint, strict typecheck (64 source files), migrations (5), and 87-test pytest suite
cd backend
alembic upgrade head
.venv/bin/ruff check . && .venv/bin/mypy app tests && .venv/bin/pytest -v

# Frontend audit, unit tests (10), typecheck, ESLint, and Next.js 15 production build
cd ../frontend
npm audit --omit=dev --audit-level=high && npm test && npm run typecheck && npm run lint && npm run build

# CI gate script syntax, lint, and strict typecheck (from repo root)
cd ..
python3 -m py_compile .github/scripts/evalgate_gate.py
backend/.venv/bin/ruff check --config backend/pyproject.toml .github/scripts/evalgate_gate.py
backend/.venv/bin/mypy --strict .github/scripts/evalgate_gate.py
```

---

## Documentation Index

- [PRD.md](./PRD.md) · [ARCHITECTURE.md](./ARCHITECTURE.md) · [DATABASE_SCHEMA.md](./DATABASE_SCHEMA.md) · [API_CONTRACTS.md](./API_CONTRACTS.md) · [SECURITY.md](./SECURITY.md) · [TESTING.md](./TESTING.md) · [DESIGN_SYSTEM.md](./DESIGN_SYSTEM.md) · [LICENSE](./LICENSE)

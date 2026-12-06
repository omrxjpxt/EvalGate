# EvalGate

**Automated PR-level LLM evaluation, baseline diff inspection, and fail-closed merge gates.**  
Catch Draft 2020-12 JSON Schema breakage, ungrounded file citations, p95 latency spikes, and cost regressions before code reaches `main`.

[![CI](https://github.com/omrxjpxt/EvalGate/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/omrxjpxt/EvalGate/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-1d1d1f?style=flat-square)](./LICENSE)
![Next.js 15](https://img.shields.io/badge/Next.js-15-000000?style=flat-square&logo=nextdotjs)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688?style=flat-square&logo=fastapi&logoColor=white)
![PostgreSQL 16](https://img.shields.io/badge/PostgreSQL-16-4169E1?style=flat-square&logo=postgresql&logoColor=white)
![Redis + ARQ](https://img.shields.io/badge/Redis_%2B_ARQ-Async_Worker-DC382D?style=flat-square&logo=redis&logoColor=white)
![Tailwind CSS](https://img.shields.io/badge/Tailwind_CSS-3.4-06B6D4?style=flat-square&logo=tailwindcss&logoColor=white)
![GitHub Actions](https://img.shields.io/badge/GitHub_Actions-PR_Gate-2088FF?style=flat-square&logo=githubactions&logoColor=white)

> **4 Dashboard Surfaces:** **Runs Explorer** (`/`) · **Side-by-Side Diff Inspector** (`/runs/[id]`) · **Versioned Golden Suites** (`/suites`) · **Gate Policy & Live PR Preview** (`/policies`)

---

## Architecture

```mermaid
flowchart LR
  BR["Browser Dashboard (/frontend)"] -->|"App Router + EventSource"| BFF["Next.js 15 BFF (/api/*)\nOrigin/Cookie Guard · Redis Sliding Window · SSE"]
  CI["GitHub Actions PR Gate\n(.github/workflows/evalgate-pr-gate.yml)"] -->|"Bearer API Key (POST /api/v1/runs)"| API
  BFF -->|"Server-side EVALGATE_API_KEY"| API["FastAPI API (/backend)"]
  API -->|"Async SQLAlchemy 2.0"| PG[("PostgreSQL 16\n(127.0.0.1:5433)")]
  API -->|"Enqueue run_evaluation + Pub/Sub"| RD[("Redis 7\n(127.0.0.1:6379)")]
  RD -->|"Dequeue + Heartbeats"| WK["ARQ Worker Pool\n3-Stage Grader · Idempotent Resume · 60s Reaper"]
  WK -->|"Gemini · OpenAI-Compat · Mock\nSSRF-Pinned HTTP Target"| PRV["LLM / Target Providers"]
  WK -->|"Persist eval_results + verdict"| PG
  WK -->|"Sticky <!-- evalgate:report --> + statuses/{sha}"| GH["GitHub REST API (or dry_run)"]
```

---

## Core Engineering Capabilities

- **3-Stage Grading Pipeline (`app/services/graders.py`):**
  1. **Draft 2020-12 JSON Schema Validator** with O(n) markdown-fence rejection (`$` root diagnostics on malformed or wrapped JSON).
  2. **Grounded Citation & Fact Checker** verifying cited repository file paths against `context_hint` / `expected_facts`.
  3. **1.0–5.0 Rubric Judge & Policy Gate (`app/services/diff_engine.py`)** paired strictly against the latest passing `main` baseline (`verdict == "PASS"`, handling `null` bootstrap baselines cleanly).
- **Race-Safe Force-Push Superseding:** New commits on an open PR transactionally cancel older in-flight `RUNNING` jobs (`verdict = "CANCELLED"`, `superseded_by_run_id`), excluding them from `Failed` regression counts and skipping stale PR comments under a per-PR Redis lock (`gh:pr_lock`).
- **Idempotent Per-Case Retries & Crash Recovery (`app/worker/tasks.py`):** Queries completed `eval_results` before resuming (`INSERT ... ON CONFLICT (eval_run_id, test_case_id) DO NOTHING`), retries transient `429`/`5xx`/transport failures per case (`MAX_CASE_TRIES = 4`), and runs a 60s ARQ heartbeat reaper (`reap_stale_runs`) to fail-close stale jobs after 5 minutes.

---

## Security & Reliability Highlights

- **Salted SHA-256 API Keys & Anti-Enumeration:** Tokens (`eg_live_<prefix>_<secret>`) use per-key 16-byte CSPRNG salts, constant-time `hmac.compare_digest` verification, and scoped capabilities (`runs:*`, `suites:*`, `policy:*`); cross-project lookups return `404` rather than `403`.
- **SSRF Connection Pinning (`app/core/ssrf.py`):** Validates `targetUrl` across loopback, RFC 1918, link-local/cloud metadata (`169.254.169.254`, `fd00:ec2::254`), site-local (`fec0::/10`), non-global, CGNAT (`100.64.0.0/10`), and unwrapped IPv4-mapped IPv6 ranges; pins TCP connections to the validated IP (defeating DNS rebinding), disables redirects (`follow_redirects=False`), caps responses at `1 MiB` (`8 KiB` on errors), and enforces strict timeouts.
- **Synchronous Secret Redaction & Bounded Inputs:** `redact_secrets()` scrubs Bearer/`x-goog-api-key` headers, `AIza`, `sk-`, GitHub tokens, `eg_live_`, PEM private keys, and Postgres/Redis DSN credentials before `structlog` JSON logging (`format_exc_info`) and PostgreSQL persistence; JSONL imports enforce `1 MiB` streaming body limits (`413`), `500`-line caps, and `64 KiB` schema caps.
- **Hardened Next.js 15 BFF (`frontend/src/lib/bff/`):** Server-only secret isolation (`assertServerOnly()`), `Origin`/`Referer` + `Sec-Fetch-Site` CSRF validation, timing-safe HMAC operator session cookies (fail-closed `EVALGATE_ALLOW_DEMO_MUTATIONS=false` default, ignored in production), atomic Redis ZSET sliding-window per-IP rate limiting (fail-closed in production), path-traversal checks (`isValidResourceId`), streaming request size caps (`413`), security headers (`X-Frame-Options: DENY`, `nosniff`, `Referrer-Policy`, `Permissions-Policy`), and `AbortController` SSE teardown.
- **Least-Privilege CI & Container Defaults:** [`.github/workflows/evalgate-pr-gate.yml`](.github/workflows/evalgate-pr-gate.yml) pins `permissions` (`contents: read`, `pull-requests: write`, `statuses: write`), `persist-credentials: false`, step timeouts, and `env:`-only inputs; [`backend/Dockerfile`](backend/Dockerfile) runs non-root (`10001:10001`), and [`docker-compose.yml`](docker-compose.yml) binds ports strictly to `127.0.0.1` with `no-new-privileges:true`.

---

## 3-Step Local Quickstart (Zero API Key Needed)

Run the full stack offline using the deterministic `mock-deterministic` provider (`GEMINI_API_KEY` and `GITHUB_TOKEN` stay empty; GitHub PR sync writes deterministic `dry_run` payloads locally):

### 1. Start PostgreSQL 16 (`5433`) & Redis 7 (`6379`)
```bash
cp .env.example .env
docker compose up -d
```

### 2. Migrate Schema, Seed `acme/codebase-ai`, and Configure Dashboard Env
```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

alembic upgrade head
python -m app.db.seed --issue-key
```
Copy `frontend/.env.example` to `frontend/.env.local`, paste the printed `eg_live_...` key into `EVALGATE_API_KEY`, and set `EVALGATE_ALLOW_DEMO_MUTATIONS=true` for local unauthenticated dashboard writes (`frontend/.env.example` defaults to `false` fail-closed):
```bash
cd ..
cp frontend/.env.example frontend/.env.local
# In frontend/.env.local, set:
#   EVALGATE_API_KEY=<key printed above>
#   EVALGATE_ALLOW_DEMO_MUTATIONS=true
```

### 3. Boot FastAPI (`8000`), ARQ Worker, and Next.js Dashboard (`3000`)
Run in three terminals from the repository root (or optionally run `backend-api` + `backend-worker` via `docker compose --profile app up -d` after setting `EVALGATE_API_KEY` in `.env`):
```bash
# Terminal 1 — FastAPI backend (port 8000)
cd backend && .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000

# Terminal 2 — ARQ async worker + 60s reaper cron
cd backend && .venv/bin/arq app.worker.settings.WorkerSettings

# Terminal 3 — Next.js 15 dashboard + BFF (port 3000)
cd frontend && npm install && npm run dev
```
Open [http://localhost:3000](http://localhost:3000), click **Run eval**, select `mock-deterministic`, and watch live SSE progress stream `0/25 → 25/25` into `/runs/[id]` (or trigger via `POST http://127.0.0.1:8000/api/v1/runs` with `Authorization: Bearer $EVALGATE_API_KEY`).

---

## GitHub Actions Integration

PR merge gating is defined in [`.github/workflows/evalgate-pr-gate.yml`](.github/workflows/evalgate-pr-gate.yml) backed by the zero-dependency Python stdlib runner [`.github/scripts/evalgate_gate.py`](.github/scripts/evalgate_gate.py), which triggers `POST /api/v1/runs`, polls until terminal verdict (`PASS`, `FAIL`, or `CANCELLED`), writes `$GITHUB_STEP_SUMMARY`, and blocks merges on `FAIL`.

---

## Verification Commands

```bash
# Backend lint, strict typecheck, and 44-case pytest suite (requires Postgres on 5433 & Redis on 6379)
cd backend
.venv/bin/ruff check . && .venv/bin/mypy app tests && .venv/bin/pytest -v

# Frontend typecheck, ESLint, and Next.js 15 production build
cd ../frontend
npm run typecheck && npm run lint && npm run build

# CI gate script syntax, lint, and strict typecheck (from repo root)
cd ..
python3 -m py_compile .github/scripts/evalgate_gate.py
backend/.venv/bin/ruff check --config backend/pyproject.toml .github/scripts/evalgate_gate.py
backend/.venv/bin/mypy --strict .github/scripts/evalgate_gate.py
```

---

## Architecture & Blueprint Docs

- [PRD.md](./PRD.md) · [ARCHITECTURE.md](./ARCHITECTURE.md) · [DATABASE_SCHEMA.md](./DATABASE_SCHEMA.md) · [API_CONTRACTS.md](./API_CONTRACTS.md) · [SECURITY.md](./SECURITY.md) · [TESTING.md](./TESTING.md) · [DESIGN_SYSTEM.md](./DESIGN_SYSTEM.md) · [LICENSE](./LICENSE)

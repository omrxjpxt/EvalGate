# EvalGate

PR-level LLM evaluation, baseline diff inspection, and automated merge gates — catch structured schema breakage, ungrounded citations, latency spikes, and cost regressions before shipping.

![Next.js 15](https://img.shields.io/badge/Next.js-15-000000?style=flat-square&logo=nextdotjs)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688?style=flat-square&logo=fastapi&logoColor=white)
![PostgreSQL 16](https://img.shields.io/badge/PostgreSQL-16-4169E1?style=flat-square&logo=postgresql&logoColor=white)
![Redis + ARQ](https://img.shields.io/badge/Redis_%2B_ARQ-Async_Worker-DC382D?style=flat-square&logo=redis&logoColor=white)
![Tailwind CSS](https://img.shields.io/badge/Tailwind_CSS-3.4-06B6D4?style=flat-square&logo=tailwindcss&logoColor=white)
![GitHub Actions](https://img.shields.io/badge/GitHub_Actions-PR_Gate-2088FF?style=flat-square&logo=githubactions&logoColor=white)

---

## Architecture

```mermaid
flowchart LR
  BR["Browser Dashboard (/frontend)"] -->|"Next.js App Router + EventSource"| BFF["Next.js 15 BFF (/api/*)\nCSRF Origin + Cookie Auth\nRedis Rate Limit + Unbuffered SSE"]
  CI["GitHub Actions PR Gate"] -->|"Bearer API Key (POST /api/v1/runs)"| API
  BFF -->|"Server-side EVALGATE_API_KEY"| API["FastAPI API (/backend)"]
  API -->|"Async SQLAlchemy 2.0"| PG[("PostgreSQL 16")]
  API -->|"Enqueue run_evaluation + Pub/Sub"| RD[("Redis 7")]
  RD -->|"Dequeue + Heartbeats"| WK["ARQ Worker Pool\n3-Stage Grader · Idempotent Resume · 60s Reaper"]
  WK -->|"Gemini · OpenAI-Compat · Mock\nSSRF-Pinned HTTP Target"| PRV["LLM / Target Providers"]
  WK -->|"Persist eval_results + verdict"| PG
  WK -->|"Sticky <!-- evalgate:report --> + statuses/{sha}"| GH["GitHub REST API (or dry_run)"]
```

---

## Key Engineering Highlights

- **Deterministic 3-Stage Grading Pipeline:**
  1. **Draft 2020-12 JSON Schema Contract Validator** with fence-stripping rejection (`$` root diagnostics on malformed or markdown-wrapped outputs).
  2. **Grounded File Citations & Assertion Checker** verifying cited repository paths and `expectedFacts` coverage.
  3. **1.0–5.0 Rubric Judge & Policy Gate** paired against the latest passing `main` baseline (failing `main` builds never corrupt baselines; bootstrap projects handle `null` baselines cleanly).
- **Race-Safe Force-Push Superseding:** New commits on the same PR transactionally transition older in-flight `RUNNING` jobs to `CANCELLED` (`superseded_by_run_id`), excluded from failure regression counts and blocked from posting out-of-order PR comments.
- **Idempotent Per-Case Retries (No Double-Billing):** Worker recovery queries existing `eval_results` (`INSERT ... ON CONFLICT (eval_run_id, test_case_id) DO NOTHING`), retries transient `429`/`5xx`/timeouts per case (`max_case_tries = 4`), persists single-case `FAIL` diagnostics cleanly when exhausted, and runs a 60s ARQ heartbeat reaper (`reap_stale_runs`) to fail-close crashed jobs.
- **SSRF Connection Pinning & Secret Redaction:** HTTP target endpoints validate URLs pre-connect against private, loopback, link-local/metadata (`169.254.169.254`), CGNAT, and IPv4-mapped IPv6 ranges, pin outbound connections directly to the validated IP (defeating DNS rebinding) with `follow_redirects=False`, and apply synchronous `redact_secrets()` before logging or DB persistence.
- **Next.js BFF Secret Isolation:** `EVALGATE_API_KEY`, `EVALGATE_DASHBOARD_SECRET`, provider keys, and `GITHUB_TOKEN` never reach browser JS bundles. Mutating `/api/*` handlers enforce strict same-origin `Origin`/`Referer` checks, HMAC-signed HTTP-only cookies (with non-prod `EVALGATE_ALLOW_DEMO_MUTATIONS=true` opt-in), Redis per-IP sliding-bucket throttling, and unbuffered Node.js SSE passthrough with `AbortController` teardown.

---

## Local Quickstart (Zero API Key Needed)

Run everything offline with the built-in `mock-deterministic` provider:

### 1. Start PostgreSQL 16 (`5433`) & Redis 7 (`6379`)
```bash
cp .env.example .env
docker compose up -d
```

### 2. Migrate Schema & Seed Sample Workspace (`acme/codebase-ai`)
```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

alembic upgrade head
python -m app.db.seed --issue-key
```
Copy the printed dev API key into `frontend/.env.local` (leave `GEMINI_API_KEY` and `GITHUB_TOKEN` empty for zero-spend deterministic runs and local GitHub `dry_run` payloads):
```bash
cd ..
cp frontend/.env.example frontend/.env.local
# Edit frontend/.env.local and set EVALGATE_API_KEY=<key printed above>
```

### 3. Boot FastAPI, ARQ Worker, and Next.js Dashboard
Open three terminals:
```bash
# Terminal 1 — FastAPI backend (port 8000)
cd backend && .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000

# Terminal 2 — ARQ async worker + 60s reaper cron
cd backend && .venv/bin/arq app.worker.settings.WorkerSettings

# Terminal 3 — Next.js 15 dashboard + BFF (port 3000)
cd frontend && npm install && npm run dev
```

### 4. Trigger a Live Evaluation Run
- **From the UI:** Open [http://localhost:3000](http://localhost:3000), click **Run eval**, choose `mock-deterministic`, and watch SSE progress stream `0/25 → 25/25` into `/runs/[id]`.
- **From the CLI:**
  ```bash
  export EVALGATE_API_KEY="<paste-key-from-seed>"

  RUN_ID=$(curl -sf -X POST http://127.0.0.1:8000/api/v1/runs \
    -H "Authorization: Bearer $EVALGATE_API_KEY" \
    -H "Content-Type: application/json" \
    -d '{"branch":"feat/ast-chunking-flash","commitSha":"demo042","prNumber":420,"provider":"mock-deterministic","model":"mock-deterministic","chunking":"ast-treesitter"}' \
    | python3 -c "import json,sys; print(json.load(sys.stdin)['run']['id'])")

  curl -N -H "Authorization: Bearer $EVALGATE_API_KEY" \
    "http://127.0.0.1:8000/api/v1/runs/${RUN_ID}/stream"
  ```

---

## GitHub Actions Integration

PR merge gating is defined in [`.github/workflows/evalgate-pr-gate.yml`](.github/workflows/evalgate-pr-gate.yml) backed by the zero-dependency Python stdlib runner [`.github/scripts/evalgate_gate.py`](.github/scripts/evalgate_gate.py):

```yaml
on:
  pull_request:
    types: [opened, synchronize, reopened]
  push:
    branches: [main]

jobs:
  evalgate-gate:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - env:
          EVALGATE_API_URL: ${{ vars.EVALGATE_API_URL }}
          EVALGATE_API_KEY: ${{ secrets.EVALGATE_API_KEY }}
          PR_NUMBER: ${{ github.event.pull_request.number || '' }}
          BRANCH: ${{ github.head_ref || github.ref_name }}
          COMMIT_SHA: ${{ github.event.pull_request.head.sha || github.sha }}
        run: python3 .github/scripts/evalgate_gate.py
```

---

## Verification Commands

```bash
# Backend lint, strict typecheck, and 35-test suite (unit, integration, worker recovery)
cd backend
.venv/bin/ruff check . && .venv/bin/mypy app tests && .venv/bin/pytest -v

# Frontend typecheck, ESLint, and production build
cd ../frontend
npm run typecheck && npm run lint && npm run build
```

---

## Architecture & Blueprint Docs

- [PRD.md](./PRD.md) · [ARCHITECTURE.md](./ARCHITECTURE.md) · [DATABASE_SCHEMA.md](./DATABASE_SCHEMA.md) · [API_CONTRACTS.md](./API_CONTRACTS.md) · [SECURITY.md](./SECURITY.md) · [TESTING.md](./TESTING.md) · [DESIGN_SYSTEM.md](./DESIGN_SYSTEM.md)

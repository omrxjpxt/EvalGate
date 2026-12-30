# EvalGate — System Architecture

**Stack (locked per [AGENTS.md](./AGENTS.md)):**  
- **Frontend:** Next.js 15 (App Router, TypeScript, Tailwind CSS) in `/frontend`  
- **Backend API & Worker:** FastAPI (Python 3.12+, Pydantic v2, async SQLAlchemy 2.0, Alembic — 5 migrations through `20261229_0005`) + ARQ worker in `/backend`  
- **Persistence & Queue:** PostgreSQL 16 + Redis 7  
- **Model Providers:** Google Gemini API (`gemini-3.5-flash-lite`, `gemini-helium`, `gemini-3.8-flash`, `gemini-4-hydrogen`, plus custom IDs), OpenAI-Compatible API, Deterministic Mock Provider (`MOCK`), SSRF-guarded HTTP Endpoint Mode  
- **Orchestration:** Docker Compose (root `.env` loaded automatically by backend services)

---

## 1. High-Level System Topology

```mermaid
flowchart LR
  CI["GitHub Actions (evalgate-pr-gate.yml)"] -->|"POST /api/v1/runs (Bearer API Key)"| API["FastAPI App (/backend)"]
  UI["Next.js 15 Dashboard (/frontend)"] -->|"Server Components / BFF Fetch"| API
  API -->|"Async SQLAlchemy + asyncpg"| PG[("PostgreSQL 16")]
  API -->|"Enqueue run_evaluation"| RD[("Redis 7 (ARQ Queue)")]
  RD -->|"Dequeue + Retries (max_tries=4)"| WK["ARQ Worker Pool"]
  WK -->|"Direct Model / Prompt"| PRV["LLM Providers (Gemini · OpenAI-Compat · Mock)"]
  WK -->|"HTTP Endpoint Mode (SSRF Guarded)"| TGT["Target PR Staging App URL"]
  WK -->|"Draft 2020-12 Schema + Citation + LLM Judge"| GRD["Grading & Diff Engine"]
  GRD -->|"Persist results + run verdict"| PG
  WK -->|"Publish live progress ticks"| RD
  API -->|"SSE / Polling stream"| UI
  WK -->|"Upsert <!-- evalgate:report --> + Commit Status"| GH["GitHub REST API"]
```

---

## 2. Evaluation Execution Sequence

```mermaid
sequenceDiagram
  autonumber
  participant GH as GitHub Action / UI
  participant BFF as Next.js BFF (/api/*)
  participant API as FastAPI API (/api/v1)
  participant DB as PostgreSQL 16
  participant Redis as Redis / ARQ
  participant Worker as ARQ Worker
  participant Provider as Gemini / OpenAI / Mock
  participant GitHub as GitHub PR API

  GH->>API: POST /api/v1/runs (branch, commitSha, prNumber, model, chunking)
  API->>DB: Mark older RUNNING PR runs CANCELLED (superseded_by_run_id), resolve latest PASS main baseline, insert new eval_run (RUNNING)
  API->>Redis: enqueue_job("run_evaluation", run_id)
  API-->>GH: 202 Accepted { run }
  opt Browser live progress
    BFF->>API: Pipe /api/v1/runs/{id}/stream (force-dynamic SSE passthrough + AbortSignal)
  end

  Worker->>DB: Load test_cases, skip existing eval_results (idempotent resume), load policy
  par Bounded Concurrency (Semaphore=5) + Per-Case Retries (max_tries=4)
    Worker->>DB: Check run.verdict != CANCELLED before launching case
    Worker->>Provider: Execute prompt / HTTP target (per-case 30s timeout + 429/5xx backoff)
    Provider-->>Worker: Output text (or FAIL judge_score=1.0 after 4 retries)
    Worker->>Worker: Stage 1 (JSON Schema $) -> Stage 2 (Citations) -> Stage 3 (1-5 Judge)
    Worker->>Worker: Redact secrets synchronously before persistence
    Worker->>DB: INSERT ... ON CONFLICT DO NOTHING eval_result + update heartbeat & progress
  end

  Worker->>DB: Re-check run.verdict != CANCELLED; finalize aggregate verdict (PASS | FAIL)
  opt prNumber present
    Worker->>Redis: Acquire gh:pr_lock:{project_id}:{pr_number}
    Worker->>DB: Verify run is still latest non-cancelled head for PR
    alt GITHUB_TOKEN configured
      Worker->>GitHub: Upsert <!-- evalgate:report --> PR comment + Commit Status (statuses/{sha})
    else GITHUB_TOKEN absent (local dev)
      Worker->>DB: Persist dry_run Markdown & status payload + structured log
    end
  end
```

---

## 3. Core Backend Components (`/backend`)

### 3.1 FastAPI Application & Next.js BFF Boundary (`app/api/v1`, `app/schemas`)
- **Serialization Boundary (`CamelModel`):** Python domain & ORM models use idiomatic `snake_case`, while Pydantic response schemas inherit a shared `CamelModel(BaseModel)` configured with `alias_generator=to_camel, populate_by_name=True`. Every response JSON payload matches TypeScript types in `/frontend/src/lib/types.ts` cleanly (`EvalRun`, `GoldenTestCase`, `GatePolicy`, `CaseComparison`, `SideResult`, `SchemaValidationError`, `CaseOutcomeTick`).
- **Async Data Access:** Async SQLAlchemy 2.0 `AsyncSession` backed by `asyncpg` connection pooling; schema migrations managed exclusively via Alembic (`alembic upgrade head`).
- **Live Run Progress (`SSE` Passthrough + Polling):**
  - Primary dashboard polls `GET /api/v1/runs` or `GET /api/v1/runs/{id}`.
  - Real-time updates stream via `GET /api/v1/runs/{id}/stream`, proxied through Next.js App Router Route Handler (`/app/api/runs/[id]/stream/route.ts`) using `export const runtime = "nodejs"; export const dynamic = "force-dynamic";` and direct `return new Response(upstream.body, ...)` passthrough with `Content-Type: text/event-stream; charset=utf-8`, `Cache-Control: no-cache, no-transform`, and `X-Accel-Buffering: no`. Upstream fetches forward `request.signal` via `AbortController` so closing a browser tab immediately closes FastAPI/Redis listeners. Backend emits `: keepalive\n\n` every `15s`.
- **Next.js BFF & Auth:** Server-side `frontend/src/middleware.ts` strips any spoofed `x-evalgate-url-project` header, validates `?project=<owner/repo>`, and forwards it so SSR (`layout.tsx`/`page.tsx`), client mutations (`withActiveProjectQuery()`), and PR links stay synchronized. `GET /api/v1/projects` resolves latest passing baseline SHAs with PostgreSQL `DISTINCT ON (project_id)`. Server-side `guardRead()` enforces signed HTTP-only `evalgate_session` cookies on every `GET /api/*` route and SSR fetch in production (`/login`, `POST /api/auth/login`, `POST /api/auth/logout`, `GET /api/auth/session`). Mutating routes (`POST /api/runs`, `POST /api/projects`, `POST /api/projects/active`, `POST /api/suites/[slug]/cases`, `POST /api/suites/[slug]/import`, `PUT /api/policies`) enforce `Sec-Fetch-Site` and SameSite `Origin`/`Referer` validation, operator session auth (with non-prod `EVALGATE_ALLOW_DEMO_MUTATIONS=true` opt-in; defaults `false`), streaming body caps (`413`), `redirect: "manual"` upstream fetches, and atomic Redis ZSET sliding-window per-IP rate limiting (honoring proxy IPs only when `EVALGATE_TRUST_PROXY=true`) before forwarding `EVALGATE_API_KEY` server-side.

### 3.2 Redis + ARQ Async Worker (`app/worker`)
- **Job Dispatch:** `run_evaluation(ctx, run_id: str)` dequeued from Redis (`queue_name = "evalgate"`).
- **Rapid Force-Push Superseding & Deduplication:**
  - Duplicate triggers for the exact same `(project_id, commit_sha, dataset_version_id, model, chunking)` while `verdict == 'RUNNING'` return `409 RUN_ALREADY_ACTIVE` (enforced by partial unique index).
  - When a newer `commit_sha` arrives for an existing `(project_id, pr_number)`, `POST /api/v1/runs` transactionally marks all prior `verdict = 'RUNNING'` runs for that PR as `verdict = 'CANCELLED'`, `superseded_by_run_id = new_run.id`, `completed_at = now()`, `rule_violations = ["Superseded by newer commit <sha>"]`.
  - Inside `run_evaluation`, the worker checks `eval_runs.verdict` before launching each queued case batch and again before finalizing aggregates/GitHub sync—immediately exiting cleanly without overwriting verdicts or posting PR comments if cancelled.
- **Idempotent Resume & Per-Case Retry Policy:**
  - On start or ARQ job restart, the worker queries existing `test_case_id`s in `eval_results WHERE eval_run_id = :run_id` and executes **only** missing test cases (`INSERT ... ON CONFLICT (eval_run_id, test_case_id) DO NOTHING`) so partial crashes (e.g., 22/25 completed) never double-bill completed cases.
  - Transient HTTP `429`/`5xx`/timeout retries run **per case** (`MAX_CASE_TRIES = 4`, exponential backoff `DEFAULT_RETRY_DELAYS = (0.5, 2.0, 5.0)`s + up to 20% jitter) rather than aborting sibling cases. If all 4 attempts fail for a single case, the worker persists a deterministic failure `eval_result` (`verdict = "FAIL"`, `judge_score = 1.00`, `judge_rationale = "Provider failed after retries: <sanitized error>"`) so remaining cases still produce full diagnostics.
- **Stale Run Heartbeat & Reaper Cron:**
  - Worker updates `eval_runs.last_heartbeat_at = now()` after each persisted case result.
  - Scheduled ARQ cron `reap_stale_runs` runs every `60s`, finding `WHERE verdict = 'RUNNING' AND last_heartbeat_at < now() - interval '5 minutes'`, marking them `verdict = 'FAIL'` (`rule_violations = ["Worker heartbeat expired after unexpected crash/timeout"]`), and reporting `failure` commit status (fail-closed).
- **Bounded Parallelism & Free-Tier Gemini Pacing:** An `asyncio.Semaphore(settings.CASE_CONCURRENCY)` (default `5`) limits concurrent in-flight requests for non-Gemini providers, while `run_snapshot.provider == "gemini"` runs sequentially (`Semaphore(1)`) and honors bounded `429` `Retry-After` headers (capped at `30.0s`) + jitter to stay safely inside free-tier RPM limits.
- **Provider Error Telemetry:** When a case fails at the transport/auth/429 layer before returning model output, the worker runs `sanitize_provider_error()` (redacts secrets *before* truncating to `512` chars), stores `eval_results.provider_error`, sets `schema_valid = True`, `schema_errors = []`, and `judge_source = "heuristic"`, keeping infrastructure outages distinct from model JSON Schema regressions.

### 3.3 Provider Layer (`app/providers`)
All providers implement a unified async protocol returning `ProviderResult(output, latency_ms, prompt_tokens, completion_tokens, cost_usd, retrieved_chunks)`:
1. **`GeminiProvider` (`gemini`):** Calls Google Gemini REST API (`gemini-3.5-flash-lite` default, `gemini-helium`, `gemini-3.8-flash`, `gemini-4-hydrogen`, plus any `_SAFE_GEMINI_MODEL_RE` custom ID such as `gemini-4-neon` or `gemini-4-carbon`). Skips internal `thought: true` parts (`extract_gemini_text`), counts `candidatesTokenCount + thoughtsTokenCount` (`extract_gemini_usage`), computes USD estimates from `GEMINI_PRICING_PER_1M`, parses `429` `Retry-After` headers (capped at `30.0s`), and reads `GEMINI_API_KEY` from root `.env`.
2. **`OpenAICompatibleProvider` (`openai-compatible`):** SSRF-pinned `/v1/chat/completions` client supporting OpenAI, Groq, OpenRouter, Ollama, and vLLM gateways (`OPENAI_COMPATIBLE_BASE_URL` / `OPENAI_API_KEY` strictly origin-bound to `effective_openai_base_url`; loopback permitted only in non-production with `EVALGATE_ALLOW_LOCAL_TARGETS=true`).
3. **`MockDeterministicProvider` (`mock-deterministic`):** Zero-network provider seeded by `(case_key, branch, commit_sha, model, chunking)` for deterministic offline testing and demos. Tagged with `MOCK` across dashboard views and PR Gate summaries.
4. **`HttpEndpointProvider` (`http-endpoint`):** Sends `{caseId, question, contextHint, chunking, contractType}` to an external staging/preview URL after passing [SECURITY.md](./SECURITY.md) SSRF resolution pinning.

### 3.4 Three-Stage Grading & Diff Engine (`app/services/graders.py`, `app/services/diff_engine.py`)

Each test case passes sequentially through up to three graders before producing a `SideResult`:

1. **Stage 1 — JSON Schema Contract Grader (Deterministic):**
   - Active when `test_case.contract_type == "JSON Schema"` and `json_schema IS NOT NULL`.
   - Parses model output cleanly with `json.loads`; if markdown code fences (e.g. ` ```json `) wrap output under `strictJsonSchema` mode or `json.loads` fails on non-JSON text, emits a deterministic root `SchemaValidationError` (`path="$"`, `expected="valid JSON object (no markdown fences)"`, `actual=<truncated raw excerpt>`, `message="Response is not valid unwrapped JSON"`).
   - Otherwise runs `jsonschema.Draft202012Validator(schema).iter_errors(payload)` and converts every failure into `SchemaValidationError`:
     - `path`: JSONPath notation starting with `$` (e.g., `$.citations[0].line_range`, `$.affected_files`, `$.answer`).
     - `expected`: Human-readable schema expectation (e.g., `array[integer, integer]`).
     - `actual`: Rendered offending value/type (e.g., `string ("42-68")`).
     - `message`: Actionable validator diagnostic.
2. **Stage 2 — Grounded Citations & Fact Grader:**
   - Extracts cited repository file paths and verifies each against candidate output expectations and known repository path rules (`requireGroundedCitations`).
   - Evaluates deterministic keyword/assertion anchors from `expected_facts[]` when running in deterministic or hybrid mode.
3. **Stage 3 — LLM-as-Judge Rubric Scorer (`1.0–5.0`) & Provenance (`judge_source`):**
   - When `provider_name != "mock-deterministic"`, Stage 1 schema validation and grounding pass, and `GEMINI_API_KEY` is configured, calls **`EVALGATE_JUDGE_MODEL`** (default `gemini-3.5-flash-lite`), skips thinking parts, unwraps markdown-fenced or brace-wrapped JSON (`_parse_judge_json`), retries once on `429` honoring `Retry-After` (capped at `15.0s`), and persists **`judge_source = "llm"`**.
   - If `GEMINI_API_KEY` is unset, Stage 1 already failed, `provider_name == "mock-deterministic"`, or the judge call fails, falls back cleanly to deterministic rubric scoring and persists **`judge_source = "heuristic"`** (rendered explicitly as **`LLM Judge`** vs **`Heuristic`** badges in Diff Inspector).
   - **Per-Case Verdict:** A case fails (`verdict = "FAIL"`) if `strictJsonSchema` fails (`not schema_valid`), `requireGroundedCitations` fails, or `judge_score < 3.0` (or explicit critical contract failure).

#### Baseline Pairing & Diff Status Classification
- **Baseline Selection:** Selects the most recent `eval_runs` row in the same project where `branch == policy.protected_branch` (default `main`), `verdict == "PASS"`, and **`dataset_version_id == run.dataset_version_id`**, excluding `mock-deterministic` runs whenever the candidate uses a non-mock provider. If zero matching passing `main` runs exist yet (brand-new project bootstrap or new dataset version), `baseline_run_id = NULL`, all metric deltas remain `null`, and `CaseComparison.baseline` / `/policies` `baselineRun` serialize cleanly as `null` for UI bootstrap empty states.
- **Per-Case `diffStatus` (`CaseDiffStatus`):**
  - Baseline `PASS` + Candidate `FAIL` -> **`"REGRESSED"`**
  - Baseline `FAIL` + Candidate `PASS` -> **`"IMPROVED"`**
  - Candidate `PASS` -> **`"PASS"`** (covers `PASS -> PASS` or bootstrap run with `baseline = null`)
  - Candidate `FAIL` (when baseline also `FAIL` or `baseline = null`) -> **`"FAIL"`**

#### Run Aggregation & Gate Policy Verdict
Given `eval_results` for a run and the project's `gate_policies` row:
- `passRate = round((passedCases / totalCases) * 100, 1)`
- `p95LatencyMs = nearest_rank_p95([r.latency_ms for r in results])`
- `costUsd = round(sum(r.cost_usd for r in results), 4)`
- `avgJudgeScore = round(mean(r.judge_score for r in results), 2)`
- Evaluates every active rule cleanly (matching `/policies` `PolicyConfigurator.tsx` logic 1:1):
  1. `passRate >= policy.minPassRatePct`
  2. `max(0, (baseline.passRate - passRate)) <= policy.maxPassDropPct` (when baseline exists)
  3. `p95LatencyMs <= policy.p95LatencyCeilingMs`
  4. `costDeltaPct <= policy.maxCostIncreasePct` (when baseline exists)
  5. `avgJudgeScore >= policy.minAvgJudgeScore`
  6. `not policy.strictJsonSchema or schemaErrors == 0`
  7. `not policy.requireGroundedCitations or ungroundedCitationCount == 0`
  8. `not policy.blockOnCriticalRegression or regressedCriticalCount == 0`
- Any failed rule appends a formatted diagnostic string to `eval_runs.rule_violations` and sets `verdict = "FAIL"`.

### 3.5 GitHub Action & PR Reporter (`app/services/github_reporter.py`)
- **Action Trigger (`.github/workflows/evalgate-pr-gate.yml` + `.github/scripts/evalgate_gate.py`):**
  - Triggers on `pull_request` (`opened`, `synchronize`, `reopened`) and `push` to `main`.
  - Runs the zero-dependency Python stdlib gate script `.github/scripts/evalgate_gate.py`, which calls `POST /api/v1/runs`, polls `GET /api/v1/runs/{id}` until terminal verdict (`PASS`, `FAIL`, or `CANCELLED`), writes `$GITHUB_STEP_SUMMARY`, and fails the workflow when `verdict == "FAIL"`.
- **Per-PR Serialization & Stale Head Guard:**
  - Before writing to GitHub, the worker acquires an owner-tokenized Redis lock `gh:pr_lock:{project_id}:{pr_number}` (`TTL = 15s`, released atomically via Lua compare-and-delete); lock contention aborts cleanly without mutating GitHub unlocked.
  - Terminal `EvalRun` verdict/results commit **before** `sync_run_to_github()` runs in an isolated session, so GitHub outages record `github_sync_status="failed"` without ever rolling back finalized verdicts.
  - Inside the lock, verify this run is still the latest non-cancelled PR run (`ORDER BY created_at DESC LIMIT 1`); stale runs abort sync immediately and record `github_sync_status = "skipped_stale"`.
- **Commit Status Check & Sticky PR Comment Upsert:**
  - **Commit Status Check:** Posts `POST /repos/{org}/{repo}/statuses/{commitSha}` (`state`: `pending` -> `success` | `failure`, `context`: `policy.statusCheckContext`, `target_url`: `{FRONTEND_BASE_URL}/runs/{run.id}`), compatible with both repository `GITHUB_TOKEN` (PAT/Actions) and GitHub App installation tokens.
  - **Sticky PR Comment:** Looks up any existing `github_comment_id` recorded across prior `eval_runs` for `(project_id, pr_number)` (fallback: scan PR issue comments for `<!-- evalgate:report -->`), then `PATCH`es or `POST`s a single comment containing the exact comparison table rendered in `/policies`, storing `github_comment_id` and `github_sync_status = "synced"`.
- **Local Dry-Run Mode:** When `GITHUB_TOKEN` and GitHub App credentials are unset (e.g., local Docker Compose or Mock Provider tests), the reporter builds the exact Markdown + status payload, sets `github_sync_status = "dry_run"`, persists `github_sync_payload` on `eval_runs`, logs the sanitized summary cleanly, and never errors out.

---

## 4. Repository & Runtime Layout

```text
Evalgate/
├── .github/
│   ├── scripts/evalgate_gate.py    # Zero-dependency Python CI runner & step summary writer
│   └── workflows/evalgate-pr-gate.yml
├── docker-compose.yml              # 127.0.0.1-bound postgres:16 (5433) + redis:7 (6379) & app profile (backend-migrate, api, worker)
├── frontend/                       # Next.js 15 App Router (Design A) + BFF routes + node --test suite
└── backend/
    ├── Dockerfile                  # Multi-stage python:3.12-slim non-root (10001) deterministic image
    ├── .dockerignore
    ├── pyproject.toml
    ├── alembic/                    # 5 PostgreSQL migrations through 20261229_0005
    ├── app/
    │   ├── core/                   # config, security, redaction, ssrf
    │   ├── db/                     # async engine, session, seed & seed_data
    │   ├── models/                 # SQLAlchemy 2.0 ORM models
    │   ├── schemas/                # Pydantic v2 CamelModel DTOs matching types.ts (extra="forbid" on inputs)
    │   ├── api/v1/                 # projects, providers, runs, suites, policies, health routers
    │   ├── providers/              # gemini, openai_compatible, mock_deterministic, http_endpoint
    │   ├── services/               # graders, diff_engine, runs_presenter, github_reporter
    │   └── worker/                 # ARQ WorkerSettings & run_evaluation / reap_stale_runs tasks
    └── tests/                      # 15 pytest modules (87 tests): unit, integration, security, SSRF, CLI, reliability, judge, e2e regressions
```

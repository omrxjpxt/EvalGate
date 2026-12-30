# EvalGate — Backend Testing & Verification Strategy

**Test Runners:**
- **Backend & CLI Gate:** `pytest` (87 tests across 15 modules) + `pytest-asyncio` + `httpx` (`ASGITransport`) + `respx`
- **Frontend Unit Tests:** Node built-in `node --test` (10 tests across 4 modules compiled via `tsc -p tsconfig.test.json` with zero extra npm dependencies)
**Zero-Spend Guarantee:** All unit, integration, and smoke tests run against `mock-deterministic` and mocked HTTP transports—zero live Gemini/OpenAI or GitHub network calls required in CI.

---

## 1. Test Suite Structure

```text
backend/tests/
├── conftest.py                       # Transactional async DB session, seeded API key fixture, ASGI client
├── test_graders_json_schema.py       # Draft 2020-12 schema validation, fence rejection, grounded citations
├── test_diff_engine.py               # CaseDiffStatus classification, nearest-rank p95, gate policy rules
├── test_security.py                  # Salted SHA-256 keys, scopes/expiry/revocation, redact_secrets(), 401 envelope
├── test_ssrf_guardrails.py           # Private/loopback/metadata/CGNAT blocking, DNS pinning, redirect blocking
├── test_seed_and_runs.py             # Idempotent seed, /health, /api/v1/runs camelCase/pagination, 404 anti-enumeration
├── test_suites_and_policies.py       # Suite versions, case creation, atomic JSONL import, GET/PUT policies
├── test_github_reporter.py           # Dry-run mode, respx PR comment upsert/PATCH, stale commit guard
├── test_arq_worker.py                # Force-push cancellation, idempotent resume, 429 per-case retries, stale reaper
├── test_projects_and_multi_tenant.py # Multi-project CRUD, operator vs project-scoped keys, isolation
├── test_providers_and_openai_compat.py # /providers/status redaction, preflight guards, OpenAI-compat SSRF/local opt-in
├── test_batch2_reliability_and_grading.py # Verdict commit isolation, baseline matching, critical regression parity, judge guards
├── test_evalgate_gate_cli.py         # PR Gate CLI: project slug header, Actions SSRF lockouts, DNS fail-closed, exit codes
├── test_p1_p2_bug_fixes.py           # SSE race re-check, 503 enqueue fail-closed, p95 filtering, DISTINCT ON, JSONL strictness, grader edge cases
├── test_upgrade3_telemetry.py        # sanitize_provider_error, configVariant alias, provider error vs schema separation
└── test_upgrade4_gemini_and_judge.py # Live Gemini catalog/pricing, thinking parts, 429 Retry-After, LLM vs heuristic judge
```

```text
frontend/src/lib/__tests__/
├── api-client-url.test.ts            # withActiveProjectQuery() URL propagation across client reads & writes
├── diff.test.ts                      # prettyFormatIfJson, JSON equivalence, side-by-side hunk alignment
├── bff-config.test.ts                # redactSecrets patterns, resource/project slug checks, resolveSafeUpstreamUrl
└── bff-guards.test.ts                # extractClientIp (EVALGATE_TRUST_PROXY), CSRF origin checks, session token sign/verify
```

---

## 2. Unit & Grading Tests

### 2.1 JSON Schema Validation (`test_graders_json_schema.py`)
- Validate `CITATION_SCHEMA_V2`, `REFACTOR_PLAN_SCHEMA`, and `SECURITY_AUDIT_SCHEMA` contracts defined in `backend/app/db/seed_data.py` (matching [schema-templates.ts](./frontend/src/lib/schema-templates.ts)).
- **Cases covered:**
  - Valid payload passes with `schemaValid=True, schemaErrors=[]`.
  - Markdown-wrapped payload (` ```json ... ``` `) under `strictJsonSchema=True` or malformed non-JSON string emits root `SchemaValidationError` (`path="$"`, `expected="valid JSON object (no markdown fences)"`) gracefully without unhandled exceptions.
  - Wrong tuple type (`"line_range": "42-68"`) emits `path="$.citations[0].line_range"`.
  - Missing required property (`symbol_kind`) and `RefactorPlan.v1` `affected_files` errors emit exact property paths.
  - O(n) `_extract_markdown_fence()` handles 20k-space unclosed fences without ReDoS backtracking.

### 2.2 Grounded Citations & Expected Facts (`test_graders_json_schema.py`)
- Verify grounded file citations (`src/auth/verify.ts`, `src/api/router.ts`) pass when matching `expected_facts` / allowed tree paths.
- Verify fabricated non-existent paths (`src/middleware/globalRateLimit.ts`) trigger `citation_grounded=False` and `verdict="FAIL"` when `requireGroundedCitations=True` (mirrors `TC-005`).

### 2.3 Baseline Pairing & Diff Math (`test_diff_engine.py`)
- **Diff Matrix Assertions:**
  - Baseline `PASS` + Candidate `PASS` -> `diffStatus="PASS"`
  - Baseline `PASS` + Candidate `FAIL` -> `diffStatus="REGRESSED"`
  - Baseline `FAIL` + Candidate `PASS` -> `diffStatus="IMPROVED"`
  - Baseline `FAIL` + Candidate `FAIL` -> `diffStatus="FAIL"`
- **Metric Math Assertions:**
  - Exact nearest-rank `p95LatencyMs` calculation (`compute_nearest_rank_p95([100] * 18 + [1094, 1200]) == 1094` and empty-list `0` check).
  - Signed `passRateDelta`, `p95LatencyDeltaMs`, `costDeltaUsd`, and `costDeltaPct`.
  - Bootstrap run (no prior passing `main` run) cleanly returns `null` for all deltas, sets `baseline_run_id = None` and `CaseComparison.baseline = None`, and avoids `ZeroDivisionError`.
  - Failed `main` baseline exclusion: when latest `main` run has `verdict="FAIL"`, pairs against the older most recent `PASS` `main` run cleanly (`run-main-41`).

### 2.4 Gate Policy Verdict Engine (`test_diff_engine.py`)
- Verify rule violations populate `ruleViolations[]` when thresholds breach (`passRate < minPassRatePct`, `passDrop > maxPassDropPct`, `avgJudgeScore < minAvgJudgeScore`, `p95LatencyMs > p95LatencyCeilingMs`, `costDeltaPct > maxCostIncreasePct`, `schemaErrors > 0` when `strictJsonSchema=True`, `ungroundedCitationCount > 0` when `requireGroundedCitations=True`, and critical `REGRESSED` case when `blockOnCriticalRegression=True`).
- PR Markdown (`<!-- evalgate:report -->`, table columns matching [PolicyConfigurator.tsx](./frontend/src/components/PolicyConfigurator.tsx), and `/runs/{id}` deep link) is verified via `sync_run_to_github` in `test_github_reporter.py`.

### 2.5 Security & SSRF Controls (`test_security.py`, `test_ssrf_guardrails.py`)
- **API Keys, Config & Headers (`test_security.py`):** Verify random salt uniqueness, constant-time pass for valid key, rejection (`401`) on tampered, expired, revoked, or oversized (`> 256` chars) keys, `403 INSUFFICIENT_SCOPE` on missing scope, `normalize_async_database_url` (`postgres://` / `postgresql://` -> `postgresql+asyncpg://`), wildcard CORS rejection, `X-Request-Id` sanitization, and path traversal checks.
- **SSRF Guardrails (`test_ssrf_guardrails.py`):** Parameterized matrix verifying rejection (`SSRFValidationError` / HTTP `422`) for:
  - `http://127.0.0.1:8000/eval`, `https://localhost/eval`, `http://[::1]/eval`
  - `http://169.254.169.254/latest/meta-data/`, `https://[fd00:ec2::254]/latest/meta-data/`, `http://[fec0::1]/eval`
  - `https://10.0.0.5/internal`, `https://172.16.1.2/internal`, `https://192.168.1.10/internal`, `https://100.64.0.10/cgnat`
  - `http://[::ffff:169.254.169.254]/`, embedded credentials, control-character URLs, and non-HTTPS URLs when `allow_insecure_http=False`
  - Mocked `socket.getaddrinfo` returning mixed internal/public records, connection pinning to validated public IP, `302` redirect rejection (`follow_redirects=False`), and `1 MiB` / `8 KiB` response & error body caps.
- **Secret Redaction (`test_security.py`):** Verify `redact_secrets()` and `structlog` `format_exc_info` scrub `Bearer ...`, `x-goog-api-key`, `AIza...`, `sk-...`, `ghp_...`, `github_pat_...`, `eg_live_...`, PEM private keys, and Postgres/Redis DSN passwords (including empty-username `redis://:pass@host`) using dynamically constructed synthetic test fixtures (zero static secret-scanner hits).

---

## 3. Integration, GitHub Reporter & ARQ Worker Tests

### 3.1 API Contracts, Seed & Suites (`test_seed_and_runs.py`, `test_suites_and_policies.py`)
- Execute against PostgreSQL 16 (port `5433`) & FastAPI `ASGITransport`:
  - Assert `seed_database()` is idempotent and produces exact dataset counts (`v2.2=19`, `v2.3=22`, `v2.4=25`) and `10` seeded runs.
  - Assert every key returned by `/api/v1/runs`, `/api/v1/runs/{id}`, `/api/v1/suites/{slug}/cases`, `/api/v1/suites/{slug}/versions`, `/api/v1/policies`, and `/api/v1/projects/{slug}` strictly matches the camelCase contract in [API_CONTRACTS.md](./API_CONTRACTS.md), including embedded `outcomeTrack` (`PENDING`-padded while running) and `topRegressions` (`<= 3`) on `GET /api/v1/runs`, `"CANCELLED"` exclusion from `?filter=failed`, and nullable `CaseComparison.baseline`.
  - Assert `POST /api/v1/suites/{slug}/cases` creates `TC-026` (enforcing `CreateTestCaseRequest` field bounds), and `POST /api/v1/suites/{slug}/import` validates JSONL atomically (`422` on malformed lines, `413 PAYLOAD_TOO_LARGE` above `1 MiB`, `500`-line limit, `64 KiB` schema cap, `201` on valid batches).
  - Assert `GET /api/v1/runs/{other_project_run_id}` returns `404 RUN_NOT_FOUND` (anti-enumeration).
  - Assert `GET /health` returns `503 DEPENDENCY_UNAVAILABLE` when Redis check exceeds `200ms` or fails.

### 3.2 Mocked GitHub PR Reporter & Local Dry-Run (`test_github_reporter.py`)
- Use `respx` to mock GitHub REST endpoints:
  - Case A (first run on PR #88): `GET .../issues/88/comments` returns `[]` -> asserts `POST .../comments` called once with `<!-- evalgate:report -->` + `POST .../statuses/{sha}` (`state="success"`, `context="evalgate / codebase-ai-core"`).
  - Case B (PR updated commit): existing `github_comment_id` reused -> asserts `PATCH .../issues/comments/{id}` updates comment cleanly without PR comment spam.
  - Case C (stale `sha_1` finishing after `sha_2`): head check aborts GitHub write and records `github_sync_status="skipped_stale"`.
  - Case D (`GITHUB_TOKEN` unset locally): verifies deterministic `github_sync_status="dry_run"` storing rendered Markdown & status check payload without outbound HTTP calls.

### 3.3 ARQ Worker Force-Push, Partial Resume & Reaper (`test_arq_worker.py`)
- **Partial Retry Idempotency (No Double-Billing):** Seed partial `eval_results` rows before re-running `run_evaluation`; assert provider is invoked **only** for the remaining missing cases (`INSERT ... ON CONFLICT DO NOTHING`).
- **Per-Case Retries (`429`):** Inject synthetic HTTP `429` errors on a failing case while other cases pass -> assert exhausted case persists deterministic `verdict="FAIL"` (`judge_score=1.00`, sanitized rationale) and remaining cases complete cleanly.
- **Rapid Force-Push Cancellation:** Trigger a newer commit on the same PR -> assert older run transitions to `verdict="CANCELLED"`, `superseded_by_run_id = new_run.id`, halts before unstarted case batches, and skips PR comment writes.
- **Heartbeat Reaper (`reap_stale_runs`):** Backdate `last_heartbeat_at` > 5m on a simulated crashed `RUNNING` run -> assert reaper transitions verdict to `FAIL` with crash diagnostic and fail-closed commit status.

---

## 4. Live Verification Record (Upgrades 1–4 & Milestones 3–4)

- **Multi-Project & BFF Write E2E (`http://localhost:3000`):** Verified `+ New project` creation & one-time `eg_live_...` copy toggle (`Copy` → `Copied`), cross-route/narrow-viewport `Switch project` visibility, `POST /api/suites/[slug]/cases` (`201`), `POST /api/suites/[slug]/import` (`201`), `PUT /api/policies` (`200`), and `mock-deterministic` `MOCK` badge rendering with `0` console/page/hydration errors.
- **Zero-Mock Live Gemini E2E (`omrxjpxt/evalgate-live-gemini`):** Verified live `gemini-3.5-flash-lite` baseline (`main`, `baseline-v1`: `PASS`, `100.0%`, p95 `2595ms`, `\$0.0008`, 3/3 `LLM Judge` `5.0/5.0`) and candidate PR run (`feat/strict-triage`, `candidate-v2`: `PASS`, `100.0%`, p95 `1963ms`, `\$0.0007`, 3/3 `LLM Judge` `5.0/5.0`, `0` provider/schema errors, no `MOCK` badge).
- **Live PR Gate CLI (`.github/scripts/evalgate_gate.py`):** Verified SSRF lockout (`GITHUB_ACTIONS=true` blocks `127.0.0.1` even with `EVALGATE_CLI_ALLOW_LOCALHOST=true`), `FAIL` gate (`exit=1`, sanitized `505`-byte summary), and `PASS` gate (`exit=0`, sanitized `440`-byte summary) using a minted project-scoped CI key.
- **Docker Container Build & Boot (`--profile app`):** Built `backend/Dockerfile` (`44.5s`), booted `evalgate-backend-api` and `evalgate-backend-worker` to `(healthy)`, confirmed `/healthz` and `/readyz` HTTP `200`, Redis worker connection, and non-root `uid=10001(evalgate) gid=10001(evalgate)`.

---

## 5. Verification Commands

```bash
# Backend lint, strict typecheck (64 source files), migrations (5), and 87-test pytest suite
cd backend
alembic upgrade head
.venv/bin/ruff check .
.venv/bin/mypy app tests
.venv/bin/pytest -v

# Frontend production audit, unit tests (10), typecheck, ESLint, and Next.js 15 production build
cd ../frontend
npm audit --omit=dev --audit-level=high
npm test
npm run typecheck
npm run lint
npm run build

# CI gate script syntax, lint, and strict typecheck (from repo root)
cd ..
python3 -m py_compile .github/scripts/evalgate_gate.py
backend/.venv/bin/ruff check --config backend/pyproject.toml .github/scripts/evalgate_gate.py
backend/.venv/bin/mypy --strict .github/scripts/evalgate_gate.py
```

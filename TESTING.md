# EvalGate — Backend Testing & Verification Strategy

**Test Runner:** `pytest` + `pytest-asyncio` + `httpx` (`ASGITransport`) + `respx`  
**Zero-Spend Guarantee:** All unit, integration, and smoke tests run against `mock-deterministic` and mocked HTTP transports—zero live Gemini/OpenAI or GitHub network calls required in CI.

---

## 1. Test Pyramid & Directory Structure

```text
backend/tests/
├── conftest.py                       # Isolated async DB session, Redis flush, test API key fixture
├── unit/
│   ├── test_graders_json_schema.py   # Draft 2020-12 schema validation & fence rejection
│   ├── test_graders_citations.py     # Grounded path verification vs fabricated paths
│   ├── test_diff_engine.py           # CaseDiffStatus classification, deltas, nearest-rank p95
│   ├── test_gate_policy.py           # Policy rules evaluation & GitHub Markdown rendering
│   └── test_security.py              # Salted SHA-256 keys, SSRF guardrails, redact_secrets()
├── integration/
│   ├── test_api_contracts.py         # /api/v1 CamelCase payloads, pagination, 404 anti-enumeration
│   ├── test_suites_import.py         # Single case create + atomic JSONL import validation
│   ├── test_github_reporter.py       # Mocked PR comment upsert & commit status updates
│   └── test_arq_worker.py            # Retry schedule (max_tries=4), dedup, fail-closed timeout
└── e2e/
    └── test_smoke_mock_provider.py   # End-to-end PR regression & passing run via Mock Provider
```

---

## 2. Unit Tests (`tests/unit/`)

### 2.1 JSON Schema Validation (`test_graders_json_schema.py`)
- Validate `CITATION_SCHEMA_V2`, `REFACTOR_PLAN_SCHEMA`, and `SECURITY_AUDIT_SCHEMA` contracts matching [mock-data.ts](./frontend/src/lib/mock-data.ts).
- **Cases covered:**
  - Valid payload passes with `schemaValid=True, schemaErrors=[]`.
  - Markdown-wrapped payload (` ```json ... ``` `) under `strictJsonSchema=True` or malformed non-JSON string emits root `SchemaValidationError` (`path="$"`, `expected="valid JSON object (no markdown fences)"`) gracefully without unhandled exceptions.
  - Wrong tuple type (`"line_range": "42-68"`) emits `path="$.citations[0].line_range"`, `expected="array[integer, integer]"`, `actual='string ("42-68")'`.
  - `additionalProperties: false` violation emits exact property path.

### 2.2 Grounded Citations & Expected Facts (`test_graders_citations.py`)
- Verify grounded file citations (`src/auth/verify.ts`, `src/api/router.ts`) pass when matching `expected_facts` / allowed tree paths.
- Verify fabricated non-existent paths (`src/middleware/globalRateLimit.ts`) trigger `citation_grounded=False` and `verdict="FAIL"` when `requireGroundedCitations=True` (mirrors `TC-005`).

### 2.3 Baseline Pairing & Diff Math (`test_diff_engine.py`)
- **Diff Matrix Assertions:**
  - Baseline `PASS` + Candidate `PASS` -> `diffStatus="PASS"`
  - Baseline `PASS` + Candidate `FAIL` -> `diffStatus="REGRESSED"`
  - Baseline `FAIL` + Candidate `PASS` -> `diffStatus="IMPROVED"`
  - Baseline `FAIL` + Candidate `FAIL` -> `diffStatus="FAIL"`
- **Metric Math Assertions:**
  - Exact nearest-rank `p95LatencyMs` calculation on 25-case datasets (`1094ms` sample check).
  - Signed `passRateDelta`, `p95LatencyDeltaMs`, `costDeltaUsd`, and `costDeltaPct`.
  - Bootstrap run (no prior passing `main` run) cleanly returns `null` for all deltas, sets `baseline_run_id = None` and `CaseComparison.baseline = None`, and avoids `ZeroDivisionError`.
  - Failed `main` baseline exclusion: when latest `main` run has `verdict="FAIL"`, pairs against the older most recent `PASS` `main` run cleanly.

### 2.4 Gate Policy Verdict Engine (`test_gate_policy.py`)
- Verify each rule independently fails verdict (`PASS` -> `FAIL`) when breached and populates exact `ruleViolations[]` strings:
  - `passRate < minPassRatePct`
  - `passDrop > maxPassDropPct`
  - `avgJudgeScore < minAvgJudgeScore`
  - `p95LatencyMs > p95LatencyCeilingMs`
  - `costDeltaPct > maxCostIncreasePct`
  - `schemaErrors > 0` when `strictJsonSchema=True` (and passes when `False`)
  - `ungroundedCitationCount > 0` when `requireGroundedCitations=True`
  - Critical `REGRESSED` case when `blockOnCriticalRegression=True`
- Verify server-rendered GitHub PR Markdown includes sentinel `<!-- evalgate:report -->`, comparison table columns matching [PolicyConfigurator.tsx](./frontend/src/components/PolicyConfigurator.tsx), and deep link `/runs/{id}`.

### 2.5 Security Controls (`test_security.py`)
- **API Keys:** Verify random salt uniqueness across keys with identical raw test strings, constant-time pass for valid key, rejection (`401`) on tampered, expired, or revoked keys.
- **SSRF Guardrails:** Parameterized matrix verifying rejection (`422` / blocked) for:
  - `http://127.0.0.1:8000`, `https://localhost/eval`, `http://[::1]/eval`
  - `http://169.254.169.254/latest/meta-data/`
  - `https://10.0.0.5/internal`, `https://172.16.1.2`, `https://192.168.1.10`
  - `http://[::ffff:169.254.169.254]/`
  - Mocked `socket.getaddrinfo` returning a private IP or shifting between checks (DNS rebinding guard) and `302` redirect rejection (`follow_redirects=False`).
- **Secret Redaction:** Verify `redact_secrets()` scrubs `Bearer ...`, `AIza...`, `sk-...`, `ghp_...`, `eg_live_...`, and Postgres/Redis DSN passwords cleanly.

---

## 3. Integration Tests (`tests/integration/`)

### 3.1 API Contracts & Type Parity (`test_api_contracts.py`)
- Execute against test PostgreSQL schema & FastAPI `AsyncClient`:
  - Assert every key returned by `/api/v1/runs`, `/api/v1/runs/{id}`, `/api/v1/suites/{slug}/cases`, and `/api/v1/projects/{slug}/policy` strictly matches the camelCase contract in [API_CONTRACTS.md](./API_CONTRACTS.md), including embedded `outcomeTrack` (`PENDING`-padded while running) and `topRegressions` (`<= 3`) on `GET /api/v1/runs`, `"CANCELLED"` exclusion from `?filter=failed`, and nullable `CaseComparison.baseline`.
  - Assert SSE `/api/v1/runs/{id}/stream` returns `Cache-Control: no-cache, no-transform` and `X-Accel-Buffering: no`, and Next.js BFF mutating routes reject invalid `Origin`, missing operator session cookies (`NODE_ENV=production`), and rate-limit bursts (`429`).
  - Assert `GET /api/v1/runs/{other_project_run_id}` returns `404 RUN_NOT_FOUND` (anti-enumeration).
  - Assert `GET /readyz` returns `503 DEPENDENCY_UNAVAILABLE` when Redis check exceeds `200ms` or fails.

### 3.2 Mocked GitHub PR Reporter & Local Dry-Run (`test_github_reporter.py`)
- Use `respx` to mock GitHub REST endpoints:
  - Case A (first run on PR #42): `GET .../issues/42/comments` returns `[]` -> asserts `POST .../comments` called once under Redis `gh:pr_lock` with `<!-- evalgate:report -->` + `POST .../statuses/{sha}` (`state="failure"`, `context="evalgate / codebase-ai-core"`).
  - Case B (PR updated commit): existing comment containing `<!-- evalgate:report -->` found -> asserts `PATCH .../issues/comments/{id}` updates comment cleanly without PR comment spam.
  - Case C (stale `sha_1` finishing after `sha_2`): head check aborts GitHub write and records `github_sync_status="skipped_stale"`.
  - Case D (`GITHUB_TOKEN` unset locally): verifies deterministic `github_sync_status="dry_run"` storing rendered Markdown & status check payload without outbound HTTP calls.

### 3.3 ARQ Worker Force-Push, Partial Resume & Reaper (`test_arq_worker.py`)
- **Partial Retry Idempotency (No Double-Billing):** Seed 22/25 persisted `eval_results` rows before re-running `run_evaluation`; assert provider is invoked **only** for the remaining 3 cases (`INSERT ... ON CONFLICT DO NOTHING`).
- **Per-Case Retries (`429`):** Inject synthetic HTTP `429` errors on case #23 for 4 attempts while other 24 cases pass -> assert case #23 persists deterministic `verdict="FAIL"` (`judge_score=1.00`, sanitized rationale) and remaining 24 cases complete cleanly.
- **Rapid Force-Push Cancellation:** Trigger PR #42 `sha_1`, then `sha_2` 3s later -> assert `sha_1` immediately marks `verdict="CANCELLED"`, `superseded_by_run_id = sha_2.id`, halts before unstarted case batches, and skips PR comment writes.
- **Heartbeat Reaper (`reap_stale_runs`):** Backdate `last_heartbeat_at` > 5m on a simulated crashed `RUNNING` run -> assert reaper transitions verdict to `FAIL` with crash diagnostic and fail-closed commit status.

---

## 4. End-to-End Smoke Test (Mock Provider)

**File:** `tests/e2e/test_smoke_mock_provider.py`  
Runs automatically on every PR against real PostgreSQL 16 + Redis 7 containers using `provider="mock-deterministic"`:

1. **Seed Baseline:** Run `python -m app.db.seed` (or test fixture) establishing `acme/codebase-ai`, `v2.4` (25 cases), `DEFAULT_GATE_POLICY`, and passing `main@a81c4f2` baseline (`run-main-41`, `96.0%` pass).
2. **Trigger Failing Candidate PR Run:** `POST /api/v1/runs` with `branch="feat/ast-chunking-flash"`, `commitSha="smoke042"`, `prNumber=142`, `provider="mock-deterministic"`, `model="mock-deterministic"`, `chunking="ast-treesitter"`. Assert `202 Accepted` and initial `verdict="RUNNING"`.
3. **Execute Worker:** Run ARQ job `run_evaluation` synchronously/in-worker until completion.
4. **Verify Fail-Closed Verdict & Diff:** `GET /api/v1/runs/{run_id}` returns `200 OK`:
   - `run.verdict == "FAIL"`, `run.schemaErrors > 0`, `run.regressedCount > 0`, `run.passRateDelta < 0`.
   - `comparisons` length equals `25`; failing cases contain non-empty `candidate.schemaErrors` or grounded citation mismatch and baseline-paired `diffStatus="REGRESSED"`.
   - Mocked GitHub reporter captured PR comment containing `<!-- evalgate:report -->` + commit status `state="failure"`.
5. **Trigger Passing Candidate PR Run:** `POST /api/v1/runs` with `branch="fix/strict-citations"`, `commitSha="smoke043"`, `prNumber=143`, `provider="mock-deterministic"`, `chunking="regex-512"`. Execute worker and assert `verdict == "PASS"`, `regressedCount == 0`, `schemaErrors == 0`, and mocked GitHub commit status `state="success"`.

---

## 5. CI Execution Commands

```bash
cd backend
pytest tests/unit -v
pytest tests/integration -v
pytest tests/e2e/test_smoke_mock_provider.py -v
pytest --cov=app --cov-report=term-missing --cov-fail-under=85
```

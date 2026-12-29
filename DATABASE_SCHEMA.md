# EvalGate — PostgreSQL 16 Database Schema

**Engine:** PostgreSQL 16 (`pgcrypto` / `gen_random_uuid()`)  
**ORM & Migrations:** Async SQLAlchemy 2.0 (`asyncpg`) + Alembic (`/backend/alembic`)  
**Frontend Contract Alignment:** Maps cleanly from SQL `snake_case` columns to `camelCase` DTOs in [frontend/src/lib/types.ts](./frontend/src/lib/types.ts).

---

## 1. Entity-Relationship Diagram

```mermaid
erDiagram
  projects ||--o{ api_keys : owns
  projects ||--o{ suites : contains
  projects ||--|| gate_policies : enforces
  projects ||--o{ eval_runs : records

  suites ||--o{ dataset_versions : versions
  dataset_versions ||--o{ test_cases : defines
  dataset_versions ||--o{ eval_runs : evaluated_on

  eval_runs ||--o| eval_runs : baseline_for
  eval_runs ||--o{ eval_results : produces
  test_cases ||--o{ eval_results : graded_by
  eval_results ||--o| eval_results : compares_to
```

---

## 2. Migration History (`backend/alembic/versions/`)

| Revision | Down Revision | Summary |
| :--- | :--- | :--- |
| `20261204_0001` | *(base)* | Initial 8-table schema (`projects`, `api_keys`, `suites`, `dataset_versions`, `test_cases`, `gate_policies`, `eval_runs`, `eval_results`) |
| `20261220_0002` | `20261204_0001` | Nullable `api_keys.project_id` (operator/workspace keys) + `projects.display_name` |
| `20261220_0003` | `20261220_0002` | Nullable `eval_results.provider_error` (`VARCHAR(512)`) for bounded, redacted provider telemetry |
| `20261220_0004` | `20261220_0003` | `eval_results.judge_source` (`VARCHAR(16)`, `DEFAULT 'heuristic'`, check `('llm', 'heuristic')`) |
| `20261229_0005` | `20261220_0004` | `eval_runs.critical_regressed_count` (`INTEGER`, `NOT NULL DEFAULT 0`) for cross-surface regression parity |

---

## 3. Core Tables & Exact DDL Specifications

### 3.1 `projects`
Stores repository configuration corresponding to `REPO_META` (`acme/codebase-ai`) and user-created projects.

| Column | Type | Constraints | Notes |
| :--- | :--- | :--- | :--- |
| `id` | `UUID` | `PRIMARY KEY DEFAULT gen_random_uuid()` | Internal project identifier |
| `slug` | `VARCHAR(160)` | `NOT NULL UNIQUE` | URL-safe repo identifier, e.g. `acme/codebase-ai` |
| `org` | `VARCHAR(80)` | `NOT NULL` | GitHub org/owner (`acme`) |
| `name` | `VARCHAR(80)` | `NOT NULL` | Repo name (`codebase-ai`) |
| `display_name` | `VARCHAR(120)` | `NULLABLE` | Optional human-friendly label (added in `20261220_0002`) |
| `default_branch` | `VARCHAR(120)` | `NOT NULL DEFAULT 'main'` | Protected baseline branch |
| `active_suite_id` | `UUID` | `NULLABLE` | Convenience FK set after initial suite creation (`ON DELETE SET NULL`) |
| `github_installation_id` | `BIGINT` | `NULLABLE` | Optional GitHub App installation ID for PR comments/statuses |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | Creation timestamp |
| `updated_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | Last modified timestamp |

**Indexes:**
- `UNIQUE (slug)`
- `INDEX idx_projects_org_name ON projects (org, name)`

---

### 3.2 `api_keys`
Stores salted SHA-256 hashes of project CI and API credentials. Raw keys are displayed once at creation and never persisted.

| Column | Type | Constraints | Notes |
| :--- | :--- | :--- | :--- |
| `id` | `UUID` | `PRIMARY KEY DEFAULT gen_random_uuid()` | Key record ID |
| `project_id` | `UUID` | `NULLABLE REFERENCES projects(id) ON DELETE CASCADE` | Owning project for project-scoped CI keys; `NULL` for operator/workspace keys (`20261220_0002`) |
| `name` | `VARCHAR(100)` | `NOT NULL` | Label, e.g. `GitHub Actions CI` |
| `key_prefix` | `VARCHAR(20)` | `NOT NULL` | Visible lookup prefix, e.g. `eg_live_9f3a` |
| `key_salt` | `BYTEA` | `NOT NULL` | 16-byte CSPRNG per-key random salt |
| `key_hash` | `CHAR(64)` | `NOT NULL UNIQUE` | Hex-encoded `SHA256(key_salt || raw_key_bytes)` |
| `scopes` | `JSONB` | `NOT NULL DEFAULT '["runs:read","runs:write","suites:read","suites:write","policy:read","policy:write"]'::jsonb` | Least-privilege capability list |
| `last_used_at` | `TIMESTAMPTZ` | `NULLABLE` | Updated asynchronously on authenticated requests |
| `expires_at` | `TIMESTAMPTZ` | `NULLABLE` | Optional expiration timestamp |
| `revoked_at` | `TIMESTAMPTZ` | `NULLABLE` | Non-null immediately invalidates key |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | Creation timestamp |

**Indexes:**
- `INDEX idx_api_keys_prefix_active ON api_keys (key_prefix) WHERE revoked_at IS NULL`
- `UNIQUE (key_hash)`
- `INDEX idx_api_keys_project_id ON api_keys (project_id)`

---

### 3.3 `suites`
Logical container for a repository's golden evaluation suite (`codebase-ai-core`).

| Column | Type | Constraints | Notes |
| :--- | :--- | :--- | :--- |
| `id` | `UUID` | `PRIMARY KEY DEFAULT gen_random_uuid()` | Suite identifier |
| `project_id` | `UUID` | `NOT NULL REFERENCES projects(id) ON DELETE CASCADE` | Owning project (`NOT NULL`) |
| `slug` | `VARCHAR(120)` | `NOT NULL` | Short slug matching `REPO_META.suiteName` (`codebase-ai-core`) |
| `name` | `VARCHAR(160)` | `NOT NULL` | Display suite name |
| `description` | `TEXT` | `NOT NULL DEFAULT ''` | Suite purpose description |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | Creation timestamp |

**Constraints & Indexes:**
- `CONSTRAINT uq_suites_project_slug UNIQUE (project_id, slug)`

---

### 3.4 `dataset_versions`
Immutable/semver-tagged snapshots of a golden suite (`v2.2` = 19 cases, `v2.3` = 22 cases, `v2.4` = 25 cases).

| Column | Type | Constraints | Notes |
| :--- | :--- | :--- | :--- |
| `id` | `UUID` | `PRIMARY KEY DEFAULT gen_random_uuid()` | Version identifier |
| `suite_id` | `UUID` | `NOT NULL REFERENCES suites(id) ON DELETE CASCADE` | Parent suite |
| `version` | `VARCHAR(32)` | `NOT NULL` | Semver tag (`v2.2`, `v2.3`, `v2.4`) |
| `is_active` | `BOOLEAN` | `NOT NULL DEFAULT false` | Marks default version used on new PR runs |
| `case_count` | `INTEGER` | `NOT NULL DEFAULT 0 CHECK (case_count >= 0)` | Cached test case count |
| `checksum_sha256` | `CHAR(64)` | `NULLABLE` | Canonical SHA-256 of sorted test case definitions |
| `created_by` | `VARCHAR(120)` | `NOT NULL DEFAULT 'system'` | Author / importer |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | Creation timestamp |

**Constraints & Indexes:**
- `CONSTRAINT uq_dataset_versions_suite_version UNIQUE (suite_id, version)`
- `CREATE UNIQUE INDEX uq_dataset_versions_single_active ON dataset_versions (suite_id) WHERE is_active = true`

---

### 3.5 `test_cases`
Individual golden test definitions mapping 1:1 to `GoldenTestCase` (`TC-001`..`TC-025`).

| Column | Type | Constraints | Notes |
| :--- | :--- | :--- | :--- |
| `id` | `UUID` | `PRIMARY KEY DEFAULT gen_random_uuid()` | Internal row UUID |
| `dataset_version_id` | `UUID` | `NOT NULL REFERENCES dataset_versions(id) ON DELETE CASCADE` | Owning suite version |
| `case_key` | `VARCHAR(32)` | `NOT NULL` | Stable case identifier exposed as `GoldenTestCase.id` (e.g., `TC-001`) |
| `sort_order` | `INTEGER` | `NOT NULL` | Deterministic execution & UI display ordering (`1..N`) |
| `title` | `VARCHAR(200)` | `NOT NULL` | Concise case title |
| `category` | `VARCHAR(32)` | `NOT NULL CHECK (category IN ('citations', 'json-schema', 'security', 'rag-grounding', 'refactor'))` | Matches `TestCaseCategory` |
| `weight` | `VARCHAR(16)` | `NOT NULL CHECK (weight IN ('Critical', 'Standard'))` | Policy criticality |
| `question` | `TEXT` | `NOT NULL` | Evaluation prompt question |
| `context_hint` | `VARCHAR(255)` | `NOT NULL DEFAULT 'src/'` | Target file paths / line hint |
| `expected_facts` | `JSONB` | `NOT NULL DEFAULT '[]'::jsonb` | JSON string array `string[]` |
| `contract_type` | `VARCHAR(32)` | `NOT NULL CHECK (contract_type IN ('JSON Schema', 'Grounded Prose', 'Code Patch'))` | Matches `ContractType` |
| `json_schema` | `JSONB` | `NULLABLE` | Draft 2020-12 JSON Schema object (formatted JSON string in API) |
| `rubric` | `TEXT` | `NOT NULL` | 1–5 grading rubric criteria |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | Creation timestamp |

**Constraints & Indexes:**
- `CONSTRAINT uq_test_cases_version_key UNIQUE (dataset_version_id, case_key)`
- `INDEX idx_test_cases_version_order ON test_cases (dataset_version_id, sort_order)`
- `INDEX idx_test_cases_category ON test_cases (dataset_version_id, category)`

*Mapping Note:* `GoldenTestCase.lastPrStatus` (`"REGRESSED" | "IMPROVED" | "PASS" | "FAIL"`) is derived from the `eval_results.diff_status` of the project's most recent non-cancelled PR evaluation run for that `case_key` (defaulting to `"PASS"` before first evaluation).

---

### 3.6 `gate_policies`
Stores blocking gate thresholds & GitHub protection rules matching `GatePolicy` 1:1.

| Column | Type | Constraints | Notes |
| :--- | :--- | :--- | :--- |
| `id` | `UUID` | `PRIMARY KEY DEFAULT gen_random_uuid()` | Policy record ID |
| `project_id` | `UUID` | `NOT NULL UNIQUE REFERENCES projects(id) ON DELETE CASCADE` | One active policy per project |
| `min_pass_rate_pct` | `NUMERIC(5,2)` | `NOT NULL DEFAULT 95.00 CHECK (min_pass_rate_pct BETWEEN 0 AND 100)` | Matches `minPassRatePct` |
| `max_pass_drop_pct` | `NUMERIC(5,2)` | `NOT NULL DEFAULT 2.00 CHECK (max_pass_drop_pct BETWEEN 0 AND 100)` | Matches `maxPassDropPct` |
| `min_avg_judge_score` | `NUMERIC(3,2)` | `NOT NULL DEFAULT 4.00 CHECK (min_avg_judge_score BETWEEN 1 AND 5)` | Matches `minAvgJudgeScore` |
| `block_on_critical_regression` | `BOOLEAN` | `NOT NULL DEFAULT true` | Matches `blockOnCriticalRegression` |
| `p95_latency_ceiling_ms` | `INTEGER` | `NOT NULL DEFAULT 1000 CHECK (p95_latency_ceiling_ms >= 100)` | Matches `p95LatencyCeilingMs` |
| `max_cost_increase_pct` | `NUMERIC(6,2)` | `NOT NULL DEFAULT 15.00 CHECK (max_cost_increase_pct >= 0)` | Matches `maxCostIncreasePct` |
| `strict_json_schema` | `BOOLEAN` | `NOT NULL DEFAULT true` | Matches `strictJsonSchema` |
| `require_grounded_citations` | `BOOLEAN` | `NOT NULL DEFAULT true` | Matches `requireGroundedCitations` |
| `protected_branch` | `VARCHAR(120)` | `NOT NULL DEFAULT 'main'` | Matches `protectedBranch` |
| `status_check_context` | `VARCHAR(160)` | `NOT NULL DEFAULT 'evalgate / codebase-ai-core'` | Matches `statusCheckContext` |
| `trigger_events` | `VARCHAR(255)` | `NOT NULL DEFAULT 'pull_request (opened, synchronize, reopened)'` | Matches `triggerEvents` |
| `updated_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | Last policy save timestamp |

---

### 3.7 `eval_runs`
Represents an execution of a golden suite against a branch/PR/commit, mapping 1:1 to `EvalRun`.

| Column | Type | Constraints | Notes |
| :--- | :--- | :--- | :--- |
| `id` | `UUID` | `PRIMARY KEY DEFAULT gen_random_uuid()` | Internal immutable run UUID |
| `slug` | `VARCHAR(64)` | `NULLABLE` | Optional human-readable identifier (e.g. `run-pr-42` for seed parity); API resolves `{run_id}` by UUID or `slug` |
| `project_id` | `UUID` | `NOT NULL REFERENCES projects(id) ON DELETE CASCADE` | Owning project (`NOT NULL`) |
| `dataset_version_id` | `UUID` | `NOT NULL REFERENCES dataset_versions(id)` | Evaluated snapshot |
| `baseline_run_id` | `UUID` | `NULLABLE REFERENCES eval_runs(id) ON DELETE SET NULL` | Self-FK to paired latest `PASS` `main` baseline (`NULL` on first bootstrap run) |
| `superseded_by_run_id` | `UUID` | `NULLABLE REFERENCES eval_runs(id) ON DELETE SET NULL` | Self-FK populated when newer PR force-push cancels this run |
| `label` | `VARCHAR(64)` | `NOT NULL` | Display label (`PR #42`, `main`, `nightly`, `manual`) |
| `pr_number` | `INTEGER` | `NULLABLE` | PR number (`42`), `NULL` for branch/canary runs |
| `title` | `VARCHAR(255)` | `NOT NULL` | PR / commit / sweep title |
| `branch` | `VARCHAR(160)` | `NOT NULL` | Candidate git branch |
| `commit_sha` | `VARCHAR(40)` | `NOT NULL` | Candidate short/full commit SHA |
| `author` | `VARCHAR(120)` | `NOT NULL` | PR/commit/trigger author |
| `baseline_branch` | `VARCHAR(120)` | `NOT NULL DEFAULT 'main'` | Baseline branch name |
| `baseline_sha` | `VARCHAR(40)` | `NOT NULL DEFAULT ''` | Baseline commit SHA (`a81c4f2`, empty string on bootstrap) |
| `provider` | `VARCHAR(32)` | `NOT NULL DEFAULT 'gemini'` | `gemini`, `openai-compatible`, `mock-deterministic`, `http-endpoint` |
| `model` | `VARCHAR(120)` | `NOT NULL` | Candidate model identifier (default `gemini-3.5-flash-lite`) |
| `chunking` | `VARCHAR(80)` | `NOT NULL` | Prompt / Config Variant identifier (accepts `configVariant` alias on `POST /api/v1/runs`; DB column kept for backwards compatibility) |
| `suite_version` | `VARCHAR(32)` | `NOT NULL` | Denormalized version label (`v2.4`) |
| `target_url` | `TEXT` | `NULLABLE` | Optional validated HTTP Endpoint target URL |
| `total_cases` | `INTEGER` | `NOT NULL` | Total cases in dataset version |
| `evaluated_cases` | `INTEGER` | `NOT NULL DEFAULT 0` | Live progress numerator (`15/25`) |
| `passed_cases` | `INTEGER` | `NOT NULL DEFAULT 0` | Passing case count |
| `regressed_count` | `INTEGER` | `NOT NULL DEFAULT 0` | Baseline PASS -> Candidate FAIL count (excluding provider/transport errors) |
| `critical_regressed_count` | `INTEGER` | `NOT NULL DEFAULT 0` | Critical-weight regressions excluding provider errors (`20261229_0005`) |
| `improved_count` | `INTEGER` | `NOT NULL DEFAULT 0` | Baseline FAIL -> Candidate PASS count |
| `pass_rate` | `NUMERIC(5,2)` | `NOT NULL DEFAULT 0.0` | Live `(passed_cases / NULLIF(evaluated_cases, 0)) * 100`, finalized over `total_cases` |
| `pass_rate_delta` | `NUMERIC(6,2)` | `NULLABLE` | Delta vs baseline (null when no prior passing baseline) |
| `p95_latency_ms` | `INTEGER` | `NOT NULL DEFAULT 0` | Candidate p95 latency in ms |
| `p95_latency_delta_ms` | `INTEGER` | `NULLABLE` | Candidate vs baseline p95 delta |
| `cost_usd` | `NUMERIC(10,4)` | `NOT NULL DEFAULT 0.0000` | Total run LLM cost |
| `cost_delta_usd` | `NUMERIC(10,4)` | `NULLABLE` | Signed cost difference vs baseline |
| `cost_delta_pct` | `NUMERIC(7,2)` | `NULLABLE` | Signed % cost change vs baseline |
| `avg_judge_score` | `NUMERIC(4,2)` | `NOT NULL DEFAULT 0.00` | Mean 1–5 rubric score |
| `schema_errors` | `INTEGER` | `NOT NULL DEFAULT 0` | Total failing JSON schema assertions |
| `ungrounded_citation_count` | `INTEGER` | `NOT NULL DEFAULT 0` | Total failing grounded-citation cases |
| `verdict` | `VARCHAR(16)` | `NOT NULL DEFAULT 'RUNNING' CHECK (verdict IN ('PASS', 'FAIL', 'RUNNING', 'CANCELLED'))` | Overall gate verdict (`CANCELLED` on superseded force-push) |
| `rule_violations` | `JSONB` | `NOT NULL DEFAULT '[]'::jsonb` | Human-readable violated gate rules or cancellation note (`string[]`) |
| `duration_sec` | `INTEGER` | `NOT NULL DEFAULT 0` | Total runtime seconds |
| `github_comment_id` | `BIGINT` | `NULLABLE` | Sticky PR comment ID (`<!-- evalgate:report -->`) for PR runs |
| `github_sync_status` | `VARCHAR(24)` | `NOT NULL DEFAULT 'pending' CHECK (github_sync_status IN ('pending', 'synced', 'dry_run', 'skipped_stale', 'failed'))` | GitHub reporter sync state |
| `github_sync_payload` | `JSONB` | `NULLABLE` | Captured `{markdown, checkState, context}` payload for dry-run inspection |
| `last_heartbeat_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | Worker progress heartbeat timestamp updated per persisted case |
| `started_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | Run start timestamp |
| `completed_at` | `TIMESTAMPTZ` | `NULLABLE` | Run completion/cancellation timestamp (`NULL` while `RUNNING`) |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | Row creation timestamp |

**Constraints & Indexes:**
- `CREATE UNIQUE INDEX uq_eval_runs_project_slug ON eval_runs (project_id, slug) WHERE slug IS NOT NULL`
- `INDEX idx_eval_runs_project_created ON eval_runs (project_id, created_at DESC)` (main dashboard listing)
- `INDEX idx_eval_runs_project_verdict ON eval_runs (project_id, verdict, created_at DESC)` (`Failed` tab filter)
- `INDEX idx_eval_runs_project_branch_verdict ON eval_runs (project_id, branch, verdict, completed_at DESC)` (fast `main` baseline lookup)
- `INDEX idx_eval_runs_pr_created ON eval_runs (project_id, pr_number, created_at DESC) WHERE pr_number IS NOT NULL` (PR superseding & sticky comment ID lookup)
- `INDEX idx_eval_runs_stale_heartbeat ON eval_runs (last_heartbeat_at) WHERE verdict = 'RUNNING'` (60s ARQ reaper sweep)
- `CREATE UNIQUE INDEX uq_eval_runs_active_dedup ON eval_runs (project_id, commit_sha, dataset_version_id, model, chunking) WHERE verdict = 'RUNNING'`

---

### 3.8 `eval_results`
Per-case grading output for each run, paired with `baseline_result_id` to materialize `CaseComparison` & `SideResult`.

| Column | Type | Constraints | Notes |
| :--- | :--- | :--- | :--- |
| `id` | `UUID` | `PRIMARY KEY DEFAULT gen_random_uuid()` | Result record ID |
| `eval_run_id` | `UUID` | `NOT NULL REFERENCES eval_runs(id) ON DELETE CASCADE` | Candidate run |
| `test_case_id` | `UUID` | `NOT NULL REFERENCES test_cases(id) ON DELETE RESTRICT` | Graded case row |
| `case_key` | `VARCHAR(32)` | `NOT NULL` | Denormalized case ID (`TC-003`) |
| `baseline_result_id` | `UUID` | `NULLABLE REFERENCES eval_results(id) ON DELETE SET NULL` | Paired baseline result from `eval_runs.baseline_run_id` |
| `diff_status` | `VARCHAR(16)` | `NOT NULL CHECK (diff_status IN ('REGRESSED', 'IMPROVED', 'PASS', 'FAIL'))` | Matches `CaseDiffStatus` |
| `verdict` | `VARCHAR(16)` | `NOT NULL CHECK (verdict IN ('PASS', 'FAIL'))` | Candidate `SideResult.verdict` |
| `model` | `VARCHAR(120)` | `NOT NULL` | Candidate model used |
| `chunking` | `VARCHAR(80)` | `NOT NULL` | Candidate chunker used |
| `latency_ms` | `INTEGER` | `NOT NULL CHECK (latency_ms >= 0)` | End-to-end call duration in ms |
| `cost_usd` | `NUMERIC(10,4)` | `NOT NULL DEFAULT 0.0000` | Case token cost |
| `judge_score` | `NUMERIC(3,2)` | `NOT NULL CHECK (judge_score BETWEEN 1.00 AND 5.00)` | 1–5 rubric score |
| `judge_source` | `VARCHAR(16)` | `NOT NULL DEFAULT 'heuristic' CHECK (judge_source IN ('llm', 'heuristic'))` | Grading provenance (`20261220_0004`): live Gemini judge vs deterministic fallback |
| `judge_rationale` | `TEXT` | `NOT NULL` | Rubric justification |
| `schema_valid` | `BOOLEAN` | `NOT NULL DEFAULT true` | Draft 2020-12 contract result |
| `schema_errors` | `JSONB` | `NOT NULL DEFAULT '[]'::jsonb` | `SchemaValidationError[]` (`path`, `expected`, `actual`, `message`) |
| `provider_error` | `VARCHAR(512)` | `NULLABLE` | Bounded, pre-redacted transport/auth/429 error (`20261220_0003`); `NULL` when model responded |
| `citation_grounded` | `BOOLEAN` | `NOT NULL DEFAULT true` | Citation/tree-path grounding check |
| `output` | `TEXT` | `NOT NULL` | Secret-redacted model output payload |
| `retrieved_chunks` | `INTEGER` | `NOT NULL DEFAULT 0` | RAG chunk count |
| `prompt_tokens` | `INTEGER` | `NOT NULL DEFAULT 0` | Input tokens consumed |
| `completion_tokens` | `INTEGER` | `NOT NULL DEFAULT 0` | Output tokens generated |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | Completion timestamp |

**Constraints & Indexes:**
- `CONSTRAINT uq_eval_results_run_case UNIQUE (eval_run_id, test_case_id)`
- `INDEX idx_eval_results_run_diff ON eval_results (eval_run_id, diff_status)`
- `INDEX idx_eval_results_run_case_key ON eval_results (eval_run_id, case_key)`

---

## 4. Seed Data Parity Rules

An idempotent CLI seed script (`python -m app.db.seed`) initializes PostgreSQL using canonical fixtures in [backend/app/db/seed_data.py](./backend/app/db/seed_data.py) matching [frontend/src/lib/types.ts](./frontend/src/lib/types.ts):
1. Project `acme/codebase-ai` (`default_branch = 'main'`).
2. Suite `codebase-ai-core` with 3 versions: `v2.2` (`19` cases), `v2.3` (`22` cases), `v2.4` (`25` cases, `is_active = true`).
3. `DEFAULT_GATE_POLICY` row attached to `acme/codebase-ai`.
4. All 10 seeded `eval_runs` (`run-main-37` through `run-pr-42` + `run-canary-43`, populated with `slug` matching frontend IDs) and corresponding `eval_results` rows preserving exact verdicts, metrics, and `TC-003`/`TC-004`/`TC-005`/`TC-006` diff payloads.

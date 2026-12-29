# EvalGate — Backend API Contracts (`/api/v1`)

**Server:** FastAPI (`Python 3.12+`, Pydantic v2 `CamelModel`)  
**Source Type Contract:** [frontend/src/lib/types.ts](./frontend/src/lib/types.ts) · [backend/app/db/seed_data.py](./backend/app/db/seed_data.py)  
**Design Goal:** Every response payload uses exact `camelCase` keys matching `/frontend/src/lib/types.ts`, and request DTOs enforce `extra="forbid"` to reject unknown fields cleanly.

---

## 1. Conventions, Auth, Pagination & Errors

### 1.1 Headers & Authentication
- **API / CI Auth:** `Authorization: Bearer <EVALGATE_API_KEY>` (also accepts `X-API-Key: <EVALGATE_API_KEY>`). Required on all `/api/v1/*` endpoints outside `/healthz` and `/readyz`.
- **Dashboard Access Pattern & BFF Guardrails:** Next.js 15 Server Components and Route Handlers inject `EVALGATE_API_KEY` strictly server-side so credentials never reach browser JS bundles. In production (`NODE_ENV=production`), `guardRead()` enforces a valid signed HTTP-only `evalgate_session` cookie across all `GET /api/*` routes and SSR fetches (redirecting unauthenticated users to `/login`). Mutating BFF handlers (`POST /api/runs`, `POST /api/projects`, `POST /api/projects/active`, `POST /api/suites/[slug]/cases`, `POST /api/suites/[slug]/import`, `PUT /api/policies`) validate `Sec-Fetch-Site` and `Origin`/`Referer` against `FRONTEND_BASE_URL`, enforce streaming payload caps (`413 PAYLOAD_TOO_LARGE`) and atomic Redis ZSET per-IP rate limiting (`429 RATE_LIMITED` at the BFF layer), and require either an HTTP-only signed operator session cookie (`EVALGATE_DASHBOARD_SECRET`) or non-production opt-in (`EVALGATE_ALLOW_DEMO_MUTATIONS=true`; defaults `false` in `.env.example` / `frontend/.env.example` and ignored when `NODE_ENV=production`). All server-side BFF fetches pass `redirect: "manual"` and reject upstream `3xx` redirects with `502 UPSTREAM_ERROR`.
- **SSE Route Passthrough (`GET /api/runs/[id]/stream`):** Next.js BFF Route Handler sets `export const runtime = "nodejs"; export const dynamic = "force-dynamic";`, pipes `upstream.body` unbuffered with `X-Accel-Buffering: no`, and forwards `request.signal` via `AbortController` to close FastAPI/Redis listeners when clients disconnect.
- **Correlation Header:** Clients may supply `X-Request-Id`; API always echoes `X-Request-Id` on every response (including errors).
- **Default Project Resolution:** Project-scoped endpoints accept `{project_slug}` URL-encoded (e.g., `acme%2Fcodebase-ai`) or expose project-scoped convenience defaults via `X-EvalGate-Project: acme/codebase-ai`.

### 1.2 Standard Pagination
List endpoints accept:
- `limit`: integer (`1..100`, default `25`)
- `cursor`: opaque base64 cursor string

Response envelope:
```json
{
  "items": [],
  "nextCursor": null,
  "total": 10
}
```

### 1.3 Uniform Error Payload
All `4xx`/`5xx` errors return:
```json
{
  "error": {
    "code": "RUN_NOT_FOUND",
    "message": "Evaluation run 'run-unknown' was not found.",
    "requestId": "req_01JEV8A2W3X9M4C",
    "details": []
  }
}
```

| Status | Code | When Used |
| :--- | :--- | :--- |
| `400` | `BAD_REQUEST` | Malformed JSONL payload or invalid query parameter |
| `401` | `UNAUTHORIZED` | Missing, expired, or revoked API key |
| `403` | `INSUFFICIENT_SCOPE` | Valid API key lacks required scope (`runs:write`, `policy:write`, etc.) |
| `404` | `RUN_NOT_FOUND` / `PROJECT_NOT_FOUND` / `CASE_NOT_FOUND` | Missing resource **or** cross-project resource access (anti-enumeration rule) |
| `409` | `RUN_ALREADY_ACTIVE` | Duplicate `RUNNING` job for `(commitSha, datasetVersion, model, chunking)` |
| `413` | `PAYLOAD_TOO_LARGE` | Request body exceeds streaming cap (e.g. `> 1 MiB` JSONL import, `> 64 KiB` run/policy, `> 128 KiB` case) |
| `422` | `VALIDATION_ERROR` | Pydantic / JSON Schema / SSRF URL guardrail rejection (`details[]` populated) |
| `429` | `RATE_LIMITED` | Enforced at the Next.js BFF per-IP Redis sliding-window limiter (`POST /api/auth/login`, `POST /api/runs`, suite/policy writes, project switches) |
| `503` | `DEPENDENCY_UNAVAILABLE` | PostgreSQL unreachable or Redis ping `> 200ms` on `/readyz` |

### 1.4 Timestamp Compatibility (`completedAt`)
`RunsExplorer.tsx` displays `evalRun.completedAt` directly (`"14m ago"` or `"Running · 15/25"`). Therefore the serialized `EvalRun` JSON preserves formatted `completedAt` alongside additive ISO-8601 fields (`completedAtIso`, `startedAtIso`):
- While running: `"completedAt": "Running · 15/25"`, `"completedAtIso": null`
- Once finished: `"completedAt": "14m ago"`, `"completedAtIso": "2026-12-03T17:20:00Z"`

---

## 2. Endpoints Reference

### 2.1 Health & Readiness

#### `GET /healthz`
Liveness probe (`200 OK`, unauthenticated).
```json
{ "status": "ok", "version": "0.1.0" }
```

#### `GET /readyz` (and `GET /health`)
Readiness probe checking PostgreSQL `SELECT 1` and Redis `PING` (`< 200ms`). Returns `200 OK` or `503 Service Unavailable`.
```json
{
  "status": "ok",
  "checks": { "postgres": "ok", "redis": "ok" }
}
```

---

### 2.2 Projects & Providers

#### `GET /api/v1/projects`
Lists accessible projects (all workspace projects for operator keys; bound project only for project-scoped CI keys).
- **Response (`200 OK`):** `{ "items": ProjectSummary[], "total": number, "isOperator": boolean }`
- Each `ProjectSummary` includes `slug`, `org`, `name`, `defaultBranch`, `defaultSuiteSlug`, `suiteVersion`, `baselineSha`, and `runCount`.

#### `POST /api/v1/projects` *(operator keys only — requires `projects:write`)*
Provisions a new isolated project, empty default suite (`v1.0`, `0` cases), default `gate_policy`, and a **one-time project-scoped CI key** (`eg_live_...`).
- **Request Body:** `{ "slug": "org/repo", "name": "Display Name", "defaultBranch": "main", "defaultSuiteSlug": null }`
- **Response (`201 Created`):** `{ "project": ProjectSummary, "apiKey": "eg_live_...", "apiKeyPrefix": "eg_live_..." }` (plaintext `apiKey` is returned exactly once and never persisted).

#### `GET /api/v1/projects/{project_slug}`
Maps 1:1 to `REPO_META` for `AppShell.tsx` header breadcrumb & `main@sha` status pill. Supports `?project=` query override and `X-EvalGate-Project` header scoping across dashboard routes. `baselineSha` reflects the latest `PASS` run on `defaultBranch` (or `null` before the first passing baseline run completes).

**Response (`200 OK`):**
```json
{
  "org": "acme",
  "name": "codebase-ai",
  "fullName": "acme/codebase-ai",
  "suiteName": "codebase-ai-core",
  "suiteVersion": "v2.4",
  "defaultBranch": "main",
  "baselineSha": "a81c4f2"
}
```

#### `GET /api/v1/providers/status` *(requires `runs:read`)*
Returns server-side provider readiness without exposing secrets (`configured`, `simulated`, `allowLocalTargets`, `missingEnvHint`, `defaultBaseUrl` with credentials/query stripped, `defaultModel`, `supportedModels`).
- Live Gemini catalog returned: `defaultModel: "gemini-3.5-flash-lite"`, `supportedModels: ["gemini-3.5-flash-lite", "gemini-helium", "gemini-3.8-flash", "gemini-4-hydrogen"]` (custom valid IDs matching `_SAFE_GEMINI_MODEL_RE` are also accepted on `POST /api/v1/runs`).

---

### 2.3 Evaluation Runs (`/`, `/runs/[id]`, GitHub Action)

#### `GET /api/v1/runs`
Powers `/` (`RunsExplorer` + sticky right inspector) and `⌘K` palette run lookup. Each run item embeds a lightweight `outcomeTrack` (`totalCases` entries padded with `PENDING` when still running) and `topRegressions` (`<= 3` entries) so clicking any row renders the right inspector immediately without an extra waterfall request.

**Query Parameters:**
- `filter`: `"all" | "pr" | "main" | "failed"` (default `"all"`; `"failed"` includes `"FAIL"` only, excluding `"CANCELLED"` force-push runs)
- `q`: search string across `label`, `title`, `branch`, `commitSha`, `model`, `chunking`, `author`
- `limit`: integer (`1..100`, default `25`)
- `cursor`: opaque string

**Response (`200 OK`):**
```json
{
  "items": [
    {
      "id": "run-pr-42",
      "label": "PR #42",
      "prNumber": 42,
      "title": "Switch chunking to AST + Gemini Flash",
      "branch": "feat/ast-chunking-flash",
      "commitSha": "d93e10a",
      "author": "maya.chen",
      "baselineRunId": "run-main-41",
      "baselineBranch": "main",
      "baselineSha": "a81c4f2",
      "provider": "gemini",
      "model": "gemini-3.5-flash-lite",
      "chunking": "ast-treesitter",
      "suiteVersion": "v2.4",
      "totalCases": 25,
      "passedCases": 22,
      "regressedCount": 3,
      "criticalRegressedCount": 3,
      "improvedCount": 1,
      "passRate": 88.0,
      "passRateDelta": -8.0,
      "p95LatencyMs": 1094,
      "p95LatencyDeltaMs": 282,
      "costUsd": 0.0257,
      "costDeltaUsd": -0.0161,
      "costDeltaPct": -38.5,
      "avgJudgeScore": 4.18,
      "schemaErrors": 2,
      "providerErrorCount": 0,
      "ungroundedCitationCount": 1,
      "verdict": "FAIL",
      "supersededByRunId": null,
      "githubSyncStatus": "synced",
      "ruleViolations": [
        "Pass rate dropped -8.0% (88.0% vs 95.0% policy floor)",
        "2 JSON schema errors (strict schema validation enabled)",
        "p95 latency 1,094ms exceeded 1,000ms ceiling (+282ms)",
        "3 critical regressions on main baseline (TC-003, TC-004, TC-005)"
      ],
      "completedAt": "14m ago",
      "completedAtIso": "2026-12-03T17:30:00Z",
      "durationSec": 46,
      "outcomeTrack": [
        { "caseId": "TC-001", "title": "JWT signature verification lookup", "status": "PASS", "latencyMs": 480, "judgeScore": 4.9 },
        { "caseId": "TC-003", "title": "Auth middleware citation tuple format", "status": "REGRESSED", "latencyMs": 622, "judgeScore": 1.0 }
      ],
      "topRegressions": [
        { "caseId": "TC-003", "reason": "Schema: line_range", "latencyDeltaMs": 82, "diffStatus": "REGRESSED" }
      ]
    }
  ],
  "counts": {
    "all": 10,
    "pr": 6,
    "main": 3,
    "failed": 2
  },
  "nextCursor": null,
  "total": 10
}
```
- `verdict` values: `"PASS" | "FAIL" | "RUNNING" | "CANCELLED"`.

#### `POST /api/v1/runs`
Triggers an asynchronous evaluation run from CI (`.github/workflows/evalgate-pr-gate.yml` / `.github/scripts/evalgate_gate.py`) or the `Run eval` modal (`AppShell.tsx`). Enqueues `run_evaluation` on Redis ARQ.
- **Force-Push Superseding:** If `prNumber != null`, transactionally cancels any older `RUNNING` runs on `(project_id, prNumber)` with a different `commitSha` (`verdict = "CANCELLED"`, `supersededByRunId = newRun.id`) before inserting the new run. Exact active duplicates `(commitSha, suiteVersion, model, chunking)` return `409 RUN_ALREADY_ACTIVE`.

**Request Body:**
```json
{
  "branch": "canary/gemini-2-pro",
  "commitSha": "7b4f91e",
  "prNumber": null,
  "title": "Manual eval sweep: gemini-3.5-flash-lite + ast-treesitter",
  "author": "maya.chen",
  "suiteName": "codebase-ai-core",
  "suiteVersion": "v2.4",
  "provider": "gemini",
  "model": "gemini-3.5-flash-lite",
  "chunking": "baseline-v1",
  "configVariant": "baseline-v1",
  "targetUrl": null
}
```
- `provider`: `"gemini" | "openai-compatible" | "mock-deterministic" | "http-endpoint"` (inferred cleanly as `"mock-deterministic"` when `model === "mock-deterministic"`).
- `configVariant` is accepted as an optional alias for `chunking` (if both are omitted, defaults to `"default"`).

**Response (`202 Accepted`):** Returns `{ "run": EvalRun }` matching the newly inserted `RUNNING` run (`"completedAt": "Running · 0/25"`).

#### `GET /api/v1/runs/{run_id}`
Powers `/runs/[id]` (`RunDiffInspector`), `CaseBarcode`, and `/policies` live sample calculation. `{run_id}` resolves by UUID **or** `slug` (`run-pr-42`).
- **`outcomeTrack` Invariant:** Always returns all `totalCases` (`25`) entries ordered by `test_cases.sort_order`, padding unevaluated cases while `RUNNING` as `{ "caseId": "TC-016", "title": "...", "status": "PENDING" }` (omitting `latencyMs` and `judgeScore`).
- **Bootstrap & Root Schema Fallback Rules:**
  - When `run.baselineRunId === null` (first project run before any passing `main` baseline exists), `baselineRun` is `null` and each item in `comparisons` returns `baseline: null`.
  - When candidate emits malformed JSON or markdown-fenced output on a `JSON Schema` case, `candidate.schemaErrors` includes a normalized root error `{ "path": "$", "expected": "valid JSON object (no markdown fences)", "actual": "...", "message": "..." }`.

**Query Parameters:**
- `diffStatus`: optional filter (`REGRESSED`, `IMPROVED`, `PASS`, `FAIL`)
- `schemaOnly`: optional boolean

**Response (`200 OK`):**
```json
{
  "run": { "...": "EvalRun (exact shape above)" },
  "baselineRun": { "...": "Paired latest PASS EvalRun or null on bootstrap" },
  "ungroundedCitationCount": 1,
  "outcomeTrack": [
    {
      "caseId": "TC-001",
      "title": "JWT signature verification lookup",
      "status": "PASS",
      "latencyMs": 480,
      "judgeScore": 4.9
    },
    {
      "caseId": "TC-016",
      "title": "Unindexed repository graceful abstinence",
      "status": "PENDING"
    }
  ],
  "comparisons": [
    {
      "caseId": "TC-003",
      "title": "Auth middleware citation tuple format",
      "category": "json-schema",
      "weight": "Critical",
      "diffStatus": "REGRESSED",
      "prompt": "Return the exact file path, symbol kind, and line range for requireWorkspaceAdmin() in CitationPayload.v2 JSON format.",
      "expectedSummary": "file_path is src/auth/jwt.ts · symbol_kind is 'function' · line_range is integer tuple [42, 68]",
      "baseline": {
        "verdict": "PASS",
        "model": "gemini-3.5-flash-lite",
        "chunking": "regex-512",
        "latencyMs": 540,
        "costUsd": 0.0017,
        "judgeScore": 5.0,
        "judgeSource": "llm",
        "judgeRationale": "Exact CitationPayload.v2 JSON match with valid [42, 68] integer tuple.",
        "schemaValid": true,
        "schemaErrors": [],
        "providerError": null,
        "output": "{ ... }",
        "retrievedChunks": 3,
        "promptTokens": 1820
      },
      "candidate": {
        "verdict": "FAIL",
        "model": "gemini-3.8-flash",
        "chunking": "ast-treesitter",
        "latencyMs": 622,
        "costUsd": 0.0009,
        "judgeScore": 1.0,
        "judgeSource": "heuristic",
        "judgeRationale": "Schema violation: returned line_range as string \"42-68\" and invented AST chunk range ending at line 69.",
        "schemaValid": false,
        "schemaErrors": [
          {
            "path": "$.citations[0].line_range",
            "expected": "array[integer, integer]",
            "actual": "string (\"42-68\")",
            "message": "line_range must be a 2-element integer tuple [startLine, endLine]"
          }
        ],
        "providerError": null,
        "output": "{ ... }",
        "retrievedChunks": 2,
        "promptTokens": 1410
      }
    }
  ]
}
```

#### `GET /api/v1/runs/{run_id}/stream`
Server-Sent Events (`text/event-stream`) emitting live updates while `verdict === "RUNNING"`.
- Headers: `Content-Type: text/event-stream; charset=utf-8`, `X-Accel-Buffering: no`, `Cache-Control: no-cache, no-transform`, `Connection: keep-alive`.
- Emits `: keepalive\n\n` every `15s` and JSON event payloads:
  - `event: progress` -> `{ "evaluatedCases": 15, "passedCases": 14, "totalCases": 25, "completedAt": "Running · 15/25", "latestTick": CaseOutcomeTick }`
  - `event: completed` -> `{ "id": "run-pr-42", "verdict": "PASS" | "FAIL", "passRate": 96.0, "completedAt": "just now" }`
  - `event: cancelled` -> `{ "verdict": "CANCELLED", "supersededByRunId": "..." }`

#### `POST /api/v1/runs/{run_id}/github-sync`
Acquires per-PR Redis lock (`gh:pr_lock`), checks latest PR head, and idempotently updates sticky PR comment (`<!-- evalgate:report -->`) + GitHub Commit Status (`statuses/{sha}`). When `GITHUB_TOKEN` is unset locally, executes deterministic dry-run returning `200 OK`:
```json
{
  "status": "dry_run",
  "commentId": null,
  "checkState": "failure",
  "context": "evalgate / codebase-ai-core",
  "markdown": "<!-- evalgate:report -->\n### EvalGate Check: FAIL (Merge Blocked)\n..."
}
```
Possible `status` values: `"synced" | "dry_run" | "skipped_stale" | "failed"`.

---

### 2.4 Golden Test Suites (`/suites`)

#### `GET /api/v1/suites/{suite_slug}/versions`
**Response (`200 OK`):**
```json
{
  "suite": {
    "slug": "codebase-ai-core",
    "name": "Codebase AI Core",
    "activeVersion": "v2.4"
  },
  "versions": [
    { "version": "v2.4", "caseCount": 25, "isActive": true, "createdAt": "2026-12-01T10:00:00Z" },
    { "version": "v2.3", "caseCount": 22, "isActive": false, "createdAt": "2026-11-20T10:00:00Z" },
    { "version": "v2.2", "caseCount": 19, "isActive": false, "createdAt": "2026-11-05T10:00:00Z" }
  ]
}
```

#### `GET /api/v1/suites/{suite_slug}/cases`
**Query Parameters:**
- `version`: version tag (default active version, e.g., `v2.4`)
- `category`: `"citations" | "json-schema" | "security" | "rag-grounding" | "refactor"`
- `q`: case-insensitive filter across `id`, `title`, `question`, `expectedFacts`

**Response (`200 OK`):**
```json
{
  "version": "v2.4",
  "items": [
    {
      "id": "TC-001",
      "title": "JWT signature verification lookup",
      "category": "citations",
      "weight": "Critical",
      "version": "v2.4",
      "question": "Where is incoming JWT RS256 signature verification implemented, and how are expired tokens rejected?",
      "contextHint": "src/auth/verify.ts · src/auth/errors.ts",
      "expectedFacts": [
        "References verifyAccessToken in src/auth/verify.ts",
        "Mentions jose jwtVerify with clockTolerance: 5",
        "Returns TokenExpiredError (HTTP 401)"
      ],
      "contractType": "JSON Schema",
      "jsonSchema": "{\n  \"$schema\": \"https://json-schema.org/draft/2020-12/schema\",\n  \"title\": \"CitationPayload.v2\", ... }",
      "rubric": "5: Exact file path, line_range tuple, symbol_kind, and accurate 401 expiry flow. <=2: Missing citation or wrong status code.",
      "lastPrStatus": "PASS"
    }
  ],
  "total": 25
}
```
*Note:* `jsonSchema` is returned as a formatted JSON string (or `null` when `contractType !== "JSON Schema"`) matching `GoldenTestCase.jsonSchema: string | null`.

#### `POST /api/v1/suites/{suite_slug}/cases`
Creates a single golden test case matching `SuitesManager.tsx` drawer form. Automatically assigns next sequential `TC-XXX` ID if omitted, validates `jsonSchema` against JSON Schema Draft 2020-12 meta-schema when `contractType === "JSON Schema"`, and increments `dataset_versions.case_count`.
- **Response:** `201 Created` returning `{ "item": GoldenTestCase }`.

#### `POST /api/v1/suites/{suite_slug}/import` (alias: `/cases/import`)
Bulk JSONL import endpoint matching `SuitesManager.tsx` JSONL drawer mode. Accepts raw JSONL lines (`text/plain` or JSON `{ "jsonl": "...", "version": "v2.4" }`), validates all lines atomically before insertion, and returns `201 Created` `{ "importedCount": 2, "items": GoldenTestCase[] }` or `422` per-line errors (`Line 2: invalid jsonSchema JSON syntax`).

---

### 2.5 Gate Policies (`/policies`)

#### `GET /api/v1/policies` (and `GET /api/v1/projects/{project_slug}/policy`)
Maps 1:1 to `GatePolicy`.

**Response (`200 OK`):**
```json
{
  "minPassRatePct": 95.0,
  "maxPassDropPct": 2.0,
  "minAvgJudgeScore": 4.0,
  "blockOnCriticalRegression": true,
  "p95LatencyCeilingMs": 1000,
  "maxCostIncreasePct": 15.0,
  "strictJsonSchema": true,
  "requireGroundedCitations": true,
  "protectedBranch": "main",
  "statusCheckContext": "evalgate / codebase-ai-core",
  "triggerEvents": "pull_request (opened, synchronize, reopened)"
}
```

#### `PUT /api/v1/policies` (and `PUT /api/v1/projects/{project_slug}/policy`)
Validates ranges (`minPassRatePct` 0..100, `maxPassDropPct` 0..50, `minAvgJudgeScore` 1.0..5.0, `p95LatencyCeilingMs` 100..30000, `maxCostIncreasePct` 0..500) and updates `gate_policies`.
- **Response (`200 OK`):** Returns updated `GatePolicy`.

*Note on Live Policy Preview:* `PolicyConfigurator.tsx` evaluates draft `GatePolicy` changes client-side in real time against the loaded `sampleRun` and `baselineRun` (including `baselineRun: null` bootstrap handling), while server-side PR Markdown (`<!-- evalgate:report -->`) is rendered by `build_pr_markdown` in `backend/app/services/github_reporter.py` using `FRONTEND_BASE_URL`.

---

## 3. Next.js BFF Auth & Project Switching Routes

| BFF Route | Auth / Guard | Behavior |
| :--- | :--- | :--- |
| `POST /api/auth/login` | Same-origin CSRF + Redis rate limit (`10 / 60s`) + `4 KiB` body cap | Constant-time SHA-256 check against `EVALGATE_DASHBOARD_SECRET`; sets HTTP-only `evalgate_session` (`SameSite=Lax`, `Secure` in prod/HTTPS) |
| `POST /api/auth/logout` | Same-origin CSRF | Clears `evalgate_session` (`Max-Age=0`) |
| `GET /api/auth/session` | Public status check | Returns `{ authenticated, required, configured, subject }` without exposing secrets |
| `POST /api/projects` | `guardMutation()` + body cap | Proxies `POST /api/v1/projects`, returns one-time `eg_live_...` CI key once, and sets `evalgate_project` cookie |
| `POST /api/projects/active` | `guardMutation()` + `4 KiB` body cap | Validates `owner/repo` slug via `isValidProjectSlug()`, confirms access via `GET /api/v1/projects/{slug}`, and sets HTTP-only `evalgate_project` cookie |

---

## 4. Frontend BFF & Backend API Mapping

| Frontend Surface / Helper (`api-server.ts` / `api-client.ts`) | Next.js BFF Route | Target Backend Endpoint |
| :--- | :--- | :--- |
| `/login` operator sign-in & sign-out controls | `POST /api/auth/login`, `POST /api/auth/logout`, `GET /api/auth/session` | BFF-local (`EVALGATE_DASHBOARD_SECRET`) |
| `AppShell` header & `fetchProjectMeta()` | SSR server fetch (`cache()`) | `GET /api/v1/projects/{slug}` |
| `AppShell` Project Switcher & `+ New project` | `GET` / `POST /api/projects` & `POST /api/projects/active` | `GET` / `POST /api/v1/projects` (cookie-backed active project) |
| `AppShell` Run eval modal provider badges | `GET /api/providers/status` (`guardRead`) | `GET /api/v1/providers/status` |
| `RunsExplorer` (`fetchRunsList` / `fetchRunsBff`) | `GET /api/runs` (`guardRead`) | `GET /api/v1/runs` (includes `provider`, `providerErrorCount`, `criticalRegressedCount`, `outcomeTrack`, `topRegressions`) |
| `AppShell` Run eval modal (`createEvalRunBff`) & SSE | `POST /api/runs` & `GET /api/runs/[id]/stream` (`guardRead`) | `POST /api/v1/runs` & `GET /api/v1/runs/{id}/stream` |
| `RunDiffInspector` (`fetchRunDetail` / `fetchRunDetailBff`) | `GET /api/runs/[id]` (`guardRead`) | `GET /api/v1/runs/{id}` |
| `SuitesManager` (`fetchSuiteVersions` / `fetchSuiteCasesBff`) | `GET /api/suites/[slug]/versions` & `/cases` (`guardRead`) | `GET /api/v1/suites/{slug}/versions` & `/cases` |
| `SuitesManager` Add Case / Import JSONL | `POST /api/suites/[slug]/cases` & `/import` | `POST /api/v1/suites/{slug}/cases` & `/import` (`409 VERSION_IN_USE` if a `RUNNING` run uses that version) |
| `PolicyConfigurator` Load / Save (`saveGatePolicyBff`) | `GET` / `PUT /api/policies` (`guardRead` / `guardMutation`) | `GET` / `PUT /api/v1/policies` |

### 4.1 Implemented Contract Invariants
1. **`types.ts` & `StatusPill.tsx`:** `RunVerdict` includes `"CANCELLED"` (`"PASS" | "FAIL" | "RUNNING" | "CANCELLED"`) with neutral muted styling so superseded force-push runs stay distinct from `"Failed"` regressions.
2. **`types.ts`, `RunDiffInspector.tsx`, & `PolicyConfigurator.tsx`:** `CaseComparison.baseline: SideResult | null` and `baselineRun: EvalRun | null` are nullable to render a calm bootstrap empty state (`"No prior passing main run yet"`) on a project's first run.
3. **`RunsExplorer.tsx`:** Consumes API-embedded `outcomeTrack` and `topRegressions` on each run item directly.
4. **`SuitesManager.tsx` & `PolicyConfigurator.tsx`:** Hydrates version counts from `/suites/{slug}/versions` and parameterizes PR report deep-link base URL from `FRONTEND_BASE_URL`.

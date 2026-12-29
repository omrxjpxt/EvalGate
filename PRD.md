# EvalGate — Product Requirements Document (PRD)

**Version:** 1.0 (MVP Blueprint)  
**Target Repository Baseline:** `acme/codebase-ai` (`suite: codebase-ai-core`, `version: v2.4`)  
**UI Specification:** [DESIGN_SYSTEM.md](./DESIGN_SYSTEM.md) · **Engineering Rules:** [AGENTS.md](./AGENTS.md)

---

## 1. Problem Statement & Product Goal

When engineering teams change an LLM prompt, adjust RAG chunking parameters (e.g., switching from fixed `regex-512` to `ast-treesitter`), or swap models (e.g., `gemini-3.5-flash-lite` to `gemini-3.8-flash`) on a GitHub Pull Request, regressions slip silently past unit tests:
- Broken structured JSON outputs (`SchemaValidationError`, invalid enums, extra properties, markdown-fenced payloads).
- Hallucinated file paths or ungrounded citations on RAG queries.
- Latency regressions breaching p95 budgets (`>1,000ms`) or unexpected token cost spikes.
- Truncated context drops reducing answer accuracy (1–5 rubric score).

**EvalGate** acts as an automated regression gate on every Pull Request and `main` build. It executes versioned golden suites asynchronously, pairs candidate results against the latest passing protected-branch baseline (`main`), blocks PR merges when configurable policy thresholds fail, posts a scannable Markdown diff table on the PR, and links directly to side-by-side case diffs in the web UI.

---

## 2. Personas

| Persona | Primary Job to Be Done | Primary Surface |
| :--- | :--- | :--- |
| **PR Author** | Verify prompt/model/chunking changes do not regress quality or break JSON schemas; diagnose exact failing test cases rapidly. | GitHub PR Comment, `/` Runs Explorer, `/runs/[id]` Diff Inspector |
| **AI Tech Lead / Reviewer** | Curate versioned golden suites (`TC-001`..`TC-025`), tighten JSON Schema contracts, and tune blocking merge policy thresholds. | `/suites` Test Suites, `/policies` Gate Policy |
| **CI Runner (`.github/workflows/evalgate-pr-gate.yml`)** | Trigger evaluations deterministically on PR events (`opened`, `synchronize`, `reopened`), wait/report status check verdicts, and block failing merges. | `POST /api/v1/runs` via `.github/scripts/evalgate_gate.py`, GitHub Commit Statuses & PR Comments |

---

## 3. MVP Scope & Explicit Boundaries

### In Scope (MVP)
- **Single-project primary workspace model (`acme/codebase-ai`)** backed by PostgreSQL multi-project schema (ready for expansion without schema breaking changes).
- **4 Web Dashboard Routes** with 1:1 typed API compatibility to [frontend/src/lib/types.ts](./frontend/src/lib/types.ts):
  1. `/` — Runs Explorer & Sticky Live Inspector + global `⌘K` Quick Jump Palette and manual `Run eval` modal.
  2. `/runs/[id]` — Diff Inspector with baseline-vs-candidate side-by-side diffs and deep-link support (`?case=TC-003`).
  3. `/suites` — Versioned Golden Suites Manager, contract schema viewer, single-case creator, and bulk JSONL importer.
  4. `/policies` — Gate Policy Configurator with live GitHub PR Rendered/Markdown & workflow YAML preview.
- **Model & Target Execution Modes:**
  - Direct provider execution: **Gemini API** (`gemini-3.5-flash-lite`, `gemini-helium`, `gemini-3.8-flash`, `gemini-4-hydrogen`, plus custom valid IDs), **OpenAI-Compatible** endpoints (origin-bound credentials), and built-in **Deterministic Mock Provider** (`mock-deterministic`).
  - **HTTP Endpoint Mode** for evaluating staging/PR deployment URLs with strict SSRF protection.
- **Multi-Project Workspaces & Operator Auth:** Switch/create projects via `GET/POST /api/v1/projects`, with production operator login (`/login`, `evalgate_session`, `guardRead()`).
- **Hybrid 3-Stage Grading:** Stage 1 Draft 2020-12 JSON Schema validation + Stage 2 citation/expected-fact grounding checks + Stage 3 1–5 rubric LLM-as-Judge scoring (`judge_source`: `"llm"` vs `"heuristic"`).
- **GitHub Integration:** Sticky PR comment (`<!-- evalgate:report -->`) + commit status check (`evalgate / codebase-ai-core`).

### Explicitly Out of Scope (Post-MVP)
- Multi-tenant organization billing, Stripe plans, SAML/OIDC enterprise SSO.
- User-uploaded arbitrary Python grader plugins executed outside sandboxed evaluators.
- Automated prompt optimization / synthetic test case auto-generation loops.
- Fine-tuning orchestration, datasets >10,000 cases per version, or Slack/PagerDuty notification channels.

---

## 4. Screen-by-Screen Functional Requirements & Acceptance Criteria

### Route 1: `/` — Runs Explorer & Sticky Inspector
- **Filter Bar & Search:**
  - Segmented tabs with live counts: `All`, `PRs`, `main`, `Failed`.
  - Search input (`Filter PR, branch, SHA`) filtering runs case-insensitively across `label`, `title`, `branch`, `commitSha`, `model`, `chunking`, and `author`.
- **Runs Table (`.list`):**
  - Displays run `label`, `title`, `model · chunking`, compact `.FAIL` schema error badge when `schemaErrors > 0`, borderless branch chip (`<code>`), pass rate + delta (`%`), p95 latency + delta (`ms`), cost + delta (`%`), `StatusPill` (`PASS`, `FAIL`, `RUNNING`, `CANCELLED`), and compact timestamp / live progress (`15/25`). Superseded force-push commits cleanly transition to `CANCELLED` without polluting the `Failed` regression filter.
  - Clicking selects a run in the right sticky inspector; double-clicking navigates to `/runs/[id]`.
- **Sticky Inspector (`.side2`):**
  - Displays `<StatusPill /> · <label> · <author>` + time, run `<h2>` title, candidate branch & SHA `→` `baselineBranch@baselineSha`, failure `.chips` (`ruleViolations` tags), full-width `Open side-by-side diff →` CTA, 3-column `.stats` strip (`Pass rate`, `p95 latency`, `Est. cost`), interactive `N cases` outcome barcode, and `Top regressions` deep-links (`/runs/[id]?case=TC-xxx`).
- **Global Shell Controls (`AppShell`):**
  - `⌘K` Quick Jump palette searches Views, Evaluation Runs, and Golden Suite Cases (`/suites?case=TC-xxx`).
  - `Run eval` modal triggers `POST /api/v1/runs` with target branch, candidate model, and chunking strategy, immediately inserting a `RUNNING` row that polls/streams progress until terminal verdict (`PASS` or `FAIL`).

### Route 2: `/runs/[id]` — Side-by-Side Diff Inspector
- **Header & Telemetry:** Back link to `/`, `<h1>` run label + verdict `<StatusPill />`, run title, `baselineBranch@baselineSha to branch@commitSha` + model/chunking tags, summary deltas (`passRate`, `p95LatencyMs`, `costUsd`, `avgJudgeScore`), and full interactive case barcode track.
- **Filtering & Navigation:**
  - Segmented filter tabs (`All`, `Regressed`, `Improved`, `Failed`), optional schema-errors filter toggle, case query search, and `Line Diff` / `Clean Output` mode switch.
  - Keyboard shortcuts: `j` / `]` next case, `k` / `[` previous case; `?case=TC-003` selects and scrolls cleanly to the requested case.
- **Comparison Pane:**
  - Displays prompt, expected summary facts, and side-by-side **Baseline (`main`)** vs. **Candidate** panels showing per-side `verdict`, `judgeScore`, `judgeRationale`, `latencyMs`, `costUsd`, `retrievedChunks`, `promptTokens`, exact line-by-line output diff or clean output, and structured `SchemaValidationError[]` (`path`, `expected`, `actual`, `message`) whenever `schemaValid === false`. Bootstrap runs with no prior passing baseline display a calm empty baseline state (`baseline = null`) rather than synthetic diffs.

### Route 3: `/suites` — Golden Test Suites Manager
- **Versioning & Discovery:**
  - Segmented version switcher (e.g., `v2.4`, `v2.3`, `v2.2`) showing exact case counts (`25`, `22`, `19`), category segmented filter (`all`, `citations`, `json-schema`, `security`, `rag-grounding`, `refactor`), and search across `id`, `title`, `question`, and `expectedFacts`.
- **Detail Inspector:**
  - Renders selected `GoldenTestCase`: `id` (`TC-001`), `weight` (`Critical` | `Standard`), `category`, `contractType` (`JSON Schema` | `Grounded Prose` | `Code Patch`), `lastPrStatus`, `question`, `contextHint`, `expectedFacts[]`, copyable formatted Draft 2020-12 JSON Schema viewer (e.g. `CitationPayload.v2`, `RefactorPlan.v1`, `SecurityAuditFinding.v1`), and grading `rubric`.
- **Creation & Bulk Import Drawer (`.dr-panel`):**
  - Slide-over drawer supporting two modes:
    - **Single Case Form:** Title, category, weight, contract type, question, context hint, expected facts (newline-delimited), JSON Schema editor (validated as JSON), and rubric -> `POST /api/v1/suites/{slug}/cases`.
    - **Import JSONL:** Paste JSONL payload with live client + server line-by-line validation preview -> `POST /api/v1/suites/{slug}/import` (also aliased at `/cases/import`).

### Route 4: `/policies` — Gate Policy Configurator
- **Grouped Controls:**
  1. **Quality & Regression Floors:** `minPassRatePct` (0–100%), `maxPassDropPct` (0–50%), `minAvgJudgeScore` (1.0–5.0), `blockOnCriticalRegression` (boolean toggle).
  2. **Performance, Cost & Contracts:** `p95LatencyCeilingMs` (100–30,000ms), `maxCostIncreasePct` (0–500%), `strictJsonSchema` (boolean toggle), `requireGroundedCitations` (boolean toggle).
  3. **GitHub Branch Protection:** `protectedBranch`, `statusCheckContext`, `triggerEvents`.
- **Live PR Preview & Actions:**
  - Any threshold tweak immediately recomputes pass/fail status client-side against the loaded PR comparison (e.g., `run-pr-42` vs `run-main-41` in the seeded workspace).
  - Switches between **Rendered** GitHub PR check table and raw **Markdown** (`<!-- evalgate:report -->`), plus copyable `.github/workflows/evalgate-pr-gate.yml` workflow YAML calling `.github/scripts/evalgate_gate.py`.
  - `Save Policy` persists settings via `PUT /api/policies` (proxied to `PUT /api/v1/policies`) so subsequent runs enforce updated floors.

---

## 5. Non-Functional Requirements

| Category | Requirement |
| :--- | :--- |
| **Determinism & Testability** | `mock-deterministic` provider completes a 25-case smoke run in `< 2s` locally with zero outbound network calls. |
| **Fail-Closed Policy** | Any unhandled grading/worker failure transitions the run to `verdict: "FAIL"` with diagnostic violation tag rather than falsely passing a PR. |
| **Anti-Enumeration** | Unknown or cross-project resource IDs consistently return `404` (`RUN_NOT_FOUND`, `PROJECT_NOT_FOUND`, etc.) rather than `403`. |
| **Secret Safety** | API keys stored strictly as salted SHA-256 hashes; bearer/API secrets redacted synchronously before DB trace or log writes. |
| **API Performance** | Read endpoints (`GET /runs`, `GET /runs/{id}`, `GET /suites`, `GET /policy`) respond `< 150ms` p95 at 1,000 historical runs via composite PostgreSQL indexes. |

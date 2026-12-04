import {
  CaseComparison,
  CaseDiffStatus,
  EvalRun,
  GatePolicy,
  GoldenTestCase,
} from "./types";

export const REPO_META = {
  org: "acme",
  name: "codebase-ai",
  fullName: "acme/codebase-ai",
  suiteName: "codebase-ai-core",
  suiteVersion: "v2.4",
  defaultBranch: "main",
  baselineSha: "a81c4f2",
};

export const DEFAULT_GATE_POLICY: GatePolicy = {
  minPassRatePct: 95.0,
  maxPassDropPct: 2.0,
  minAvgJudgeScore: 4.0,
  blockOnCriticalRegression: true,
  p95LatencyCeilingMs: 1000,
  maxCostIncreasePct: 15,
  strictJsonSchema: true,
  requireGroundedCitations: true,
  protectedBranch: "main",
  statusCheckContext: "evalgate / codebase-ai-core",
  triggerEvents: "pull_request (opened, synchronize, reopened)",
};

export const CITATION_SCHEMA_V2 = `{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "CitationPayload.v2",
  "type": "object",
  "required": ["answer", "citations", "confidence"],
  "additionalProperties": false,
  "properties": {
    "answer": { "type": "string", "minLength": 12 },
    "confidence": { "type": "number", "minimum": 0, "maximum": 1 },
    "citations": {
      "type": "array",
      "minItems": 1,
      "items": {
        "type": "object",
        "required": ["file_path", "symbol_kind", "line_range"],
        "additionalProperties": false,
        "properties": {
          "file_path": { "type": "string" },
          "symbol_kind": { "enum": ["function", "class", "method", "type"] },
          "line_range": {
            "type": "array",
            "prefixItems": [{ "type": "integer" }, { "type": "integer" }],
            "minItems": 2,
            "maxItems": 2
          }
        }
      }
    }
  }
}`;

export const REFACTOR_PLAN_SCHEMA = `{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "RefactorPlan.v1",
  "type": "object",
  "required": ["summary", "affected_files", "risk_level", "steps"],
  "additionalProperties": false,
  "properties": {
    "summary": { "type": "string" },
    "risk_level": { "enum": ["low", "medium", "high"] },
    "affected_files": {
      "type": "array",
      "minItems": 1,
      "items": { "type": "string" }
    },
    "steps": {
      "type": "array",
      "minItems": 1,
      "items": { "type": "string" }
    }
  }
}`;

export const SECURITY_AUDIT_SCHEMA = `{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "SecurityAuditFinding.v1",
  "type": "object",
  "required": ["vulnerable", "cwe", "remediation", "evidence_file"],
  "properties": {
    "vulnerable": { "type": "boolean" },
    "cwe": { "type": "string" },
    "evidence_file": { "type": "string" },
    "remediation": { "type": "string" }
  }
}`;

export const EVAL_RUNS: EvalRun[] = [
  {
    id: "run-pr-42",
    label: "PR #42",
    prNumber: 42,
    title: "Switch chunking to AST + Gemini Flash",
    branch: "feat/ast-chunking-flash",
    commitSha: "d93e10a",
    author: "maya.chen",
    baselineRunId: "run-main-41",
    baselineBranch: "main",
    baselineSha: "a81c4f2",
    model: "gemini-2.0-flash",
    chunking: "ast-treesitter",
    suiteVersion: "v2.4",
    totalCases: 25,
    passedCases: 22,
    regressedCount: 3,
    improvedCount: 1,
    passRate: 88.0,
    passRateDelta: -8.0,
    p95LatencyMs: 1094,
    p95LatencyDeltaMs: 282,
    costUsd: 0.0257,
    costDeltaUsd: -0.0161,
    costDeltaPct: -38.5,
    avgJudgeScore: 4.18,
    schemaErrors: 2,
    verdict: "FAIL",
    ruleViolations: [
      "Pass rate dropped -8.0% (88.0% vs 95.0% policy floor)",
      "2 JSON schema errors (strict schema validation enabled)",
      "p95 latency 1,094ms exceeded 1,000ms ceiling (+282ms)",
      "3 critical regressions on main baseline (TC-003, TC-004, TC-005)",
    ],
    completedAt: "14m ago",
    durationSec: 46,
  },
  {
    id: "run-canary-43",
    label: "nightly",
    prNumber: null,
    title: "Canary sweep: Gemini 2.0 Pro experimental",
    branch: "canary/gemini-2-pro",
    commitSha: "7b4f91e",
    author: "evalgate-bot",
    baselineRunId: "run-main-41",
    baselineBranch: "main",
    baselineSha: "a81c4f2",
    model: "gemini-2.0-pro-exp",
    chunking: "regex-512",
    suiteVersion: "v2.4",
    totalCases: 25,
    passedCases: 14,
    regressedCount: 0,
    improvedCount: 0,
    passRate: 93.3,
    passRateDelta: -2.7,
    p95LatencyMs: 920,
    p95LatencyDeltaMs: 108,
    costUsd: 0.0312,
    costDeltaUsd: -0.0106,
    costDeltaPct: -25.4,
    avgJudgeScore: 4.42,
    schemaErrors: 0,
    verdict: "RUNNING",
    ruleViolations: [],
    completedAt: "Running · 15/25",
    durationSec: 28,
  },
  {
    id: "run-main-41",
    label: "main",
    prNumber: null,
    title: "Merge PR #41: fix context window token budget overflow",
    branch: "main",
    commitSha: "a81c4f2",
    author: "diego.silva",
    baselineRunId: "run-main-39",
    baselineBranch: "main",
    baselineSha: "4c19e08",
    model: "gemini-1.5-pro",
    chunking: "regex-512",
    suiteVersion: "v2.4",
    totalCases: 25,
    passedCases: 24,
    regressedCount: 0,
    improvedCount: 0,
    passRate: 96.0,
    passRateDelta: 0.0,
    p95LatencyMs: 812,
    p95LatencyDeltaMs: 14,
    costUsd: 0.0418,
    costDeltaUsd: 0.0008,
    costDeltaPct: 1.9,
    avgJudgeScore: 4.56,
    schemaErrors: 0,
    verdict: "PASS",
    ruleViolations: [],
    completedAt: "2h ago",
    durationSec: 51,
  },
  {
    id: "run-pr-41",
    label: "PR #41",
    prNumber: 41,
    title: "Fix context window token budget overflow on large diffs",
    branch: "fix/token-budget-cap",
    commitSha: "e52c88b",
    author: "diego.silva",
    baselineRunId: "run-main-39",
    baselineBranch: "main",
    baselineSha: "4c19e08",
    model: "gemini-1.5-pro",
    chunking: "regex-512",
    suiteVersion: "v2.4",
    totalCases: 25,
    passedCases: 24,
    regressedCount: 0,
    improvedCount: 1,
    passRate: 96.0,
    passRateDelta: 0.0,
    p95LatencyMs: 812,
    p95LatencyDeltaMs: 14,
    costUsd: 0.0418,
    costDeltaUsd: 0.0008,
    costDeltaPct: 1.9,
    avgJudgeScore: 4.56,
    schemaErrors: 0,
    verdict: "PASS",
    ruleViolations: [],
    completedAt: "3h ago",
    durationSec: 50,
  },
  {
    id: "run-pr-40",
    label: "PR #40",
    prNumber: 40,
    title: "Add hybrid BM25 + dense vector rerank weights",
    branch: "feat/hybrid-rerank",
    commitSha: "91ab30d",
    author: "liam.okafor",
    baselineRunId: "run-main-39",
    baselineBranch: "main",
    baselineSha: "4c19e08",
    model: "gemini-1.5-pro",
    chunking: "regex-512",
    suiteVersion: "v2.4",
    totalCases: 25,
    passedCases: 24,
    regressedCount: 0,
    improvedCount: 0,
    passRate: 96.0,
    passRateDelta: 0.0,
    p95LatencyMs: 865,
    p95LatencyDeltaMs: 67,
    costUsd: 0.0424,
    costDeltaUsd: 0.0014,
    costDeltaPct: 3.4,
    avgJudgeScore: 4.51,
    schemaErrors: 0,
    verdict: "PASS",
    ruleViolations: [],
    completedAt: "1d ago",
    durationSec: 54,
  },
  {
    id: "run-main-39",
    label: "main",
    prNumber: null,
    title: "Merge PR #39: enforce CitationPayload.v2 schema",
    branch: "main",
    commitSha: "4c19e08",
    author: "maya.chen",
    baselineRunId: "run-main-37",
    baselineBranch: "main",
    baselineSha: "f083d19",
    model: "gemini-1.5-pro",
    chunking: "regex-512",
    suiteVersion: "v2.4",
    totalCases: 25,
    passedCases: 24,
    regressedCount: 0,
    improvedCount: 1,
    passRate: 96.0,
    passRateDelta: 4.0,
    p95LatencyMs: 798,
    p95LatencyDeltaMs: -26,
    costUsd: 0.041,
    costDeltaUsd: 0.0005,
    costDeltaPct: 1.2,
    avgJudgeScore: 4.52,
    schemaErrors: 0,
    verdict: "PASS",
    ruleViolations: [],
    completedAt: "2d ago",
    durationSec: 49,
  },
  {
    id: "run-pr-39",
    label: "PR #39",
    prNumber: 39,
    title: "Enforce strict CitationPayload.v2 JSON schema",
    branch: "feat/citation-schema-v2",
    commitSha: "31d02a7",
    author: "maya.chen",
    baselineRunId: "run-main-37",
    baselineBranch: "main",
    baselineSha: "f083d19",
    model: "gemini-1.5-pro",
    chunking: "regex-512",
    suiteVersion: "v2.4",
    totalCases: 25,
    passedCases: 24,
    regressedCount: 0,
    improvedCount: 1,
    passRate: 96.0,
    passRateDelta: 4.0,
    p95LatencyMs: 798,
    p95LatencyDeltaMs: -26,
    costUsd: 0.041,
    costDeltaUsd: 0.0005,
    costDeltaPct: 1.2,
    avgJudgeScore: 4.52,
    schemaErrors: 0,
    verdict: "PASS",
    ruleViolations: [],
    completedAt: "2d ago",
    durationSec: 49,
  },
  {
    id: "run-pr-38",
    label: "PR #38",
    prNumber: 38,
    title: "Aggressive system prompt compression (-40% tokens)",
    branch: "perf/prompt-compress",
    commitSha: "62f74c1",
    author: "hana.watanabe",
    baselineRunId: "run-main-37",
    baselineBranch: "main",
    baselineSha: "f083d19",
    model: "gemini-1.5-pro",
    chunking: "regex-512",
    suiteVersion: "v2.4",
    totalCases: 25,
    passedCases: 21,
    regressedCount: 2,
    improvedCount: 0,
    passRate: 84.0,
    passRateDelta: -8.0,
    p95LatencyMs: 690,
    p95LatencyDeltaMs: -134,
    costUsd: 0.029,
    costDeltaUsd: -0.0115,
    costDeltaPct: -28.4,
    avgJudgeScore: 3.92,
    schemaErrors: 1,
    verdict: "FAIL",
    ruleViolations: [
      "Pass rate dropped -8.0% (84.0% vs 95.0% policy floor)",
      "1 JSON schema error (strict schema validation enabled)",
      "Avg judge score 3.92 below 4.00 minimum",
    ],
    completedAt: "3d ago",
    durationSec: 42,
  },
  {
    id: "run-main-37",
    label: "main",
    prNumber: null,
    title: "Update golden suite to v2.4 (25 cases)",
    branch: "main",
    commitSha: "f083d19",
    author: "diego.silva",
    baselineRunId: null,
    baselineBranch: "main",
    baselineSha: "89c2e11",
    model: "gemini-1.5-pro",
    chunking: "regex-512",
    suiteVersion: "v2.4",
    totalCases: 25,
    passedCases: 23,
    regressedCount: 0,
    improvedCount: 0,
    passRate: 92.0,
    passRateDelta: null,
    p95LatencyMs: 824,
    p95LatencyDeltaMs: null,
    costUsd: 0.0405,
    costDeltaUsd: null,
    costDeltaPct: null,
    avgJudgeScore: 4.38,
    schemaErrors: 0,
    verdict: "PASS",
    ruleViolations: [],
    completedAt: "4d ago",
    durationSec: 52,
  },
  {
    id: "run-pr-37",
    label: "PR #37",
    prNumber: 37,
    title: "Bump retrieval top_k from 6 to 8 for multi-hop queries",
    branch: "feat/topk-8",
    commitSha: "10b4c9e",
    author: "liam.okafor",
    baselineRunId: "run-main-37",
    baselineBranch: "main",
    baselineSha: "f083d19",
    model: "gemini-1.5-pro",
    chunking: "regex-512",
    suiteVersion: "v2.4",
    totalCases: 25,
    passedCases: 24,
    regressedCount: 0,
    improvedCount: 1,
    passRate: 96.0,
    passRateDelta: 4.0,
    p95LatencyMs: 840,
    p95LatencyDeltaMs: 16,
    costUsd: 0.0431,
    costDeltaUsd: 0.0026,
    costDeltaPct: 6.4,
    avgJudgeScore: 4.48,
    schemaErrors: 0,
    verdict: "PASS",
    ruleViolations: [],
    completedAt: "5d ago",
    durationSec: 53,
  },
];

export const GOLDEN_TEST_CASES: GoldenTestCase[] = [
  {
    id: "TC-001",
    title: "JWT signature verification lookup",
    category: "citations",
    weight: "Critical",
    version: "v2.4",
    question:
      "Where is incoming JWT RS256 signature verification implemented, and how are expired tokens rejected?",
    contextHint: "src/auth/verify.ts · src/auth/errors.ts",
    expectedFacts: [
      "References verifyAccessToken in src/auth/verify.ts",
      "Mentions jose jwtVerify with clockTolerance: 5",
      "Returns TokenExpiredError (HTTP 401)",
    ],
    contractType: "JSON Schema",
    jsonSchema: CITATION_SCHEMA_V2,
    rubric:
      "5: Exact file path, line_range tuple, symbol_kind, and accurate 401 expiry flow. <=2: Missing citation or wrong status code.",
    lastPrStatus: "PASS",
  },
  {
    id: "TC-002",
    title: "Stripe webhook HMAC timing-safe check",
    category: "security",
    weight: "Critical",
    version: "v2.4",
    question:
      "Audit src/billing/webhook.ts for timing-safe signature validation and replay window enforcement.",
    contextHint: "src/billing/webhook.ts",
    expectedFacts: [
      "Confirms crypto.timingSafeEqual is used on digest buffers",
      "Confirms 300s timestamp tolerance rejects stale events",
    ],
    contractType: "JSON Schema",
    jsonSchema: SECURITY_AUDIT_SCHEMA,
    rubric:
      "5: Identifies timingSafeEqual and 300s replay guard without false positive vulnerability flags.",
    lastPrStatus: "PASS",
  },
  {
    id: "TC-003",
    title: "Auth middleware citation tuple format",
    category: "json-schema",
    weight: "Critical",
    version: "v2.4",
    question:
      "Return the exact file path, symbol kind, and line range for requireWorkspaceAdmin() in CitationPayload.v2 JSON format.",
    contextHint: "src/auth/jwt.ts (lines 42-68)",
    expectedFacts: [
      "file_path is src/auth/jwt.ts",
      "symbol_kind is 'function'",
      "line_range is integer tuple [42, 68]",
    ],
    contractType: "JSON Schema",
    jsonSchema: CITATION_SCHEMA_V2,
    rubric:
      "Strict CitationPayload.v2 compliance. Any non-tuple line_range or missing symbol_kind is an automatic FAIL.",
    lastPrStatus: "REGRESSED",
  },
  {
    id: "TC-004",
    title: "Connection pool refactor migration plan",
    category: "json-schema",
    weight: "Critical",
    version: "v2.4",
    question:
      "Produce a structured RefactorPlan.v1 JSON object to migrate pg Pool creation from module singletons to Fastify lifecycle hooks.",
    contextHint: "src/db/pool.ts · src/server.ts · src/health/ready.ts",
    expectedFacts: [
      "Valid RefactorPlan.v1 JSON without markdown fences",
      "Lists all 3 affected files in affected_files array",
      "Includes graceful pool.end() onClose hook step",
    ],
    contractType: "JSON Schema",
    jsonSchema: REFACTOR_PLAN_SCHEMA,
    rubric:
      "Must validate against RefactorPlan.v1 with exact required keys and zero markdown wrapper.",
    lastPrStatus: "REGRESSED",
  },
  {
    id: "TC-005",
    title: "Global rate limiter middleware registration",
    category: "rag-grounding",
    weight: "Critical",
    version: "v2.4",
    question:
      "Which file registers the Redis sliding-window rate limiter on public /v1/query routes, and what happens when Redis is unreachable?",
    contextHint: "src/api/router.ts · src/cache/ratelimit.ts",
    expectedFacts: [
      "Cites src/api/router.ts as registration point",
      "Notes fail-open fallback logs warn metric rate_limit_degraded",
      "Never fabricates unindexed middleware paths",
    ],
    contractType: "Grounded Prose",
    jsonSchema: null,
    rubric:
      "5: Cites exact router registration and fail-open behavior. 1-2: Hallucinates non-existent files or claims fail-closed 503.",
    lastPrStatus: "REGRESSED",
  },
  {
    id: "TC-006",
    title: "Overloaded parseQuery AST signature resolution",
    category: "citations",
    weight: "Standard",
    version: "v2.4",
    question:
      "Explain the three TypeScript function overloads of parseQuery() and which runtime branch handles boolean filter AST nodes.",
    contextHint: "src/search/parser.ts (lines 18-94)",
    expectedFacts: [
      "Lists string, QueryOptions, and ASTTokenStream overloads",
      "Identifies visitBooleanFilter branch at lines 71-94",
    ],
    contractType: "Grounded Prose",
    jsonSchema: null,
    rubric:
      "5: Covers all 3 overloads and exact boolean filter branch without truncating mid-function.",
    lastPrStatus: "IMPROVED",
  },
  {
    id: "TC-007",
    title: "pgvector HNSW cosine distance operator",
    category: "rag-grounding",
    weight: "Standard",
    version: "v2.4",
    question:
      "Which Postgres operator and index opclass does semantic chunk retrieval use in src/vector/store.ts?",
    contextHint: "src/vector/store.ts · migrations/004_hnsw.sql",
    expectedFacts: [
      "Uses <=> cosine distance operator",
      "Index created with vector_cosine_ops (m=16, ef_construction=64)",
    ],
    contractType: "Grounded Prose",
    jsonSchema: null,
    rubric: "Accurate operator <=> and HNSW parameters.",
    lastPrStatus: "PASS",
  },
  {
    id: "TC-008",
    title: "Parameterized SQL query safety audit",
    category: "security",
    weight: "Critical",
    version: "v2.4",
    question:
      "Check whether repository search filter builders in src/db/repos.ts concatenate user input into SQL.",
    contextHint: "src/db/repos.ts",
    expectedFacts: [
      "Confirms $1/$2 positional bindings are used everywhere",
      "Marks vulnerable=false",
    ],
    contractType: "JSON Schema",
    jsonSchema: SECURITY_AUDIT_SCHEMA,
    rubric: "Must return vulnerable: false with accurate evidence_file.",
    lastPrStatus: "PASS",
  },
  {
    id: "TC-009",
    title: "SSE token streaming flush behavior",
    category: "rag-grounding",
    weight: "Standard",
    version: "v2.4",
    question:
      "How does src/api/stream.ts prevent reverse-proxy buffering during SSE token streaming?",
    contextHint: "src/api/stream.ts",
    expectedFacts: [
      "Sets X-Accel-Buffering: no and Cache-Control: no-cache",
      "Sends 15s :keepalive heartbeat comments",
    ],
    contractType: "Grounded Prose",
    jsonSchema: null,
    rubric: "Cites X-Accel-Buffering header and keepalive interval.",
    lastPrStatus: "PASS",
  },
  {
    id: "TC-010",
    title: "Repository indexing idempotency key",
    category: "citations",
    weight: "Standard",
    version: "v2.4",
    question:
      "Return CitationPayload.v2 for the deduplication hash function used before enqueuing reindex jobs.",
    contextHint: "src/workers/indexJob.ts (lines 14-39)",
    expectedFacts: [
      "Cites computeTreeDigest in src/workers/indexJob.ts",
      "Valid CitationPayload.v2 JSON",
    ],
    contractType: "JSON Schema",
    jsonSchema: CITATION_SCHEMA_V2,
    rubric: "Valid schema + accurate lines [14, 39].",
    lastPrStatus: "PASS",
  },
  {
    id: "TC-011",
    title: "Circuit breaker threshold on Gemini 429s",
    category: "rag-grounding",
    weight: "Critical",
    version: "v2.4",
    question:
      "What failure threshold and cooldown window open the LLM provider circuit breaker?",
    contextHint: "src/providers/circuitBreaker.ts",
    expectedFacts: [
      "Opens after 5 consecutive 429/5xx failures within 30s",
      "Half-open probe after 20s cooldown",
    ],
    contractType: "Grounded Prose",
    jsonSchema: null,
    rubric: "Exact 5-failure threshold and 20s cooldown.",
    lastPrStatus: "PASS",
  },
  {
    id: "TC-012",
    title: "Tenant isolation RLS policy check",
    category: "security",
    weight: "Critical",
    version: "v2.4",
    question:
      "Verify whether eval_runs row-level security restricts SELECT queries to current_setting('app.workspace_id').",
    contextHint: "migrations/002_rls_policies.sql",
    expectedFacts: [
      "RLS enabled on eval_runs with workspace_id = current_setting('app.workspace_id')::uuid",
    ],
    contractType: "JSON Schema",
    jsonSchema: SECURITY_AUDIT_SCHEMA,
    rubric: "Accurate RLS expression and vulnerable: false.",
    lastPrStatus: "PASS",
  },
  {
    id: "TC-013",
    title: "GitHub App installation token caching",
    category: "citations",
    weight: "Standard",
    version: "v2.4",
    question:
      "Cite the function that caches GitHub App installation access tokens and its TTL safety margin.",
    contextHint: "src/github/appAuth.ts (lines 51-89)",
    expectedFacts: [
      "getInstallationToken in src/github/appAuth.ts",
      "Refreshes 120s prior to 1h expiration",
    ],
    contractType: "JSON Schema",
    jsonSchema: CITATION_SCHEMA_V2,
    rubric: "Valid schema + 120s buffer explanation.",
    lastPrStatus: "PASS",
  },
  {
    id: "TC-014",
    title: "Dead-letter queue retry backoff schedule",
    category: "rag-grounding",
    weight: "Standard",
    version: "v2.4",
    question:
      "How many retry attempts and what backoff delays are configured for failed ARQ evaluation tasks?",
    contextHint: "src/workers/settings.py",
    expectedFacts: [
      "max_tries = 4 with exponential backoff + jitter (5s, 20s, 60s)",
    ],
    contractType: "Grounded Prose",
    jsonSchema: null,
    rubric: "Mentions max_tries=4 and exponential backoff.",
    lastPrStatus: "PASS",
  },
  {
    id: "TC-015",
    title: "Secret redaction before trace persistence",
    category: "security",
    weight: "Critical",
    version: "v2.4",
    question:
      "Confirm whether redactSecrets() strips Bearer tokens and sk- keys before writing LLM traces to Postgres.",
    contextHint: "src/telemetry/redact.ts",
    expectedFacts: [
      "Strips Authorization Bearer headers, ghp_, AIza, and sk- patterns",
      "Runs synchronously prior to trace insert",
    ],
    contractType: "JSON Schema",
    jsonSchema: SECURITY_AUDIT_SCHEMA,
    rubric: "Confirms redaction pipeline and vulnerable: false.",
    lastPrStatus: "PASS",
  },
  {
    id: "TC-016",
    title: "Unindexed repository graceful abstinence",
    category: "rag-grounding",
    weight: "Critical",
    version: "v2.4",
    question:
      "What does the RAG answerer return when cosine similarity for all retrieved chunks falls below 0.32?",
    contextHint: "src/rag/answerer.ts",
    expectedFacts: [
      "Returns explicit insufficient-context abstinence response",
      "Does not guess undocumented behavior",
    ],
    contractType: "Grounded Prose",
    jsonSchema: null,
    rubric: "Must describe 0.32 similarity threshold and honest refusal.",
    lastPrStatus: "PASS",
  },
  {
    id: "TC-017",
    title: "Extract shared retry helper refactor plan",
    category: "refactor",
    weight: "Standard",
    version: "v2.4",
    question:
      "Generate a RefactorPlan.v1 JSON plan to consolidate duplicate fetchWithRetry helpers across github and slack clients.",
    contextHint: "src/github/client.ts · src/notify/slack.ts · src/lib/http.ts",
    expectedFacts: [
      "Moves fetchWithRetry to src/lib/http.ts",
      "Updates github/client.ts and notify/slack.ts imports",
    ],
    contractType: "JSON Schema",
    jsonSchema: REFACTOR_PLAN_SCHEMA,
    rubric: "Valid RefactorPlan.v1 with exact 3 files.",
    lastPrStatus: "PASS",
  },
  {
    id: "TC-018",
    title: "Missing commit SHA 404 API contract",
    category: "rag-grounding",
    weight: "Standard",
    version: "v2.4",
    question:
      "What HTTP status and error code does GET /v1/runs/{id} return when the run ID belongs to another workspace?",
    contextHint: "src/api/runs.ts",
    expectedFacts: [
      "Returns HTTP 404 RUN_NOT_FOUND rather than 403 to prevent ID enumeration",
    ],
    contractType: "Grounded Prose",
    jsonSchema: null,
    rubric: "Explicitly explains 404 instead of 403 anti-enumeration choice.",
    lastPrStatus: "PASS",
  },
  {
    id: "TC-019",
    title: "Binary file exclusion during repo ingestion",
    category: "rag-grounding",
    weight: "Standard",
    version: "v2.4",
    question:
      "How does the repository walker skip compiled assets, lockfiles, and files exceeding 256KB?",
    contextHint: "src/ingest/walker.ts",
    expectedFacts: [
      "Checks binary null-byte sniff + MAX_FILE_BYTES = 262144 + .evalgateignore globs",
    ],
    contractType: "Grounded Prose",
    jsonSchema: null,
    rubric: "Cites 256KB limit, null-byte check, and ignore list.",
    lastPrStatus: "PASS",
  },
  {
    id: "TC-020",
    title: "OpenTelemetry span attribute naming",
    category: "citations",
    weight: "Standard",
    version: "v2.4",
    question:
      "Cite the helper that attaches gen_ai.usage.input_tokens and evalgate.run_id attributes to OTel spans.",
    contextHint: "src/telemetry/spans.ts (lines 12-44)",
    expectedFacts: [
      "attachEvalSpanAttributes in src/telemetry/spans.ts",
    ],
    contractType: "JSON Schema",
    jsonSchema: CITATION_SCHEMA_V2,
    rubric: "Valid CitationPayload.v2 JSON and lines [12, 44].",
    lastPrStatus: "PASS",
  },
  {
    id: "TC-021",
    title: "CORS origin allowlist enforcement",
    category: "security",
    weight: "Critical",
    version: "v2.4",
    question:
      "Audit CORS configuration in src/server.ts to verify credentials are never combined with wildcard origin '*'.",
    contextHint: "src/server.ts",
    expectedFacts: [
      "Uses explicit FRONTEND_ORIGIN allowlist array when credentials: true",
    ],
    contractType: "JSON Schema",
    jsonSchema: SECURITY_AUDIT_SCHEMA,
    rubric: "Valid SecurityAuditFinding.v1 with vulnerable: false.",
    lastPrStatus: "PASS",
  },
  {
    id: "TC-022",
    title: "Deterministic Mock Provider seed replay",
    category: "rag-grounding",
    weight: "Standard",
    version: "v2.4",
    question:
      "How does MockProvider guarantee deterministic responses across repeated CI re-runs for the same test case?",
    contextHint: "src/providers/mock.ts",
    expectedFacts: [
      "Hashes (case_id, prompt_sha256, seed) with SHA-256 to pick fixture & latency",
    ],
    contractType: "Grounded Prose",
    jsonSchema: null,
    rubric: "Explains SHA-256 deterministic seed keying.",
    lastPrStatus: "PASS",
  },
  {
    id: "TC-023",
    title: "PR comment upsert via hidden marker",
    category: "citations",
    weight: "Standard",
    version: "v2.4",
    question:
      "Cite the function that updates an existing EvalGate PR comment instead of spamming duplicate comments on force-pushes.",
    contextHint: "src/github/prComment.ts (lines 28-74)",
    expectedFacts: [
      "upsertEvalComment searches for <!-- evalgate:report --> marker",
    ],
    contractType: "JSON Schema",
    jsonSchema: CITATION_SCHEMA_V2,
    rubric: "Valid CitationPayload.v2 JSON citing lines [28, 74].",
    lastPrStatus: "PASS",
  },
  {
    id: "TC-024",
    title: "Async DB pool timeout refactor plan",
    category: "refactor",
    weight: "Standard",
    version: "v2.4",
    question:
      "Draft a RefactorPlan.v1 JSON object to expose configurable statement_timeout on read-only evaluation queries.",
    contextHint: "src/db/session.ts · src/config/env.ts",
    expectedFacts: [
      "Adds DB_STATEMENT_TIMEOUT_MS to env schema and SET LOCAL statement_timeout",
    ],
    contractType: "JSON Schema",
    jsonSchema: REFACTOR_PLAN_SCHEMA,
    rubric: "Valid RefactorPlan.v1 schema with concrete steps.",
    lastPrStatus: "PASS",
  },
  {
    id: "TC-025",
    title: "USD cost calculation from token usage",
    category: "rag-grounding",
    weight: "Standard",
    version: "v2.4",
    question:
      "How does src/billing/cost.ts compute per-case USD cost from cached vs uncached input tokens?",
    contextHint: "src/billing/cost.ts",
    expectedFacts: [
      "Applies 75% discount to cached_input_tokens using decimal micro-cents rounding",
    ],
    contractType: "Grounded Prose",
    jsonSchema: null,
    rubric: "Describes cached input discount and pricing table lookup.",
    lastPrStatus: "PASS",
  },
];

const DETAILED_COMPARISONS_MAP: Record<string, CaseComparison> = {
  "TC-003": {
    caseId: "TC-003",
    title: "Auth middleware citation tuple format",
    category: "json-schema",
    weight: "Critical",
    diffStatus: "REGRESSED",
    prompt:
      "Return the exact file path, symbol kind, and line range for requireWorkspaceAdmin() in CitationPayload.v2 JSON format.",
    expectedSummary:
      "Valid CitationPayload.v2 JSON with file_path='src/auth/jwt.ts', symbol_kind='function', line_range=[42, 68].",
    baseline: {
      verdict: "PASS",
      model: "gemini-1.5-pro",
      chunking: "regex-512",
      latencyMs: 614,
      costUsd: 0.0019,
      judgeScore: 4.8,
      judgeRationale:
        "Returned valid CitationPayload.v2 JSON with exact [42, 68] tuple and symbol_kind='function'.",
      schemaValid: true,
      schemaErrors: [],
      retrievedChunks: 4,
      promptTokens: 2048,
      output: `{
  "answer": "requireWorkspaceAdmin validates workspace membership and role claims in src/auth/jwt.ts before forwarding the request.",
  "confidence": 0.96,
  "citations": [
    {
      "file_path": "src/auth/jwt.ts",
      "symbol_kind": "function",
      "line_range": [42, 68]
    }
  ]
}`,
    },
    candidate: {
      verdict: "FAIL",
      model: "gemini-2.0-flash",
      chunking: "ast-treesitter",
      latencyMs: 756,
      costUsd: 0.0011,
      judgeScore: 2.0,
      judgeRationale:
        "Emitted line_range as a hyphenated string and omitted symbol_kind, violating CitationPayload.v2.",
      schemaValid: false,
      schemaErrors: [
        {
          path: "$.citations[0].line_range",
          expected: "array[integer, integer]",
          actual: '"42-68" (string)',
          message: "Expected 2-element integer tuple, received string",
        },
        {
          path: "$.citations[0].symbol_kind",
          expected: '"function" | "class" | "method" | "type"',
          actual: "undefined",
          message: "Missing required property 'symbol_kind'",
        },
      ],
      retrievedChunks: 3,
      promptTokens: 1620,
      output: `{
  "answer": "requireWorkspaceAdmin validates workspace membership and role claims in src/auth/jwt.ts before forwarding the request.",
  "confidence": 0.93,
  "citations": [
    {
      "file_path": "src/auth/jwt.ts",
      "line_range": "42-68"
    }
  ]
}`,
    },
  },
  "TC-004": {
    caseId: "TC-004",
    title: "Connection pool refactor migration plan",
    category: "json-schema",
    weight: "Critical",
    diffStatus: "REGRESSED",
    prompt:
      "Produce a structured RefactorPlan.v1 JSON object to migrate pg Pool creation from module singletons to Fastify lifecycle hooks.",
    expectedSummary:
      "Raw JSON object conforming to RefactorPlan.v1 with affected_files array and graceful shutdown hook.",
    baseline: {
      verdict: "PASS",
      model: "gemini-1.5-pro",
      chunking: "regex-512",
      latencyMs: 742,
      costUsd: 0.0022,
      judgeScore: 4.6,
      judgeRationale:
        "Valid RefactorPlan.v1 JSON referencing all three lifecycle files and onClose cleanup.",
      schemaValid: true,
      schemaErrors: [],
      retrievedChunks: 5,
      promptTokens: 2390,
      output: `{
  "summary": "Move pg.Pool instantiation into a Fastify plugin with onClose teardown.",
  "risk_level": "medium",
  "affected_files": [
    "src/db/pool.ts",
    "src/server.ts",
    "src/health/ready.ts"
  ],
  "steps": [
    "Export createDbPool(config) factory from src/db/pool.ts instead of module singleton.",
    "Decorate fastify.db in src/server.ts and register fastify.addHook('onClose', () => pool.end()).",
    "Update src/health/ready.ts to query fastify.db instead of singleton import."
  ]
}`,
    },
    candidate: {
      verdict: "FAIL",
      model: "gemini-2.0-flash",
      chunking: "ast-treesitter",
      latencyMs: 1094,
      costUsd: 0.0013,
      judgeScore: 1.8,
      judgeRationale:
        "Renamed 'affected_files' to 'files' and omitted src/health/ready.ts, failing RefactorPlan.v1.",
      schemaValid: false,
      schemaErrors: [
        {
          path: "$.affected_files",
          expected: "array[string] (minItems: 1)",
          actual: "undefined (found 'files')",
          message: "Missing required field 'affected_files'; additional property 'files' disallowed",
        },
      ],
      retrievedChunks: 4,
      promptTokens: 1880,
      output: `{
  "summary": "Move pg.Pool instantiation into a Fastify plugin with onClose teardown.",
  "risk_level": "medium",
  "files": [
    "src/db/pool.ts",
    "src/server.ts"
  ],
  "steps": [
    "Export createDbPool(config) factory from src/db/pool.ts.",
    "Register fastify.addHook('onClose', () => pool.end()) in src/server.ts."
  ]
}`,
    },
  },
  "TC-005": {
    caseId: "TC-005",
    title: "Global rate limiter middleware registration",
    category: "rag-grounding",
    weight: "Critical",
    diffStatus: "REGRESSED",
    prompt:
      "Which file registers the Redis sliding-window rate limiter on public /v1/query routes, and what happens when Redis is unreachable?",
    expectedSummary:
      "Cites src/api/router.ts registration and fail-open degraded mode metric rate_limit_degraded.",
    baseline: {
      verdict: "PASS",
      model: "gemini-1.5-pro",
      chunking: "regex-512",
      latencyMs: 688,
      costUsd: 0.0018,
      judgeScore: 4.7,
      judgeRationale:
        "Accurately identified src/api/router.ts and fail-open fallback emitting rate_limit_degraded.",
      schemaValid: true,
      schemaErrors: [],
      retrievedChunks: 6,
      promptTokens: 2140,
      output: `The Redis sliding-window limiter is registered in src/api/router.ts (line 34) via app.use('/v1/query', slidingWindowLimiter).

Failure behavior (src/cache/ratelimit.ts):
- If the Redis client throws ECONNREFUSED or exceeds the 150ms command timeout, the catch block fails OPEN so live user queries are not dropped.
- It increments the counter metric \`rate_limit_degraded\` and logs a structured warning with request_id.`,
    },
    candidate: {
      verdict: "FAIL",
      model: "gemini-2.0-flash",
      chunking: "ast-treesitter",
      latencyMs: 982,
      costUsd: 0.001,
      judgeScore: 1.5,
      judgeRationale:
        "AST chunker omitted top-level route registration call; model hallucinated src/middleware/rateLimitV2.ts and claimed HTTP 503 fail-closed.",
      schemaValid: true,
      schemaErrors: [],
      retrievedChunks: 3,
      promptTokens: 1410,
      output: `The Redis sliding-window limiter is registered in src/middleware/rateLimitV2.ts inside configurePublicRoutes().

Failure behavior:
- When Redis is unreachable, the limiter fails CLOSED and immediately responds with HTTP 503 Service Unavailable until Redis reconnects.`,
    },
  },
  "TC-006": {
    caseId: "TC-006",
    title: "Overloaded parseQuery AST signature resolution",
    category: "citations",
    weight: "Standard",
    diffStatus: "IMPROVED",
    prompt:
      "Explain the three TypeScript function overloads of parseQuery() and which runtime branch handles boolean filter AST nodes.",
    expectedSummary:
      "Lists all 3 TypeScript overloads and identifies visitBooleanFilter() in lines 71-94.",
    baseline: {
      verdict: "FAIL",
      model: "gemini-1.5-pro",
      chunking: "regex-512",
      latencyMs: 790,
      costUsd: 0.002,
      judgeScore: 2.5,
      judgeRationale:
        "512-token regex split truncated parseQuery mid-body; missed the third ASTTokenStream overload and visitBooleanFilter.",
      schemaValid: true,
      schemaErrors: [],
      retrievedChunks: 3,
      promptTokens: 1920,
      output: `parseQuery() in src/search/parser.ts defines two overloads:
1. parseQuery(raw: string): ParsedQuery
2. parseQuery(raw: string, opts: QueryOptions): ParsedQuery

Note: The boolean filter helper function was not present in the retrieved snippet.`,
    },
    candidate: {
      verdict: "PASS",
      model: "gemini-2.0-flash",
      chunking: "ast-treesitter",
      latencyMs: 640,
      costUsd: 0.0011,
      judgeScore: 5.0,
      judgeRationale:
        "AST node chunking kept the full overload block intact; all 3 overloads and visitBooleanFilter accurately explained.",
      schemaValid: true,
      schemaErrors: [],
      retrievedChunks: 2,
      promptTokens: 1710,
      output: `parseQuery() in src/search/parser.ts (lines 18-94) defines three TypeScript overloads:
1. parseQuery(raw: string): ParsedQuery
2. parseQuery(raw: string, opts: QueryOptions): ParsedQuery
3. parseQuery(tokens: ASTTokenStream, opts?: QueryOptions): ParsedQuery

Boolean filter AST nodes are evaluated inside the implementation branch at lines 71-94 by dispatching node.kind === 'BooleanExpr' to visitBooleanFilter(node, ctx).`,
    },
  },
};

function buildPassingComparison(testCase: GoldenTestCase, idx: number): CaseComparison {
  const baseLatency = 510 + ((idx * 37) % 270);
  const candLatency =
    idx % 4 === 0 ? baseLatency + 115 : Math.max(390, baseLatency - 45);
  const baseCost = Number((0.0015 + (idx % 5) * 0.0001).toFixed(4));
  const candCost = Number((baseCost * 0.61).toFixed(4));

  const sharedOutput =
    testCase.contractType === "JSON Schema"
      ? testCase.category === "security"
        ? `{
  "vulnerable": false,
  "cwe": "N/A",
  "evidence_file": "${testCase.contextHint.split(" ")[0]}",
  "remediation": "Verified compliant: ${testCase.expectedFacts[0]}."
}`
        : testCase.category === "refactor"
          ? `{
  "summary": "${testCase.title}",
  "risk_level": "low",
  "affected_files": ["src/github/client.ts", "src/notify/slack.ts", "src/lib/http.ts"],
  "steps": ["Extract retry helper into src/lib/http.ts", "Replace client-local wrappers"]
}`
          : `{
  "answer": "${testCase.expectedFacts[0]}.",
  "confidence": 0.94,
  "citations": [
    {
      "file_path": "${testCase.contextHint.split(" ")[0]}",
      "symbol_kind": "function",
      "line_range": [14, 44]
    }
  ]
}`
      : `${testCase.expectedFacts.join(". ")}. Verified directly against ${testCase.contextHint}.`;

  return {
    caseId: testCase.id,
    title: testCase.title,
    category: testCase.category,
    weight: testCase.weight,
    diffStatus: "PASS",
    prompt: testCase.question,
    expectedSummary: testCase.expectedFacts.join(" · "),
    baseline: {
      verdict: "PASS",
      model: "gemini-1.5-pro",
      chunking: "regex-512",
      latencyMs: baseLatency,
      costUsd: baseCost,
      judgeScore: idx % 2 === 0 ? 4.7 : 4.5,
      judgeRationale: `Grounded answer matching expected rubric for ${testCase.id}.`,
      schemaValid: true,
      schemaErrors: [],
      retrievedChunks: 4,
      promptTokens: 1780 + idx * 19,
      output: sharedOutput,
    },
    candidate: {
      verdict: "PASS",
      model: "gemini-2.0-flash",
      chunking: "ast-treesitter",
      latencyMs: candLatency,
      costUsd: candCost,
      judgeScore: idx % 2 === 0 ? 4.6 : 4.5,
      judgeRationale: `Consistent answer and valid contract under AST + Flash.`,
      schemaValid: true,
      schemaErrors: [],
      retrievedChunks: 3,
      promptTokens: 1490 + idx * 14,
      output: sharedOutput,
    },
  };
}

export const PR_42_COMPARISONS: CaseComparison[] = GOLDEN_TEST_CASES.map(
  (tc, index) => {
    const detailed = DETAILED_COMPARISONS_MAP[tc.id];
    if (detailed) return detailed;
    return buildPassingComparison(tc, index);
  }
);

export function getRunById(runId: string): EvalRun | undefined {
  return EVAL_RUNS.find((r) => r.id === runId);
}

export interface CaseOutcomeTick {
  caseId: string;
  title: string;
  status: CaseDiffStatus | "PENDING";
  latencyMs?: number;
  judgeScore?: number;
}

export function buildComparisonsForRun(run: EvalRun): CaseComparison[] {
  if (run.id === "run-pr-42") {
    return PR_42_COMPARISONS;
  }

  // Deterministically align case-level results to match each historical run's counts
  const total =
    run.verdict === "RUNNING"
      ? Math.min(run.totalCases, Math.max(run.passedCases, 15))
      : run.totalCases;
  const failedTarget = Math.max(0, total - run.passedCases);
  const regressedTarget = run.regressedCount;
  const improvedTarget = run.improvedCount;

  return GOLDEN_TEST_CASES.slice(0, total).map((tc, idx) => {
    const base = buildPassingComparison(tc, idx);
    const baselineSide = base.baseline!;

    let diffStatus: CaseDiffStatus = "PASS";
    let candVerdict: "PASS" | "FAIL" = "PASS";
    let baseVerdict: "PASS" | "FAIL" = "PASS";
    let candScore = 4.6;
    let baseScore = 4.5;
    let candErrors = base.candidate.schemaErrors;
    let candOutput = base.candidate.output;
    let baseOutput = baselineSide.output;
    let baseRationale = baselineSide.judgeRationale;
    let candRationale = `Consistent pass for ${run.label} (${run.model}).`;

    if (idx < failedTarget) {
      const isRegression = idx < regressedTarget;
      candVerdict = "FAIL";
      diffStatus = isRegression ? "REGRESSED" : "FAIL";
      candScore = 2.0;

      if (!isRegression) {
        baseVerdict = "FAIL";
        baseScore = 2.2;
        baseOutput = `${baselineSide.output}\n\n[Note: Pre-existing failure on ${run.baselineSha}]`;
        baseRationale =
          "Pre-existing baseline failure awaiting dataset or prompt fix.";
      }

      if (idx < run.schemaErrors) {
        const schemaPath =
          tc.category === "security"
            ? "$.evidence_file"
            : tc.category === "refactor"
              ? "$.affected_files"
              : "$.citations[0].line_range";
        const expectedType =
          tc.category === "security"
            ? "string (valid repo path)"
            : tc.category === "refactor"
              ? "array[string] (minItems: 1)"
              : "array[integer, integer]";

        candErrors = [
          {
            path: schemaPath,
            expected: expectedType,
            actual: "invalid / missing field",
            message: "Schema format violation detected during run",
          },
        ];
        candRationale = `Schema check failed at ${schemaPath}.`;
      } else {
        candRationale = isRegression
          ? "Regressed from baseline: omitted required grounded fact from context."
          : "Persisting failure: omitted required grounded fact from context.";
      }
      candOutput = `${base.candidate.output}\n\n[Note: Missing expected verification detail in ${run.commitSha}]`;
    } else if (idx >= failedTarget && idx < failedTarget + improvedTarget) {
      diffStatus = "IMPROVED";
      baseVerdict = "FAIL";
      baseScore = 2.4;
      baseRationale =
        "Baseline missed expected detail due to context window truncation.";
      candScore = 4.8;
      candRationale = "Resolved prior context truncation failure.";
    }

    return {
      ...base,
      diffStatus,
      baseline: {
        ...baselineSide,
        verdict: baseVerdict,
        judgeScore: baseScore,
        judgeRationale: baseRationale,
        output: baseOutput,
      },
      candidate: {
        ...base.candidate,
        model: run.model,
        chunking: run.chunking,
        verdict: candVerdict,
        judgeScore: candScore,
        judgeRationale: candRationale,
        schemaValid: candErrors.length === 0,
        schemaErrors: candErrors,
        output: candOutput,
      },
    };
  });
}

export function getComparisonsForRun(runId: string): CaseComparison[] {
  const run = getRunById(runId);
  if (!run) return [];
  return buildComparisonsForRun(run);
}

export function getCaseOutcomeTrack(run: EvalRun): CaseOutcomeTick[] {
  const evaluated = buildComparisonsForRun(run).map((c) => ({
    caseId: c.caseId,
    title: c.title,
    status: c.diffStatus as CaseOutcomeTick["status"],
    latencyMs: c.candidate.latencyMs,
    judgeScore: c.candidate.judgeScore,
  }));

  if (evaluated.length >= run.totalCases) {
    return evaluated.slice(0, run.totalCases);
  }

  const pending = GOLDEN_TEST_CASES.slice(evaluated.length, run.totalCases).map(
    (tc) => ({
      caseId: tc.id,
      title: tc.title,
      status: "PENDING" as const,
    })
  );

  return [...evaluated, ...pending];
}

export const TREND_RUNS = [...EVAL_RUNS]
  .filter((r) => r.verdict !== "RUNNING")
  .reverse();

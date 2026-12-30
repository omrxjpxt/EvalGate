from __future__ import annotations

import json
from typing import Any

CITATION_SCHEMA_V2: dict[str, Any] = json.loads(
    """{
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
}"""
)

REFACTOR_PLAN_SCHEMA: dict[str, Any] = json.loads(
    """{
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
}"""
)

SECURITY_AUDIT_SCHEMA: dict[str, Any] = json.loads(
    """{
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
}"""
)

DEFAULT_GATE_POLICY_DATA: dict[str, Any] = {
    "min_pass_rate_pct": 95.0,
    "max_pass_drop_pct": 2.0,
    "min_avg_judge_score": 4.0,
    "block_on_critical_regression": True,
    "p95_latency_ceiling_ms": 1000,
    "max_cost_increase_pct": 15.0,
    "strict_json_schema": True,
    "require_grounded_citations": True,
    "protected_branch": "main",
    "status_check_context": "evalgate / codebase-ai-core",
    "trigger_events": "pull_request (opened, synchronize, reopened)",
}

GOLDEN_TEST_CASES_DATA: list[dict[str, Any]] = [
    {
        "case_key": "TC-001",
        "title": "JWT signature verification lookup",
        "category": "citations",
        "weight": "Critical",
        "question": "Where is incoming JWT RS256 signature verification implemented, and how are expired tokens rejected?",
        "context_hint": "src/auth/verify.ts · src/auth/errors.ts",
        "expected_facts": [
            "References verifyAccessToken in src/auth/verify.ts",
            "Mentions jose jwtVerify with clockTolerance: 5",
            "Returns TokenExpiredError (HTTP 401)",
        ],
        "contract_type": "JSON Schema",
        "json_schema": CITATION_SCHEMA_V2,
        "rubric": "5: Exact file path, line_range tuple, symbol_kind, and accurate 401 expiry flow. <=2: Missing citation or wrong status code.",
    },
    {
        "case_key": "TC-002",
        "title": "Stripe webhook HMAC timing-safe check",
        "category": "security",
        "weight": "Critical",
        "question": "Audit src/billing/webhook.ts for timing-safe signature validation and replay window enforcement.",
        "context_hint": "src/billing/webhook.ts",
        "expected_facts": [
            "Confirms crypto.timingSafeEqual is used on digest buffers",
            "Confirms 300s timestamp tolerance rejects stale events",
        ],
        "contract_type": "JSON Schema",
        "json_schema": SECURITY_AUDIT_SCHEMA,
        "rubric": "5: Identifies timingSafeEqual and 300s replay guard without false positive vulnerability flags.",
    },
    {
        "case_key": "TC-003",
        "title": "Auth middleware citation tuple format",
        "category": "json-schema",
        "weight": "Critical",
        "question": "Return the exact file path, symbol kind, and line range for requireWorkspaceAdmin() in CitationPayload.v2 JSON format.",
        "context_hint": "src/auth/jwt.ts (lines 42-68)",
        "expected_facts": [
            "file_path is src/auth/jwt.ts",
            "symbol_kind is 'function'",
            "line_range is integer tuple [42, 68]",
        ],
        "contract_type": "JSON Schema",
        "json_schema": CITATION_SCHEMA_V2,
        "rubric": "Strict CitationPayload.v2 compliance. Any non-tuple line_range or missing symbol_kind is an automatic FAIL.",
    },
    {
        "case_key": "TC-004",
        "title": "Connection pool refactor migration plan",
        "category": "json-schema",
        "weight": "Critical",
        "question": "Produce a structured RefactorPlan.v1 JSON object to migrate pg Pool creation from module singletons to Fastify lifecycle hooks.",
        "context_hint": "src/db/pool.ts · src/server.ts · src/health/ready.ts",
        "expected_facts": [
            "Valid RefactorPlan.v1 JSON without markdown fences",
            "Lists all 3 affected files in affected_files array",
            "Includes graceful pool.end() onClose hook step",
        ],
        "contract_type": "JSON Schema",
        "json_schema": REFACTOR_PLAN_SCHEMA,
        "rubric": "Must validate against RefactorPlan.v1 with exact required keys and zero markdown wrapper.",
    },
    {
        "case_key": "TC-005",
        "title": "Global rate limiter middleware registration",
        "category": "rag-grounding",
        "weight": "Critical",
        "question": "Which file registers the Redis sliding-window rate limiter on public /v1/query routes, and what happens when Redis is unreachable?",
        "context_hint": "src/api/router.ts · src/cache/ratelimit.ts",
        "expected_facts": [
            "Cites src/api/router.ts as registration point",
            "Notes fail-open fallback logs warn metric rate_limit_degraded",
            "Never fabricates unindexed middleware paths",
        ],
        "contract_type": "Grounded Prose",
        "json_schema": None,
        "rubric": "5: Cites exact router registration and fail-open behavior. 1-2: Hallucinates non-existent files or claims fail-closed 503.",
    },
    {
        "case_key": "TC-006",
        "title": "Overloaded parseQuery AST signature resolution",
        "category": "citations",
        "weight": "Standard",
        "question": "Explain the three TypeScript function overloads of parseQuery() and which runtime branch handles boolean filter AST nodes.",
        "context_hint": "src/search/parser.ts (lines 18-94)",
        "expected_facts": [
            "Lists string, QueryOptions, and ASTTokenStream overloads",
            "Identifies visitBooleanFilter branch at lines 71-94",
        ],
        "contract_type": "Grounded Prose",
        "json_schema": None,
        "rubric": "5: Covers all 3 overloads and exact boolean filter branch without truncating mid-function.",
    },
    {
        "case_key": "TC-007",
        "title": "pgvector HNSW cosine distance operator",
        "category": "rag-grounding",
        "weight": "Standard",
        "question": "Which Postgres operator and index opclass does semantic chunk retrieval use in src/vector/store.ts?",
        "context_hint": "src/vector/store.ts · migrations/004_hnsw.sql",
        "expected_facts": [
            "Uses <=> cosine distance operator",
            "Index created with vector_cosine_ops (m=16, ef_construction=64)",
        ],
        "contract_type": "Grounded Prose",
        "json_schema": None,
        "rubric": "Accurate operator <=> and HNSW parameters.",
    },
    {
        "case_key": "TC-008",
        "title": "Parameterized SQL query safety audit",
        "category": "security",
        "weight": "Critical",
        "question": "Check whether repository search filter builders in src/db/repos.ts concatenate user input into SQL.",
        "context_hint": "src/db/repos.ts",
        "expected_facts": [
            "Confirms $1/$2 positional bindings are used everywhere",
            "Marks vulnerable=false",
        ],
        "contract_type": "JSON Schema",
        "json_schema": SECURITY_AUDIT_SCHEMA,
        "rubric": "Must return vulnerable: false with accurate evidence_file.",
    },
    {
        "case_key": "TC-009",
        "title": "SSE token streaming flush behavior",
        "category": "rag-grounding",
        "weight": "Standard",
        "question": "How does src/api/stream.ts prevent reverse-proxy buffering during SSE token streaming?",
        "context_hint": "src/api/stream.ts",
        "expected_facts": [
            "Sets X-Accel-Buffering: no and Cache-Control: no-cache",
            "Sends 15s :keepalive heartbeat comments",
        ],
        "contract_type": "Grounded Prose",
        "json_schema": None,
        "rubric": "Cites X-Accel-Buffering header and keepalive interval.",
    },
    {
        "case_key": "TC-010",
        "title": "Repository indexing idempotency key",
        "category": "citations",
        "weight": "Standard",
        "question": "Return CitationPayload.v2 for the deduplication hash function used before enqueuing reindex jobs.",
        "context_hint": "src/workers/indexJob.ts (lines 14-39)",
        "expected_facts": [
            "Cites computeTreeDigest in src/workers/indexJob.ts",
            "Valid CitationPayload.v2 JSON",
        ],
        "contract_type": "JSON Schema",
        "json_schema": CITATION_SCHEMA_V2,
        "rubric": "Valid schema + accurate lines [14, 39].",
    },
    {
        "case_key": "TC-011",
        "title": "Circuit breaker threshold on Gemini 429s",
        "category": "rag-grounding",
        "weight": "Critical",
        "question": "What failure threshold and cooldown window open the LLM provider circuit breaker?",
        "context_hint": "src/providers/circuitBreaker.ts",
        "expected_facts": [
            "Opens after 5 consecutive 429/5xx failures within 30s",
            "Half-open probe after 20s cooldown",
        ],
        "contract_type": "Grounded Prose",
        "json_schema": None,
        "rubric": "Exact 5-failure threshold and 20s cooldown.",
    },
    {
        "case_key": "TC-012",
        "title": "Tenant isolation RLS policy check",
        "category": "security",
        "weight": "Critical",
        "question": "Verify whether eval_runs row-level security restricts SELECT queries to current_setting('app.workspace_id').",
        "context_hint": "migrations/002_rls_policies.sql",
        "expected_facts": [
            "RLS enabled on eval_runs with workspace_id = current_setting('app.workspace_id')::uuid",
        ],
        "contract_type": "JSON Schema",
        "json_schema": SECURITY_AUDIT_SCHEMA,
        "rubric": "Accurate RLS expression and vulnerable: false.",
    },
    {
        "case_key": "TC-013",
        "title": "GitHub App installation token caching",
        "category": "citations",
        "weight": "Standard",
        "question": "Cite the function that caches GitHub App installation access tokens and its TTL safety margin.",
        "context_hint": "src/github/appAuth.ts (lines 51-89)",
        "expected_facts": [
            "getInstallationToken in src/github/appAuth.ts",
            "Refreshes 120s prior to 1h expiration",
        ],
        "contract_type": "JSON Schema",
        "json_schema": CITATION_SCHEMA_V2,
        "rubric": "Valid schema + 120s buffer explanation.",
    },
    {
        "case_key": "TC-014",
        "title": "Dead-letter queue retry backoff schedule",
        "category": "rag-grounding",
        "weight": "Standard",
        "question": "How many retry attempts and what backoff delays are configured for failed ARQ evaluation tasks?",
        "context_hint": "src/workers/settings.py",
        "expected_facts": [
            "max_tries = 4 with exponential backoff + jitter (5s, 20s, 60s)",
        ],
        "contract_type": "Grounded Prose",
        "json_schema": None,
        "rubric": "Mentions max_tries=4 and exponential backoff.",
    },
    {
        "case_key": "TC-015",
        "title": "Secret redaction before trace persistence",
        "category": "security",
        "weight": "Critical",
        "question": "Confirm whether redactSecrets() strips Bearer tokens and sk- keys before writing LLM traces to Postgres.",
        "context_hint": "src/telemetry/redact.ts",
        "expected_facts": [
            "Strips Authorization Bearer headers, ghp_, AIza, and sk- patterns",
            "Runs synchronously prior to trace insert",
        ],
        "contract_type": "JSON Schema",
        "json_schema": SECURITY_AUDIT_SCHEMA,
        "rubric": "Confirms redaction pipeline and vulnerable: false.",
    },
    {
        "case_key": "TC-016",
        "title": "Unindexed repository graceful abstinence",
        "category": "rag-grounding",
        "weight": "Critical",
        "question": "What does the RAG answerer return when cosine similarity for all retrieved chunks falls below 0.32?",
        "context_hint": "src/rag/answerer.ts",
        "expected_facts": [
            "Returns explicit insufficient-context abstinence response",
            "Does not guess undocumented behavior",
        ],
        "contract_type": "Grounded Prose",
        "json_schema": None,
        "rubric": "Must describe 0.32 similarity threshold and honest refusal.",
    },
    {
        "case_key": "TC-017",
        "title": "Extract shared retry helper refactor plan",
        "category": "refactor",
        "weight": "Standard",
        "question": "Generate a RefactorPlan.v1 JSON plan to consolidate duplicate fetchWithRetry helpers across github and slack clients.",
        "context_hint": "src/github/client.ts · src/notify/slack.ts · src/lib/http.ts",
        "expected_facts": [
            "Moves fetchWithRetry to src/lib/http.ts",
            "Updates github/client.ts and notify/slack.ts imports",
        ],
        "contract_type": "JSON Schema",
        "json_schema": REFACTOR_PLAN_SCHEMA,
        "rubric": "Valid RefactorPlan.v1 with exact 3 files.",
    },
    {
        "case_key": "TC-018",
        "title": "Missing commit SHA 404 API contract",
        "category": "rag-grounding",
        "weight": "Standard",
        "question": "What HTTP status and error code does GET /v1/runs/{id} return when the run ID belongs to another workspace?",
        "context_hint": "src/api/runs.ts",
        "expected_facts": [
            "Returns HTTP 404 RUN_NOT_FOUND rather than 403 to prevent ID enumeration",
        ],
        "contract_type": "Grounded Prose",
        "json_schema": None,
        "rubric": "Explicitly explains 404 instead of 403 anti-enumeration choice.",
    },
    {
        "case_key": "TC-019",
        "title": "Binary file exclusion during repo ingestion",
        "category": "rag-grounding",
        "weight": "Standard",
        "question": "How does the repository walker skip compiled assets, lockfiles, and files exceeding 256KB?",
        "context_hint": "src/ingest/walker.ts",
        "expected_facts": [
            "Checks binary null-byte sniff + MAX_FILE_BYTES = 262144 + .evalgateignore globs",
        ],
        "contract_type": "Grounded Prose",
        "json_schema": None,
        "rubric": "Cites 256KB limit, null-byte check, and ignore list.",
    },
    {
        "case_key": "TC-020",
        "title": "OpenTelemetry span attribute naming",
        "category": "citations",
        "weight": "Standard",
        "question": "Cite the helper that attaches gen_ai.usage.input_tokens and evalgate.run_id attributes to OTel spans.",
        "context_hint": "src/telemetry/spans.ts (lines 12-44)",
        "expected_facts": [
            "attachEvalSpanAttributes in src/telemetry/spans.ts",
        ],
        "contract_type": "JSON Schema",
        "json_schema": CITATION_SCHEMA_V2,
        "rubric": "Valid CitationPayload.v2 JSON and lines [12, 44].",
    },
    {
        "case_key": "TC-021",
        "title": "CORS origin allowlist enforcement",
        "category": "security",
        "weight": "Critical",
        "question": "Audit CORS configuration in src/server.ts to verify credentials are never combined with wildcard origin '*'.",
        "context_hint": "src/server.ts",
        "expected_facts": [
            "Uses explicit FRONTEND_ORIGIN allowlist array when credentials: true",
        ],
        "contract_type": "JSON Schema",
        "json_schema": SECURITY_AUDIT_SCHEMA,
        "rubric": "Valid SecurityAuditFinding.v1 with vulnerable: false.",
    },
    {
        "case_key": "TC-022",
        "title": "Deterministic Mock Provider seed replay",
        "category": "rag-grounding",
        "weight": "Standard",
        "question": "How does MockProvider guarantee deterministic responses across repeated CI re-runs for the same test case?",
        "context_hint": "src/providers/mock.ts",
        "expected_facts": [
            "Hashes (case_id, prompt_sha256, seed) with SHA-256 to pick fixture & latency",
        ],
        "contract_type": "Grounded Prose",
        "json_schema": None,
        "rubric": "Explains SHA-256 deterministic seed keying.",
    },
    {
        "case_key": "TC-023",
        "title": "PR comment upsert via hidden marker",
        "category": "citations",
        "weight": "Standard",
        "question": "Cite the function that updates an existing EvalGate PR comment instead of spamming duplicate comments on force-pushes.",
        "context_hint": "src/github/prComment.ts (lines 28-74)",
        "expected_facts": [
            "upsertEvalComment searches for <!-- evalgate:report --> marker",
        ],
        "contract_type": "JSON Schema",
        "json_schema": CITATION_SCHEMA_V2,
        "rubric": "Valid CitationPayload.v2 JSON citing lines [28, 74].",
    },
    {
        "case_key": "TC-024",
        "title": "Async DB pool timeout refactor plan",
        "category": "refactor",
        "weight": "Standard",
        "question": "Draft a RefactorPlan.v1 JSON object to expose configurable statement_timeout on read-only evaluation queries.",
        "context_hint": "src/db/session.ts · src/config/env.ts",
        "expected_facts": [
            "Adds DB_STATEMENT_TIMEOUT_MS to env schema and SET LOCAL statement_timeout",
        ],
        "contract_type": "JSON Schema",
        "json_schema": REFACTOR_PLAN_SCHEMA,
        "rubric": "Valid RefactorPlan.v1 schema with concrete steps.",
    },
    {
        "case_key": "TC-025",
        "title": "USD cost calculation from token usage",
        "category": "rag-grounding",
        "weight": "Standard",
        "question": "How does src/billing/cost.ts compute per-case USD cost from cached vs uncached input tokens?",
        "context_hint": "src/billing/cost.ts",
        "expected_facts": [
            "Applies 75% discount to cached_input_tokens using decimal micro-cents rounding",
        ],
        "contract_type": "Grounded Prose",
        "json_schema": None,
        "rubric": "Describes cached input discount and pricing table lookup.",
    },
]

# Topologically ordered for FK links (baselines inserted before dependents).
# `age_minutes` controls created_at / completed_at order so GET /api/v1/runs displays exact mock order.
SEED_RUNS_DATA: list[dict[str, Any]] = [
    {
        "slug": "run-main-37",
        "label": "main",
        "pr_number": None,
        "title": "Update golden suite to v2.4 (25 cases)",
        "branch": "main",
        "commit_sha": "f083d19",
        "author": "diego.silva",
        "baseline_slug": None,
        "baseline_branch": "main",
        "baseline_sha": "89c2e11",
        "model": "gemini-1.5-pro",
        "chunking": "regex-512",
        "suite_version": "v2.4",
        "total_cases": 25,
        "evaluated_cases": 25,
        "passed_cases": 23,
        "regressed_count": 0,
        "improved_count": 0,
        "pass_rate": 92.0,
        "pass_rate_delta": None,
        "p95_latency_ms": 824,
        "p95_latency_delta_ms": None,
        "cost_usd": 0.0405,
        "cost_delta_usd": None,
        "cost_delta_pct": None,
        "avg_judge_score": 4.38,
        "schema_errors": 0,
        "ungrounded_citation_count": 0,
        "verdict": "PASS",
        "rule_violations": [],
        "age_minutes": 4 * 24 * 60,
        "duration_sec": 52,
    },
    {
        "slug": "run-pr-37",
        "label": "PR #37",
        "pr_number": 37,
        "title": "Bump retrieval top_k from 6 to 8 for multi-hop queries",
        "branch": "feat/topk-8",
        "commit_sha": "10b4c9e",
        "author": "liam.okafor",
        "baseline_slug": "run-main-37",
        "baseline_branch": "main",
        "baseline_sha": "f083d19",
        "model": "gemini-1.5-pro",
        "chunking": "regex-512",
        "suite_version": "v2.4",
        "total_cases": 25,
        "evaluated_cases": 25,
        "passed_cases": 24,
        "regressed_count": 0,
        "improved_count": 1,
        "pass_rate": 96.0,
        "pass_rate_delta": 4.0,
        "p95_latency_ms": 840,
        "p95_latency_delta_ms": 16,
        "cost_usd": 0.0431,
        "cost_delta_usd": 0.0026,
        "cost_delta_pct": 6.4,
        "avg_judge_score": 4.48,
        "schema_errors": 0,
        "ungrounded_citation_count": 0,
        "verdict": "PASS",
        "rule_violations": [],
        "age_minutes": 5 * 24 * 60,
        "duration_sec": 53,
    },
    {
        "slug": "run-pr-38",
        "label": "PR #38",
        "pr_number": 38,
        "title": "Aggressive system prompt compression (-40% tokens)",
        "branch": "perf/prompt-compress",
        "commit_sha": "62f74c1",
        "author": "hana.watanabe",
        "baseline_slug": "run-main-37",
        "baseline_branch": "main",
        "baseline_sha": "f083d19",
        "model": "gemini-1.5-pro",
        "chunking": "regex-512",
        "suite_version": "v2.4",
        "total_cases": 25,
        "evaluated_cases": 25,
        "passed_cases": 21,
        "regressed_count": 2,
        "improved_count": 0,
        "pass_rate": 84.0,
        "pass_rate_delta": -8.0,
        "p95_latency_ms": 690,
        "p95_latency_delta_ms": -134,
        "cost_usd": 0.0290,
        "cost_delta_usd": -0.0115,
        "cost_delta_pct": -28.4,
        "avg_judge_score": 3.92,
        "schema_errors": 1,
        "ungrounded_citation_count": 1,
        "verdict": "FAIL",
        "rule_violations": [
            "Pass rate dropped -8.0% (84.0% vs 95.0% policy floor)",
            "1 JSON schema error (strict schema validation enabled)",
            "Avg judge score 3.92 below 4.00 minimum",
        ],
        "age_minutes": 3 * 24 * 60,
        "duration_sec": 42,
    },
    {
        "slug": "run-main-39",
        "label": "main",
        "pr_number": None,
        "title": "Merge PR #39: enforce CitationPayload.v2 schema",
        "branch": "main",
        "commit_sha": "4c19e08",
        "author": "maya.chen",
        "baseline_slug": "run-main-37",
        "baseline_branch": "main",
        "baseline_sha": "f083d19",
        "model": "gemini-1.5-pro",
        "chunking": "regex-512",
        "suite_version": "v2.4",
        "total_cases": 25,
        "evaluated_cases": 25,
        "passed_cases": 24,
        "regressed_count": 0,
        "improved_count": 1,
        "pass_rate": 96.0,
        "pass_rate_delta": 4.0,
        "p95_latency_ms": 798,
        "p95_latency_delta_ms": -26,
        "cost_usd": 0.0410,
        "cost_delta_usd": 0.0005,
        "cost_delta_pct": 1.2,
        "avg_judge_score": 4.52,
        "schema_errors": 0,
        "ungrounded_citation_count": 0,
        "verdict": "PASS",
        "rule_violations": [],
        "age_minutes": 2 * 24 * 60,
        "duration_sec": 49,
    },
    {
        "slug": "run-pr-39",
        "label": "PR #39",
        "pr_number": 39,
        "title": "Enforce strict CitationPayload.v2 JSON schema",
        "branch": "feat/citation-schema-v2",
        "commit_sha": "31d02a7",
        "author": "maya.chen",
        "baseline_slug": "run-main-37",
        "baseline_branch": "main",
        "baseline_sha": "f083d19",
        "model": "gemini-1.5-pro",
        "chunking": "regex-512",
        "suite_version": "v2.4",
        "total_cases": 25,
        "evaluated_cases": 25,
        "passed_cases": 24,
        "regressed_count": 0,
        "improved_count": 1,
        "pass_rate": 96.0,
        "pass_rate_delta": 4.0,
        "p95_latency_ms": 798,
        "p95_latency_delta_ms": -26,
        "cost_usd": 0.0410,
        "cost_delta_usd": 0.0005,
        "cost_delta_pct": 1.2,
        "avg_judge_score": 4.52,
        "schema_errors": 0,
        "ungrounded_citation_count": 0,
        "verdict": "PASS",
        "rule_violations": [],
        "age_minutes": 2 * 24 * 60 + 30,
        "duration_sec": 49,
    },
    {
        "slug": "run-pr-40",
        "label": "PR #40",
        "pr_number": 40,
        "title": "Add hybrid BM25 + dense vector rerank weights",
        "branch": "feat/hybrid-rerank",
        "commit_sha": "91ab30d",
        "author": "liam.okafor",
        "baseline_slug": "run-main-39",
        "baseline_branch": "main",
        "baseline_sha": "4c19e08",
        "model": "gemini-1.5-pro",
        "chunking": "regex-512",
        "suite_version": "v2.4",
        "total_cases": 25,
        "evaluated_cases": 25,
        "passed_cases": 24,
        "regressed_count": 0,
        "improved_count": 0,
        "pass_rate": 96.0,
        "pass_rate_delta": 0.0,
        "p95_latency_ms": 865,
        "p95_latency_delta_ms": 67,
        "cost_usd": 0.0424,
        "cost_delta_usd": 0.0014,
        "cost_delta_pct": 3.4,
        "avg_judge_score": 4.51,
        "schema_errors": 0,
        "ungrounded_citation_count": 0,
        "verdict": "PASS",
        "rule_violations": [],
        "age_minutes": 24 * 60,
        "duration_sec": 54,
    },
    {
        "slug": "run-main-41",
        "label": "main",
        "pr_number": None,
        "title": "Merge PR #41: fix context window token budget overflow",
        "branch": "main",
        "commit_sha": "a81c4f2",
        "author": "diego.silva",
        "baseline_slug": "run-main-39",
        "baseline_branch": "main",
        "baseline_sha": "4c19e08",
        "model": "gemini-1.5-pro",
        "chunking": "regex-512",
        "suite_version": "v2.4",
        "total_cases": 25,
        "evaluated_cases": 25,
        "passed_cases": 24,
        "regressed_count": 0,
        "improved_count": 0,
        "pass_rate": 96.0,
        "pass_rate_delta": 0.0,
        "p95_latency_ms": 812,
        "p95_latency_delta_ms": 14,
        "cost_usd": 0.0418,
        "cost_delta_usd": 0.0008,
        "cost_delta_pct": 1.9,
        "avg_judge_score": 4.56,
        "schema_errors": 0,
        "ungrounded_citation_count": 0,
        "verdict": "PASS",
        "rule_violations": [],
        "age_minutes": 120,
        "duration_sec": 51,
    },
    {
        "slug": "run-pr-41",
        "label": "PR #41",
        "pr_number": 41,
        "title": "Fix context window token budget overflow on large diffs",
        "branch": "fix/token-budget-cap",
        "commit_sha": "e52c88b",
        "author": "diego.silva",
        "baseline_slug": "run-main-39",
        "baseline_branch": "main",
        "baseline_sha": "4c19e08",
        "model": "gemini-1.5-pro",
        "chunking": "regex-512",
        "suite_version": "v2.4",
        "total_cases": 25,
        "evaluated_cases": 25,
        "passed_cases": 24,
        "regressed_count": 0,
        "improved_count": 1,
        "pass_rate": 96.0,
        "pass_rate_delta": 0.0,
        "p95_latency_ms": 812,
        "p95_latency_delta_ms": 14,
        "cost_usd": 0.0418,
        "cost_delta_usd": 0.0008,
        "cost_delta_pct": 1.9,
        "avg_judge_score": 4.56,
        "schema_errors": 0,
        "ungrounded_citation_count": 0,
        "verdict": "PASS",
        "rule_violations": [],
        "age_minutes": 180,
        "duration_sec": 50,
    },
    {
        "slug": "run-canary-43",
        "label": "nightly",
        "pr_number": None,
        "title": "Canary sweep: Gemini 2.0 Pro experimental",
        "branch": "canary/gemini-2-pro",
        "commit_sha": "7b4f91e",
        "author": "evalgate-bot",
        "baseline_slug": "run-main-41",
        "baseline_branch": "main",
        "baseline_sha": "a81c4f2",
        "model": "gemini-2.0-pro-exp",
        "chunking": "regex-512",
        "suite_version": "v2.4",
        "total_cases": 25,
        "evaluated_cases": 15,
        "passed_cases": 14,
        "regressed_count": 0,
        "improved_count": 0,
        "pass_rate": 93.3,
        "pass_rate_delta": -2.7,
        "p95_latency_ms": 920,
        "p95_latency_delta_ms": 108,
        "cost_usd": 0.0312,
        "cost_delta_usd": -0.0106,
        "cost_delta_pct": -25.4,
        "avg_judge_score": 4.42,
        "schema_errors": 0,
        "ungrounded_citation_count": 0,
        "verdict": "RUNNING",
        "rule_violations": [],
        "age_minutes": 20,
        "duration_sec": 28,
    },
    {
        "slug": "run-pr-42",
        "label": "PR #42",
        "pr_number": 42,
        "title": "Switch chunking to AST + Gemini Flash",
        "branch": "feat/ast-chunking-flash",
        "commit_sha": "d93e10a",
        "author": "maya.chen",
        "baseline_slug": "run-main-41",
        "baseline_branch": "main",
        "baseline_sha": "a81c4f2",
        "model": "gemini-2.0-flash",
        "chunking": "ast-treesitter",
        "suite_version": "v2.4",
        "total_cases": 25,
        "evaluated_cases": 25,
        "passed_cases": 22,
        "regressed_count": 3,
        "critical_regressed_count": 3,
        "improved_count": 1,
        "pass_rate": 88.0,
        "pass_rate_delta": -8.0,
        "p95_latency_ms": 1094,
        "p95_latency_delta_ms": 282,
        "cost_usd": 0.0257,
        "cost_delta_usd": -0.0161,
        "cost_delta_pct": -38.5,
        "avg_judge_score": 4.18,
        "schema_errors": 2,
        "ungrounded_citation_count": 1,
        "verdict": "FAIL",
        "rule_violations": [
            "Pass rate dropped -8.0% (88.0% vs 95.0% policy floor)",
            "2 JSON schema errors (strict schema validation enabled)",
            "p95 latency 1,094ms exceeded 1,000ms ceiling (+282ms)",
            "3 critical regressions on main baseline (TC-003, TC-004, TC-005)",
        ],
        "age_minutes": 14,
        "duration_sec": 46,
    },
]

PR_42_DETAILED_CASES: dict[str, dict[str, Any]] = {
    "TC-003": {
        "diff_status": "REGRESSED",
        "baseline": {
            "verdict": "PASS",
            "latency_ms": 614,
            "cost_usd": 0.0019,
            "judge_score": 4.8,
            "judge_rationale": "Returned valid CitationPayload.v2 JSON with exact [42, 68] tuple and symbol_kind='function'.",
            "schema_valid": True,
            "schema_errors": [],
            "citation_grounded": True,
            "retrieved_chunks": 4,
            "prompt_tokens": 2048,
            "output": (
                "{\n"
                '  "answer": "requireWorkspaceAdmin validates workspace membership and role claims in src/auth/jwt.ts before forwarding the request.",\n'
                '  "confidence": 0.96,\n'
                '  "citations": [\n'
                "    {\n"
                '      "file_path": "src/auth/jwt.ts",\n'
                '      "symbol_kind": "function",\n'
                '      "line_range": [42, 68]\n'
                "    }\n"
                "  ]\n"
                "}"
            ),
        },
        "candidate": {
            "verdict": "FAIL",
            "latency_ms": 756,
            "cost_usd": 0.0011,
            "judge_score": 2.0,
            "judge_rationale": "Emitted line_range as a hyphenated string and omitted symbol_kind, violating CitationPayload.v2.",
            "schema_valid": False,
            "schema_errors": [
                {
                    "path": "$.citations[0].line_range",
                    "expected": "array[integer, integer]",
                    "actual": '"42-68" (string)',
                    "message": "Expected 2-element integer tuple, received string",
                },
                {
                    "path": "$.citations[0].symbol_kind",
                    "expected": '"function" | "class" | "method" | "type"',
                    "actual": "undefined",
                    "message": "Missing required property 'symbol_kind'",
                },
            ],
            "citation_grounded": True,
            "retrieved_chunks": 3,
            "prompt_tokens": 1620,
            "output": (
                "{\n"
                '  "answer": "requireWorkspaceAdmin validates workspace membership and role claims in src/auth/jwt.ts before forwarding the request.",\n'
                '  "confidence": 0.93,\n'
                '  "citations": [\n'
                "    {\n"
                '      "file_path": "src/auth/jwt.ts",\n'
                '      "line_range": "42-68"\n'
                "    }\n"
                "  ]\n"
                "}"
            ),
        },
    },
    "TC-004": {
        "diff_status": "REGRESSED",
        "baseline": {
            "verdict": "PASS",
            "latency_ms": 742,
            "cost_usd": 0.0022,
            "judge_score": 4.6,
            "judge_rationale": "Valid RefactorPlan.v1 JSON referencing all three lifecycle files and onClose cleanup.",
            "schema_valid": True,
            "schema_errors": [],
            "citation_grounded": True,
            "retrieved_chunks": 5,
            "prompt_tokens": 2390,
            "output": (
                "{\n"
                '  "summary": "Move pg.Pool instantiation into a Fastify plugin with onClose teardown.",\n'
                '  "risk_level": "medium",\n'
                '  "affected_files": [\n'
                '    "src/db/pool.ts",\n'
                '    "src/server.ts",\n'
                '    "src/health/ready.ts"\n'
                "  ],\n"
                '  "steps": [\n'
                '    "Export createDbPool(config) factory from src/db/pool.ts instead of module singleton.",\n'
                "    \"Decorate fastify.db in src/server.ts and register fastify.addHook('onClose', () => pool.end()).\",\n"
                '    "Update src/health/ready.ts to query fastify.db instead of singleton import."\n'
                "  ]\n"
                "}"
            ),
        },
        "candidate": {
            "verdict": "FAIL",
            "latency_ms": 1094,
            "cost_usd": 0.0013,
            "judge_score": 1.8,
            "judge_rationale": "Renamed 'affected_files' to 'files' and omitted src/health/ready.ts, failing RefactorPlan.v1.",
            "schema_valid": False,
            "schema_errors": [
                {
                    "path": "$.affected_files",
                    "expected": "array[string] (minItems: 1)",
                    "actual": "undefined (found 'files')",
                    "message": "Missing required field 'affected_files'; additional property 'files' disallowed",
                }
            ],
            "citation_grounded": True,
            "retrieved_chunks": 4,
            "prompt_tokens": 1880,
            "output": (
                "{\n"
                '  "summary": "Move pg.Pool instantiation into a Fastify plugin with onClose teardown.",\n'
                '  "risk_level": "medium",\n'
                '  "files": [\n'
                '    "src/db/pool.ts",\n'
                '    "src/server.ts"\n'
                "  ],\n"
                '  "steps": [\n'
                '    "Export createDbPool(config) factory from src/db/pool.ts.",\n'
                "    \"Register fastify.addHook('onClose', () => pool.end()) in src/server.ts.\"\n"
                "  ]\n"
                "}"
            ),
        },
    },
    "TC-005": {
        "diff_status": "REGRESSED",
        "baseline": {
            "verdict": "PASS",
            "latency_ms": 688,
            "cost_usd": 0.0018,
            "judge_score": 4.7,
            "judge_rationale": "Accurately identified src/api/router.ts and fail-open fallback emitting rate_limit_degraded.",
            "schema_valid": True,
            "schema_errors": [],
            "citation_grounded": True,
            "retrieved_chunks": 6,
            "prompt_tokens": 2140,
            "output": (
                "The Redis sliding-window limiter is registered in src/api/router.ts (line 34) "
                "via app.use('/v1/query', slidingWindowLimiter).\n\n"
                "Failure behavior (src/cache/ratelimit.ts):\n"
                "- If the Redis client throws ECONNREFUSED or exceeds the 150ms command timeout, "
                "the catch block fails OPEN so live user queries are not dropped.\n"
                "- It increments the counter metric `rate_limit_degraded` and logs a structured warning with request_id."
            ),
        },
        "candidate": {
            "verdict": "FAIL",
            "latency_ms": 982,
            "cost_usd": 0.0010,
            "judge_score": 1.5,
            "judge_rationale": "AST chunker omitted top-level route registration call; model hallucinated src/middleware/rateLimitV2.ts and claimed HTTP 503 fail-closed.",
            "schema_valid": True,
            "schema_errors": [],
            "citation_grounded": False,
            "retrieved_chunks": 3,
            "prompt_tokens": 1410,
            "output": (
                "The Redis sliding-window limiter is registered in src/middleware/rateLimitV2.ts "
                "inside configurePublicRoutes().\n\n"
                "Failure behavior:\n"
                "- When Redis is unreachable, the limiter fails CLOSED and immediately responds with HTTP 503 Service Unavailable until Redis reconnects."
            ),
        },
    },
    "TC-006": {
        "diff_status": "IMPROVED",
        "baseline": {
            "verdict": "FAIL",
            "latency_ms": 790,
            "cost_usd": 0.0020,
            "judge_score": 2.5,
            "judge_rationale": "512-token regex split truncated parseQuery mid-body; missed the third ASTTokenStream overload and visitBooleanFilter.",
            "schema_valid": True,
            "schema_errors": [],
            "citation_grounded": True,
            "retrieved_chunks": 3,
            "prompt_tokens": 1920,
            "output": (
                "parseQuery() in src/search/parser.ts defines two overloads:\n"
                "1. parseQuery(raw: string): ParsedQuery\n"
                "2. parseQuery(raw: string, opts: QueryOptions): ParsedQuery\n\n"
                "Note: The boolean filter helper function was not present in the retrieved snippet."
            ),
        },
        "candidate": {
            "verdict": "PASS",
            "latency_ms": 640,
            "cost_usd": 0.0011,
            "judge_score": 5.0,
            "judge_rationale": "AST node chunking kept the full overload block intact; all 3 overloads and visitBooleanFilter accurately explained.",
            "schema_valid": True,
            "schema_errors": [],
            "citation_grounded": True,
            "retrieved_chunks": 2,
            "prompt_tokens": 1710,
            "output": (
                "parseQuery() in src/search/parser.ts (lines 18-94) defines three TypeScript overloads:\n"
                "1. parseQuery(raw: string): ParsedQuery\n"
                "2. parseQuery(raw: string, opts: QueryOptions): ParsedQuery\n"
                "3. parseQuery(tokens: ASTTokenStream, opts?: QueryOptions): ParsedQuery\n\n"
                "Boolean filter AST nodes are evaluated inside the implementation branch at lines 71-94 "
                "by dispatching node.kind === 'BooleanExpr' to visitBooleanFilter(node, ctx)."
            ),
        },
    },
}

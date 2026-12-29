export type RunVerdict = "PASS" | "FAIL" | "RUNNING" | "CANCELLED";

export type CaseDiffStatus = "REGRESSED" | "IMPROVED" | "PASS" | "FAIL";

export type CaseOutcomeStatus = CaseDiffStatus | "PENDING";

export type TestCaseCategory =
  | "citations"
  | "json-schema"
  | "security"
  | "rag-grounding"
  | "refactor";

export type ContractType = "JSON Schema" | "Grounded Prose" | "Code Patch";

export interface SchemaValidationError {
  path: string;
  expected: string;
  actual: string;
  message: string;
}

export interface SideResult {
  verdict: "PASS" | "FAIL";
  model: string;
  chunking: string;
  latencyMs: number;
  costUsd: number;
  judgeScore: number;
  judgeSource?: "llm" | "heuristic";
  judgeRationale: string;
  schemaValid: boolean;
  schemaErrors: SchemaValidationError[];
  providerError?: string | null;
  output: string;
  retrievedChunks: number;
  promptTokens: number;
}

export interface CaseComparison {
  caseId: string;
  title: string;
  category: TestCaseCategory;
  weight: "Critical" | "Standard";
  diffStatus: CaseDiffStatus;
  prompt: string;
  expectedSummary: string;
  baseline: SideResult | null;
  candidate: SideResult;
}

export interface CaseOutcomeTick {
  caseId: string;
  title: string;
  status: CaseOutcomeStatus;
  latencyMs?: number | null;
  judgeScore?: number | null;
}

export interface TopRegressionItem {
  caseId: string;
  reason: string;
  latencyDeltaMs: number | null;
  diffStatus: CaseDiffStatus;
}

export interface EvalRun {
  id: string;
  label: string;
  prNumber: number | null;
  title: string;
  branch: string;
  commitSha: string;
  author: string;
  baselineRunId: string | null;
  baselineBranch: string;
  baselineSha: string;
  provider?: ProviderId | string;
  model: string;
  chunking: string;
  suiteVersion: string;
  totalCases: number;
  passedCases: number;
  regressedCount: number;
  criticalRegressedCount?: number;
  improvedCount: number;
  passRate: number;
  passRateDelta: number | null;
  p95LatencyMs: number;
  p95LatencyDeltaMs: number | null;
  costUsd: number;
  costDeltaUsd: number | null;
  costDeltaPct: number | null;
  avgJudgeScore: number;
  schemaErrors: number;
  providerErrorCount?: number;
  ungroundedCitationCount?: number;
  verdict: RunVerdict;
  supersededByRunId?: string | null;
  githubSyncStatus?: string;
  ruleViolations: string[];
  completedAt: string;
  completedAtIso?: string | null;
  durationSec: number;
  outcomeTrack?: CaseOutcomeTick[];
  topRegressions?: TopRegressionItem[];
}

export interface RunFilterCounts {
  all: number;
  pr: number;
  main: number;
  failed: number;
}

export interface RunListResponse {
  items: EvalRun[];
  counts: RunFilterCounts;
  nextCursor: string | null;
  total: number;
}

export interface RunDetailResponse {
  run: EvalRun;
  baselineRun: EvalRun | null;
  ungroundedCitationCount: number;
  outcomeTrack: CaseOutcomeTick[];
  comparisons: CaseComparison[];
}

export interface GoldenTestCase {
  id: string;
  title: string;
  category: TestCaseCategory;
  weight: "Critical" | "Standard";
  version: string;
  question: string;
  contextHint: string;
  expectedFacts: string[];
  contractType: ContractType;
  jsonSchema: string | null;
  rubric: string;
  lastPrStatus: CaseDiffStatus;
}

export interface SuiteInfo {
  slug: string;
  name: string;
  activeVersion: string;
}

export interface DatasetVersionInfo {
  version: string;
  caseCount: number;
  isActive: boolean;
  createdAt: string;
}

export interface SuiteVersionsResponse {
  suite: SuiteInfo;
  versions: DatasetVersionInfo[];
}

export interface TestCaseListResponse {
  version: string;
  items: GoldenTestCase[];
  total: number;
}

export interface GatePolicy {
  minPassRatePct: number;
  maxPassDropPct: number;
  minAvgJudgeScore: number;
  blockOnCriticalRegression: boolean;
  p95LatencyCeilingMs: number;
  maxCostIncreasePct: number;
  strictJsonSchema: boolean;
  requireGroundedCitations: boolean;
  protectedBranch: string;
  statusCheckContext: string;
  triggerEvents: string;
}

export interface ProjectMeta {
  org: string;
  name: string;
  fullName: string;
  suiteName: string;
  suiteVersion: string;
  defaultBranch: string;
  baselineSha: string | null;
}

export interface ProjectSummary {
  slug: string;
  org: string;
  name: string;
  defaultBranch: string;
  defaultSuiteSlug: string;
  suiteVersion: string;
  baselineSha: string | null;
  runCount: number;
}

export interface ProjectListResponse {
  items: ProjectSummary[];
  total: number;
  isOperator: boolean;
}

export interface CreateProjectPayload {
  slug: string;
  name: string;
  defaultBranch: string;
  defaultSuiteSlug?: string | null;
}

export interface CreateProjectResponse {
  project: ProjectSummary;
  apiKey: string;
  apiKeyPrefix: string;
}

export type ProviderId =
  | "http-endpoint"
  | "openai-compatible"
  | "gemini"
  | "mock-deterministic";

export interface ProviderStatusItem {
  id: ProviderId;
  label: string;
  configured: boolean;
  simulated: boolean;
  allowLocalTargets: boolean;
  missingEnvHint: string | null;
  defaultBaseUrl: string | null;
  defaultModel: string | null;
  supportedModels: string[];
}

export interface ProvidersStatusResponse {
  providers: ProviderStatusItem[];
  allowLocalTargets: boolean;
}

export interface CreateEvalRunPayload {
  branch: string;
  commitSha: string;
  prNumber?: number | null;
  label?: string | null;
  title?: string | null;
  author?: string;
  suiteName?: string | null;
  suiteVersion?: string | null;
  provider?:
    | "gemini"
    | "openai-compatible"
    | "mock-deterministic"
    | "http-endpoint"
    | null;
  model: string;
  chunking: string;
  configVariant?: string | null;
  targetUrl?: string | null;
}

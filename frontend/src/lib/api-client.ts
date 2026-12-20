import { isValidResourceId } from "./path-safety";
import type {
  ContractType,
  CreateEvalRunPayload,
  CreateProjectPayload,
  CreateProjectResponse,
  EvalRun,
  GatePolicy,
  GoldenTestCase,
  ProjectListResponse,
  ProjectMeta,
  ProvidersStatusResponse,
  RunDetailResponse,
  RunListResponse,
  TestCaseCategory,
  TestCaseListResponse,
} from "./types";

export class ApiClientError extends Error {
  status: number;
  code: string;
  details: unknown[];

  constructor(
    status: number,
    code: string,
    message: string,
    details: unknown[] = []
  ) {
    super(message);
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

function assertValidClientResourceId(value: string, label: string): void {
  if (!isValidResourceId(value)) {
    throw new ApiClientError(400, "BAD_REQUEST", `Invalid ${label}.`);
  }
}

async function parseJsonOrThrow<T>(res: Response): Promise<T> {
  const text = await res.text();
  let parsed: unknown = null;
  if (text) {
    try {
      parsed = JSON.parse(text);
    } catch {
      parsed = null;
    }
  }

  if (!res.ok) {
    const errObj =
      parsed &&
      typeof parsed === "object" &&
      "error" in parsed &&
      parsed.error &&
      typeof parsed.error === "object"
        ? (parsed.error as {
            code?: string;
            message?: string;
            details?: unknown[];
          })
        : null;
    throw new ApiClientError(
      res.status,
      errObj?.code ?? "REQUEST_FAILED",
      errObj?.message ?? `Request failed (${res.status})`,
      Array.isArray(errObj?.details) ? errObj.details : []
    );
  }

  return parsed as T;
}

export async function fetchRunsBff(params?: {
  filter?: "all" | "pr" | "main" | "failed";
  q?: string;
  limit?: number;
}): Promise<RunListResponse> {
  const qs = new URLSearchParams();
  if (params?.filter) qs.set("filter", params.filter);
  if (params?.q) qs.set("q", params.q);
  if (params?.limit) qs.set("limit", String(params.limit));
  const query = qs.toString();
  const res = await fetch(query ? `/api/runs?${query}` : "/api/runs", {
    cache: "no-store",
  });
  return parseJsonOrThrow<RunListResponse>(res);
}

export async function createEvalRunBff(
  payload: CreateEvalRunPayload
): Promise<{ run: EvalRun }> {
  const res = await fetch("/api/runs", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return parseJsonOrThrow<{ run: EvalRun }>(res);
}

export async function fetchRunDetailBff(
  id: string
): Promise<RunDetailResponse> {
  assertValidClientResourceId(id, "run ID");
  const res = await fetch(`/api/runs/${encodeURIComponent(id)}`, {
    cache: "no-store",
  });
  return parseJsonOrThrow<RunDetailResponse>(res);
}

export async function fetchSuiteCasesBff(
  suiteSlug: string,
  version?: string
): Promise<TestCaseListResponse> {
  assertValidClientResourceId(suiteSlug, "suite slug");
  const qs = new URLSearchParams();
  if (version) qs.set("version", version);
  const query = qs.toString();
  const res = await fetch(
    query
      ? `/api/suites/${encodeURIComponent(suiteSlug)}/cases?${query}`
      : `/api/suites/${encodeURIComponent(suiteSlug)}/cases`,
    { cache: "no-store" }
  );
  return parseJsonOrThrow<TestCaseListResponse>(res);
}

export async function createSuiteCaseBff(
  suiteSlug: string,
  payload: {
    title: string;
    category: TestCaseCategory;
    weight: "Critical" | "Standard";
    version?: string;
    question: string;
    contextHint: string;
    expectedFacts: string[];
    contractType: ContractType;
    jsonSchema: string | null;
    rubric: string;
  }
): Promise<{ item: GoldenTestCase }> {
  assertValidClientResourceId(suiteSlug, "suite slug");
  const res = await fetch(
    `/api/suites/${encodeURIComponent(suiteSlug)}/cases`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }
  );
  return parseJsonOrThrow<{ item: GoldenTestCase }>(res);
}

export async function importSuiteJsonlBff(
  suiteSlug: string,
  payload: { jsonl: string; version?: string }
): Promise<{ importedCount: number; items: GoldenTestCase[] }> {
  assertValidClientResourceId(suiteSlug, "suite slug");
  const res = await fetch(
    `/api/suites/${encodeURIComponent(suiteSlug)}/import`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }
  );
  return parseJsonOrThrow<{ importedCount: number; items: GoldenTestCase[] }>(
    res
  );
}

export async function saveGatePolicyBff(
  policy: GatePolicy
): Promise<GatePolicy> {
  const res = await fetch("/api/policies", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(policy),
  });
  return parseJsonOrThrow<GatePolicy>(res);
}

export async function fetchProjectsBff(): Promise<ProjectListResponse> {
  const res = await fetch("/api/projects", { cache: "no-store" });
  return parseJsonOrThrow<ProjectListResponse>(res);
}

export async function createProjectBff(
  payload: CreateProjectPayload
): Promise<CreateProjectResponse> {
  const res = await fetch("/api/projects", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return parseJsonOrThrow<CreateProjectResponse>(res);
}

export async function switchActiveProjectBff(
  slug: string
): Promise<{ activeProject: string; project: ProjectMeta }> {
  const res = await fetch("/api/projects/active", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ slug }),
  });
  return parseJsonOrThrow<{ activeProject: string; project: ProjectMeta }>(res);
}

export async function fetchProvidersStatusBff(): Promise<ProvidersStatusResponse> {
  const res = await fetch("/api/providers/status", { cache: "no-store" });
  return parseJsonOrThrow<ProvidersStatusResponse>(res);
}

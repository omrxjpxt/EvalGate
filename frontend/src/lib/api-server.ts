import { getBffConfig } from "@/lib/bff/config";
import type {
  GatePolicy,
  ProjectMeta,
  RunDetailResponse,
  RunListResponse,
  SuiteVersionsResponse,
  TestCaseListResponse,
} from "./types";

export class BackendFetchError extends Error {
  status: number;
  code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

async function serverFetchJson<T>(
  path: string,
  options?: { allow404?: boolean }
): Promise<T | null> {
  const config = getBffConfig();
  if (!config.apiKey) {
    throw new BackendFetchError(
      503,
      "DEPENDENCY_UNAVAILABLE",
      "EVALGATE_API_KEY is not configured in frontend server environment."
    );
  }

  let res: Response;
  try {
    res = await fetch(`${config.apiUrl}${path}`, {
      method: "GET",
      headers: {
        Authorization: `Bearer ${config.apiKey}`,
        "X-EvalGate-Project": config.projectSlug,
      },
      cache: "no-store",
    });
  } catch {
    throw new BackendFetchError(
      503,
      "DEPENDENCY_UNAVAILABLE",
      "Unable to connect to EvalGate backend API."
    );
  }

  if (options?.allow404 && res.status === 404) {
    return null;
  }

  if (!res.ok) {
    let message = `Backend responded with HTTP ${res.status}`;
    let code = "BACKEND_ERROR";
    try {
      const payload = (await res.json()) as {
        error?: { code?: string; message?: string };
      };
      if (payload.error?.message) message = payload.error.message;
      if (payload.error?.code) code = payload.error.code;
    } catch {
      // ignore parse fallback
    }
    throw new BackendFetchError(res.status, code, message);
  }

  return (await res.json()) as T;
}

export async function fetchProjectMeta(): Promise<ProjectMeta> {
  const config = getBffConfig();
  const encoded = encodeURIComponent(config.projectSlug);
  return (await serverFetchJson<ProjectMeta>(
    `/api/v1/projects/${encoded}`
  )) as ProjectMeta;
}

export async function fetchRunsList(params?: {
  filter?: "all" | "pr" | "main" | "failed";
  q?: string;
  limit?: number;
  cursor?: string;
}): Promise<RunListResponse> {
  const qs = new URLSearchParams();
  if (params?.filter) qs.set("filter", params.filter);
  if (params?.q) qs.set("q", params.q);
  if (params?.limit) qs.set("limit", String(params.limit));
  if (params?.cursor) qs.set("cursor", params.cursor);
  const query = qs.toString();
  return (await serverFetchJson<RunListResponse>(
    query ? `/api/v1/runs?${query}` : "/api/v1/runs"
  )) as RunListResponse;
}

export async function fetchRunDetail(
  runId: string,
  params?: { diffStatus?: string; schemaOnly?: boolean }
): Promise<RunDetailResponse | null> {
  const qs = new URLSearchParams();
  if (params?.diffStatus) qs.set("diffStatus", params.diffStatus);
  if (params?.schemaOnly) qs.set("schemaOnly", "true");
  const query = qs.toString();
  const base = `/api/v1/runs/${encodeURIComponent(runId)}`;
  return serverFetchJson<RunDetailResponse>(query ? `${base}?${query}` : base, {
    allow404: true,
  });
}

export async function fetchSuiteVersions(
  suiteSlug?: string
): Promise<SuiteVersionsResponse> {
  const slug = suiteSlug || getBffConfig().suiteSlug;
  return (await serverFetchJson<SuiteVersionsResponse>(
    `/api/v1/suites/${encodeURIComponent(slug)}/versions`
  )) as SuiteVersionsResponse;
}

export async function fetchSuiteCases(
  suiteSlug?: string,
  version?: string
): Promise<TestCaseListResponse> {
  const slug = suiteSlug || getBffConfig().suiteSlug;
  const qs = new URLSearchParams();
  if (version) qs.set("version", version);
  const query = qs.toString();
  return (await serverFetchJson<TestCaseListResponse>(
    query
      ? `/api/v1/suites/${encodeURIComponent(slug)}/cases?${query}`
      : `/api/v1/suites/${encodeURIComponent(slug)}/cases`
  )) as TestCaseListResponse;
}

export async function fetchGatePolicy(): Promise<GatePolicy> {
  return (await serverFetchJson<GatePolicy>("/api/v1/policies")) as GatePolicy;
}

export function getFrontendBaseUrl(): string {
  return getBffConfig().frontendBaseUrl;
}

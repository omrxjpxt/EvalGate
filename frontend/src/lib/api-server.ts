import { cache } from "react";
import { cookies, headers } from "next/headers";
import { redirect } from "next/navigation";
import {
  ACTIVE_PROJECT_COOKIE,
  assertServerOnly,
  getBffConfig,
  redactSecrets,
  resolveActiveProjectSlug,
  resolveSafeUpstreamUrl,
  sanitizeUpstreamContentType,
} from "@/lib/bff/config";
import {
  getOperatorSessionStatus,
  SESSION_COOKIE_NAME,
  type OperatorSessionStatus,
} from "@/lib/bff/guards";
import { isValidResourceId } from "@/lib/path-safety";
import type {
  GatePolicy,
  ProjectListResponse,
  ProjectMeta,
  ProvidersStatusResponse,
  RunDetailResponse,
  RunListResponse,
  SuiteVersionsResponse,
  TestCaseListResponse,
} from "./types";

const SERVER_FETCH_TIMEOUT_MS = 15_000;

export class BackendFetchError extends Error {
  status: number;
  code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

export const getServerSessionStatus = cache(
  async (): Promise<OperatorSessionStatus> => {
    let cookieHeader: string | null = null;
    try {
      const store = await cookies();
      const token = store.get(SESSION_COOKIE_NAME)?.value;
      if (token) {
        cookieHeader = `${SESSION_COOKIE_NAME}=${token}`;
      }
    } catch {
      // Allow build-time rendering outside request context.
    }
    return getOperatorSessionStatus(cookieHeader);
  }
);

export async function requireServerPageAuth(): Promise<OperatorSessionStatus> {
  const session = await getServerSessionStatus();
  if (session.required && !session.authenticated) {
    redirect("/login");
  }
  return session;
}

export const getActiveServerProjectSlug = cache(
  async (queryProject?: string | null): Promise<string> => {
    let cookieVal: string | null = null;
    let urlHeaderVal: string | null = null;
    try {
      const hdrs = await headers();
      urlHeaderVal = hdrs.get("x-evalgate-url-project")?.trim() || null;
    } catch {
      // Allow build-time rendering outside request context.
    }
    try {
      const store = await cookies();
      cookieVal = store.get(ACTIVE_PROJECT_COOKIE)?.value ?? null;
    } catch {
      // Allow build-time rendering outside request context.
    }
    return resolveActiveProjectSlug({
      queryProject: queryProject ?? urlHeaderVal,
      cookieValue: cookieVal,
    });
  }
);

async function serverFetchJson<T>(
  path: string,
  options?: { allow404?: boolean; projectSlug?: string }
): Promise<T | null> {
  assertServerOnly();
  const session = await getServerSessionStatus();
  if (session.required && !session.authenticated) {
    throw new BackendFetchError(
      401,
      "UNAUTHORIZED",
      "Operator sign-in is required to view EvalGate data."
    );
  }
  const config = getBffConfig();
  if (!config.apiKey) {
    throw new BackendFetchError(
      503,
      "DEPENDENCY_UNAVAILABLE",
      "Dashboard backend authentication is not configured on the server."
    );
  }

  const normalizedPath = path.startsWith("/") ? path.slice(1) : path;
  const targetUrl = resolveSafeUpstreamUrl(config.apiUrl, normalizedPath);
  if (!targetUrl) {
    throw new BackendFetchError(
      400,
      "BAD_REQUEST",
      "Invalid backend resource path."
    );
  }

  const activeSlug =
    options?.projectSlug ?? (await getActiveServerProjectSlug());

  let res: Response;
  try {
    res = await fetch(targetUrl.toString(), {
      method: "GET",
      headers: {
        Authorization: `Bearer ${config.apiKey}`,
        "X-EvalGate-Project": activeSlug,
      },
      cache: "no-store",
      redirect: "manual",
      signal: AbortSignal.timeout(SERVER_FETCH_TIMEOUT_MS),
    });
  } catch {
    throw new BackendFetchError(
      503,
      "DEPENDENCY_UNAVAILABLE",
      "Unable to connect to EvalGate backend API."
    );
  }

  if (res.status >= 300 && res.status < 400) {
    await res.body?.cancel().catch(() => {});
    throw new BackendFetchError(
      502,
      "UPSTREAM_ERROR",
      "Backend API attempted an unexpected redirect."
    );
  }

  if (options?.allow404 && res.status === 404) {
    await res.body?.cancel().catch(() => {});
    return null;
  }

  const safeContentType = sanitizeUpstreamContentType(
    res.headers.get("content-type")
  );

  if (!res.ok) {
    let message = `Backend responded with HTTP ${res.status}`;
    let code = "BACKEND_ERROR";
    if (safeContentType) {
      try {
        const payload = (await res.json()) as {
          error?: { code?: string; message?: string };
        };
        if (payload.error?.message) {
          message = redactSecrets(payload.error.message, config);
        }
        if (payload.error?.code) code = payload.error.code;
      } catch {
        // ignore parse fallback
      }
    } else {
      await res.body?.cancel().catch(() => {});
    }
    throw new BackendFetchError(res.status, code, message);
  }

  if (!safeContentType) {
    await res.body?.cancel().catch(() => {});
    throw new BackendFetchError(
      502,
      "UPSTREAM_ERROR",
      "Backend API returned an unsupported content type."
    );
  }

  return (await res.json()) as T;
}

export const fetchProjectsList = cache(
  async (): Promise<ProjectListResponse> => {
    return (await serverFetchJson<ProjectListResponse>(
      "/api/v1/projects"
    )) as ProjectListResponse;
  }
);

export const fetchProvidersStatus = cache(
  async (): Promise<ProvidersStatusResponse> => {
    return (await serverFetchJson<ProvidersStatusResponse>(
      "/api/v1/providers/status"
    )) as ProvidersStatusResponse;
  }
);

const fetchProjectMetaCached = cache(
  async (activeSlug: string): Promise<ProjectMeta> => {
    const encoded = encodeURIComponent(activeSlug);
    return (await serverFetchJson<ProjectMeta>(`/api/v1/projects/${encoded}`, {
      projectSlug: activeSlug,
    })) as ProjectMeta;
  }
);

export async function fetchProjectMeta(
  projectSlug?: string
): Promise<ProjectMeta> {
  const activeSlug = projectSlug ?? (await getActiveServerProjectSlug());
  return fetchProjectMetaCached(activeSlug);
}

const fetchRunsListCached = cache(
  async (
    filter: string,
    q: string,
    limit: number,
    cursor: string,
    projectSlug: string
  ): Promise<RunListResponse> => {
    const qs = new URLSearchParams();
    if (filter) qs.set("filter", filter);
    if (q) qs.set("q", q);
    if (limit > 0) qs.set("limit", String(limit));
    if (cursor) qs.set("cursor", cursor);
    const query = qs.toString();
    return (await serverFetchJson<RunListResponse>(
      query ? `/api/v1/runs?${query}` : "/api/v1/runs",
      { projectSlug: projectSlug || undefined }
    )) as RunListResponse;
  }
);

export async function fetchRunsList(params?: {
  filter?: "all" | "pr" | "main" | "failed";
  q?: string;
  limit?: number;
  cursor?: string;
  projectSlug?: string;
}): Promise<RunListResponse> {
  const activeSlug =
    params?.projectSlug ?? (await getActiveServerProjectSlug());
  return fetchRunsListCached(
    params?.filter ?? "",
    params?.q ?? "",
    params?.limit ?? 0,
    params?.cursor ?? "",
    activeSlug
  );
}

const fetchRunDetailCached = cache(
  async (
    runId: string,
    diffStatus: string,
    schemaOnly: boolean,
    projectSlug: string
  ): Promise<RunDetailResponse | null> => {
    if (!isValidResourceId(runId)) {
      return null;
    }
    const qs = new URLSearchParams();
    if (diffStatus) qs.set("diffStatus", diffStatus);
    if (schemaOnly) qs.set("schemaOnly", "true");
    const query = qs.toString();
    const base = `/api/v1/runs/${encodeURIComponent(runId)}`;
    return serverFetchJson<RunDetailResponse>(query ? `${base}?${query}` : base, {
      allow404: true,
      projectSlug: projectSlug || undefined,
    });
  }
);

export async function fetchRunDetail(
  runId: string,
  params?: { diffStatus?: string; schemaOnly?: boolean; projectSlug?: string }
): Promise<RunDetailResponse | null> {
  const activeSlug =
    params?.projectSlug ?? (await getActiveServerProjectSlug());
  return fetchRunDetailCached(
    runId,
    params?.diffStatus ?? "",
    Boolean(params?.schemaOnly),
    activeSlug
  );
}

const fetchSuiteVersionsCached = cache(
  async (slug: string, projectSlug: string): Promise<SuiteVersionsResponse> => {
    if (!isValidResourceId(slug)) {
      throw new BackendFetchError(400, "BAD_REQUEST", "Invalid suite slug.");
    }
    return (await serverFetchJson<SuiteVersionsResponse>(
      `/api/v1/suites/${encodeURIComponent(slug)}/versions`,
      { projectSlug: projectSlug || undefined }
    )) as SuiteVersionsResponse;
  }
);

export async function fetchSuiteVersions(
  suiteSlug?: string,
  projectSlug?: string
): Promise<SuiteVersionsResponse> {
  const activeSlug = projectSlug ?? (await getActiveServerProjectSlug());
  return fetchSuiteVersionsCached(
    suiteSlug || getBffConfig().suiteSlug,
    activeSlug
  );
}

const fetchSuiteCasesCached = cache(
  async (
    slug: string,
    version: string,
    projectSlug: string
  ): Promise<TestCaseListResponse> => {
    if (!isValidResourceId(slug)) {
      throw new BackendFetchError(400, "BAD_REQUEST", "Invalid suite slug.");
    }
    const qs = new URLSearchParams();
    if (version) qs.set("version", version);
    const query = qs.toString();
    return (await serverFetchJson<TestCaseListResponse>(
      query
        ? `/api/v1/suites/${encodeURIComponent(slug)}/cases?${query}`
        : `/api/v1/suites/${encodeURIComponent(slug)}/cases`,
      { projectSlug: projectSlug || undefined }
    )) as TestCaseListResponse;
  }
);

export async function fetchSuiteCases(
  suiteSlug?: string,
  version?: string,
  projectSlug?: string
): Promise<TestCaseListResponse> {
  const activeSlug = projectSlug ?? (await getActiveServerProjectSlug());
  return fetchSuiteCasesCached(
    suiteSlug || getBffConfig().suiteSlug,
    version ?? "",
    activeSlug
  );
}

const fetchGatePolicyCached = cache(
  async (projectSlug: string): Promise<GatePolicy> => {
    return (await serverFetchJson<GatePolicy>("/api/v1/policies", {
      projectSlug: projectSlug || undefined,
    })) as GatePolicy;
  }
);

export async function fetchGatePolicy(
  projectSlug?: string
): Promise<GatePolicy> {
  const activeSlug = projectSlug ?? (await getActiveServerProjectSlug());
  return fetchGatePolicyCached(activeSlug);
}

export function getFrontendBaseUrl(): string {
  return getBffConfig().frontendBaseUrl;
}

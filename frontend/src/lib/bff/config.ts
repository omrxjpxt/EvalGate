import { NextResponse } from "next/server";

export interface BffConfig {
  apiUrl: string;
  apiKey: string;
  projectSlug: string;
  suiteSlug: string;
  dashboardSecret: string;
  allowDemoMutations: boolean;
  frontendBaseUrl: string;
  redisUrl: string;
}

export function getBffConfig(): BffConfig {
  return {
    apiUrl: (process.env.EVALGATE_API_URL || "http://127.0.0.1:8000").replace(
      /\/+$/,
      ""
    ),
    apiKey: process.env.EVALGATE_API_KEY || "",
    projectSlug: process.env.EVALGATE_PROJECT_SLUG || "acme/codebase-ai",
    suiteSlug: process.env.EVALGATE_SUITE_SLUG || "codebase-ai-core",
    dashboardSecret: process.env.EVALGATE_DASHBOARD_SECRET || "",
    allowDemoMutations:
      (process.env.EVALGATE_ALLOW_DEMO_MUTATIONS || "").toLowerCase() ===
      "true",
    frontendBaseUrl: (
      process.env.FRONTEND_BASE_URL || "http://localhost:3000"
    ).replace(/\/+$/, ""),
    redisUrl: process.env.REDIS_URL || "redis://localhost:6379/0",
  };
}

export function buildBffErrorResponse(
  status: number,
  code: string,
  message: string,
  details: unknown[] = [],
  extraHeaders?: Record<string, string>
): NextResponse {
  const requestId = `req_bff_${crypto.randomUUID().replace(/-/g, "").slice(0, 12)}`;
  return NextResponse.json(
    {
      error: {
        code,
        message,
        requestId,
        details,
      },
    },
    {
      status,
      headers: {
        "X-Request-Id": requestId,
        "X-Content-Type-Options": "nosniff",
        ...extraHeaders,
      },
    }
  );
}

export async function proxyBackendJson(
  path: string,
  init: {
    method?: string;
    body?: string;
    contentType?: string;
    requestId?: string | null;
  } = {}
): Promise<NextResponse> {
  const config = getBffConfig();
  if (!config.apiKey) {
    return buildBffErrorResponse(
      503,
      "DEPENDENCY_UNAVAILABLE",
      "EVALGATE_API_KEY is not configured on the dashboard server."
    );
  }

  const headers = new Headers();
  headers.set("Authorization", `Bearer ${config.apiKey}`);
  headers.set("X-EvalGate-Project", config.projectSlug);
  if (init.contentType) {
    headers.set("Content-Type", init.contentType);
  } else if (init.body !== undefined) {
    headers.set("Content-Type", "application/json");
  }
  if (init.requestId) {
    headers.set("X-Request-Id", init.requestId);
  }

  try {
    const upstream = await fetch(`${config.apiUrl}${path}`, {
      method: init.method ?? "GET",
      headers,
      body: init.body,
      cache: "no-store",
    });

    const text = await upstream.text();
    const resHeaders = new Headers();
    resHeaders.set("X-Content-Type-Options", "nosniff");
    const reqId = upstream.headers.get("X-Request-Id");
    if (reqId) {
      resHeaders.set("X-Request-Id", reqId);
    }

    if (!text) {
      return new NextResponse(null, { status: upstream.status, headers: resHeaders });
    }

    const upstreamContentType =
      upstream.headers.get("content-type") || "application/json; charset=utf-8";
    resHeaders.set("Content-Type", upstreamContentType);
    return new NextResponse(text, {
      status: upstream.status,
      headers: resHeaders,
    });
  } catch {
    return buildBffErrorResponse(
      503,
      "DEPENDENCY_UNAVAILABLE",
      "Unable to reach EvalGate API backend."
    );
  }
}

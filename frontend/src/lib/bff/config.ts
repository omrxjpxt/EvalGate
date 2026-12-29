import { NextResponse } from "next/server";
import {
  isValidProjectSlug,
  isValidResourceId,
  sanitizeHttpOriginUrl,
} from "@/lib/path-safety";

export interface BffConfig {
  apiUrl: string;
  apiKey: string;
  projectSlug: string;
  suiteSlug: string;
  dashboardSecret: string;
  allowDemoMutations: boolean;
  trustProxy: boolean;
  frontendBaseUrl: string;
  redisUrl: string;
}

export const ACTIVE_PROJECT_COOKIE = "evalgate_project";

const UPSTREAM_TIMEOUT_MS = 15_000;

function parseCookieValueSimple(
  cookieHeader: string | null | undefined,
  name: string
): string | null {
  if (!cookieHeader) return null;
  for (const part of cookieHeader.split(";")) {
    const trimmed = part.trim();
    const eqIdx = trimmed.indexOf("=");
    if (eqIdx === -1) continue;
    if (trimmed.slice(0, eqIdx).trim() === name) {
      const rawVal = trimmed.slice(eqIdx + 1).trim();
      try {
        return decodeURIComponent(rawVal);
      } catch {
        return null;
      }
    }
  }
  return null;
}

export function resolveActiveProjectSlug(opts?: {
  queryProject?: string | null;
  cookieHeader?: string | null;
  cookieValue?: string | null;
}): string {
  const config = getBffConfig();
  const q = opts?.queryProject?.trim();
  if (q && isValidProjectSlug(q)) {
    return q;
  }
  const cVal =
    opts?.cookieValue?.trim() ??
    parseCookieValueSimple(opts?.cookieHeader, ACTIVE_PROJECT_COOKIE)?.trim();
  if (cVal && isValidProjectSlug(cVal)) {
    return cVal;
  }
  return config.projectSlug;
}

export function buildActiveProjectCookieOptions(maxAge = 60 * 60 * 24 * 30): {
  name: string;
  httpOnly: true;
  sameSite: "lax";
  secure: boolean;
  path: string;
  maxAge: number;
} {
  const config = getBffConfig();
  const isProdOrHttps =
    process.env.NODE_ENV === "production" ||
    config.frontendBaseUrl.startsWith("https://");
  return {
    name: ACTIVE_PROJECT_COOKIE,
    httpOnly: true,
    sameSite: "lax",
    secure: isProdOrHttps,
    path: "/",
    maxAge,
  };
}

const ALLOWED_UPSTREAM_CONTENT_TYPES = new Set([
  "application/json",
  "application/problem+json",
  "text/plain",
]);

export function assertServerOnly(): void {
  if (typeof window !== "undefined") {
    throw new Error("BFF configuration must only be accessed on the server.");
  }
}

export function getBffConfig(): BffConfig {
  assertServerOnly();
  const rawProjectSlug = (process.env.EVALGATE_PROJECT_SLUG || "").trim();
  const rawSuiteSlug = (process.env.EVALGATE_SUITE_SLUG || "").trim();

  return {
    apiUrl: sanitizeHttpOriginUrl(
      process.env.EVALGATE_API_URL,
      "http://127.0.0.1:8000"
    ),
    apiKey: process.env.EVALGATE_API_KEY || "",
    projectSlug: isValidProjectSlug(rawProjectSlug)
      ? rawProjectSlug
      : "acme/codebase-ai",
    suiteSlug: isValidResourceId(rawSuiteSlug)
      ? rawSuiteSlug
      : "codebase-ai-core",
    dashboardSecret: process.env.EVALGATE_DASHBOARD_SECRET || "",
    allowDemoMutations:
      process.env.NODE_ENV !== "production" &&
      (process.env.EVALGATE_ALLOW_DEMO_MUTATIONS || "").trim().toLowerCase() ===
        "true",
    trustProxy:
      (process.env.EVALGATE_TRUST_PROXY || "").trim().toLowerCase() === "true",
    frontendBaseUrl: sanitizeHttpOriginUrl(
      process.env.FRONTEND_BASE_URL,
      "http://localhost:3000"
    ),
    redisUrl: process.env.REDIS_URL || "redis://localhost:6379/0",
  };
}

export function redactSecrets(input: string, config?: BffConfig): string {
  if (!input) return input;
  let out = input;

  if (config) {
    if (config.apiKey.length >= 8) {
      out = out.split(config.apiKey).join("[REDACTED]");
    }
    if (config.dashboardSecret.length >= 8) {
      out = out.split(config.dashboardSecret).join("[REDACTED]");
    }
    try {
      const parsedRedis = new URL(config.redisUrl);
      if (parsedRedis.password) {
        out = out.split(parsedRedis.password).join("[REDACTED]");
        const decoded = decodeURIComponent(parsedRedis.password);
        if (decoded && decoded !== parsedRedis.password) {
          out = out.split(decoded).join("[REDACTED]");
        }
      }
    } catch {
      // ignore invalid URL
    }
  }

  return out
    .replace(
      /(Authorization:\s*Bearer\s+)[A-Za-z0-9._-]+/gi,
      "$1[REDACTED]"
    )
    .replace(
      /(Authorization:\s*Basic\s+)[A-Za-z0-9+/=._-]+/gi,
      "$1[REDACTED]"
    )
    .replace(
      /((?:x-api-key|x-goog-api-key)(?:["']?\s*[:=]\s*["']?))[^\s"',}]+/gi,
      "$1[REDACTED]"
    )
    .replace(/\bBearer\s+[A-Za-z0-9._-]{12,}/gi, "Bearer [REDACTED]")
    .replace(/\bBasic\s+[A-Za-z0-9+/=]{16,}/gi, "Basic [REDACTED]")
    .replace(
      /([?&](?:key|api_key|apiKey|token|access_token)=)[^&#\s"'<>]+/gi,
      "$1[REDACTED]"
    )
    .replace(/\bAIza[0-9A-Za-z_-]{20,}/g, "[REDACTED]")
    .replace(/\bsk-[A-Za-z0-9_-]{20,}/g, "[REDACTED]")
    .replace(/\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9_]{20,}/g, "[REDACTED]")
    .replace(/\bgithub_pat_[A-Za-z0-9_]{20,}/g, "[REDACTED]")
    .replace(/\beg_live_[A-Za-z0-9_-]+/g, "[REDACTED]")
    .replace(
      /-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----/g,
      "[REDACTED]"
    )
    .replace(/-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----/g, "[REDACTED]")
    .replace(
      /((?:https?|postgres(?:ql)?(?:\+\w+)?|rediss?):\/\/[^:\s/@"']*:)[^@\s/"']+(@)/gi,
      "$1[REDACTED]$2"
    );
}

export function sanitizeUpstreamContentType(
  contentType: string | null
): string | null {
  if (!contentType) {
    return "application/json; charset=utf-8";
  }
  const mediaType = contentType.split(";")[0]?.trim().toLowerCase() || "";
  if (!ALLOWED_UPSTREAM_CONTENT_TYPES.has(mediaType)) {
    return null;
  }
  return contentType;
}

export function resolveSafeUpstreamUrl(
  apiUrl: string,
  path: string
): URL | null {
  try {
    const pathOnly = path.split("?")[0]?.split("#")[0] ?? "";
    if (pathOnly.includes("\\") || pathOnly.includes("..")) {
      return null;
    }
    for (const seg of pathOnly.split("/")) {
      if (!seg) continue;
      let decoded: string;
      try {
        decoded = decodeURIComponent(seg);
      } catch {
        return null;
      }
      if (
        decoded === "." ||
        decoded === ".." ||
        decoded.includes("..") ||
        decoded.includes("\\")
      ) {
        return null;
      }
    }

    const base = new URL(apiUrl);
    const basePath = base.pathname.replace(/\/+$/, "");
    const resolved = new URL(path, `${base.origin}${basePath}/`);
    if (resolved.origin !== base.origin) {
      return null;
    }
    const expectedPrefix = `${basePath}/api/v1/`;
    if (!resolved.pathname.startsWith(expectedPrefix)) {
      return null;
    }
    if (resolved.pathname.includes("..")) {
      return null;
    }
    return resolved;
  } catch {
    return null;
  }
}

export function parseValidResourceIdParam(
  raw: string,
  label: string
): { ok: true; value: string } | { ok: false; response: NextResponse } {
  if (!isValidResourceId(raw)) {
    return {
      ok: false,
      response: buildBffErrorResponse(
        400,
        "BAD_REQUEST",
        `Invalid ${label} parameter.`
      ),
    };
  }
  return { ok: true, value: raw };
}

export function buildBffErrorResponse(
  status: number,
  code: string,
  message: string,
  details: unknown[] = [],
  extraHeaders?: Record<string, string>
): NextResponse {
  assertServerOnly();
  const requestId = `req_bff_${crypto.randomUUID().replace(/-/g, "").slice(0, 12)}`;
  const safeMessage = redactSecrets(message);
  return NextResponse.json(
    {
      error: {
        code,
        message: safeMessage,
        requestId,
        details,
      },
    },
    {
      status,
      headers: {
        "X-Request-Id": requestId,
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "no-store",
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
    projectSlug?: string;
  } = {}
): Promise<NextResponse> {
  const config = getBffConfig();
  if (!config.apiKey) {
    return buildBffErrorResponse(
      503,
      "DEPENDENCY_UNAVAILABLE",
      "Dashboard backend authentication is not configured on the server."
    );
  }

  const normalizedPath = path.startsWith("/") ? path.slice(1) : path;
  const targetUrl = resolveSafeUpstreamUrl(config.apiUrl, normalizedPath);
  if (!targetUrl) {
    return buildBffErrorResponse(
      400,
      "BAD_REQUEST",
      "Invalid upstream resource path."
    );
  }

  const effectiveProject =
    init.projectSlug && isValidProjectSlug(init.projectSlug)
      ? init.projectSlug
      : config.projectSlug;

  const headers = new Headers();
  headers.set("Authorization", `Bearer ${config.apiKey}`);
  headers.set("X-EvalGate-Project", effectiveProject);
  if (init.contentType) {
    headers.set("Content-Type", init.contentType);
  } else if (init.body !== undefined) {
    headers.set("Content-Type", "application/json");
  }
  if (init.requestId) {
    headers.set("X-Request-Id", init.requestId);
  }

  try {
    const upstream = await fetch(targetUrl.toString(), {
      method: init.method ?? "GET",
      headers,
      body: init.body,
      cache: "no-store",
      redirect: "manual",
      signal: AbortSignal.timeout(UPSTREAM_TIMEOUT_MS),
    });

    if (upstream.status >= 300 && upstream.status < 400) {
      await upstream.body?.cancel().catch(() => {});
      return buildBffErrorResponse(
        502,
        "UPSTREAM_ERROR",
        "Upstream service attempted an unexpected redirect."
      );
    }

    const safeContentType = sanitizeUpstreamContentType(
      upstream.headers.get("content-type")
    );
    if (!safeContentType) {
      await upstream.body?.cancel().catch(() => {});
      return buildBffErrorResponse(
        upstream.status >= 400 ? upstream.status : 502,
        "UPSTREAM_ERROR",
        "Upstream service returned an unsupported response format."
      );
    }

    const text = await upstream.text();
    const resHeaders = new Headers();
    resHeaders.set("X-Content-Type-Options", "nosniff");
    resHeaders.set("Cache-Control", "no-store");
    const reqId = upstream.headers.get("X-Request-Id");
    if (reqId) {
      resHeaders.set("X-Request-Id", reqId);
    }

    if (!text) {
      return new NextResponse(null, { status: upstream.status, headers: resHeaders });
    }

    resHeaders.set("Content-Type", safeContentType);
    return new NextResponse(redactSecrets(text, config), {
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

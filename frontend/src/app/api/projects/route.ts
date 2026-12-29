import { NextResponse, type NextRequest } from "next/server";
import {
  buildActiveProjectCookieOptions,
  buildBffErrorResponse,
  getBffConfig,
  proxyBackendJson,
  redactSecrets,
  resolveActiveProjectSlug,
  resolveSafeUpstreamUrl,
  sanitizeUpstreamContentType,
} from "@/lib/bff/config";
import {
  guardMutation,
  guardRead,
  readBoundedRequestBody,
} from "@/lib/bff/guards";
import { isValidProjectSlug } from "@/lib/path-safety";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const MAX_PROJECT_BODY_BYTES = 16 * 1024;
const UPSTREAM_TIMEOUT_MS = 15_000;

export async function GET(req: NextRequest) {
  const denied = guardRead(req);
  if (denied) return denied;

  const projectSlug = resolveActiveProjectSlug({
    queryProject: req.nextUrl.searchParams.get("project"),
    cookieHeader: req.headers.get("cookie"),
  });
  return proxyBackendJson("/api/v1/projects", {
    method: "GET",
    requestId: req.headers.get("x-request-id"),
    projectSlug,
  });
}

export async function POST(req: NextRequest) {
  const blocked = await guardMutation(req, {
    bucket: "projects",
    maxRequests: 10,
    windowSec: 60,
  });
  if (blocked) return blocked;

  const bodyResult = await readBoundedRequestBody(req, MAX_PROJECT_BODY_BYTES);
  if (!bodyResult.ok) return bodyResult.response;

  const config = getBffConfig();
  if (!config.apiKey) {
    return buildBffErrorResponse(
      503,
      "DEPENDENCY_UNAVAILABLE",
      "Dashboard backend authentication is not configured on the server."
    );
  }

  const targetUrl = resolveSafeUpstreamUrl(config.apiUrl, "api/v1/projects");
  if (!targetUrl) {
    return buildBffErrorResponse(400, "BAD_REQUEST", "Invalid upstream path.");
  }

  const headers = new Headers({
    Authorization: `Bearer ${config.apiKey}`,
    "Content-Type": req.headers.get("content-type") ?? "application/json",
  });
  const reqId = req.headers.get("x-request-id");
  if (reqId) {
    headers.set("X-Request-Id", reqId);
  }

  try {
    const upstream = await fetch(targetUrl.toString(), {
      method: "POST",
      headers,
      body: bodyResult.body,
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
    const resHeaders = new Headers({
      "X-Content-Type-Options": "nosniff",
      "Cache-Control": "no-store",
    });
    const upstreamReqId = upstream.headers.get("X-Request-Id");
    if (upstreamReqId) {
      resHeaders.set("X-Request-Id", upstreamReqId);
    }

    if (!upstream.ok) {
      resHeaders.set("Content-Type", safeContentType);
      return new NextResponse(redactSecrets(text, config), {
        status: upstream.status,
        headers: resHeaders,
      });
    }

    // Preserve ONLY the newly minted one-time CI apiKey on 201 Created;
    // redact everything else and never cache or log the plaintext key.
    let parsed: {
      project?: { slug?: unknown };
      apiKey?: unknown;
      apiKeyPrefix?: unknown;
    } | null = null;
    try {
      parsed = JSON.parse(text) as {
        project?: { slug?: unknown };
        apiKey?: unknown;
        apiKeyPrefix?: unknown;
      };
    } catch {
      parsed = null;
    }

    if (
      !parsed ||
      !parsed.project ||
      typeof parsed.project.slug !== "string" ||
      !isValidProjectSlug(parsed.project.slug) ||
      typeof parsed.apiKey !== "string" ||
      !parsed.apiKey.startsWith("eg_live_") ||
      typeof parsed.apiKeyPrefix !== "string"
    ) {
      return buildBffErrorResponse(
        502,
        "UPSTREAM_ERROR",
        "Upstream returned an unexpected project creation payload."
      );
    }

    const response = NextResponse.json(
      {
        project: parsed.project,
        apiKey: parsed.apiKey,
        apiKeyPrefix: parsed.apiKeyPrefix,
      },
      { status: upstream.status, headers: resHeaders }
    );

    const cookieOpts = buildActiveProjectCookieOptions();
    response.cookies.set(cookieOpts.name, parsed.project.slug, {
      httpOnly: cookieOpts.httpOnly,
      sameSite: cookieOpts.sameSite,
      secure: cookieOpts.secure,
      path: cookieOpts.path,
      maxAge: cookieOpts.maxAge,
    });
    return response;
  } catch {
    return buildBffErrorResponse(
      503,
      "DEPENDENCY_UNAVAILABLE",
      "Unable to reach EvalGate API backend."
    );
  }
}

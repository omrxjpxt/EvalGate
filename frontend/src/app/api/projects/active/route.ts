import { NextResponse, type NextRequest } from "next/server";
import {
  buildActiveProjectCookieOptions,
  buildBffErrorResponse,
  getBffConfig,
  resolveSafeUpstreamUrl,
} from "@/lib/bff/config";
import { guardMutation, readBoundedRequestBody } from "@/lib/bff/guards";
import { isValidProjectSlug } from "@/lib/path-safety";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const MAX_SWITCH_BODY_BYTES = 4 * 1024;
const UPSTREAM_TIMEOUT_MS = 10_000;

export async function POST(req: NextRequest) {
  const blocked = await guardMutation(req, {
    bucket: "projects_switch",
    maxRequests: 30,
    windowSec: 60,
  });
  if (blocked) return blocked;

  const bodyResult = await readBoundedRequestBody(req, MAX_SWITCH_BODY_BYTES);
  if (!bodyResult.ok) return bodyResult.response;

  let slug = "";
  try {
    const parsed = JSON.parse(bodyResult.body) as { slug?: unknown };
    if (typeof parsed.slug === "string") {
      slug = parsed.slug.trim();
    }
  } catch {
    return buildBffErrorResponse(400, "BAD_REQUEST", "Invalid JSON payload.");
  }

  if (!isValidProjectSlug(slug)) {
    return buildBffErrorResponse(
      400,
      "BAD_REQUEST",
      "Invalid project slug format (expected 'owner/repo')."
    );
  }

  const config = getBffConfig();
  if (!config.apiKey) {
    return buildBffErrorResponse(
      503,
      "DEPENDENCY_UNAVAILABLE",
      "Dashboard backend authentication is not configured on the server."
    );
  }

  const targetUrl = resolveSafeUpstreamUrl(
    config.apiUrl,
    `api/v1/projects/${encodeURIComponent(slug)}`
  );
  if (!targetUrl) {
    return buildBffErrorResponse(400, "BAD_REQUEST", "Invalid project slug.");
  }

  try {
    const upstream = await fetch(targetUrl.toString(), {
      method: "GET",
      headers: {
        Authorization: `Bearer ${config.apiKey}`,
        "X-EvalGate-Project": slug,
      },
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
    if (!upstream.ok) {
      await upstream.body?.cancel().catch(() => {});
      return buildBffErrorResponse(
        upstream.status === 404 ? 404 : upstream.status,
        upstream.status === 404 ? "PROJECT_NOT_FOUND" : "UPSTREAM_ERROR",
        `Project '${slug}' is not accessible.`
      );
    }
    const meta = await upstream.json();
    const response = NextResponse.json(
      { activeProject: slug, project: meta },
      {
        status: 200,
        headers: {
          "Cache-Control": "no-store",
          "X-Content-Type-Options": "nosniff",
        },
      }
    );
    const cookieOpts = buildActiveProjectCookieOptions();
    response.cookies.set(cookieOpts.name, slug, {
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

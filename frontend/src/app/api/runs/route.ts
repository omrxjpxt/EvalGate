import type { NextRequest } from "next/server";
import { proxyBackendJson, resolveActiveProjectSlug } from "@/lib/bff/config";
import {
  guardMutation,
  guardRead,
  readBoundedRequestBody,
} from "@/lib/bff/guards";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const MAX_RUN_BODY_BYTES = 64 * 1024;

export async function GET(req: NextRequest) {
  const denied = guardRead(req);
  if (denied) return denied;

  const projectSlug = resolveActiveProjectSlug({
    queryProject: req.nextUrl.searchParams.get("project"),
    cookieHeader: req.headers.get("cookie"),
  });
  const qs = req.nextUrl.searchParams.toString();
  const path = qs ? `/api/v1/runs?${qs}` : "/api/v1/runs";
  return proxyBackendJson(path, {
    method: "GET",
    requestId: req.headers.get("x-request-id"),
    projectSlug,
  });
}

export async function POST(req: NextRequest) {
  const blocked = await guardMutation(req, {
    bucket: "runs",
    maxRequests: 10,
    windowSec: 60,
  });
  if (blocked) return blocked;

  const bodyResult = await readBoundedRequestBody(req, MAX_RUN_BODY_BYTES);
  if (!bodyResult.ok) return bodyResult.response;

  const projectSlug = resolveActiveProjectSlug({
    queryProject: req.nextUrl.searchParams.get("project"),
    cookieHeader: req.headers.get("cookie"),
  });
  return proxyBackendJson("/api/v1/runs", {
    method: "POST",
    body: bodyResult.body,
    contentType: req.headers.get("content-type") ?? "application/json",
    requestId: req.headers.get("x-request-id"),
    projectSlug,
  });
}

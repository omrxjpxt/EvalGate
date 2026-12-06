import type { NextRequest } from "next/server";
import { proxyBackendJson } from "@/lib/bff/config";
import { guardMutation, readBoundedRequestBody } from "@/lib/bff/guards";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const MAX_POLICY_BODY_BYTES = 64 * 1024;

export async function GET(req: NextRequest) {
  return proxyBackendJson("/api/v1/policies", {
    method: "GET",
    requestId: req.headers.get("x-request-id"),
  });
}

export async function PUT(req: NextRequest) {
  const blocked = await guardMutation(req, {
    bucket: "policies",
    maxRequests: 30,
    windowSec: 60,
  });
  if (blocked) return blocked;

  const bodyResult = await readBoundedRequestBody(req, MAX_POLICY_BODY_BYTES);
  if (!bodyResult.ok) return bodyResult.response;

  return proxyBackendJson("/api/v1/policies", {
    method: "PUT",
    body: bodyResult.body,
    contentType: req.headers.get("content-type") ?? "application/json",
    requestId: req.headers.get("x-request-id"),
  });
}

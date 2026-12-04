import type { NextRequest } from "next/server";
import { guardMutation } from "@/lib/bff/guards";
import { proxyBackendJson } from "@/lib/bff/config";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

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

  const body = await req.text();
  return proxyBackendJson("/api/v1/policies", {
    method: "PUT",
    body,
    contentType: req.headers.get("content-type") ?? "application/json",
    requestId: req.headers.get("x-request-id"),
  });
}

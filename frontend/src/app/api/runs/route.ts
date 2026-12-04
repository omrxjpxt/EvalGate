import type { NextRequest } from "next/server";
import { guardMutation } from "@/lib/bff/guards";
import { proxyBackendJson } from "@/lib/bff/config";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function GET(req: NextRequest) {
  const qs = req.nextUrl.searchParams.toString();
  const path = qs ? `/api/v1/runs?${qs}` : "/api/v1/runs";
  return proxyBackendJson(path, {
    method: "GET",
    requestId: req.headers.get("x-request-id"),
  });
}

export async function POST(req: NextRequest) {
  const blocked = await guardMutation(req, {
    bucket: "runs",
    maxRequests: 10,
    windowSec: 60,
  });
  if (blocked) return blocked;

  const body = await req.text();
  return proxyBackendJson("/api/v1/runs", {
    method: "POST",
    body,
    contentType: req.headers.get("content-type") ?? "application/json",
    requestId: req.headers.get("x-request-id"),
  });
}

import type { NextRequest } from "next/server";
import { proxyBackendJson, resolveActiveProjectSlug } from "@/lib/bff/config";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function GET(req: NextRequest) {
  const projectSlug = resolveActiveProjectSlug({
    queryProject: req.nextUrl.searchParams.get("project"),
    cookieHeader: req.headers.get("cookie"),
  });
  return proxyBackendJson("/api/v1/providers/status", {
    method: "GET",
    requestId: req.headers.get("x-request-id"),
    projectSlug,
  });
}

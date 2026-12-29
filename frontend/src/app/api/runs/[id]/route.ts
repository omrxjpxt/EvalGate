import type { NextRequest } from "next/server";
import {
  parseValidResourceIdParam,
  proxyBackendJson,
  resolveActiveProjectSlug,
} from "@/lib/bff/config";
import { guardRead } from "@/lib/bff/guards";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function GET(
  req: NextRequest,
  { params }: { params: Promise<{ id: string }> }
) {
  const denied = guardRead(req);
  if (denied) return denied;

  const { id } = await params;
  const validated = parseValidResourceIdParam(id, "run ID");
  if (!validated.ok) return validated.response;

  const qs = req.nextUrl.searchParams.toString();
  const base = `/api/v1/runs/${encodeURIComponent(validated.value)}`;
  const path = qs ? `${base}?${qs}` : base;

  const projectSlug = resolveActiveProjectSlug({
    queryProject: req.nextUrl.searchParams.get("project"),
    cookieHeader: req.headers.get("cookie"),
  });
  return proxyBackendJson(path, {
    method: "GET",
    requestId: req.headers.get("x-request-id"),
    projectSlug,
  });
}

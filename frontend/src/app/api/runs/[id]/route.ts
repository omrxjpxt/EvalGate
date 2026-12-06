import type { NextRequest } from "next/server";
import {
  parseValidResourceIdParam,
  proxyBackendJson,
} from "@/lib/bff/config";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function GET(
  req: NextRequest,
  { params }: { params: Promise<{ id: string }> }
) {
  const { id } = await params;
  const validated = parseValidResourceIdParam(id, "run ID");
  if (!validated.ok) return validated.response;

  const qs = req.nextUrl.searchParams.toString();
  const base = `/api/v1/runs/${encodeURIComponent(validated.value)}`;
  const path = qs ? `${base}?${qs}` : base;

  return proxyBackendJson(path, {
    method: "GET",
    requestId: req.headers.get("x-request-id"),
  });
}

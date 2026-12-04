import type { NextRequest } from "next/server";
import { proxyBackendJson } from "@/lib/bff/config";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function GET(
  req: NextRequest,
  { params }: { params: Promise<{ id: string }> }
) {
  const { id } = await params;
  const qs = req.nextUrl.searchParams.toString();
  const base = `/api/v1/runs/${encodeURIComponent(id)}`;
  const path = qs ? `${base}?${qs}` : base;

  return proxyBackendJson(path, {
    method: "GET",
    requestId: req.headers.get("x-request-id"),
  });
}

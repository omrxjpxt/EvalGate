import type { NextRequest } from "next/server";
import { guardMutation } from "@/lib/bff/guards";
import { proxyBackendJson } from "@/lib/bff/config";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function GET(
  req: NextRequest,
  { params }: { params: Promise<{ slug: string }> }
) {
  const { slug } = await params;
  const qs = req.nextUrl.searchParams.toString();
  const base = `/api/v1/suites/${encodeURIComponent(slug)}/cases`;
  const path = qs ? `${base}?${qs}` : base;

  return proxyBackendJson(path, {
    method: "GET",
    requestId: req.headers.get("x-request-id"),
  });
}

export async function POST(
  req: NextRequest,
  { params }: { params: Promise<{ slug: string }> }
) {
  const blocked = await guardMutation(req, {
    bucket: "suites",
    maxRequests: 30,
    windowSec: 60,
  });
  if (blocked) return blocked;

  const { slug } = await params;
  const body = await req.text();
  return proxyBackendJson(
    `/api/v1/suites/${encodeURIComponent(slug)}/cases`,
    {
      method: "POST",
      body,
      contentType: req.headers.get("content-type") ?? "application/json",
      requestId: req.headers.get("x-request-id"),
    }
  );
}

import type { NextRequest } from "next/server";
import { proxyBackendJson } from "@/lib/bff/config";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function GET(
  req: NextRequest,
  { params }: { params: Promise<{ slug: string }> }
) {
  const { slug } = await params;
  return proxyBackendJson(
    `/api/v1/suites/${encodeURIComponent(slug)}/versions`,
    {
      method: "GET",
      requestId: req.headers.get("x-request-id"),
    }
  );
}

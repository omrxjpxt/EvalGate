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
  { params }: { params: Promise<{ slug: string }> }
) {
  const denied = guardRead(req);
  if (denied) return denied;

  const { slug } = await params;
  const validated = parseValidResourceIdParam(slug, "suite slug");
  if (!validated.ok) return validated.response;

  const projectSlug = resolveActiveProjectSlug({
    queryProject: req.nextUrl.searchParams.get("project"),
    cookieHeader: req.headers.get("cookie"),
  });
  return proxyBackendJson(
    `/api/v1/suites/${encodeURIComponent(validated.value)}/versions`,
    {
      method: "GET",
      requestId: req.headers.get("x-request-id"),
      projectSlug,
    }
  );
}

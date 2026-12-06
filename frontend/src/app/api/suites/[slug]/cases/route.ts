import type { NextRequest } from "next/server";
import {
  parseValidResourceIdParam,
  proxyBackendJson,
} from "@/lib/bff/config";
import { guardMutation, readBoundedRequestBody } from "@/lib/bff/guards";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const MAX_CASE_BODY_BYTES = 128 * 1024;

export async function GET(
  req: NextRequest,
  { params }: { params: Promise<{ slug: string }> }
) {
  const { slug } = await params;
  const validated = parseValidResourceIdParam(slug, "suite slug");
  if (!validated.ok) return validated.response;

  const qs = req.nextUrl.searchParams.toString();
  const base = `/api/v1/suites/${encodeURIComponent(validated.value)}/cases`;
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
  const validated = parseValidResourceIdParam(slug, "suite slug");
  if (!validated.ok) return validated.response;

  const bodyResult = await readBoundedRequestBody(req, MAX_CASE_BODY_BYTES);
  if (!bodyResult.ok) return bodyResult.response;

  return proxyBackendJson(
    `/api/v1/suites/${encodeURIComponent(validated.value)}/cases`,
    {
      method: "POST",
      body: bodyResult.body,
      contentType: req.headers.get("content-type") ?? "application/json",
      requestId: req.headers.get("x-request-id"),
    }
  );
}

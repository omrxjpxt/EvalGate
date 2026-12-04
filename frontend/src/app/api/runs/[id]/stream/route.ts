import type { NextRequest } from "next/server";
import { buildBffErrorResponse, getBffConfig } from "@/lib/bff/config";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function GET(
  req: NextRequest,
  { params }: { params: Promise<{ id: string }> }
) {
  const { id } = await params;
  const config = getBffConfig();
  if (!config.apiKey) {
    return buildBffErrorResponse(
      503,
      "DEPENDENCY_UNAVAILABLE",
      "EVALGATE_API_KEY is not configured on the dashboard server."
    );
  }

  const controller = new AbortController();
  const onAbort = () => controller.abort();
  if (req.signal.aborted) {
    controller.abort();
  } else {
    req.signal.addEventListener("abort", onAbort, { once: true });
  }

  const upstreamHeaders = new Headers({
    Authorization: `Bearer ${config.apiKey}`,
    "X-EvalGate-Project": config.projectSlug,
    Accept: "text/event-stream",
  });
  const reqId = req.headers.get("x-request-id");
  if (reqId) {
    upstreamHeaders.set("X-Request-Id", reqId);
  }

  try {
    const upstream = await fetch(
      `${config.apiUrl}/api/v1/runs/${encodeURIComponent(id)}/stream`,
      {
        method: "GET",
        headers: upstreamHeaders,
        signal: controller.signal,
        cache: "no-store",
      }
    );

    if (!upstream.ok || !upstream.body) {
      req.signal.removeEventListener("abort", onAbort);
      const errText = await upstream.text();
      return new Response(errText || upstream.statusText, {
        status: upstream.status,
        headers: {
          "Content-Type":
            upstream.headers.get("content-type") ??
            "application/json; charset=utf-8",
          "X-Content-Type-Options": "nosniff",
        },
      });
    }

    const resHeaders = new Headers({
      "Content-Type": "text/event-stream; charset=utf-8",
      "Cache-Control": "no-cache, no-transform",
      "X-Accel-Buffering": "no",
      Connection: "keep-alive",
      "X-Content-Type-Options": "nosniff",
    });
    const upstreamReqId = upstream.headers.get("X-Request-Id");
    if (upstreamReqId) {
      resHeaders.set("X-Request-Id", upstreamReqId);
    }

    return new Response(upstream.body, {
      status: upstream.status,
      headers: resHeaders,
    });
  } catch (err) {
    req.signal.removeEventListener("abort", onAbort);
    if (err instanceof Error && err.name === "AbortError") {
      return new Response(null, { status: 499 });
    }
    return buildBffErrorResponse(
      503,
      "DEPENDENCY_UNAVAILABLE",
      "Unable to reach EvalGate SSE stream."
    );
  }
}

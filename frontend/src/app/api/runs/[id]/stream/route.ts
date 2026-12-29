import type { NextRequest } from "next/server";
import {
  buildBffErrorResponse,
  getBffConfig,
  parseValidResourceIdParam,
  redactSecrets,
  resolveActiveProjectSlug,
  resolveSafeUpstreamUrl,
  sanitizeUpstreamContentType,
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

  const config = getBffConfig();
  if (!config.apiKey) {
    return buildBffErrorResponse(
      503,
      "DEPENDENCY_UNAVAILABLE",
      "Dashboard backend authentication is not configured on the server."
    );
  }

  const targetUrl = resolveSafeUpstreamUrl(
    config.apiUrl,
    `api/v1/runs/${encodeURIComponent(validated.value)}/stream`
  );
  if (!targetUrl) {
    return buildBffErrorResponse(400, "BAD_REQUEST", "Invalid run ID parameter.");
  }

  if (req.signal.aborted) {
    return new Response(null, { status: 499 });
  }

  const controller = new AbortController();
  const onAbort = () => controller.abort();
  req.signal.addEventListener("abort", onAbort, { once: true });

  const projectSlug = resolveActiveProjectSlug({
    queryProject: req.nextUrl.searchParams.get("project"),
    cookieHeader: req.headers.get("cookie"),
  });
  const upstreamHeaders = new Headers({
    Authorization: `Bearer ${config.apiKey}`,
    "X-EvalGate-Project": projectSlug,
    Accept: "text/event-stream",
  });
  const reqId = req.headers.get("x-request-id");
  if (reqId) {
    upstreamHeaders.set("X-Request-Id", reqId);
  }

  try {
    const upstream = await fetch(targetUrl.toString(), {
      method: "GET",
      headers: upstreamHeaders,
      signal: controller.signal,
      cache: "no-store",
      redirect: "manual",
    });

    if (upstream.status >= 300 && upstream.status < 400) {
      req.signal.removeEventListener("abort", onAbort);
      await upstream.body?.cancel().catch(() => {});
      controller.abort();
      return buildBffErrorResponse(
        502,
        "UPSTREAM_ERROR",
        "Upstream service attempted an unexpected redirect."
      );
    }

    if (!upstream.ok || !upstream.body) {
      req.signal.removeEventListener("abort", onAbort);
      const safeContentType = sanitizeUpstreamContentType(
        upstream.headers.get("content-type")
      );
      if (!safeContentType) {
        await upstream.body?.cancel().catch(() => {});
        controller.abort();
        return buildBffErrorResponse(
          upstream.status >= 400 ? upstream.status : 502,
          "UPSTREAM_ERROR",
          "Upstream service returned an unsupported response format."
        );
      }

      const errText = await upstream.text().catch(() => "");
      controller.abort();
      return new Response(
        redactSecrets(errText || upstream.statusText, config),
        {
          status: upstream.status,
          headers: {
            "Content-Type": safeContentType,
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
          },
        }
      );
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

    const reader = upstream.body.getReader();
    let cleanedUp = false;
    let onControllerAbort: (() => void) | null = null;

    const cleanup = (abortUpstream: boolean) => {
      if (cleanedUp) return;
      cleanedUp = true;
      req.signal.removeEventListener("abort", onAbort);
      if (onControllerAbort) {
        controller.signal.removeEventListener("abort", onControllerAbort);
      }
      if (abortUpstream && !controller.signal.aborted) {
        controller.abort();
      }
      try {
        reader.releaseLock();
      } catch {
        // ignore if lock already released
      }
    };

    const stream = new ReadableStream<Uint8Array>({
      start(streamController) {
        onControllerAbort = () => {
          void reader.cancel().catch(() => {});
          try {
            streamController.close();
          } catch {
            // ignore if already closed
          }
          cleanup(false);
        };
        if (controller.signal.aborted) {
          onControllerAbort();
          return;
        }
        controller.signal.addEventListener("abort", onControllerAbort, {
          once: true,
        });
      },
      async pull(streamController) {
        try {
          const { done, value } = await reader.read();
          if (done) {
            cleanup(false);
            streamController.close();
            return;
          }
          if (value && value.byteLength > 0) {
            streamController.enqueue(value);
          }
        } catch (err) {
          cleanup(true);
          if (!controller.signal.aborted) {
            streamController.error(err);
          } else {
            try {
              streamController.close();
            } catch {
              // ignore if already closed
            }
          }
        }
      },
      async cancel() {
        await reader.cancel().catch(() => {});
        cleanup(true);
      },
    });

    return new Response(stream, {
      status: upstream.status,
      headers: resHeaders,
    });
  } catch (err) {
    req.signal.removeEventListener("abort", onAbort);
    controller.abort();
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

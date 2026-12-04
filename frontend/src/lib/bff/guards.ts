import { createHmac, timingSafeEqual } from "node:crypto";
import type { NextResponse } from "next/server";
import { buildBffErrorResponse, getBffConfig } from "./config";
import { checkRateLimit } from "./redis-rate-limit";

const SESSION_COOKIE_NAME = "evalgate_session";

export function signOperatorSessionToken(
  sub: string,
  secret: string,
  ttlSeconds = 3600
): string {
  const payload = Buffer.from(
    JSON.stringify({ sub, exp: Date.now() + ttlSeconds * 1000 }),
    "utf8"
  ).toString("base64url");
  const sig = createHmac("sha256", secret).update(payload).digest("hex");
  return `${payload}.${sig}`;
}

function parseCookieValue(
  cookieHeader: string | null,
  name: string
): string | null {
  if (!cookieHeader) return null;
  for (const part of cookieHeader.split(";")) {
    const trimmed = part.trim();
    const eqIdx = trimmed.indexOf("=");
    if (eqIdx === -1) continue;
    if (trimmed.slice(0, eqIdx).trim() === name) {
      return trimmed.slice(eqIdx + 1).trim();
    }
  }
  return null;
}

export function verifyOperatorSessionCookie(
  cookieHeader: string | null,
  secret: string
): boolean {
  if (!secret) return false;
  const rawToken = parseCookieValue(cookieHeader, SESSION_COOKIE_NAME);
  if (!rawToken) return false;

  const dotIdx = rawToken.indexOf(".");
  if (dotIdx <= 0) return false;

  const payloadB64 = rawToken.slice(0, dotIdx);
  const sigHex = rawToken.slice(dotIdx + 1);
  if (!/^[a-f0-9]+$/i.test(sigHex) || sigHex.length % 2 !== 0) {
    return false;
  }

  const providedSig = Buffer.from(sigHex, "hex");
  const expectedSig = createHmac("sha256", secret).update(payloadB64).digest();
  if (providedSig.length !== expectedSig.length) {
    return false;
  }
  if (!timingSafeEqual(providedSig, expectedSig)) {
    return false;
  }

  try {
    const decoded = JSON.parse(
      Buffer.from(payloadB64, "base64url").toString("utf8")
    ) as { exp?: unknown };
    return typeof decoded.exp === "number" && decoded.exp > Date.now();
  } catch {
    return false;
  }
}

function extractClientIp(req: Request): string {
  const xff = req.headers.get("x-forwarded-for");
  if (xff) {
    const first = xff.split(",")[0]?.trim();
    if (first) return first;
  }
  const realIp = req.headers.get("x-real-ip")?.trim();
  return realIp || "127.0.0.1";
}

function isSameOriginMutation(req: Request, frontendBaseUrl: string): boolean {
  let expectedOrigin: string;
  try {
    expectedOrigin = new URL(frontendBaseUrl).origin;
  } catch {
    return false;
  }

  const originHeader = req.headers.get("origin");
  if (originHeader) {
    try {
      return new URL(originHeader).origin === expectedOrigin;
    } catch {
      return false;
    }
  }

  const refererHeader = req.headers.get("referer");
  if (refererHeader) {
    try {
      return new URL(refererHeader).origin === expectedOrigin;
    } catch {
      return false;
    }
  }

  return false;
}

/**
 * Enforces SECURITY.md BFF guardrails on mutating Route Handlers:
 * 1. Strict same-origin Origin / Referer validation against FRONTEND_BASE_URL
 * 2. Signed HTTP-only operator cookie (EVALGATE_DASHBOARD_SECRET), with non-prod demo opt-in
 * 3. Redis per-IP sliding-bucket rate limiting
 */
export async function guardMutation(
  req: Request,
  opts: { bucket: string; maxRequests: number; windowSec: number }
): Promise<NextResponse | null> {
  const config = getBffConfig();

  if (!isSameOriginMutation(req, config.frontendBaseUrl)) {
    return buildBffErrorResponse(
      403,
      "FORBIDDEN",
      "Cross-origin or missing Origin/Referer header rejected."
    );
  }

  const hasValidSession = verifyOperatorSessionCookie(
    req.headers.get("cookie"),
    config.dashboardSecret
  );
  const allowDemoBypass =
    process.env.NODE_ENV !== "production" && config.allowDemoMutations;

  if (!hasValidSession && !allowDemoBypass) {
    return buildBffErrorResponse(
      401,
      "UNAUTHORIZED",
      "Signed operator session cookie is required for mutations."
    );
  }

  const clientIp = extractClientIp(req);
  try {
    const rl = await checkRateLimit({
      redisUrl: config.redisUrl,
      ip: clientIp,
      bucket: opts.bucket,
      maxRequests: opts.maxRequests,
      windowSec: opts.windowSec,
    });
    if (!rl.allowed) {
      return buildBffErrorResponse(
        429,
        "RATE_LIMITED",
        `Rate limit exceeded for ${opts.bucket}. Retry in ${rl.retryAfterSec}s.`,
        [],
        { "Retry-After": String(rl.retryAfterSec) }
      );
    }
  } catch {
    if (process.env.NODE_ENV === "production") {
      return buildBffErrorResponse(
        503,
        "DEPENDENCY_UNAVAILABLE",
        "Rate limiter dependency unavailable."
      );
    }
  }

  return null;
}

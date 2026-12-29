import { createHash, createHmac, timingSafeEqual } from "node:crypto";
import net from "node:net";
import type { NextResponse } from "next/server";
import { buildBffErrorResponse, getBffConfig, type BffConfig } from "./config";
import { checkRateLimit, type RateLimitResult } from "./redis-rate-limit";

export const SESSION_COOKIE_NAME = "evalgate_session";
const PLACEHOLDER_DASHBOARD_SECRET = "replace-with-32-byte-random-secret";
const MAX_LOCAL_FALLBACK_BUCKETS = 2000;

const localFallbackHits = new Map<string, number[]>();

export function isUsableDashboardSecret(secret: string): boolean {
  if (!secret) return false;
  if (
    process.env.NODE_ENV === "production" &&
    secret === PLACEHOLDER_DASHBOARD_SECRET
  ) {
    return false;
  }
  return true;
}

export function isDashboardAuthRequired(
  config: BffConfig = getBffConfig()
): boolean {
  if (process.env.NODE_ENV === "production") {
    return true;
  }
  return (
    isUsableDashboardSecret(config.dashboardSecret) &&
    !config.allowDemoMutations
  );
}

export function verifyOperatorPassphrase(
  candidate: string,
  secret: string
): boolean {
  if (!isUsableDashboardSecret(secret) || !candidate) return false;
  const candidateDigest = createHash("sha256").update(candidate, "utf8").digest();
  const secretDigest = createHash("sha256").update(secret, "utf8").digest();
  return timingSafeEqual(candidateDigest, secretDigest);
}

export function signOperatorSessionToken(
  sub: string,
  secret: string,
  ttlSeconds = 3600
): string {
  if (!isUsableDashboardSecret(secret)) {
    throw new Error(
      "EVALGATE_DASHBOARD_SECRET must be configured with a non-placeholder secret."
    );
  }
  const cleanSub = sub.trim();
  if (!cleanSub) {
    throw new Error("Operator session subject must be non-empty.");
  }
  if (!Number.isFinite(ttlSeconds) || ttlSeconds <= 0) {
    throw new Error("Operator session TTL must be a positive number.");
  }

  const payload = Buffer.from(
    JSON.stringify({ sub: cleanSub, exp: Date.now() + ttlSeconds * 1000 }),
    "utf8"
  ).toString("base64url");
  const sig = createHmac("sha256", secret).update(payload).digest("hex");
  return `${payload}.${sig}`;
}

export function buildOperatorSessionCookieOptions(ttlSeconds = 3600): {
  name: string;
  httpOnly: true;
  sameSite: "lax";
  secure: boolean;
  path: string;
  maxAge: number;
} {
  const config = getBffConfig();
  const isProdOrHttps =
    process.env.NODE_ENV === "production" ||
    config.frontendBaseUrl.startsWith("https://");
  return {
    name: SESSION_COOKIE_NAME,
    httpOnly: true,
    sameSite: "lax",
    secure: isProdOrHttps,
    path: "/",
    maxAge: ttlSeconds,
  };
}

export function setOperatorSessionCookie(
  res: NextResponse,
  sub: string,
  secret: string,
  ttlSeconds = 3600
): void {
  const token = signOperatorSessionToken(sub, secret, ttlSeconds);
  const opts = buildOperatorSessionCookieOptions(ttlSeconds);
  res.cookies.set(opts.name, token, {
    httpOnly: opts.httpOnly,
    sameSite: opts.sameSite,
    secure: opts.secure,
    path: opts.path,
    maxAge: opts.maxAge,
  });
}

export function clearOperatorSessionCookie(res: NextResponse): void {
  const opts = buildOperatorSessionCookieOptions(0);
  res.cookies.set(opts.name, "", {
    httpOnly: opts.httpOnly,
    sameSite: opts.sameSite,
    secure: opts.secure,
    path: opts.path,
    maxAge: 0,
  });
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
      let val = trimmed.slice(eqIdx + 1).trim();
      if (val.length >= 2 && val.startsWith('"') && val.endsWith('"')) {
        val = val.slice(1, -1);
      }
      return val;
    }
  }
  return null;
}

export function parseVerifiedSessionSubject(
  cookieHeader: string | null,
  secret: string
): string | null {
  if (!isUsableDashboardSecret(secret)) return null;
  const rawToken = parseCookieValue(cookieHeader, SESSION_COOKIE_NAME);
  if (!rawToken) return null;

  const dotIdx = rawToken.indexOf(".");
  if (dotIdx <= 0 || dotIdx !== rawToken.lastIndexOf(".")) return null;

  const payloadB64 = rawToken.slice(0, dotIdx);
  const sigHex = rawToken.slice(dotIdx + 1);
  if (!/^[A-Za-z0-9_-]+$/.test(payloadB64)) {
    return null;
  }
  if (!/^[a-f0-9]{64}$/i.test(sigHex)) {
    return null;
  }

  const providedSig = Buffer.from(sigHex, "hex");
  const expectedSig = createHmac("sha256", secret).update(payloadB64).digest();
  if (providedSig.length !== expectedSig.length) {
    return null;
  }
  if (!timingSafeEqual(providedSig, expectedSig)) {
    return null;
  }

  try {
    const decoded = JSON.parse(
      Buffer.from(payloadB64, "base64url").toString("utf8")
    ) as { sub?: unknown; exp?: unknown };
    if (
      typeof decoded.sub === "string" &&
      decoded.sub.trim().length > 0 &&
      typeof decoded.exp === "number" &&
      Number.isFinite(decoded.exp) &&
      decoded.exp > Date.now()
    ) {
      return decoded.sub.trim();
    }
    return null;
  } catch {
    return null;
  }
}

export function verifyOperatorSessionCookie(
  cookieHeader: string | null,
  secret: string
): boolean {
  return parseVerifiedSessionSubject(cookieHeader, secret) !== null;
}

export interface OperatorSessionStatus {
  authenticated: boolean;
  required: boolean;
  configured: boolean;
  subject: string | null;
}

export function getOperatorSessionStatus(
  cookieHeader: string | null
): OperatorSessionStatus {
  const config = getBffConfig();
  const configured = isUsableDashboardSecret(config.dashboardSecret);
  const subject = parseVerifiedSessionSubject(
    cookieHeader,
    config.dashboardSecret
  );
  return {
    authenticated: subject !== null,
    required: isDashboardAuthRequired(config),
    configured,
    subject,
  };
}

function normalizeValidatedIp(raw: string | null | undefined): string | null {
  if (!raw) return null;
  let candidate = raw.trim();
  if (!candidate) return null;
  if (candidate.toLowerCase().startsWith("::ffff:")) {
    const v4Part = candidate.slice(7);
    if (net.isIPv4(v4Part)) {
      candidate = v4Part;
    }
  }
  return net.isIP(candidate) !== 0 ? candidate : null;
}

export function extractClientIp(req: Request, trustProxy: boolean): string {
  if (!trustProxy) {
    return "127.0.0.1";
  }

  const xff = req.headers.get("x-forwarded-for");
  if (xff) {
    const entries = xff.split(",");
    // Rightmost entry is appended by the outermost trusted reverse proxy.
    for (let i = entries.length - 1; i >= 0; i--) {
      const ip = normalizeValidatedIp(entries[i]);
      if (ip) return ip;
    }
  }

  const realIp = normalizeValidatedIp(req.headers.get("x-real-ip"));
  if (realIp) return realIp;

  return "127.0.0.1";
}

function checkInMemoryRateLimit({
  ip,
  bucket,
  maxRequests,
  windowSec,
}: {
  ip: string;
  bucket: string;
  maxRequests: number;
  windowSec: number;
}): RateLimitResult {
  const nowMs = Date.now();
  const cutoff = nowMs - windowSec * 1000;
  const key = `${bucket}:${ip}`;

  if (
    !localFallbackHits.has(key) &&
    localFallbackHits.size >= MAX_LOCAL_FALLBACK_BUCKETS
  ) {
    const oldestKey = localFallbackHits.keys().next().value;
    if (oldestKey) localFallbackHits.delete(oldestKey);
  }

  const hits = (localFallbackHits.get(key) ?? []).filter((ts) => ts > cutoff);
  if (hits.length >= maxRequests) {
    localFallbackHits.set(key, hits);
    const oldest = hits[0] ?? nowMs;
    const retryAfterSec = Math.max(
      1,
      Math.ceil(Math.max(1000, windowSec * 1000 - (nowMs - oldest)) / 1000)
    );
    return { allowed: false, remaining: 0, retryAfterSec };
  }

  hits.push(nowMs);
  localFallbackHits.set(key, hits);
  return {
    allowed: true,
    remaining: Math.max(0, maxRequests - hits.length),
    retryAfterSec: windowSec,
  };
}

export function isSameOriginMutation(
  req: Request,
  frontendBaseUrl: string
): boolean {
  const fetchSite = req.headers.get("sec-fetch-site")?.trim().toLowerCase();
  if (fetchSite === "cross-site") {
    return false;
  }

  let expectedOrigin: string;
  try {
    const expectedUrl = new URL(frontendBaseUrl);
    if (expectedUrl.protocol !== "http:" && expectedUrl.protocol !== "https:") {
      return false;
    }
    expectedOrigin = expectedUrl.origin;
    if (!expectedOrigin || expectedOrigin === "null") {
      return false;
    }
  } catch {
    return false;
  }

  const originHeader = req.headers.get("origin");
  if (originHeader !== null) {
    try {
      const originUrl = new URL(originHeader.trim());
      return (
        (originUrl.protocol === "http:" || originUrl.protocol === "https:") &&
        originUrl.origin === expectedOrigin
      );
    } catch {
      return false;
    }
  }

  const refererHeader = req.headers.get("referer");
  if (refererHeader !== null) {
    try {
      const refUrl = new URL(refererHeader.trim());
      return (
        (refUrl.protocol === "http:" || refUrl.protocol === "https:") &&
        refUrl.origin === expectedOrigin
      );
    } catch {
      return false;
    }
  }

  return false;
}

/**
 * Streams and bounds request bodies so oversized payloads fail with HTTP 413
 * without buffering unbounded data into Node.js memory.
 */
export async function readBoundedRequestBody(
  req: Request,
  maxBytes: number
): Promise<
  { ok: true; body: string } | { ok: false; response: NextResponse }
> {
  const rawContentLength = req.headers.get("content-length");
  if (rawContentLength !== null) {
    if (!/^\d+$/.test(rawContentLength.trim())) {
      return {
        ok: false,
        response: buildBffErrorResponse(
          400,
          "BAD_REQUEST",
          "Invalid Content-Length header."
        ),
      };
    }
    const declaredBytes = Number.parseInt(rawContentLength.trim(), 10);
    if (declaredBytes > maxBytes) {
      return {
        ok: false,
        response: buildBffErrorResponse(
          413,
          "PAYLOAD_TOO_LARGE",
          `Request body exceeds maximum allowed size of ${maxBytes} bytes.`
        ),
      };
    }
  }

  if (!req.body) {
    return { ok: true, body: "" };
  }

  const reader = req.body.getReader();
  const chunks: Uint8Array[] = [];
  let totalBytes = 0;

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      if (!value || value.byteLength === 0) continue;

      totalBytes += value.byteLength;
      if (totalBytes > maxBytes) {
        await reader.cancel().catch(() => {});
        return {
          ok: false,
          response: buildBffErrorResponse(
            413,
            "PAYLOAD_TOO_LARGE",
            `Request body exceeds maximum allowed size of ${maxBytes} bytes.`
          ),
        };
      }
      chunks.push(value);
    }
  } catch {
    return {
      ok: false,
      response: buildBffErrorResponse(
        400,
        "BAD_REQUEST",
        "Failed to read request body."
      ),
    };
  } finally {
    reader.releaseLock();
  }

  const combined = new Uint8Array(totalBytes);
  let offset = 0;
  for (const chunk of chunks) {
    combined.set(chunk, offset);
    offset += chunk.byteLength;
  }

  try {
    const body = new TextDecoder("utf-8", { fatal: true }).decode(combined);
    return { ok: true, body };
  } catch {
    return {
      ok: false,
      response: buildBffErrorResponse(
        400,
        "BAD_REQUEST",
        "Request body must be valid UTF-8."
      ),
    };
  }
}

export async function enforceRateLimit(
  req: Request,
  opts: { bucket: string; maxRequests: number; windowSec: number },
  config: BffConfig = getBffConfig()
): Promise<NextResponse | null> {
  const clientIp = extractClientIp(req, config.trustProxy);
  let rl: RateLimitResult;
  try {
    rl = await checkRateLimit({
      redisUrl: config.redisUrl,
      ip: clientIp,
      bucket: opts.bucket,
      maxRequests: opts.maxRequests,
      windowSec: opts.windowSec,
    });
  } catch {
    if (process.env.NODE_ENV === "production") {
      return buildBffErrorResponse(
        503,
        "DEPENDENCY_UNAVAILABLE",
        "Rate limiter dependency unavailable."
      );
    }
    rl = checkInMemoryRateLimit({
      ip: clientIp,
      bucket: opts.bucket,
      maxRequests: opts.maxRequests,
      windowSec: opts.windowSec,
    });
  }

  if (!rl.allowed) {
    return buildBffErrorResponse(
      429,
      "RATE_LIMITED",
      `Rate limit exceeded for ${opts.bucket}. Retry in ${rl.retryAfterSec}s.`,
      [],
      { "Retry-After": String(rl.retryAfterSec) }
    );
  }

  return null;
}

/**
 * Enforces operator session authentication on read Route Handlers:
 * - In production (NODE_ENV=production): always requires a valid evalgate_session cookie.
 * - In non-production dev: allows local browsing when EVALGATE_DASHBOARD_SECRET is unset
 *   or EVALGATE_ALLOW_DEMO_MUTATIONS=true, while honoring a valid cookie when present.
 */
export function guardRead(req: Request): NextResponse | null {
  const config = getBffConfig();
  if (
    verifyOperatorSessionCookie(
      req.headers.get("cookie"),
      config.dashboardSecret
    )
  ) {
    return null;
  }
  if (!isDashboardAuthRequired(config)) {
    return null;
  }
  return buildBffErrorResponse(
    401,
    "UNAUTHORIZED",
    "Signed operator session cookie is required."
  );
}

/**
 * Enforces SECURITY.md BFF guardrails on mutating Route Handlers:
 * 1. Strict same-origin Origin / Referer validation against FRONTEND_BASE_URL
 * 2. Signed HTTP-only operator cookie (EVALGATE_DASHBOARD_SECRET), with non-prod demo opt-in
 * 3. Redis per-IP sliding-window rate limiting (fail-closed in production)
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

  return enforceRateLimit(req, opts, config);
}

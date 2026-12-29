import { NextResponse, type NextRequest } from "next/server";
import { buildBffErrorResponse, getBffConfig } from "@/lib/bff/config";
import {
  enforceRateLimit,
  isSameOriginMutation,
  isUsableDashboardSecret,
  readBoundedRequestBody,
  setOperatorSessionCookie,
  verifyOperatorPassphrase,
} from "@/lib/bff/guards";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const MAX_LOGIN_BODY_BYTES = 4 * 1024;

export async function POST(req: NextRequest) {
  const config = getBffConfig();

  if (!isSameOriginMutation(req, config.frontendBaseUrl)) {
    return buildBffErrorResponse(
      403,
      "FORBIDDEN",
      "Cross-origin or missing Origin/Referer header rejected."
    );
  }

  const limited = await enforceRateLimit(
    req,
    { bucket: "auth_login", maxRequests: 10, windowSec: 60 },
    config
  );
  if (limited) return limited;

  if (!isUsableDashboardSecret(config.dashboardSecret)) {
    return buildBffErrorResponse(
      503,
      "DEPENDENCY_UNAVAILABLE",
      "Operator authentication is not configured (set EVALGATE_DASHBOARD_SECRET)."
    );
  }

  const bodyResult = await readBoundedRequestBody(req, MAX_LOGIN_BODY_BYTES);
  if (!bodyResult.ok) return bodyResult.response;

  let passphrase = "";
  try {
    const parsed = JSON.parse(bodyResult.body) as { passphrase?: unknown };
    if (typeof parsed.passphrase === "string") {
      passphrase = parsed.passphrase;
    }
  } catch {
    return buildBffErrorResponse(400, "BAD_REQUEST", "Invalid JSON payload.");
  }

  if (!passphrase || !verifyOperatorPassphrase(passphrase, config.dashboardSecret)) {
    return buildBffErrorResponse(
      401,
      "UNAUTHORIZED",
      "Invalid operator passphrase."
    );
  }

  const res = NextResponse.json(
    { authenticated: true, subject: "operator" },
    {
      status: 200,
      headers: {
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
      },
    }
  );
  setOperatorSessionCookie(res, "operator", config.dashboardSecret);
  return res;
}

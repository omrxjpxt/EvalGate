import { NextResponse, type NextRequest } from "next/server";
import { buildBffErrorResponse, getBffConfig } from "@/lib/bff/config";
import {
  clearOperatorSessionCookie,
  isDashboardAuthRequired,
  isSameOriginMutation,
} from "@/lib/bff/guards";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function POST(req: NextRequest) {
  const config = getBffConfig();

  if (!isSameOriginMutation(req, config.frontendBaseUrl)) {
    return buildBffErrorResponse(
      403,
      "FORBIDDEN",
      "Cross-origin or missing Origin/Referer header rejected."
    );
  }

  const res = NextResponse.json(
    { authenticated: false, required: isDashboardAuthRequired(config) },
    {
      status: 200,
      headers: {
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
      },
    }
  );
  clearOperatorSessionCookie(res);
  return res;
}

import { NextResponse, type NextRequest } from "next/server";
import { getOperatorSessionStatus } from "@/lib/bff/guards";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function GET(req: NextRequest) {
  const status = getOperatorSessionStatus(req.headers.get("cookie"));
  return NextResponse.json(status, {
    status: 200,
    headers: {
      "Cache-Control": "no-store",
      "X-Content-Type-Options": "nosniff",
    },
  });
}

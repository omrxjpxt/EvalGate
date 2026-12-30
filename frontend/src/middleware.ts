import { NextResponse, type NextRequest } from "next/server";
import { isValidProjectSlug } from "@/lib/path-safety";

export const URL_PROJECT_HEADER = "x-evalgate-url-project";

export function middleware(request: NextRequest) {
  const requestHeaders = new Headers(request.headers);
  // Always strip any client-supplied header before setting from validated query param.
  requestHeaders.delete(URL_PROJECT_HEADER);

  const queryProject = request.nextUrl.searchParams.get("project")?.trim();
  if (queryProject && isValidProjectSlug(queryProject)) {
    requestHeaders.set(URL_PROJECT_HEADER, queryProject);
  }

  return NextResponse.next({
    request: { headers: requestHeaders },
  });
}

export const config = {
  matcher: ["/((?!api/|_next/static|_next/image|favicon\\.ico|icon\\.svg).*)"],
};

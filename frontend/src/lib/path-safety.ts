const RESOURCE_ID_RE = /^[A-Za-z0-9](?:[A-Za-z0-9._-]{0,126}[A-Za-z0-9])?$/;

/**
 * Validates dynamic [id] / [slug] route segments (UUIDs, run slugs, suite slugs).
 * Rejects path traversal tokens (".", ".."), encoded octets ("%"), slashes,
 * backslashes, query/fragment delimiters, whitespace, and control characters.
 */
export function isValidResourceId(value: string): boolean {
  if (typeof value !== "string" || value.length === 0 || value.length > 128) {
    return false;
  }
  if (value.includes("..")) {
    return false;
  }
  return RESOURCE_ID_RE.test(value);
}

/**
 * Validates project slugs such as "acme/codebase-ai" (1 or 2 safe segments).
 */
export function isValidProjectSlug(value: string): boolean {
  if (typeof value !== "string" || value.length === 0 || value.length > 200) {
    return false;
  }
  if (value.includes("..")) {
    return false;
  }
  const parts = value.split("/");
  if (parts.length < 1 || parts.length > 2) {
    return false;
  }
  return parts.every((part) => isValidResourceId(part));
}

/**
 * Ensures configured HTTP(S) base URLs cannot smuggle javascript:/data: schemes
 * or embedded credentials into server fetches or rendered Markdown links.
 */
export function sanitizeHttpOriginUrl(
  raw: string | undefined,
  fallback = "http://localhost:3000"
): string {
  const candidate = (raw || "").trim();
  if (!candidate) return fallback;
  try {
    const parsed = new URL(candidate);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
      return fallback;
    }
    if (!parsed.origin || parsed.origin === "null") {
      return fallback;
    }
    if (parsed.username || parsed.password) {
      return fallback;
    }
    const cleanPath = parsed.pathname.replace(/\/+$/, "");
    return cleanPath && cleanPath !== "/"
      ? `${parsed.origin}${cleanPath}`
      : parsed.origin;
  } catch {
    return fallback;
  }
}

export function buildRunHref(runId: string, caseId?: string): string {
  if (!isValidResourceId(runId)) {
    return "/";
  }
  const base = `/runs/${encodeURIComponent(runId)}`;
  if (caseId && isValidResourceId(caseId)) {
    return `${base}?case=${encodeURIComponent(caseId)}`;
  }
  return base;
}

export function buildSuiteCaseHref(caseId: string): string {
  if (!isValidResourceId(caseId)) {
    return "/suites";
  }
  return `/suites?case=${encodeURIComponent(caseId)}`;
}

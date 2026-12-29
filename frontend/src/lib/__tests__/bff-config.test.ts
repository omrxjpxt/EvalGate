import assert from "node:assert/strict";
import test from "node:test";
import {
  redactSecrets,
  resolveSafeUpstreamUrl,
  type BffConfig,
} from "../bff/config";
import { isValidProjectSlug, isValidResourceId } from "../path-safety";

test("redactSecrets scrubs headers, query params, tokens, DSNs, PEMs, and config secrets", () => {
  const bearerTok = `tok_${"A".repeat(20)}`;
  const googleTok = `AIza${"B".repeat(35)}`;
  const openaiTok = `sk-${"C".repeat(30)}`;
  const ghTok = `ghp_${"D".repeat(24)}`;
  const ghPat = `github_pat_${"E".repeat(24)}`;
  const egTok = `eg_live_${"F".repeat(16)}`;
  const apiKey = `eg_live_cfg_${"G".repeat(16)}`;
  const dashSecret = `dash_secret_${"H".repeat(20)}`;

  const cfg: BffConfig = {
    apiUrl: "http://127.0.0.1:8000",
    apiKey,
    projectSlug: "acme/codebase-ai",
    suiteSlug: "codebase-ai-core",
    dashboardSecret: dashSecret,
    allowDemoMutations: false,
    trustProxy: false,
    frontendBaseUrl: "http://localhost:3000",
    redisUrl: "redis://:redisSecret99@localhost:6379/0",
  };

  const sample = [
    `Authorization: Bearer ${bearerTok}`,
    `x-api-key: ${apiKey}`,
    `x-goog-api-key=${googleTok}`,
    `https://api.example.com/v1?key=${openaiTok}&access_token=${ghTok}`,
    `pat=${ghPat} eg=${egTok} dash=${dashSecret}`,
    "postgresql+asyncpg://user:pgSecret42@db:5432/evalgate",
    "redis://:redisSecret99@cache:6379/0",
    "-----BEGIN PRIVATE KEY-----\nabcdef\n-----END PRIVATE KEY-----",
  ].join(" ");

  const scrubbed = redactSecrets(sample, cfg);
  for (const needle of [
    bearerTok,
    googleTok,
    openaiTok,
    ghTok,
    ghPat,
    egTok,
    apiKey,
    dashSecret,
    "pgSecret42",
    "redisSecret99",
    "abcdef",
  ]) {
    assert.equal(scrubbed.includes(needle), false, `secret leaked: ${needle.slice(0, 6)}`);
  }
});

test("isValidResourceId and isValidProjectSlug enforce strict patterns", () => {
  assert.equal(isValidResourceId("run-pr-42"), true);
  assert.equal(isValidResourceId("a3c888b3-5ff0-4b0f-90c4-6f8b9e71dce7"), true);
  assert.equal(isValidResourceId(".."), false);
  assert.equal(isValidResourceId("run/../etc"), false);
  assert.equal(isValidResourceId("run%2e%2e"), false);
  assert.equal(isValidResourceId(""), false);

  assert.equal(isValidProjectSlug("acme/codebase-ai"), true);
  assert.equal(isValidProjectSlug("omrxjpxt/evalgate-live-gemini"), true);
  assert.equal(isValidProjectSlug("Acme/Repo"), false);
  assert.equal(isValidProjectSlug("acme/../other"), false);
  assert.equal(isValidProjectSlug("single-segment"), false);
});

test("resolveSafeUpstreamUrl blocks traversal, encoding tricks, and origin swaps", () => {
  const ok = resolveSafeUpstreamUrl("http://127.0.0.1:8000", "api/v1/runs?limit=10");
  assert.equal(ok?.toString(), "http://127.0.0.1:8000/api/v1/runs?limit=10");

  assert.equal(resolveSafeUpstreamUrl("http://127.0.0.1:8000", "api/v1/../health"), null);
  assert.equal(resolveSafeUpstreamUrl("http://127.0.0.1:8000", "api/v1/%2e%2e/health"), null);
  assert.equal(resolveSafeUpstreamUrl("http://127.0.0.1:8000", "api/v1/runs\\evil"), null);
  assert.equal(resolveSafeUpstreamUrl("http://127.0.0.1:8000", "https://evil.example/api/v1/runs"), null);
  assert.equal(resolveSafeUpstreamUrl("http://127.0.0.1:8000", "healthz"), null);
});

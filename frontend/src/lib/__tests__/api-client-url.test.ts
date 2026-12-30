import assert from "node:assert/strict";
import test from "node:test";
import { withActiveProjectQuery } from "../api-client";

test("withActiveProjectQuery appends valid explicit project slug and preserves existing params", () => {
  assert.equal(
    withActiveProjectQuery("/api/runs", "omrxjpxt/evalgate-live-gemini"),
    "/api/runs?project=omrxjpxt%2Fevalgate-live-gemini"
  );
  assert.equal(
    withActiveProjectQuery("/api/runs?limit=50", "acme/codebase-ai"),
    "/api/runs?limit=50&project=acme%2Fcodebase-ai"
  );
  assert.equal(
    withActiveProjectQuery("/api/policies", "INVALID/../SLUG"),
    "/api/policies"
  );
});

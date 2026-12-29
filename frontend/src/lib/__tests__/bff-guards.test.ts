import assert from "node:assert/strict";
import test from "node:test";
import {
  SESSION_COOKIE_NAME,
  extractClientIp,
  isSameOriginMutation,
  parseVerifiedSessionSubject,
  signOperatorSessionToken,
  verifyOperatorSessionCookie,
} from "../bff/guards";

test("extractClientIp ignores proxy headers unless trustProxy is enabled", () => {
  const req = new Request("http://localhost:3000/api/runs", {
    headers: {
      "x-forwarded-for": "203.0.113.10, 198.51.100.7",
      "x-real-ip": "192.0.2.5",
    },
  });

  assert.equal(extractClientIp(req, false), "127.0.0.1");
  // Rightmost valid entry is appended by the outermost trusted reverse proxy.
  assert.equal(extractClientIp(req, true), "198.51.100.7");

  const mappedReq = new Request("http://localhost:3000/api/runs", {
    headers: { "x-forwarded-for": "not-an-ip, ::ffff:192.0.2.99" },
  });
  assert.equal(extractClientIp(mappedReq, true), "192.0.2.99");
});

test("isSameOriginMutation validates Origin, Referer, and Sec-Fetch-Site strictly", () => {
  const base = "http://localhost:3000";

  assert.equal(
    isSameOriginMutation(
      new Request(`${base}/api/runs`, {
        method: "POST",
        headers: { origin: base, "sec-fetch-site": "same-origin" },
      }),
      base
    ),
    true
  );
  assert.equal(
    isSameOriginMutation(
      new Request(`${base}/api/runs`, {
        method: "POST",
        headers: { referer: `${base}/policies` },
      }),
      base
    ),
    true
  );
  assert.equal(
    isSameOriginMutation(
      new Request(`${base}/api/runs`, {
        method: "POST",
        headers: { origin: base, "sec-fetch-site": "cross-site" },
      }),
      base
    ),
    false
  );
  assert.equal(
    isSameOriginMutation(
      new Request(`${base}/api/runs`, {
        method: "POST",
        headers: { origin: "https://evil.example" },
      }),
      base
    ),
    false
  );
  // Missing Origin and Referer fails closed.
  assert.equal(
    isSameOriginMutation(new Request(`${base}/api/runs`, { method: "POST" }), base),
    false
  );
  // Empty Origin header must NOT fall back to Referer.
  assert.equal(
    isSameOriginMutation(
      new Request(`${base}/api/runs`, {
        method: "POST",
        headers: { origin: "", referer: `${base}/` },
      }),
      base
    ),
    false
  );
});

test("operator session token sign and verify round-trip rejects tampering and expiry", () => {
  const secret = `test_session_secret_${"S".repeat(24)}`;
  const token = signOperatorSessionToken("operator", secret, 60);
  const cookie = `${SESSION_COOKIE_NAME}=${token}`;

  assert.equal(verifyOperatorSessionCookie(cookie, secret), true);
  assert.equal(parseVerifiedSessionSubject(cookie, secret), "operator");
  assert.equal(verifyOperatorSessionCookie(cookie, `${secret}_wrong`), false);

  const [payloadB64, sigHex] = token.split(".");
  const tamperedSig = `${sigHex.slice(0, -1)}${sigHex.endsWith("0") ? "1" : "0"}`;
  assert.equal(
    verifyOperatorSessionCookie(`${SESSION_COOKIE_NAME}=${payloadB64}.${tamperedSig}`, secret),
    false
  );

  const expiredPayload = Buffer.from(
    JSON.stringify({ sub: "operator", exp: Date.now() - 10_000 }),
    "utf8"
  ).toString("base64url");
  assert.equal(
    verifyOperatorSessionCookie(`${SESSION_COOKIE_NAME}=${expiredPayload}.${sigHex}`, secret),
    false
  );
});

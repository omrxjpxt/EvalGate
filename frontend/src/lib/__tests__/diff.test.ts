import assert from "node:assert/strict";
import test from "node:test";
import {
  computeLineDiff,
  computeSideBySideDiffFromLines,
  prettyFormatIfJson,
} from "../diff";

test("prettyFormatIfJson formats objects and arrays and leaves non-JSON verbatim", () => {
  assert.equal(
    prettyFormatIfJson('{"a":1,"b":[2,3]}'),
    '{\n  "a": 1,\n  "b": [\n    2,\n    3\n  ]\n}'
  );
  assert.equal(prettyFormatIfJson("[1,2]"), "[\n  1,\n  2\n]");
  assert.equal(prettyFormatIfJson("plain prose response"), "plain prose response");
  assert.equal(prettyFormatIfJson("{not valid json"), "{not valid json");
  assert.equal(prettyFormatIfJson("123"), "123");
});

test("formatted and minified equivalent JSON produce zero diff changes", () => {
  const minified = '{"answer":"ok","citations":[{"file_path":"src/auth.ts","line_range":[1,5]}]}';
  const formatted = JSON.stringify(JSON.parse(minified), null, 2);

  const lines = computeLineDiff(
    prettyFormatIfJson(minified),
    prettyFormatIfJson(formatted)
  );
  assert.ok(lines.length > 0);
  assert.ok(lines.every((l) => l.kind === "same"));

  const rows = computeSideBySideDiffFromLines(lines);
  assert.equal(rows.length, lines.length);
  assert.ok(rows.every((r) => r.kind === "same"));
});

test("computeSideBySideDiffFromLines aligns modified, removed, and added hunks", () => {
  const left = prettyFormatIfJson('{"status":"pass","score":5,"oldField":true}');
  const right = prettyFormatIfJson('{"status":"fail","score":2,"newField":true}');
  const rows = computeSideBySideDiffFromLines(computeLineDiff(left, right));

  assert.ok(rows.some((r) => r.kind === "same" && r.left?.text === "{"));
  assert.ok(
    rows.some(
      (r) =>
        r.kind === "modified" &&
        r.left?.text.includes('"pass"') &&
        r.right?.text.includes('"fail"')
    )
  );
  assert.ok(rows.some((r) => r.kind === "same" && r.right?.text === "}"));
});

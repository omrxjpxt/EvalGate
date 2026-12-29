export type DiffLineKind = "same" | "removed" | "added";

export interface DiffLine {
  kind: DiffLineKind;
  text: string;
  baselineLineNo: number | null;
  candidateLineNo: number | null;
}

const MAX_LCS_CELLS = 250_000;

/**
 * Deterministic LCS line-level diff between baseline and candidate outputs.
 * Keeps side-by-side inspection clean and legible for JSON and text answers.
 */
export function computeLineDiff(
  baselineText: string,
  candidateText: string
): DiffLine[] {
  const a = baselineText.split("\n");
  const b = candidateText.split("\n");
  const m = a.length;
  const n = b.length;

  // Guard against quadratic memory/CPU exhaustion on unusually large outputs
  if (m * n > MAX_LCS_CELLS) {
    const lines: DiffLine[] = [];
    const maxLen = Math.max(m, n);
    let baseNo = 1;
    let candNo = 1;
    for (let k = 0; k < maxLen; k++) {
      const hasA = k < m;
      const hasB = k < n;
      if (hasA && hasB && a[k] === b[k]) {
        lines.push({
          kind: "same",
          text: a[k],
          baselineLineNo: baseNo++,
          candidateLineNo: candNo++,
        });
      } else {
        if (hasA) {
          lines.push({
            kind: "removed",
            text: a[k],
            baselineLineNo: baseNo++,
            candidateLineNo: null,
          });
        }
        if (hasB) {
          lines.push({
            kind: "added",
            text: b[k],
            baselineLineNo: null,
            candidateLineNo: candNo++,
          });
        }
      }
    }
    return lines;
  }

  // Build DP table
  const dp: number[][] = Array.from({ length: m + 1 }, () =>
    new Array<number>(n + 1).fill(0)
  );

  for (let i = m - 1; i >= 0; i--) {
    for (let j = n - 1; j >= 0; j--) {
      if (a[i] === b[j]) {
        dp[i][j] = dp[i + 1][j + 1] + 1;
      } else {
        dp[i][j] = Math.max(dp[i + 1][j], dp[i][j + 1]);
      }
    }
  }

  const lines: DiffLine[] = [];
  let i = 0;
  let j = 0;
  let baseNo = 1;
  let candNo = 1;

  while (i < m && j < n) {
    if (a[i] === b[j]) {
      lines.push({
        kind: "same",
        text: a[i],
        baselineLineNo: baseNo++,
        candidateLineNo: candNo++,
      });
      i++;
      j++;
    } else if (dp[i + 1][j] >= dp[i][j + 1]) {
      lines.push({
        kind: "removed",
        text: a[i],
        baselineLineNo: baseNo++,
        candidateLineNo: null,
      });
      i++;
    } else {
      lines.push({
        kind: "added",
        text: b[j],
        baselineLineNo: null,
        candidateLineNo: candNo++,
      });
      j++;
    }
  }

  while (i < m) {
    lines.push({
      kind: "removed",
      text: a[i],
      baselineLineNo: baseNo++,
      candidateLineNo: null,
    });
    i++;
  }

  while (j < n) {
    lines.push({
      kind: "added",
      text: b[j],
      baselineLineNo: null,
      candidateLineNo: candNo++,
    });
    j++;
  }

  return lines;
}

export type SideBySideRowKind = "same" | "modified" | "removed" | "added";

export interface SideBySideCell {
  lineNo: number;
  text: string;
}

export interface SideBySideDiffRow {
  kind: SideBySideRowKind;
  left: SideBySideCell | null;
  right: SideBySideCell | null;
}

function bigramSimilarity(a: string, b: string): number {
  const x = a.trim();
  const y = b.trim();
  if (x === y) return 1;
  if (x.length === 0 && y.length === 0) return 0.5;
  if (x.length < 2 || y.length < 2) return 0;

  const counts = new Map<string, number>();
  for (let i = 0; i < x.length - 1; i++) {
    const bg = x.slice(i, i + 2);
    counts.set(bg, (counts.get(bg) ?? 0) + 1);
  }

  let overlap = 0;
  for (let j = 0; j < y.length - 1; j++) {
    const bg = y.slice(j, j + 2);
    const prev = counts.get(bg) ?? 0;
    if (prev > 0) {
      overlap++;
      counts.set(bg, prev - 1);
    }
  }

  return (2 * overlap) / (x.length - 1 + (y.length - 1));
}

function alignHunk(
  removed: SideBySideCell[],
  added: SideBySideCell[]
): SideBySideDiffRow[] {
  const rLen = removed.length;
  const aLen = added.length;

  if (rLen === 0) {
    return added.map((cell) => ({ kind: "added", left: null, right: cell }));
  }
  if (aLen === 0) {
    return removed.map((cell) => ({ kind: "removed", left: cell, right: null }));
  }
  if (rLen === 1 && aLen === 1) {
    return [{ kind: "modified", left: removed[0], right: added[0] }];
  }

  // Fallback to linear index pairing for unusually large hunks
  if (rLen * aLen > 2500) {
    const rows: SideBySideDiffRow[] = [];
    const maxLen = Math.max(rLen, aLen);
    for (let k = 0; k < maxLen; k++) {
      const left = removed[k] ?? null;
      const right = added[k] ?? null;
      rows.push({
        kind: left && right ? "modified" : left ? "removed" : "added",
        left,
        right,
      });
    }
    return rows;
  }

  const dp: number[][] = Array.from({ length: rLen + 1 }, () =>
    new Array<number>(aLen + 1).fill(0)
  );
  const simGrid: number[][] = Array.from({ length: rLen }, (_, i) =>
    Array.from({ length: aLen }, (_, j) => {
      const sim = bigramSimilarity(removed[i].text, added[j].text);
      return sim >= 0.22 ? sim : -0.15;
    })
  );

  for (let i = rLen - 1; i >= 0; i--) {
    for (let j = aLen - 1; j >= 0; j--) {
      const pair = simGrid[i][j] + dp[i + 1][j + 1];
      const skipRem = dp[i + 1][j];
      const skipAdd = dp[i][j + 1];
      dp[i][j] = Math.max(pair, skipRem, skipAdd);
    }
  }

  const rows: SideBySideDiffRow[] = [];
  let i = 0;
  let j = 0;
  while (i < rLen && j < aLen) {
    const pair = simGrid[i][j] + dp[i + 1][j + 1];
    const skipRem = dp[i + 1][j];
    const skipAdd = dp[i][j + 1];
    if (pair >= skipRem && pair >= skipAdd && simGrid[i][j] > 0) {
      rows.push({ kind: "modified", left: removed[i], right: added[j] });
      i++;
      j++;
    } else if (skipRem >= skipAdd) {
      rows.push({ kind: "removed", left: removed[i], right: null });
      i++;
    } else {
      rows.push({ kind: "added", left: null, right: added[j] });
      j++;
    }
  }
  while (i < rLen) {
    rows.push({ kind: "removed", left: removed[i], right: null });
    i++;
  }
  while (j < aLen) {
    rows.push({ kind: "added", left: null, right: added[j] });
    j++;
  }
  return rows;
}

/**
 * Pretty-print valid JSON object/array outputs before line-level diffing so
 * minified vs formatted JSON payloads compare cleanly.
 */
export function prettyFormatIfJson(text: string): string {
  const trimmed = text.trim();
  if (!trimmed || (trimmed[0] !== "{" && trimmed[0] !== "[")) {
    return text;
  }
  try {
    const parsed: unknown = JSON.parse(trimmed);
    if (parsed && typeof parsed === "object") {
      return JSON.stringify(parsed, null, 2);
    }
  } catch {
    // Non-JSON prose or malformed output stays verbatim.
  }
  return text;
}

/**
 * Aligns precomputed line-level diff hunks into synchronized side-by-side rows.
 */
export function computeSideBySideDiffFromLines(
  diffLines: DiffLine[]
): SideBySideDiffRow[] {
  const rows: SideBySideDiffRow[] = [];

  let idx = 0;
  while (idx < diffLines.length) {
    const line = diffLines[idx];
    if (line.kind === "same") {
      rows.push({
        kind: "same",
        left: { lineNo: line.baselineLineNo ?? 1, text: line.text },
        right: { lineNo: line.candidateLineNo ?? 1, text: line.text },
      });
      idx++;
      continue;
    }

    const removed: SideBySideCell[] = [];
    const added: SideBySideCell[] = [];
    while (idx < diffLines.length && diffLines[idx].kind !== "same") {
      const curr = diffLines[idx];
      if (curr.kind === "removed") {
        removed.push({ lineNo: curr.baselineLineNo ?? 1, text: curr.text });
      } else {
        added.push({ lineNo: curr.candidateLineNo ?? 1, text: curr.text });
      }
      idx++;
    }

    rows.push(...alignHunk(removed, added));
  }

  return rows;
}

/**
 * Aligns line-level diff hunks into synchronized side-by-side rows so
 * baseline and candidate edits stay vertically aligned across panes.
 */
export function computeSideBySideDiff(
  baselineText: string,
  candidateText: string
): SideBySideDiffRow[] {
  return computeSideBySideDiffFromLines(
    computeLineDiff(baselineText, candidateText)
  );
}

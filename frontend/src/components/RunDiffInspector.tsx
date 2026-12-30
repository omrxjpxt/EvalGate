"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { AnimatePresence, motion } from "framer-motion";
import {
  EASE_APPLE,
  LivePulseDot,
  SPRING_SNAPPY,
} from "@/lib/motion";
import { fetchRunDetailBff, withActiveProjectQuery } from "@/lib/api-client";
import { isValidResourceId } from "@/lib/path-safety";
import type {
  CaseComparison,
  CaseOutcomeTick,
  EvalRun,
} from "@/lib/types";
import {
  computeLineDiff,
  computeSideBySideDiffFromLines,
  prettyFormatIfJson,
} from "@/lib/diff";
import { StatusPill } from "./StatusPill";
import { CaseBarcode } from "./CaseBarcode";
import { useEvalContext } from "./EvalContext";
import {
  CheckIcon,
  ChevronLeftIcon,
  ChevronRightIcon,
  CopyIcon,
} from "./icons";

function hasRealSchemaErrors(comp: CaseComparison): boolean {
  if (comp.candidate.schemaErrors.length === 0) return false;
  if (
    comp.candidate.providerError &&
    comp.candidate.schemaErrors.every(
      (err) => err.actual === "provider failure"
    )
  ) {
    return false;
  }
  return true;
}

type DiffFilterTab = "all" | "regressed" | "improved" | "failed";

function formatSigned(val: number, unit: string, decimals = 0): string {
  const sign = val > 0 ? "+" : val < 0 ? "−" : "";
  return `${sign}${Math.abs(val).toFixed(decimals)}${unit}`;
}

function applyTickToTrack(
  track: CaseOutcomeTick[],
  totalCases: number,
  latestTick?: CaseOutcomeTick
): CaseOutcomeTick[] {
  const base = [...track];
  for (let i = base.length; i < totalCases; i++) {
    base.push({
      caseId: `TC-${String(i + 1).padStart(3, "0")}`,
      title: "Pending evaluation",
      status: "PENDING",
    });
  }
  if (!latestTick) return base;
  const idx = base.findIndex((t) => t.caseId === latestTick.caseId);
  if (idx >= 0) {
    base[idx] = latestTick;
    return base;
  }
  const pendingIdx = base.findIndex((t) => t.status === "PENDING");
  if (pendingIdx >= 0) {
    base[pendingIdx] = latestTick;
    return base;
  }
  return [...base, latestTick];
}

export function RunDiffInspector({
  run: initialRun,
  outcomeTrack: initialOutcomeTrack,
  comparisons: initialComparisons,
  p95LatencyCeilingMs = 1000,
  initialCaseId,
}: {
  run: EvalRun;
  outcomeTrack: CaseOutcomeTick[];
  comparisons: CaseComparison[];
  p95LatencyCeilingMs?: number;
  initialCaseId?: string;
}) {
  const router = useRouter();
  const evalCtx = useEvalContext();

  const [run, setRun] = useState<EvalRun>(initialRun);
  const [outcomeTrack, setOutcomeTrack] =
    useState<CaseOutcomeTick[]>(initialOutcomeTrack);
  const [comparisons, setComparisons] =
    useState<CaseComparison[]>(initialComparisons);

  useEffect(() => {
    setRun(initialRun);
    setOutcomeTrack(initialOutcomeTrack);
    setComparisons(initialComparisons);
  }, [initialRun, initialOutcomeTrack, initialComparisons]);

  // Sync live updates from EvalContext when run was triggered in the same session.
  const contextRun = evalCtx?.runs.find((r) => r.id === initialRun.id);
  const prevContextVerdictRef = useRef(contextRun?.verdict ?? initialRun.verdict);
  useEffect(() => {
    if (!contextRun) return;
    setRun(contextRun);
    if (contextRun.outcomeTrack && contextRun.outcomeTrack.length > 0) {
      setOutcomeTrack(contextRun.outcomeTrack);
    }
    const prevV = prevContextVerdictRef.current;
    prevContextVerdictRef.current = contextRun.verdict;
    if (prevV === "RUNNING" && contextRun.verdict !== "RUNNING") {
      void fetchRunDetailBff(contextRun.id)
        .then((detail) => {
          setRun(detail.run);
          setOutcomeTrack(detail.outcomeTrack);
          setComparisons(detail.comparisons);
        })
        .catch(() => {});
    }
  }, [contextRun]);

  // Direct SSE listener when opening a RUNNING run detail route directly.
  useEffect(() => {
    if (
      run.verdict !== "RUNNING" ||
      typeof EventSource === "undefined" ||
      !isValidResourceId(initialRun.id)
    ) {
      return;
    }

    let activeEs: EventSource | null = null;
    let retryTimer: ReturnType<typeof setTimeout> | null = null;
    let detailTimer: ReturnType<typeof setTimeout> | null = null;
    let lastDetailFetchAt = 0;
    let cancelled = false;
    let attempts = 0;

    const scheduleDetailRefresh = () => {
      if (cancelled || detailTimer) return;
      const elapsed = Date.now() - lastDetailFetchAt;
      const waitMs = elapsed >= 1000 ? 80 : 1000 - elapsed;
      detailTimer = setTimeout(() => {
        detailTimer = null;
        if (cancelled) return;
        lastDetailFetchAt = Date.now();
        void fetchRunDetailBff(initialRun.id)
          .then((detail) => {
            if (cancelled) return;
            setRun(detail.run);
            setOutcomeTrack(detail.outcomeTrack);
            setComparisons(detail.comparisons);
          })
          .catch(() => {});
      }, waitMs);
    };

    const connect = () => {
      if (cancelled) return;
      const es = new EventSource(
        withActiveProjectQuery(`/api/runs/${encodeURIComponent(initialRun.id)}/stream`)
      );
      activeEs = es;

      es.addEventListener("progress", (ev: MessageEvent<string>) => {
        attempts = 0;
        try {
          const data = JSON.parse(ev.data) as {
            evaluatedCases?: number;
            passedCases?: number;
            totalCases?: number;
            completedAt?: string;
            latestTick?: CaseOutcomeTick;
          };
          setRun((prev) => {
            const total = data.totalCases ?? prev.totalCases;
            const evaluated = data.evaluatedCases ?? 0;
            const passed = data.passedCases ?? prev.passedCases;
            return {
              ...prev,
              totalCases: total,
              passedCases: passed,
              passRate:
                evaluated > 0
                  ? Number(((passed / evaluated) * 100).toFixed(1))
                  : prev.passRate,
              completedAt: data.completedAt ?? prev.completedAt,
            };
          });
          setOutcomeTrack((prev) =>
            applyTickToTrack(
              prev,
              data.totalCases ?? initialRun.totalCases,
              data.latestTick
            )
          );
          if (data.latestTick) {
            scheduleDetailRefresh();
          }
        } catch {
          // Ignore malformed event.
        }
      });

      const handleDone = () => {
        es.close();
        if (retryTimer) {
          clearTimeout(retryTimer);
          retryTimer = null;
        }
        if (detailTimer) {
          clearTimeout(detailTimer);
          detailTimer = null;
        }
        void fetchRunDetailBff(initialRun.id)
          .then((detail) => {
            if (cancelled) return;
            setRun(detail.run);
            setOutcomeTrack(detail.outcomeTrack);
            setComparisons(detail.comparisons);
            router.refresh();
          })
          .catch(() => {});
      };

      es.addEventListener("completed", handleDone);
      es.addEventListener("cancelled", handleDone);
      es.onerror = () => {
        es.close();
        if (cancelled) return;
        attempts += 1;
        if (attempts <= 4) {
          const delayMs = Math.min(10_000, 1000 * 2 ** (attempts - 1));
          retryTimer = setTimeout(connect, delayMs);
        }
      };
    };

    connect();

    return () => {
      cancelled = true;
      if (retryTimer) clearTimeout(retryTimer);
      if (detailTimer) clearTimeout(detailTimer);
      activeEs?.close();
    };
  }, [initialRun.id, initialRun.totalCases, router, run.verdict]);

  const defaultCase =
    (initialCaseId
      ? comparisons.find((c) => c.caseId === initialCaseId)
      : undefined) ??
    comparisons.find((c) => c.diffStatus === "REGRESSED") ??
    comparisons.find((c) => c.candidate.verdict === "FAIL") ??
    comparisons[0];

  const [tab, setTab] = useState<DiffFilterTab>("all");
  const [query, setQuery] = useState("");
  const [schemaOnly, setSchemaOnly] = useState(false);
  const [selectedId, setSelectedId] = useState<string>(
    defaultCase?.caseId ?? ""
  );
  const [diffMode, setDiffMode] = useState<"diff" | "raw">("diff");
  const [copiedSide, setCopiedSide] = useState<"baseline" | "candidate" | null>(
    null
  );
  const copyTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const railListRef = useRef<HTMLDivElement | null>(null);
  const lastSyncedCaseIdRef = useRef<string | undefined>(initialCaseId);

  useEffect(() => {
    if (!selectedId && defaultCase?.caseId) {
      setSelectedId(defaultCase.caseId);
    }
  }, [defaultCase?.caseId, selectedId]);

  useEffect(() => {
    if (!initialCaseId) {
      lastSyncedCaseIdRef.current = undefined;
      return;
    }
    if (initialCaseId === lastSyncedCaseIdRef.current) return;
    if (comparisons.some((c) => c.caseId === initialCaseId)) {
      lastSyncedCaseIdRef.current = initialCaseId;
      setTab("all");
      setSchemaOnly(false);
      setQuery("");
      setSelectedId(initialCaseId);
    }
  }, [initialCaseId, comparisons]);

  const barcodeCases = useMemo(
    () => applyTickToTrack(outcomeTrack, run.totalCases),
    [outcomeTrack, run.totalCases]
  );

  const counts = useMemo(() => {
    return {
      all: comparisons.length,
      regressed: comparisons.filter((c) => c.diffStatus === "REGRESSED").length,
      improved: comparisons.filter((c) => c.diffStatus === "IMPROVED").length,
      failed: comparisons.filter((c) => c.candidate.verdict === "FAIL").length,
      schemaErrors: comparisons.filter(hasRealSchemaErrors).length,
      providerErrors: comparisons.filter((c) =>
        Boolean(c.candidate.providerError)
      ).length,
    };
  }, [comparisons]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return comparisons.filter((c) => {
      if (tab === "regressed" && c.diffStatus !== "REGRESSED") return false;
      if (tab === "improved" && c.diffStatus !== "IMPROVED") return false;
      if (tab === "failed" && c.candidate.verdict !== "FAIL") return false;
      if (schemaOnly && !hasRealSchemaErrors(c)) return false;

      if (!q) return true;
      return (
        c.caseId.toLowerCase().includes(q) ||
        c.title.toLowerCase().includes(q) ||
        c.category.toLowerCase().includes(q) ||
        c.prompt.toLowerCase().includes(q) ||
        c.candidate.schemaErrors.some((err) =>
          err.path.toLowerCase().includes(q)
        )
      );
    });
  }, [comparisons, tab, query, schemaOnly]);

  const activeCase =
    filtered.find((c) => c.caseId === selectedId) ?? filtered[0] ?? null;

  const activeIndex = activeCase
    ? filtered.findIndex((c) => c.caseId === activeCase.caseId)
    : -1;

  const diffLines = useMemo(() => {
    if (!activeCase || !activeCase.baseline) return [];
    return computeLineDiff(
      prettyFormatIfJson(activeCase.baseline.output),
      prettyFormatIfJson(activeCase.candidate.output)
    );
  }, [activeCase]);

  const sideBySideRows = useMemo(() => {
    if (diffLines.length === 0) return [];
    return computeSideBySideDiffFromLines(diffLines);
  }, [diffLines]);

  const handleCopy = async (side: "baseline" | "candidate", text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      if (copyTimerRef.current) clearTimeout(copyTimerRef.current);
      setCopiedSide(side);
      copyTimerRef.current = setTimeout(() => setCopiedSide(null), 1500);
    } catch {
      setCopiedSide(null);
    }
  };

  const stepCase = useCallback(
    (delta: number) => {
      if (filtered.length <= 1 || activeIndex < 0) return;
      const nextIdx = (activeIndex + delta + filtered.length) % filtered.length;
      setSelectedId(filtered[nextIdx].caseId);
    },
    [filtered, activeIndex]
  );

  useEffect(() => {
    return () => {
      if (copyTimerRef.current) clearTimeout(copyTimerRef.current);
    };
  }, []);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      if (
        document.querySelector('[role="dialog"]') ||
        (target &&
          (target.tagName === "INPUT" ||
            target.tagName === "TEXTAREA" ||
            target.tagName === "SELECT" ||
            target.isContentEditable))
      ) {
        return;
      }
      if (e.key === "j" || e.key === "]") {
        stepCase(1);
      } else if (e.key === "k" || e.key === "[") {
        stepCase(-1);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [stepCase]);

  const handleSelectBarcodeCase = (caseId: string) => {
    if (!comparisons.some((c) => c.caseId === caseId)) return;
    setTab("all");
    setSchemaOnly(false);
    setQuery("");
    setSelectedId(caseId);
  };

  useEffect(() => {
    const list = railListRef.current;
    if (!list || !selectedId) return;
    const itemEl = list.querySelector<HTMLElement>(
      `[data-case-id="${CSS.escape(selectedId)}"]`
    );
    if (!itemEl) return;
    const lr = list.getBoundingClientRect();
    const ir = itemEl.getBoundingClientRect();
    if (ir.top < lr.top) {
      list.scrollTop -= lr.top - ir.top;
    } else if (ir.bottom > lr.bottom) {
      list.scrollTop += ir.bottom - lr.bottom;
    }
  }, [selectedId]);

  const activeBaseline = activeCase?.baseline ?? null;

  return (
    <div className="wrap">
      {/* Back link */}
      <Link
        href="/"
        className="inline-flex items-center gap-1.5 text-[13px] font-medium text-[var(--mut)] hover:text-[var(--ink)] transition-colors"
      >
        <ChevronLeftIcon className="w-3.5 h-3.5" />
        <span>Back to runs</span>
      </Link>

      {/* Clean Hero Heading + Verdict Pill + Telemetry */}
      <div className="mt-3 flex flex-wrap items-center gap-3.5">
        <h1>{run.label}</h1>
        <StatusPill status={run.verdict} />
        {run.provider === "mock-deterministic" ? (
          <StatusPill status="NEUTRAL" label="MOCK" />
        ) : null}
      </div>
      <p className="m mt-2 text-[17px]">{run.title}</p>

      <div className="mt-4 flex flex-wrap items-center justify-between gap-4">
        <div className="flex flex-wrap items-center gap-1.5">
          {run.baselineSha ? (
            <>
              <code>
                {run.baselineBranch}@{run.baselineSha}
              </code>
              <span className="m">→</span>
            </>
          ) : (
            <>
              <code>No baseline ({run.baselineBranch})</code>
              <span className="m">→</span>
            </>
          )}
          <code>
            {run.branch}@{run.commitSha}
          </code>
          <code>{run.model}</code>
          <span className="m text-[12px] ml-1">Prompt / Config Variant</span>
          <code>{run.chunking}</code>
        </div>

        <div className="flex flex-wrap items-center gap-x-5 gap-y-1.5 text-[13px]">
          <span>
            <span className="m">Pass rate </span>
            <b data-kpi-metric="diff-pass-rate">{run.passRate.toFixed(1)}%</b>
            {run.passRateDelta !== null ? (
              <span
                className={`ml-1 font-semibold ${
                  run.passRateDelta < 0
                    ? "bad"
                    : run.passRateDelta > 0
                      ? "ok"
                      : "m"
                }`}
              >
                {formatSigned(run.passRateDelta, "%", 1)}
              </span>
            ) : null}
          </span>
          <span>
            <span className="m">p95 </span>
            <b data-kpi-metric="diff-p95">{run.p95LatencyMs}ms</b>
            {run.p95LatencyDeltaMs !== null ? (
              (() => {
                const outage =
                  (run.providerErrorCount ?? 0) > 0 && run.verdict === "FAIL";
                const improved = run.p95LatencyDeltaMs < -100;
                return (
                  <span
                    className={`ml-1 font-semibold ${
                      run.p95LatencyMs > p95LatencyCeilingMs
                        ? "bad"
                        : improved && !outage
                          ? "ok"
                          : "m"
                    }`}
                  >
                    {outage && improved
                      ? "—"
                      : formatSigned(run.p95LatencyDeltaMs, "ms", 0)}
                  </span>
                );
              })()
            ) : null}
          </span>
          <span>
            <span className="m">Cost </span>
            <b data-kpi-metric="diff-cost">${run.costUsd.toFixed(4)}</b>
            {run.costDeltaPct !== null ? (
              (() => {
                const outage =
                  (run.providerErrorCount ?? 0) > 0 && run.verdict === "FAIL";
                const improved = run.costDeltaPct < -5;
                return (
                  <span
                    className={`ml-1 font-semibold ${
                      improved && !outage
                        ? "ok"
                        : run.costDeltaPct > 5
                          ? "bad"
                          : "m"
                    }`}
                  >
                    {outage && improved
                      ? "—"
                      : formatSigned(run.costDeltaPct, "%", 1)}
                  </span>
                );
              })()
            ) : null}
          </span>
          <span>
            <span className="m">Judge </span>
            <b>{run.avgJudgeScore.toFixed(2)}/5</b>
          </span>
        </div>
      </div>

      {/* Interactive N-Case Barcode + Reason Chips */}
      <div className="mt-5 space-y-3">
        <CaseBarcode
          cases={barcodeCases}
          runId={run.id}
          tooltipPlacement="bottom"
          selectedCaseId={activeCase?.caseId}
          onSelectCase={handleSelectBarcodeCase}
        />

        {run.verdict === "CANCELLED" ? (
          <div className="chips">
            <span className="chip NEUTRAL">
              {run.ruleViolations[0] || "Superseded by newer commit"}
            </span>
          </div>
        ) : run.ruleViolations.length > 0 ? (
          <div className="chips">
            {run.ruleViolations.slice(0, 4).map((rule) => (
              <span key={rule} className="chip FAIL">
                {rule}
              </span>
            ))}
          </div>
        ) : run.verdict === "RUNNING" ? (
          <div className="chips">
            <span className="chip RUNNING inline-flex items-center gap-2">
              <LivePulseDot tone="warn" />
              <span>
                Evaluating {comparisons.length}/{run.totalCases} cases
                {run.baselineSha
                  ? ` against ${run.baselineBranch}@${run.baselineSha}`
                  : ""}
              </span>
            </span>
          </div>
        ) : (
          <div className="chips">
            <span className="chip PASS">
              All gate checks passed · {run.passedCases}/{run.totalCases} passed
            </span>
          </div>
        )}
      </div>

      {/* Controls Bar (.bar) */}
      <div className="bar">
        <div className="flex flex-wrap items-center gap-2.5 min-w-0 max-w-full">
          <div
            className="seg seg-motion no-scrollbar"
            role="tablist"
            aria-label="Filter evaluation cases"
          >
            {(
              [
                { id: "all", label: "All", count: counts.all },
                { id: "regressed", label: "Regressed", count: counts.regressed },
                { id: "improved", label: "Improved", count: counts.improved },
                { id: "failed", label: "Failed", count: counts.failed },
              ] as const
            ).map((item) => {
              const active = tab === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() => setTab(item.id)}
                  className={active ? "on" : undefined}
                >
                  {active ? (
                    <motion.span
                      layoutId="diff-filter-pill"
                      transition={SPRING_SNAPPY}
                      aria-hidden="true"
                      className="absolute inset-0 rounded-full bg-[var(--cd)] shadow-[0_1px_3px_rgba(0,0,0,0.14)]"
                    />
                  ) : null}
                  <span className="relative z-10">
                    {item.label} <span className="m">{item.count}</span>
                  </span>
                </button>
              );
            })}
          </div>

          {counts.schemaErrors > 0 ? (
            <button
              type="button"
              onClick={() => setSchemaOnly((prev) => !prev)}
              className={
                schemaOnly
                  ? "cta text-[13px] py-2 px-4"
                  : "btn-pill text-[13px] py-2 px-4"
              }
            >
              Schema errors ({counts.schemaErrors})
            </button>
          ) : null}
        </div>

        <div className="flex flex-wrap items-center gap-2.5 min-w-0 max-w-full">
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search TC-ID, prompt"
            aria-label="Search test cases"
            className="pill-input w-[220px]"
          />

          <div
            className="seg seg-motion"
            role="tablist"
            aria-label="Diff view mode"
          >
            <button
              type="button"
              role="tab"
              aria-selected={diffMode === "diff"}
              onClick={() => setDiffMode("diff")}
              className={diffMode === "diff" ? "on" : undefined}
            >
              {diffMode === "diff" ? (
                <motion.span
                  layoutId="diff-mode-pill"
                  transition={SPRING_SNAPPY}
                  aria-hidden="true"
                  className="absolute inset-0 rounded-full bg-[var(--cd)] shadow-[0_1px_3px_rgba(0,0,0,0.14)]"
                />
              ) : null}
              <span className="relative z-10">Line Diff</span>
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={diffMode === "raw"}
              onClick={() => setDiffMode("raw")}
              className={diffMode === "raw" ? "on" : undefined}
            >
              {diffMode === "raw" ? (
                <motion.span
                  layoutId="diff-mode-pill"
                  transition={SPRING_SNAPPY}
                  aria-hidden="true"
                  className="absolute inset-0 rounded-full bg-[var(--cd)] shadow-[0_1px_3px_rgba(0,0,0,0.14)]"
                />
              ) : null}
              <span className="relative z-10">Clean Output</span>
            </button>
          </div>

          <div className="inline-flex items-center rounded-full border border-[var(--ln)] bg-[var(--cd)] p-0.5">
            <button
              type="button"
              onClick={() => stepCase(-1)}
              disabled={filtered.length <= 1}
              aria-label="Previous case"
              className="w-8 h-8 rounded-full inline-flex items-center justify-center text-[var(--mut)] hover:text-[var(--ink)] hover:bg-[color-mix(in_srgb,var(--mut)_8%,transparent)] disabled:opacity-35 transition-colors"
            >
              <ChevronLeftIcon className="w-3.5 h-3.5" />
            </button>
            <span className="px-2.5 text-[12px] font-semibold text-[var(--mut)] tabular-nums">
              {activeIndex >= 0
                ? `${activeIndex + 1} / ${filtered.length}`
                : "0 / 0"}
            </span>
            <button
              type="button"
              onClick={() => stepCase(1)}
              disabled={filtered.length <= 1}
              aria-label="Next case"
              className="w-8 h-8 rounded-full inline-flex items-center justify-center text-[var(--mut)] hover:text-[var(--ink)] hover:bg-[color-mix(in_srgb,var(--mut)_8%,transparent)] disabled:opacity-35 transition-colors"
            >
              <ChevronRightIcon className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>
      </div>

      {/* Floating Card Split: Left Case Selector Rail + Right Synchronized Diff Viewer */}
      <div className="mt-5 grid grid-cols-1 lg:grid-cols-[310px_minmax(0,1fr)] gap-6 items-start">
        {/* Left Floating Card: Case Selector Rail */}
        <aside
          aria-label="Test cases list"
          className="card overflow-hidden lg:sticky lg:top-[76px]"
        >
          <div
            ref={railListRef}
            className="max-h-[300px] lg:max-h-[calc(100vh-116px)] overflow-y-auto divide-y divide-[var(--ln)]"
          >
            {filtered.length === 0 ? (
              <p className="m p-6">
                {run.verdict === "RUNNING" && comparisons.length === 0
                  ? "Evaluating test cases…"
                  : "No cases match this filter."}
              </p>
            ) : (
              filtered.map((item) => {
                const isSelected = activeCase?.caseId === item.caseId;
                const scoreDelta = item.baseline
                  ? item.candidate.judgeScore - item.baseline.judgeScore
                  : null;
                return (
                  <button
                    key={item.caseId}
                    type="button"
                    data-case-id={item.caseId}
                    onClick={() => setSelectedId(item.caseId)}
                    className={`relative w-full text-left px-4 py-3.5 transition-colors duration-100 ${
                      isSelected
                        ? ""
                        : "hover:bg-[color-mix(in_srgb,var(--mut)_7%,transparent)]"
                    }`}
                  >
                    {isSelected ? (
                      <motion.span
                        layoutId="diff-active-case"
                        transition={SPRING_SNAPPY}
                        aria-hidden="true"
                        className="absolute inset-0 bg-[color-mix(in_srgb,var(--acc)_8%,transparent)] pointer-events-none"
                      />
                    ) : null}
                    <div className="relative z-10">
                      <div className="flex items-center justify-between gap-2">
                        <code>{item.caseId}</code>
                        <StatusPill status={item.diffStatus} />
                      </div>
                      <div className="mt-1.5 text-[13.5px] font-semibold text-[var(--ink)] line-clamp-1">
                        {item.title}
                      </div>
                      <div className="mt-1 flex items-center justify-between gap-2 text-[12px] text-[var(--mut)]">
                        <span>{item.category}</span>
                        <div className="flex items-center gap-1.5">
                          {item.candidate.providerError ? (
                            <>
                              <span className="bad font-semibold">
                                provider
                              </span>
                              <span className="m" aria-hidden="true">
                                ·
                              </span>
                            </>
                          ) : hasRealSchemaErrors(item) ? (
                            <>
                              <span className="bad font-semibold">schema</span>
                              <span className="m" aria-hidden="true">
                                ·
                              </span>
                            </>
                          ) : null}
                          {item.baseline ? (
                            <span
                              className={
                                scoreDelta !== null && scoreDelta < -0.5
                                  ? "bad font-semibold"
                                  : scoreDelta !== null && scoreDelta > 0.5
                                    ? "ok font-semibold"
                                    : "m"
                              }
                            >
                              {item.baseline.judgeScore.toFixed(1)} →{" "}
                              {item.candidate.judgeScore.toFixed(1)}
                            </span>
                          ) : (
                            <span className="m">
                              Score {item.candidate.judgeScore.toFixed(1)}
                            </span>
                          )}
                        </div>
                      </div>
                    </div>
                  </button>
                );
              })
            )}
          </div>
        </aside>

        {/* Right Floating Card: Synchronized Side-by-Side Diff Viewer */}
        <section
          aria-label="Side-by-side comparison"
          className="card overflow-hidden min-w-0"
        >
          {!activeCase ? (
            <div className="p-12 text-center m">
              {run.verdict === "RUNNING"
                ? "Waiting for initial case evaluations to stream in…"
                : "Select a test case to inspect baseline vs. candidate diff."}
            </div>
          ) : (
            <AnimatePresence mode="wait" initial={false}>
              <motion.div
                key={activeCase.caseId}
                initial={{ opacity: 0, y: 4 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: -3 }}
                transition={{ duration: 0.15, ease: EASE_APPLE }}
              >
              {/* Case Header & Prompt */}
              <div className="px-6 py-5 border-b border-[var(--ln)] space-y-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <code>{activeCase.caseId}</code>
                    <code>{activeCase.category}</code>
                    <code>{activeCase.weight}</code>
                    <StatusPill status={activeCase.diffStatus} />
                  </div>
                  <span className="text-[12px] text-[var(--mut)]">
                    Context chunks:{" "}
                    {activeBaseline
                      ? `${activeBaseline.retrievedChunks} vs `
                      : ""}
                    {activeCase.candidate.retrievedChunks} · Press <code>j</code>
                    /<code>k</code>
                  </span>
                </div>

                <h2 className="text-[25px] leading-[1.15] pt-0.5">
                  {activeCase.title}
                </h2>

                <p className="text-[14px] leading-[1.5] text-[var(--ink)]">
                  {activeCase.prompt}
                </p>

                <div className="text-[13px] text-[var(--mut)]">
                  <b className="text-[var(--ink)] font-semibold">Expected: </b>
                  {activeCase.expectedSummary}
                </div>
              </div>

              {/* Provider Error Telemetry Strip */}
              {activeCase.candidate.providerError ? (
                <motion.div
                  initial={{ opacity: 0, y: 3 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ duration: 0.18, ease: EASE_APPLE }}
                  data-testid="provider-error-callout"
                  className="px-6 py-4 bg-[var(--badb)] border-b border-[var(--ln)] space-y-2"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-[12px] font-bold text-[var(--bad)]">
                      Candidate ({run.label}) · Transport / Provider Failure
                    </span>
                    <StatusPill status="FAIL" label="Provider Error" />
                  </div>
                  <p className="font-mono text-[12px] leading-[1.5] text-[var(--bad)] break-words">
                    Provider error: {activeCase.candidate.providerError}
                  </p>
                  <p className="text-[12px] text-[var(--mut)]">
                    The provider failed before returning a model output. This is
                    not a JSON Schema regression from the model.
                  </p>
                </motion.div>
              ) : null}

              {/* Schema Validation Failures Strip (skip legacy synthetic provider-failure entries) */}
              {(() => {
                const modelSchemaErrors = activeCase.candidate.providerError
                  ? activeCase.candidate.schemaErrors.filter(
                      (err) => err.actual !== "provider failure"
                    )
                  : activeCase.candidate.schemaErrors;
                if (modelSchemaErrors.length === 0) return null;
                return (
                <div className="px-6 py-4 bg-[var(--badb)] border-b border-[var(--ln)] space-y-2.5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[12px] font-bold text-[var(--bad)]">
                      Candidate ({run.label}) · JSON Schema Validation Failures
                    </span>
                    <span className="text-[12px] font-semibold text-[var(--bad)]">
                      {modelSchemaErrors.length}{" "}
                      {modelSchemaErrors.length === 1
                        ? "violation"
                        : "violations"}
                    </span>
                  </div>
                  <div className="grid grid-cols-1 xl:grid-cols-2 gap-3">
                    {modelSchemaErrors.map((err, idx) => (
                      <div
                        key={`${err.path}-${idx}`}
                        className="border-l-2 border-[var(--bad)] pl-3 text-[12.5px]"
                      >
                        <div>
                          <span className="font-mono font-semibold text-[var(--bad)]">
                            {err.path}
                          </span>
                          <span className="text-[var(--ink)]">
                            {" "}
                            — {err.message}
                          </span>
                        </div>
                        <div className="mt-0.5 text-[12px] text-[var(--mut)] font-mono">
                          expected{" "}
                          <span className="text-[var(--ink)]">
                            {err.expected}
                          </span>{" "}
                          · got{" "}
                          <span className="text-[var(--bad)] font-semibold">
                            {err.actual}
                          </span>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
                );
              })()}

              {/* Synchronized Split Diff Grid */}
              <div className="grid grid-cols-1 xl:grid-cols-2 xl:grid-rows-[auto_auto_1fr_auto]">
                {/* ROW 1 LEFT: BASELINE HEADER */}
                <div className="order-1 xl:order-none px-5 py-3 bg-[color-mix(in_srgb,var(--mut)_4%,transparent)] border-b xl:border-r border-[var(--ln)] min-w-0">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2 min-w-0">
                      <span className="text-[13px] font-bold text-[var(--mut)]">
                        Baseline · {run.baselineBranch}
                      </span>
                      {activeBaseline ? (
                        <code title="Prompt / Config Variant">
                          {activeBaseline.model} · {activeBaseline.chunking}
                        </code>
                      ) : (
                        <code>no baseline yet</code>
                      )}
                    </div>
                    <div className="flex items-center gap-2 shrink-0">
                      {activeBaseline ? (
                        <>
                          <button
                            type="button"
                            onClick={() =>
                              handleCopy("baseline", activeBaseline.output)
                            }
                            aria-label="Copy baseline output"
                            className="p-1.5 rounded-full text-[var(--mut)] hover:text-[var(--ink)] hover:bg-[color-mix(in_srgb,var(--mut)_12%,transparent)] transition-colors"
                          >
                            {copiedSide === "baseline" ? (
                              <CheckIcon className="w-3.5 h-3.5 text-[var(--ok)]" />
                            ) : (
                              <CopyIcon className="w-3.5 h-3.5" />
                            )}
                          </button>
                          <StatusPill status={activeBaseline.verdict} />
                        </>
                      ) : (
                        <StatusPill status="NEUTRAL" label="BOOTSTRAP" />
                      )}
                    </div>
                  </div>
                </div>

                {/* ROW 1 RIGHT: CANDIDATE HEADER */}
                <div className="order-5 xl:order-none px-5 py-3 bg-[color-mix(in_srgb,var(--mut)_4%,transparent)] border-b border-[var(--ln)] min-w-0">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2 min-w-0">
                      <span className="text-[13px] font-bold text-[var(--ink)]">
                        Candidate · {run.label}
                      </span>
                      <code title="Prompt / Config Variant">
                        {activeCase.candidate.model} ·{" "}
                        {activeCase.candidate.chunking}
                      </code>
                    </div>
                    <div className="flex items-center gap-2 shrink-0">
                      <button
                        type="button"
                        onClick={() =>
                          handleCopy("candidate", activeCase.candidate.output)
                        }
                        aria-label="Copy candidate output"
                        className="p-1.5 rounded-full text-[var(--mut)] hover:text-[var(--ink)] hover:bg-[color-mix(in_srgb,var(--mut)_12%,transparent)] transition-colors"
                      >
                        {copiedSide === "candidate" ? (
                          <CheckIcon className="w-3.5 h-3.5 text-[var(--ok)]" />
                        ) : (
                          <CopyIcon className="w-3.5 h-3.5" />
                        )}
                      </button>
                      <StatusPill status={activeCase.diffStatus} />
                    </div>
                  </div>
                </div>

                {/* ROW 2 LEFT: BASELINE METRICS */}
                <div className="order-2 xl:order-none px-5 py-2.5 border-b xl:border-r border-[var(--ln)] flex flex-wrap items-center gap-x-4 gap-y-1 text-[12.5px] min-w-0">
                  {activeBaseline ? (
                    <>
                      <span>
                        <span className="m">Latency </span>
                        <b>{activeBaseline.latencyMs}ms</b>
                      </span>
                      <span>
                        <span className="m">Cost </span>
                        <b>${activeBaseline.costUsd.toFixed(4)}</b>
                      </span>
                      <span className="inline-flex items-center gap-1.5">
                        <span>
                          <span className="m">Judge </span>
                          <b>{activeBaseline.judgeScore.toFixed(1)}/5.0</b>
                        </span>
                        <span
                          className={`inline-flex items-center px-1.5 py-[1px] rounded-full text-[10.5px] font-semibold whitespace-nowrap ${
                            activeBaseline.judgeSource === "llm"
                              ? "PASS"
                              : "NEUTRAL"
                          }`}
                        >
                          {activeBaseline.judgeSource === "llm"
                            ? "LLM Judge"
                            : "Heuristic"}
                        </span>
                      </span>
                      <span>
                        <span className="m">Schema </span>
                        <b className={activeBaseline.schemaValid ? "ok" : "bad"}>
                          {activeBaseline.schemaValid ? "Valid" : "Error"}
                        </b>
                      </span>
                    </>
                  ) : (
                    <span className="m">
                      No passing baseline run on{" "}
                      <code>{run.baselineBranch}</code> yet.
                    </span>
                  )}
                </div>

                {/* ROW 2 RIGHT: CANDIDATE METRICS */}
                <div className="order-6 xl:order-none px-5 py-2.5 border-b border-[var(--ln)] flex flex-wrap items-center gap-x-4 gap-y-1 text-[12.5px] min-w-0">
                  {(() => {
                    const isCaseProvErr = Boolean(
                      activeCase.candidate.providerError
                    );
                    const latDelta = activeBaseline
                      ? activeCase.candidate.latencyMs -
                        activeBaseline.latencyMs
                      : null;
                    const costDelta = activeBaseline
                      ? activeCase.candidate.costUsd - activeBaseline.costUsd
                      : null;
                    const scoreDelta = activeBaseline
                      ? activeCase.candidate.judgeScore -
                        activeBaseline.judgeScore
                      : null;
                    return (
                      <>
                        <span>
                          <span className="m">Latency </span>
                          <b>{activeCase.candidate.latencyMs}ms</b>
                          {latDelta !== null ? (
                            <span
                              className={`ml-1 font-medium ${
                                latDelta > 80
                                  ? "bad"
                                  : latDelta < 0 && !isCaseProvErr
                                    ? "ok"
                                    : "m"
                              }`}
                            >
                              {isCaseProvErr && latDelta < 0
                                ? "(—)"
                                : `(${formatSigned(latDelta, "ms", 0)})`}
                            </span>
                          ) : null}
                        </span>

                        <span>
                          <span className="m">Cost </span>
                          <b>${activeCase.candidate.costUsd.toFixed(4)}</b>
                          {costDelta !== null ? (
                            <span
                              className={`ml-1 font-medium ${
                                costDelta < 0 && !isCaseProvErr
                                  ? "ok"
                                  : costDelta > 0
                                    ? "bad"
                                    : "m"
                              }`}
                            >
                              {isCaseProvErr && costDelta < 0
                                ? "(—)"
                                : `(${costDelta >= 0 ? "+" : "−"}$${Math.abs(costDelta).toFixed(4)})`}
                            </span>
                          ) : null}
                        </span>

                        <span className="inline-flex items-center gap-1.5">
                          <span>
                            <span className="m">Judge </span>
                            <b>
                              {activeCase.candidate.judgeScore.toFixed(1)}/5.0
                            </b>
                            {scoreDelta !== null ? (
                              <span
                                className={`ml-1 font-medium ${
                                  scoreDelta < -0.5
                                    ? "bad"
                                    : scoreDelta > 0.5
                                      ? "ok"
                                      : "m"
                                }`}
                              >
                                ({formatSigned(scoreDelta, "", 1)})
                              </span>
                            ) : null}
                          </span>
                          <span
                            className={`inline-flex items-center px-1.5 py-[1px] rounded-full text-[10.5px] font-semibold whitespace-nowrap ${
                              activeCase.candidate.judgeSource === "llm"
                                ? "PASS"
                                : "NEUTRAL"
                            }`}
                          >
                            {activeCase.candidate.judgeSource === "llm"
                              ? "LLM Judge"
                              : "Heuristic"}
                          </span>
                        </span>

                        <span>
                          <span className="m">Schema </span>
                          {activeCase.candidate.providerError &&
                          activeCase.candidate.schemaErrors.every(
                            (err) => err.actual === "provider failure"
                          ) ? (
                            <b className="m">Skipped</b>
                          ) : activeCase.candidate.schemaValid ? (
                            <b className="ok">Valid</b>
                          ) : (
                            <b className="bad">
                              {activeCase.candidate.schemaErrors.length}{" "}
                              {activeCase.candidate.schemaErrors.length === 1
                                ? "error"
                                : "errors"}
                            </b>
                          )}
                        </span>
                      </>
                    );
                  })()}
                </div>

                {/* ROW 3 DESKTOP: SYNCHRONIZED ROW-BY-ROW SIDE-BY-SIDE DIFF OR BOOTSTRAP EMPTY BASELINE */}
                <div
                  data-testid="sync-diff-pane"
                  className="hidden xl:block xl:col-span-2 relative bg-[var(--cd)] border-b border-[var(--ln)] font-mono text-[12px] leading-[20px] py-2 min-w-0"
                >
                  <div
                    aria-hidden="true"
                    className="pointer-events-none absolute inset-y-0 left-1/2 -translate-x-px w-px bg-[var(--ln)]"
                  />
                  {!activeBaseline ? (
                    <div className="grid grid-cols-2">
                      <div className="px-5 py-4 font-sans text-[13px] text-[var(--mut)] leading-[1.5]">
                        No passing baseline output yet. Once a build on{" "}
                        <code>{run.baselineBranch}</code> passes gate policy,
                        line-by-line diffs appear here.
                      </div>
                      <pre className="px-5 py-1 whitespace-pre-wrap break-words text-[var(--ink)] min-w-0">
                        {activeCase.candidate.output}
                      </pre>
                    </div>
                  ) : diffMode === "raw" ? (
                    <div className="grid grid-cols-2">
                      <pre className="px-5 py-1 whitespace-pre-wrap break-words text-[var(--ink)] min-w-0">
                        {activeBaseline.output}
                      </pre>
                      <pre className="px-5 py-1 whitespace-pre-wrap break-words text-[var(--ink)] min-w-0">
                        {activeCase.candidate.output}
                      </pre>
                    </div>
                  ) : (
                    <div>
                      {sideBySideRows.map((row, i) => {
                        const leftChanged =
                          row.left !== null &&
                          (row.kind === "removed" || row.kind === "modified");
                        const rightChanged =
                          row.right !== null &&
                          (row.kind === "added" || row.kind === "modified");

                        return (
                          <div
                            key={`sync-${i}`}
                            data-diff-row={i}
                            data-diff-kind={row.kind}
                            className="grid grid-cols-2"
                          >
                            {row.left === null ? (
                              <div
                                className="px-4 py-0.5 bg-[color-mix(in_srgb,var(--mut)_4%,transparent)] text-transparent select-none flex items-start gap-2 min-w-0"
                                aria-hidden="true"
                              >
                                <span className="w-6 text-right shrink-0 text-[10.5px] leading-[20px]">
                                  ·
                                </span>
                                <span className="w-3 shrink-0"> </span>
                                <span className="min-w-0 flex-1"> </span>
                              </div>
                            ) : (
                              <div
                                className={`px-4 py-0.5 flex items-start gap-2 min-w-0 ${
                                  leftChanged
                                    ? "bg-[var(--badb)] text-[#7a000c]"
                                    : "text-[var(--ink)]"
                                }`}
                              >
                                <span className="w-6 text-right shrink-0 text-[10.5px] leading-[20px] text-[var(--mut)] tabular-nums select-none">
                                  {row.left.lineNo}
                                </span>
                                <span
                                  className={`w-3 shrink-0 select-none font-semibold ${
                                    leftChanged
                                      ? "text-[var(--bad)]"
                                      : "text-transparent"
                                  }`}
                                >
                                  {leftChanged ? "-" : " "}
                                </span>
                                <span className="whitespace-pre-wrap break-words min-w-0 flex-1">
                                  {row.left.text || " "}
                                </span>
                              </div>
                            )}

                            {row.right === null ? (
                              <div
                                className="px-4 py-0.5 bg-[color-mix(in_srgb,var(--mut)_4%,transparent)] text-transparent select-none flex items-start gap-2 min-w-0"
                                aria-hidden="true"
                              >
                                <span className="w-6 text-right shrink-0 text-[10.5px] leading-[20px]">
                                  ·
                                </span>
                                <span className="w-3 shrink-0"> </span>
                                <span className="min-w-0 flex-1"> </span>
                              </div>
                            ) : (
                              <div
                                className={`px-4 py-0.5 flex items-start gap-2 min-w-0 ${
                                  rightChanged
                                    ? "bg-[var(--okb)] text-[#115e27]"
                                    : "text-[var(--ink)]"
                                }`}
                              >
                                <span className="w-6 text-right shrink-0 text-[10.5px] leading-[20px] text-[var(--mut)] tabular-nums select-none">
                                  {row.right.lineNo}
                                </span>
                                <span
                                  className={`w-3 shrink-0 select-none font-semibold ${
                                    rightChanged
                                      ? "text-[var(--ok)]"
                                      : "text-transparent"
                                  }`}
                                >
                                  {rightChanged ? "+" : " "}
                                </span>
                                <span className="whitespace-pre-wrap break-words min-w-0 flex-1">
                                  {row.right.text || " "}
                                </span>
                              </div>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  )}
                </div>

                {/* ROW 3 MOBILE/TABLET: STACKED BASELINE OUTPUT */}
                <div className="order-3 xl:hidden bg-[var(--cd)] border-b border-[var(--ln)] font-mono text-[12px] leading-[19px] py-2 min-w-0">
                  {!activeBaseline ? (
                    <div className="px-4 py-3 font-sans text-[13px] text-[var(--mut)]">
                      No passing baseline output yet.
                    </div>
                  ) : diffMode === "raw" ? (
                    <pre className="px-4 py-1 whitespace-pre-wrap break-words text-[var(--ink)]">
                      {activeBaseline.output}
                    </pre>
                  ) : (
                    <div>
                      {diffLines
                        .filter((line) => line.kind !== "added")
                        .map((line, i) => {
                          const isRemoved = line.kind === "removed";
                          return (
                            <div
                              key={`mob-b-${i}`}
                              className={`px-3 py-0.5 flex items-start gap-2 ${
                                isRemoved
                                  ? "bg-[var(--badb)] text-[#7a000c]"
                                  : "text-[var(--ink)]"
                              }`}
                            >
                              <span className="w-6 text-right shrink-0 text-[10.5px] leading-[19px] text-[var(--mut)] tabular-nums select-none">
                                {line.baselineLineNo}
                              </span>
                              <span
                                className={`w-3 shrink-0 select-none font-semibold ${
                                  isRemoved
                                    ? "text-[var(--bad)]"
                                    : "text-transparent"
                                }`}
                              >
                                {isRemoved ? "-" : " "}
                              </span>
                              <span className="whitespace-pre-wrap break-words min-w-0 flex-1">
                                {line.text || " "}
                              </span>
                            </div>
                          );
                        })}
                    </div>
                  )}
                </div>

                {/* ROW 3 MOBILE/TABLET: STACKED CANDIDATE OUTPUT */}
                <div className="order-7 xl:hidden bg-[var(--cd)] border-b border-[var(--ln)] font-mono text-[12px] leading-[19px] py-2 min-w-0">
                  {!activeBaseline || diffMode === "raw" ? (
                    <pre className="px-4 py-1 whitespace-pre-wrap break-words text-[var(--ink)]">
                      {activeCase.candidate.output}
                    </pre>
                  ) : (
                    <div>
                      {diffLines
                        .filter((line) => line.kind !== "removed")
                        .map((line, i) => {
                          const isAdded = line.kind === "added";
                          return (
                            <div
                              key={`mob-c-${i}`}
                              className={`px-3 py-0.5 flex items-start gap-2 ${
                                isAdded
                                  ? "bg-[var(--okb)] text-[#115e27]"
                                  : "text-[var(--ink)]"
                              }`}
                            >
                              <span className="w-6 text-right shrink-0 text-[10.5px] leading-[19px] text-[var(--mut)] tabular-nums select-none">
                                {line.candidateLineNo}
                              </span>
                              <span
                                className={`w-3 shrink-0 select-none font-semibold ${
                                  isAdded
                                    ? "text-[var(--ok)]"
                                    : "text-transparent"
                                }`}
                              >
                                {isAdded ? "+" : " "}
                              </span>
                              <span className="whitespace-pre-wrap break-words min-w-0 flex-1">
                                {line.text || " "}
                              </span>
                            </div>
                          );
                        })}
                    </div>
                  )}
                </div>

                {/* ROW 4 LEFT: BASELINE JUDGE RATIONALE */}
                <motion.div
                  initial={{ opacity: 0, y: 3 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ duration: 0.18, delay: 0.04, ease: EASE_APPLE }}
                  className="order-4 xl:order-none px-5 py-3.5 bg-[color-mix(in_srgb,var(--mut)_3%,transparent)] border-b xl:border-b-0 xl:border-r border-[var(--ln)] text-[13px] text-[var(--mut)] min-w-0"
                >
                  <span className="font-semibold text-[var(--ink)]">
                    Judge rationale:{" "}
                  </span>
                  {activeBaseline ? (
                    <>
                      <span
                        className={`inline-flex items-center px-1.5 py-[1px] mr-1.5 rounded-full text-[10.5px] font-semibold align-middle ${
                          activeBaseline.judgeSource === "llm"
                            ? "PASS"
                            : "NEUTRAL"
                        }`}
                      >
                        {activeBaseline.judgeSource === "llm"
                          ? "LLM Judge"
                          : "Heuristic"}
                      </span>
                      {activeBaseline.judgeRationale}
                    </>
                  ) : (
                    "Available once a passing baseline exists."
                  )}
                </motion.div>

                {/* ROW 4 RIGHT: CANDIDATE JUDGE RATIONALE */}
                <motion.div
                  initial={{ opacity: 0, y: 3 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ duration: 0.18, delay: 0.06, ease: EASE_APPLE }}
                  className="order-8 xl:order-none px-5 py-3.5 bg-[color-mix(in_srgb,var(--mut)_3%,transparent)] text-[13px] text-[var(--mut)] min-w-0"
                >
                  <span className="font-semibold text-[var(--ink)]">
                    Judge rationale:{" "}
                  </span>
                  <span
                    className={`inline-flex items-center px-1.5 py-[1px] mr-1.5 rounded-full text-[10.5px] font-semibold align-middle ${
                      activeCase.candidate.judgeSource === "llm"
                        ? "PASS"
                        : "NEUTRAL"
                    }`}
                  >
                    {activeCase.candidate.judgeSource === "llm"
                      ? "LLM Judge"
                      : "Heuristic"}
                  </span>
                  {activeCase.candidate.judgeRationale}
                </motion.div>
              </div>
              </motion.div>
            </AnimatePresence>
          )}
        </section>
      </div>
    </div>
  );
}

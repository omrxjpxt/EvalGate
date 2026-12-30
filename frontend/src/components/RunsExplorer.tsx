"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { AnimatePresence, motion } from "framer-motion";
import {
  AnimatedNumber,
  EASE_APPLE,
  FADE_FAST,
  LivePulseDot,
  SPRING_SNAPPY,
} from "@/lib/motion";
import { buildRunHref } from "@/lib/path-safety";
import type {
  CaseOutcomeTick,
  EvalRun,
  GatePolicy,
  RunFilterCounts,
} from "@/lib/types";
import { StatusPill } from "./StatusPill";
import { CaseBarcode } from "./CaseBarcode";
import { useEvalContext } from "./EvalContext";
import { ArrowRightIcon, SearchIcon, XIcon } from "./icons";

type RunFilterTab = "all" | "pr" | "main" | "failed";

function deltaTone(
  val: number | null,
  invert: boolean,
  threshold: number
): "" | "ok" | "bad" {
  if (val === null) return "";
  const goodDir = invert ? -val : val;
  if (goodDir < -threshold) return "bad";
  if (goodDir > threshold) return "ok";
  return "";
}

function formatSigned(
  val: number | null,
  unit: string,
  decimals = 0
): string {
  if (val === null) return "—";
  const sign = val > 0 ? "+" : val < 0 ? "−" : "";
  return `${sign}${Math.abs(val).toFixed(decimals)}${unit}`;
}

function buildTrackTicks(run: EvalRun): CaseOutcomeTick[] {
  const existing = run.outcomeTrack ?? [];
  if (existing.length >= run.totalCases && existing.length > 0) {
    return existing;
  }
  const padded = [...existing];
  for (let i = padded.length; i < run.totalCases; i++) {
    padded.push({
      caseId: `TC-${String(i + 1).padStart(3, "0")}`,
      title: "Pending evaluation",
      status: "PENDING",
    });
  }
  return padded;
}

function getRuleTagsForRun(
  run: EvalRun,
  evaluatedCount: number,
  regressionCount: number,
  gatePolicy?: GatePolicy
): Array<{
  label: string;
  tone: "FAIL" | "PASS" | "RUNNING" | "NEUTRAL";
}> {
  if (run.verdict === "CANCELLED") {
    return [
      {
        label: run.ruleViolations[0] || "Superseded by newer commit",
        tone: "NEUTRAL",
      },
    ];
  }

  if (run.verdict === "RUNNING") {
    return [
      {
        label: `${evaluatedCount}/${run.totalCases} live`,
        tone: "RUNNING",
      },
      { label: run.model, tone: "RUNNING" },
    ];
  }

  if (run.verdict === "PASS") {
    return [{ label: "No regressions", tone: "PASS" }];
  }

  const minPassFloor = gatePolicy?.minPassRatePct ?? 95.0;
  const p95Ceiling = gatePolicy?.p95LatencyCeilingMs ?? 1000;

  const tags: Array<{
    label: string;
    tone: "FAIL" | "PASS" | "RUNNING" | "NEUTRAL";
  }> = [];
  if (run.passRateDelta !== null && run.passRate < minPassFloor) {
    tags.push({
      label: `${formatSigned(run.passRateDelta, "% pass rate", 1)}`,
      tone: "FAIL",
    });
  }
  const provErrors = run.providerErrorCount ?? 0;
  if (provErrors > 0) {
    tags.push({
      label: `${provErrors} provider err`,
      tone: "FAIL",
    });
  }
  if (run.schemaErrors > 0 && provErrors === 0) {
    tags.push({
      label: `${run.schemaErrors} schema err`,
      tone: "FAIL",
    });
  }
  if (regressionCount > 0) {
    tags.push({
      label: `${regressionCount} ${regressionCount === 1 ? "regression" : "regressions"}`,
      tone: "FAIL",
    });
  }
  if (
    tags.length === 0 &&
    run.p95LatencyDeltaMs !== null &&
    run.p95LatencyMs > p95Ceiling
  ) {
    tags.push({
      label: `+${run.p95LatencyDeltaMs}ms p95`,
      tone: "FAIL",
    });
  }
  if (tags.length === 0 && run.ruleViolations.length > 0) {
    tags.push({
      label: run.ruleViolations[0],
      tone: "FAIL",
    });
  }
  return tags.length > 0
    ? tags
    : [{ label: "Gate policy violated", tone: "FAIL" }];
}

export function RunsExplorer({
  runs: initialRuns,
  initialCounts,
  gatePolicy,
  projectSlug,
  defaultBranch = "main",
  caseCount = 0,
}: {
  runs: EvalRun[];
  initialCounts?: RunFilterCounts;
  gatePolicy?: GatePolicy;
  projectSlug?: string;
  defaultBranch?: string;
  caseCount?: number;
}) {
  const router = useRouter();
  const evalCtx = useEvalContext();
  const ctxMatchesProject =
    !projectSlug || !evalCtx?.projectSlug || evalCtx.projectSlug === projectSlug;
  const runs = useMemo(
    () =>
      ctxMatchesProject && evalCtx?.runs
        ? evalCtx.runs.length > 0
          ? evalCtx.runs
          : initialRuns
        : initialRuns,
    [ctxMatchesProject, evalCtx?.runs, initialRuns]
  );

  const [tab, setTab] = useState<RunFilterTab>("all");
  const [query, setQuery] = useState("");
  const [selectedRunId, setSelectedRunId] = useState<string>(
    () => runs[0]?.id ?? ""
  );

  const lastTriggeredIdRef = useRef<string | null>(null);
  const activeBannerRun = ctxMatchesProject
    ? (evalCtx?.lastTriggeredRun ?? null)
    : null;
  useEffect(() => {
    if (activeBannerRun && activeBannerRun.id !== lastTriggeredIdRef.current) {
      lastTriggeredIdRef.current = activeBannerRun.id;
      setTab("all");
      setQuery("");
      setSelectedRunId(activeBannerRun.id);
    } else if (!activeBannerRun) {
      lastTriggeredIdRef.current = null;
    }
  }, [activeBannerRun]);

  const counts = useMemo<RunFilterCounts>(() => {
    if (
      ctxMatchesProject &&
      evalCtx?.counts &&
      evalCtx.counts.all >= runs.length
    ) {
      return evalCtx.counts;
    }
    if (initialCounts && initialCounts.all >= runs.length) {
      return initialCounts;
    }
    return {
      all: runs.length,
      pr: runs.filter((r) => r.prNumber !== null).length,
      main: runs.filter((r) => r.branch === defaultBranch).length,
      failed: runs.filter((r) => r.verdict === "FAIL").length,
    };
  }, [ctxMatchesProject, evalCtx?.counts, initialCounts, runs, defaultBranch]);

  const filteredRuns = useMemo(() => {
    const q = query.trim().toLowerCase();
    return runs.filter((run) => {
      if (tab === "pr" && run.prNumber === null) return false;
      if (tab === "main" && run.branch !== defaultBranch) return false;
      if (tab === "failed" && run.verdict !== "FAIL") return false;

      if (!q) return true;
      return (
        run.label.toLowerCase().includes(q) ||
        run.title.toLowerCase().includes(q) ||
        run.branch.toLowerCase().includes(q) ||
        run.commitSha.toLowerCase().includes(q) ||
        run.author.toLowerCase().includes(q) ||
        run.model.toLowerCase().includes(q) ||
        run.chunking.toLowerCase().includes(q)
      );
    });
  }, [runs, tab, query, defaultBranch]);

  const selectedRun = useMemo(() => {
    return (
      filteredRuns.find((r) => r.id === selectedRunId) ??
      filteredRuns[0] ??
      runs.find((r) => r.id === selectedRunId) ??
      runs[0]
    );
  }, [filteredRuns, runs, selectedRunId]);

  const selectedBarcode = useMemo(
    () => (selectedRun ? buildTrackTicks(selectedRun) : []),
    [selectedRun]
  );

  const evaluatedCount = useMemo(
    () => selectedBarcode.filter((t) => t.status !== "PENDING").length,
    [selectedBarcode]
  );

  const topRegressions = useMemo(
    () => selectedRun?.topRegressions ?? [],
    [selectedRun]
  );

  const ruleTags = useMemo(
    () =>
      selectedRun
        ? getRuleTagsForRun(
            selectedRun,
            evaluatedCount,
            selectedRun.regressedCount || topRegressions.length,
            gatePolicy
          )
        : [],
    [selectedRun, evaluatedCount, topRegressions.length, gatePolicy]
  );

  const liveProgressRatio = useMemo(() => {
    const active = activeBannerRun;
    if (!active || active.verdict !== "RUNNING") return 1;
    const track = active.outcomeTrack ?? [];
    if (track.length > 0 && active.totalCases > 0) {
      const done = track.filter((t) => t.status !== "PENDING").length;
      if (done > 0) return Math.min(1, Math.max(0.05, done / active.totalCases));
    }
    const m = /(\d+)\s*\/\s*(\d+)/.exec(active.completedAt);
    if (m) {
      const done = Number(m[1]);
      const total = Number(m[2]);
      if (total > 0) return Math.min(1, Math.max(0.05, done / total));
    }
    return 0.06;
  }, [activeBannerRun]);

  return (
    <div className="wrap">
      {/* Page Heading */}
      <h1>Runs</h1>
      <p className="m mt-2 text-[17px]">
        Every PR and main build, graded against your golden suite.
      </p>

      {/* Live Notification Banner (only after launching a run via Run eval modal) */}
      <AnimatePresence initial={false}>
        {activeBannerRun ? (
          <motion.div
            key={activeBannerRun.id}
            initial={{ opacity: 0, y: -8 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -6 }}
            transition={FADE_FAST}
            className="card mt-5 overflow-hidden"
          >
            <div className="px-5 py-3 flex flex-wrap items-center justify-between gap-3">
              <div className="flex items-center gap-3 min-w-0">
                {activeBannerRun.verdict === "RUNNING" ? (
                  <LivePulseDot tone="warn" />
                ) : null}
                <StatusPill
                  status={activeBannerRun.verdict}
                  label={
                    activeBannerRun.verdict === "RUNNING"
                      ? activeBannerRun.completedAt.startsWith("Running · ")
                        ? `LIVE · ${activeBannerRun.completedAt.replace("Running · ", "")}`
                        : "QUEUED"
                      : undefined
                  }
                />
                <b className="truncate">{activeBannerRun.title}</b>
                <code>{activeBannerRun.branch}</code>
              </div>
              <div className="flex items-center gap-3 shrink-0">
                <Link
                  href={buildRunHref(activeBannerRun.id)}
                  className="font-semibold hover:underline"
                >
                  Live diff →
                </Link>
                <button
                  type="button"
                  onClick={evalCtx?.clearLastTriggered}
                  aria-label="Dismiss run notification"
                  className="x2"
                >
                  <XIcon className="w-3.5 h-3.5" />
                </button>
              </div>
            </div>
            {activeBannerRun.verdict === "RUNNING" ? (
              <div className="h-[2.5px] w-full bg-[color-mix(in_srgb,var(--wn)_18%,transparent)] overflow-hidden">
                <motion.div
                  className="h-full w-full bg-[var(--wn)]"
                  style={{ transformOrigin: "left" }}
                  initial={{ scaleX: 0.04 }}
                  animate={{ scaleX: liveProgressRatio }}
                  transition={{ duration: 0.35, ease: EASE_APPLE }}
                />
              </div>
            ) : null}
          </motion.div>
        ) : null}
      </AnimatePresence>

      {/* Filter Bar (.bar) */}
      <div className="bar">
        <div
          className="seg seg-motion"
          role="tablist"
          aria-label="Filter runs by source or verdict"
        >
          {(
            [
              { id: "all", label: "All", count: counts.all },
              { id: "pr", label: "PRs", count: counts.pr },
              { id: "main", label: defaultBranch, count: counts.main },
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
                    layoutId="runs-filter-pill"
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

        <div className="relative max-w-full">
          <SearchIcon className="w-3.5 h-3.5 text-[var(--mut)] absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none" />
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Filter PR, branch, SHA"
            aria-label="Filter runs"
            className="pill-input pl-9"
          />
        </div>
      </div>

      {/* Main Split (.split): Left Run List Card + Right Sticky Inspector Card */}
      <div className="split">
        <div
          className="card list min-w-0 w-full"
          role="list"
          aria-label="Evaluation runs"
        >
          {filteredRuns.length === 0 ? (
            <div className="p-8 space-y-2.5">
              {runs.length === 0 ? (
                <>
                  <div className="text-[15px] font-bold text-[var(--ink)]">
                    No evaluation runs yet
                  </div>
                  <p className="m text-[13.5px] leading-[1.5] max-w-[460px]">
                    {projectSlug ? (
                      <>
                        <code>{projectSlug}</code> has no recorded runs yet.{" "}
                      </>
                    ) : null}
                    {caseCount === 0
                      ? "Add golden test cases in Test Suites first, then click Run eval or trigger from GitHub Actions."
                      : "Click Run eval to run your first evaluation baseline, or trigger a sweep from GitHub Actions."}
                  </p>
                  {caseCount === 0 ? (
                    <div className="pt-1">
                      <Link href="/suites" className="btn-pill inline-flex items-center gap-1.5">
                        <span>Go to Test Suites</span>
                        <ArrowRightIcon className="w-3.5 h-3.5" />
                      </Link>
                    </div>
                  ) : null}
                </>
              ) : (
                <p className="m">No runs match this filter.</p>
              )}
            </div>
          ) : (
            filteredRuns.map((run, idx) => {
              const isSelected = selectedRun?.id === run.id;
              const isProviderOutage =
                (run.providerErrorCount ?? 0) > 0 && run.verdict === "FAIL";
              const passTone = deltaTone(run.passRateDelta, false, 0);
              const rawLatTone = deltaTone(run.p95LatencyDeltaMs, true, 100);
              const latTone =
                isProviderOutage && rawLatTone === "ok" ? "" : rawLatTone;
              const rawCostTone = deltaTone(run.costDeltaPct, true, 5);
              const costTone =
                isProviderOutage && rawCostTone === "ok" ? "" : rawCostTone;
              const compactWhen = run.completedAt.startsWith("Running · ")
                ? run.completedAt.replace("Running · ", "")
                : run.completedAt.replace(/ ago$/, "");

              return (
                <motion.div
                  key={run.id}
                  role="listitem"
                  tabIndex={0}
                  aria-current={isSelected ? "true" : undefined}
                  initial={idx < 10 ? { opacity: 0, y: 6 } : false}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{
                    duration: 0.18,
                    delay: idx < 10 ? idx * 0.025 : 0,
                    ease: EASE_APPLE,
                  }}
                  whileTap={{ scale: 0.994 }}
                  onClick={() => setSelectedRunId(run.id)}
                  onDoubleClick={() => router.push(buildRunHref(run.id))}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      setSelectedRunId(run.id);
                    }
                  }}
                  className={`row ${isSelected ? "sel" : ""}`}
                >
                  {/* Col 1: Run label + title + sub (model, variant, mock/provider/schema tags) */}
                  <div className="min-w-0">
                    <div>
                      <b>{run.label}</b>{" "}
                      <span className="font-medium">{run.title}</span>
                    </div>
                    <div className="m sub items-center !gap-x-2 !gap-y-1">
                      <span
                        className="whitespace-nowrap"
                        title="Prompt / Config Variant"
                      >
                        {run.model} · {run.chunking}
                      </span>
                      {run.provider === "mock-deterministic" ? (
                        <span className="inline-flex items-center px-2 py-[1px] rounded-full text-[10.5px] font-bold tracking-[0.04em] NEUTRAL whitespace-nowrap">
                          MOCK
                        </span>
                      ) : null}
                      {(run.providerErrorCount ?? 0) > 0 ? (
                        <span className="inline-flex items-center px-2 py-[1px] rounded-full text-[11px] font-semibold FAIL whitespace-nowrap">
                          {run.providerErrorCount} provider err
                        </span>
                      ) : null}
                      {run.schemaErrors > 0 &&
                      (run.providerErrorCount ?? 0) === 0 ? (
                        <span className="inline-flex items-center px-2 py-[1px] rounded-full text-[11px] font-semibold FAIL whitespace-nowrap">
                          {run.schemaErrors} schema err
                        </span>
                      ) : null}
                    </div>
                  </div>

                  {/* Col 2: Borderless branch chip */}
                  <div className="x min-w-0">
                    <code title={run.branch}>{run.branch}</code>
                  </div>

                  {/* Col 3: Pass rate */}
                  <div className="nm">
                    <b>{run.passRate.toFixed(1)}%</b>
                    <i className={passTone}>
                      {run.passRateDelta === null
                        ? "baseline"
                        : formatSigned(run.passRateDelta, "%", 1)}
                    </i>
                  </div>

                  {/* Col 4: p95 latency */}
                  <div className="nm x">
                    <b>{run.p95LatencyMs}ms</b>
                    <i className={latTone}>
                      {isProviderOutage && rawLatTone === "ok"
                        ? "—"
                        : formatSigned(run.p95LatencyDeltaMs, "ms", 0)}
                    </i>
                  </div>

                  {/* Col 5: Cost */}
                  <div className="nm x">
                    <b>${run.costUsd.toFixed(4)}</b>
                    <i className={costTone}>
                      {isProviderOutage && rawCostTone === "ok"
                        ? "—"
                        : formatSigned(run.costDeltaPct, "%", 1)}
                    </i>
                  </div>

                  {/* Col 6: Status pill */}
                  <div>
                    <StatusPill status={run.verdict} />
                  </div>

                  {/* Col 7: Time */}
                  <div className="m x text-right">{compactWhen}</div>
                </motion.div>
              );
            })
          )}
        </div>

        {/* Right Sticky Inspector Card (.card.side2) */}
        <aside
          className="card side2 min-w-0 w-full"
          aria-label="Live run inspector"
        >
          {selectedRun ? (
            <div className="det">
              <AnimatePresence mode="wait" initial={false}>
                <motion.div
                  key={`head-${selectedRun.id}`}
                  initial={{ opacity: 0, y: 6 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, y: -4 }}
                  transition={FADE_FAST}
                >
                  {/* Top .dh */}
                  <div className="dh !gap-1.5 flex-wrap">
                    {selectedRun.verdict === "RUNNING" ? (
                      <LivePulseDot tone="warn" />
                    ) : null}
                    <StatusPill status={selectedRun.verdict} />
                    {selectedRun.provider === "mock-deterministic" ? (
                      <span className="inline-flex items-center px-2 py-[2px] rounded-full text-[10.5px] font-bold tracking-[0.04em] NEUTRAL shrink-0">
                        MOCK
                      </span>
                    ) : null}
                    <span className="m shrink-0" aria-hidden="true">
                      ·
                    </span>
                    <b className="shrink-0">{selectedRun.label}</b>
                    {selectedRun.author ? (
                      <>
                        <span className="m shrink-0" aria-hidden="true">
                          ·
                        </span>
                        <span className="m truncate">{selectedRun.author}</span>
                      </>
                    ) : null}
                    <span className="m ml-auto shrink-0">
                      {selectedRun.completedAt.startsWith("Running · ")
                        ? `${selectedRun.completedAt.replace("Running · ", "")} live`
                        : selectedRun.completedAt}
                    </span>
                  </div>

                  {/* h2 */}
                  <h2>{selectedRun.title}</h2>

                  {/* Branch / SHA row */}
                  <div className="flex gap-[6px] items-center flex-wrap">
                    <code>{selectedRun.branch}</code>
                    <code>{selectedRun.commitSha}</code>
                    {selectedRun.baselineSha ? (
                      <>
                        <span className="m" aria-hidden="true">
                          →
                        </span>
                        <code>
                          {selectedRun.baselineBranch}@{selectedRun.baselineSha}
                        </code>
                      </>
                    ) : (
                      <span className="m text-[12px]">
                        · no passing {selectedRun.baselineBranch} baseline yet
                      </span>
                    )}
                  </div>

                  <div className="flex items-center gap-1.5 flex-wrap mt-2 text-[12px]">
                    <span className="m">Prompt / Config Variant</span>
                    <code>{selectedRun.chunking}</code>
                  </div>

                  {/* Reason .chips */}
                  <div className="chips">
                    {ruleTags.map((tag) => (
                      <span key={tag.label} className={`chip ${tag.tone}`}>
                        {tag.label}
                      </span>
                    ))}
                  </div>
                </motion.div>
              </AnimatePresence>

              {/* Full-width .cta */}
              <Link
                href={buildRunHref(selectedRun.id)}
                className="cta w-full p-[13px] mt-1"
              >
                <span>Open side-by-side diff</span>
                <ArrowRightIcon className="w-3.5 h-3.5 shrink-0" />
              </Link>

              {/* 3-Column .stats strip with smooth numeric roll */}
              <div className="stats">
                <div>
                  <small>Pass rate</small>
                  <b data-kpi-metric="pass-rate" className="tabular-nums">
                    <AnimatedNumber
                      value={selectedRun.passRate}
                      decimals={1}
                      suffix="%"
                    />
                  </b>
                  <i
                    className={
                      deltaTone(selectedRun.passRateDelta, false, 0) || "mut"
                    }
                  >
                    {selectedRun.passRateDelta === null
                      ? "baseline"
                      : `${formatSigned(selectedRun.passRateDelta, "%", 1)} vs ${selectedRun.baselineBranch}`}
                  </i>
                </div>
                <div>
                  <small>p95 latency</small>
                  <b data-kpi-metric="p95-latency" className="tabular-nums">
                    <AnimatedNumber
                      value={selectedRun.p95LatencyMs}
                      decimals={0}
                      suffix="ms"
                    />
                  </b>
                  {(() => {
                    const outage =
                      (selectedRun.providerErrorCount ?? 0) > 0 &&
                      selectedRun.verdict === "FAIL";
                    const t = deltaTone(selectedRun.p95LatencyDeltaMs, true, 100);
                    return (
                      <i className={outage && t === "ok" ? "mut" : t || "mut"}>
                        {selectedRun.p95LatencyDeltaMs === null ||
                        (outage && t === "ok")
                          ? selectedRun.p95LatencyDeltaMs === null
                            ? "baseline"
                            : "—"
                          : formatSigned(selectedRun.p95LatencyDeltaMs, "ms", 0)}
                      </i>
                    );
                  })()}
                </div>
                <div>
                  <small>Est. cost</small>
                  <b data-kpi-metric="est-cost" className="tabular-nums">
                    <AnimatedNumber
                      value={selectedRun.costUsd}
                      decimals={4}
                      prefix="$"
                    />
                  </b>
                  {(() => {
                    const outage =
                      (selectedRun.providerErrorCount ?? 0) > 0 &&
                      selectedRun.verdict === "FAIL";
                    const t = deltaTone(selectedRun.costDeltaPct, true, 5);
                    return (
                      <i className={outage && t === "ok" ? "mut" : t || "mut"}>
                        {selectedRun.costDeltaPct === null ||
                        (outage && t === "ok")
                          ? selectedRun.costDeltaPct === null
                            ? "baseline"
                            : "—"
                          : formatSigned(selectedRun.costDeltaPct, "%", 1)}
                      </i>
                    );
                  })()}
                </div>
              </div>

              <AnimatePresence mode="wait" initial={false}>
                <motion.div
                  key={`body-${selectedRun.id}`}
                  initial={{ opacity: 0, y: 6 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, y: -4 }}
                  transition={FADE_FAST}
                >
                  {/* N cases label + .st barcode */}
                  <div className="lb">
                    <span>
                      {selectedRun.totalCases}{" "}
                      {selectedRun.totalCases === 1 ? "case" : "cases"}
                    </span>
                    <span className="m font-normal">
                      {selectedRun.passedCases}/{selectedRun.totalCases} passed
                    </span>
                  </div>
                  <CaseBarcode
                    cases={selectedBarcode}
                    runId={selectedRun.id}
                    tooltipPlacement="top"
                  />

                  {/* Top regressions label + .rg rows */}
                  <div className="lb">
                    <span>Top regressions</span>
                    <Link
                      href={buildRunHref(selectedRun.id)}
                      className="m font-normal hover:text-[var(--ink)] transition-colors"
                    >
                      Inspect all
                    </Link>
                  </div>
                  {topRegressions.length > 0 ? (
                    <div>
                      {topRegressions.map((item) => {
                        const latDelta = item.latencyDeltaMs;
                        return (
                          <Link
                            key={item.caseId}
                            href={buildRunHref(selectedRun.id, item.caseId)}
                            className="rg"
                          >
                            <span className="bad" aria-hidden="true">
                              ●
                            </span>
                            <code>{item.caseId}</code>
                            <span className="min-w-0 truncate">
                              {item.reason}
                            </span>
                            <span
                              className={
                                latDelta !== null && latDelta > 0
                                  ? "d"
                                  : "d-ok"
                              }
                            >
                              {latDelta === null
                                ? "—"
                                : `${latDelta > 0 ? "+" : latDelta < 0 ? "−" : ""}${Math.abs(latDelta)}ms`}
                            </span>
                          </Link>
                        );
                      })}
                    </div>
                  ) : (
                    <div className="m py-3 border-t border-[var(--ln)]">
                      {selectedRun.verdict === "RUNNING"
                        ? `Evaluating ${evaluatedCount}/${selectedRun.totalCases} cases. Nothing regressed so far.`
                        : selectedRun.verdict === "CANCELLED"
                          ? "Run cancelled before completion after a newer commit arrived."
                          : selectedRun.baselineSha
                            ? `Clean run. Nothing regressed against ${selectedRun.baselineBranch}.`
                            : "Clean bootstrap run."}
                    </div>
                  )}
                </motion.div>
              </AnimatePresence>
            </div>
          ) : (
            <p className="m">Select an evaluation run to inspect results.</p>
          )}
        </aside>
      </div>
    </div>
  );
}

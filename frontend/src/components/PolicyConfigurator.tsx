"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { AnimatePresence, motion } from "framer-motion";
import { EASE_APPLE, FADE_FAST, SPRING_SNAPPY } from "@/lib/motion";
import { ApiClientError, saveGatePolicyBff } from "@/lib/api-client";
import { buildRunHref, sanitizeHttpOriginUrl } from "@/lib/path-safety";
import type { EvalRun, GatePolicy, ProjectMeta } from "@/lib/types";
import { StatusPill } from "./StatusPill";
import { CheckIcon, ChevronRightIcon, CopyIcon } from "./icons";

function NumericInput({
  value,
  min,
  max,
  step,
  ariaLabel,
  className,
  resetSignal,
  onValueChange,
}: {
  value: number;
  min: number;
  max: number;
  step?: string;
  ariaLabel: string;
  className: string;
  resetSignal: number;
  onValueChange: (val: number) => void;
}) {
  const [draft, setDraft] = useState<string>(String(value));
  const isFocusedRef = useRef(false);

  useEffect(() => {
    if (!isFocusedRef.current) {
      setDraft(String(value));
    }
  }, [resetSignal, value]);

  return (
    <input
      type="number"
      step={step}
      min={min}
      max={max}
      aria-label={ariaLabel}
      value={draft}
      onFocus={() => {
        isFocusedRef.current = true;
      }}
      onChange={(e) => {
        const raw = e.target.value;
        setDraft(raw);
        if (raw.trim() === "") return;
        const parsed = Number(raw);
        if (Number.isFinite(parsed)) {
          onValueChange(Math.min(max, Math.max(min, parsed)));
        }
      }}
      onBlur={() => {
        isFocusedRef.current = false;
        const parsed = Number(draft);
        if (draft.trim() === "" || !Number.isFinite(parsed)) {
          setDraft(String(value));
          return;
        }
        const clamped = Math.min(max, Math.max(min, parsed));
        onValueChange(clamped);
        setDraft(String(clamped));
      }}
      className={className}
    />
  );
}

function ToggleSwitch({
  checked,
  onChange,
  label,
}: {
  checked: boolean;
  onChange: (next: boolean) => void;
  label: string;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      onClick={() => onChange(!checked)}
      className={`relative inline-flex h-[26px] w-[46px] shrink-0 items-center rounded-full transition-colors duration-150 ${
        checked
          ? "bg-[var(--ink)]"
          : "bg-[color-mix(in_srgb,var(--mut)_24%,transparent)]"
      }`}
    >
      <motion.span
        layout={false}
        animate={{ x: checked ? 20 : 0 }}
        transition={SPRING_SNAPPY}
        className="inline-block h-[20px] w-[20px] ml-[3px] rounded-full bg-[var(--cd)] shadow-[0_1px_3px_rgba(0,0,0,0.18)]"
      />
    </button>
  );
}

export function PolicyConfigurator({
  defaultPolicy,
  sampleRun,
  baselineRun,
  ungroundedCitationCount,
  projectMeta,
  frontendBaseUrl,
}: {
  defaultPolicy: GatePolicy;
  sampleRun: EvalRun | null;
  baselineRun: EvalRun | null;
  ungroundedCitationCount: number;
  projectMeta: ProjectMeta;
  frontendBaseUrl: string;
}) {
  const router = useRouter();
  const [savedPolicy, setSavedPolicy] = useState<GatePolicy>(defaultPolicy);
  const [policy, setPolicy] = useState<GatePolicy>(defaultPolicy);
  const [resetSignal, setResetSignal] = useState(0);
  const [previewMode, setPreviewMode] = useState<"rendered" | "raw">(
    "rendered"
  );
  const [saving, setSaving] = useState(false);
  const [savedNotice, setSavedNotice] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [copiedMd, setCopiedMd] = useState(false);
  const [copiedYaml, setCopiedYaml] = useState(false);
  const savedTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const mdTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const yamlTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    setSavedPolicy(defaultPolicy);
    setPolicy(defaultPolicy);
  }, [defaultPolicy]);

  useEffect(() => {
    return () => {
      if (savedTimerRef.current) clearTimeout(savedTimerRef.current);
      if (mdTimerRef.current) clearTimeout(mdTimerRef.current);
      if (yamlTimerRef.current) clearTimeout(yamlTimerRef.current);
    };
  }, []);

  const branchName = (policy.protectedBranch.trim() || "main").replace(
    /[\r\n]+/g,
    " "
  );
  const safeFrontendBaseUrl = sanitizeHttpOriginUrl(
    frontendBaseUrl,
    "http://localhost:3000"
  );
  const safeCheckContext = policy.statusCheckContext.replace(/[\r\n]+/g, " ");
  const safeSuiteName = projectMeta.suiteName.replace(/[\r\n]+/g, " ");
  const safeSuiteVersion = projectMeta.suiteVersion.replace(/[\r\n]+/g, " ");

  const liveChecks = useMemo(() => {
    if (!sampleRun) {
      return {
        allPassed: true,
        failingCount: 0,
        rows: [] as Array<{
          name: string;
          baseline: string;
          candidate: string;
          delta: string;
          rule: string;
          passed: boolean;
        }>,
      };
    }

    const passRateOk =
      sampleRun.totalCases > 0 && sampleRun.passRate >= policy.minPassRatePct;
    const dropPct = baselineRun
      ? Math.abs(Math.min(0, sampleRun.passRateDelta ?? 0))
      : 0;
    const dropOk = !baselineRun || dropPct <= policy.maxPassDropPct;
    const latencyOk = sampleRun.p95LatencyMs <= policy.p95LatencyCeilingMs;
    const costFromZero =
      baselineRun !== null &&
      baselineRun.costUsd === 0 &&
      sampleRun.costUsd > 0;
    const costPct =
      baselineRun && sampleRun.costDeltaPct !== null
        ? sampleRun.costDeltaPct
        : null;
    const costOk =
      baselineRun === null ||
      (!costFromZero &&
        (costPct === null || costPct <= policy.maxCostIncreasePct));
    const judgeOk = sampleRun.avgJudgeScore >= policy.minAvgJudgeScore;
    const providerErrorCount = sampleRun.providerErrorCount ?? 0;
    const providerOk = providerErrorCount === 0;
    const schemaOk = !policy.strictJsonSchema || sampleRun.schemaErrors === 0;
    const groundingOk =
      !policy.requireGroundedCitations || ungroundedCitationCount === 0;
    const criticalRegressed =
      sampleRun.criticalRegressedCount ?? sampleRun.regressedCount;
    const baseCriticalRegressed = baselineRun
      ? (baselineRun.criticalRegressedCount ?? baselineRun.regressedCount)
      : 0;
    const baseUngrounded = baselineRun
      ? (baselineRun.ungroundedCitationCount ?? 0)
      : 0;
    const criticalOk =
      !policy.blockOnCriticalRegression || criticalRegressed === 0;

    const passDelta = sampleRun.passRateDelta;
    const latDelta = sampleRun.p95LatencyDeltaMs;
    const judgeDelta = baselineRun
      ? sampleRun.avgJudgeScore - baselineRun.avgJudgeScore
      : null;

    const rows = [
      {
        name: "Pass Rate",
        baseline: baselineRun
          ? `${baselineRun.passRate.toFixed(1)}% (${baselineRun.passedCases}/${baselineRun.totalCases})`
          : "No baseline",
        candidate: `${sampleRun.passRate.toFixed(1)}% (${sampleRun.passedCases}/${sampleRun.totalCases})`,
        delta:
          passDelta !== null
            ? `${passDelta > 0 ? "+" : ""}${passDelta.toFixed(1)}%`
            : "—",
        rule: `>= ${policy.minPassRatePct.toFixed(1)}% floor, <= ${policy.maxPassDropPct.toFixed(1)}% drop`,
        passed: passRateOk && dropOk,
      },
      {
        name: "p95 Latency",
        baseline: baselineRun ? `${baselineRun.p95LatencyMs}ms` : "No baseline",
        candidate: `${sampleRun.p95LatencyMs}ms`,
        delta:
          latDelta !== null
            ? `${latDelta > 0 ? "+" : ""}${latDelta}ms`
            : "—",
        rule: `<= ${policy.p95LatencyCeilingMs}ms ceiling`,
        passed: latencyOk,
      },
      {
        name: "Est. Cost / Run",
        baseline: baselineRun
          ? `$${baselineRun.costUsd.toFixed(4)}`
          : "No baseline",
        candidate: `$${sampleRun.costUsd.toFixed(4)}`,
        delta: !baselineRun
          ? "—"
          : costFromZero
            ? "from $0"
            : costPct !== null
              ? `${costPct > 0 ? "+" : ""}${costPct.toFixed(1)}%`
              : "—",
        rule: `<= +${policy.maxCostIncreasePct}% max delta`,
        passed: costOk,
      },
      {
        name: "Avg Judge Score",
        baseline: baselineRun
          ? `${baselineRun.avgJudgeScore.toFixed(2)} / 5.0`
          : "No baseline",
        candidate: `${sampleRun.avgJudgeScore.toFixed(2)} / 5.0`,
        delta:
          judgeDelta !== null
            ? `${judgeDelta > 0 ? "+" : ""}${judgeDelta.toFixed(2)}`
            : "—",
        rule: `>= ${policy.minAvgJudgeScore.toFixed(1)} minimum`,
        passed: judgeOk,
      },
      {
        name: "Provider Errors",
        baseline: baselineRun ? "—" : "No baseline",
        candidate: `${providerErrorCount} errors`,
        delta: providerErrorCount > 0 ? `+${providerErrorCount}` : "0",
        rule: "0 transport/auth errors",
        passed: providerOk,
      },
      {
        name: "JSON Schema",
        baseline: baselineRun
          ? `${baselineRun.schemaErrors} errors`
          : "No baseline",
        candidate: `${sampleRun.schemaErrors} errors`,
        delta: `${sampleRun.schemaErrors > 0 ? `+${sampleRun.schemaErrors}` : "0"}`,
        rule: policy.strictJsonSchema ? "Strict (0 allowed)" : "Non-blocking",
        passed: schemaOk,
      },
      {
        name: "Grounded Citations",
        baseline: baselineRun
          ? `${baseUngrounded} ungrounded`
          : "No baseline",
        candidate: `${ungroundedCitationCount} ungrounded`,
        delta: `${ungroundedCitationCount > 0 ? `+${ungroundedCitationCount}` : "0"}`,
        rule: policy.requireGroundedCitations
          ? "Verify git tree paths"
          : "Advisory only",
        passed: groundingOk,
      },
      {
        name: "Critical Regressions",
        baseline: baselineRun ? `${baseCriticalRegressed}` : "No baseline",
        candidate: `${criticalRegressed}`,
        delta: `${criticalRegressed > 0 ? `+${criticalRegressed}` : "0"}`,
        rule: policy.blockOnCriticalRegression
          ? "Block on regression"
          : "Advisory only",
        passed: criticalOk,
      },
    ];

    const failingCount = rows.filter((r) => !r.passed).length;

    return {
      allPassed: failingCount === 0,
      failingCount,
      rows,
    };
  }, [policy, sampleRun, baselineRun, ungroundedCitationCount]);

  const markdownSource = useMemo(() => {
    if (!sampleRun) {
      return `<!-- evalgate:report -->\n### EvalGate Check\n\nNo completed evaluation runs yet for \`${safeSuiteName} ${safeSuiteVersion}\`.`;
    }
    const verdictHeader = liveChecks.allPassed
      ? "### EvalGate Check: PASS"
      : "### EvalGate Check: FAIL (Merge Blocked)";
    const baselineRef = sampleRun.baselineSha
      ? `\`${branchName}@${sampleRun.baselineSha}\``
      : `\`${branchName}\` (bootstrap)`;
    const lines = [
      "<!-- evalgate:report -->",
      verdictHeader,
      "",
      `Comparing \`${sampleRun.label}@${sampleRun.commitSha}\` (\`${sampleRun.model}\` · \`${sampleRun.chunking}\`) against ${baselineRef} on suite \`${safeSuiteName} ${safeSuiteVersion}\`.`,
      "",
      `| Metric | ${branchName} | ${sampleRun.label} | Delta | Policy | Status |`,
      "| :--- | ---: | ---: | ---: | :--- | :--- |",
      ...liveChecks.rows.map(
        (r) =>
          `| ${r.name} | ${r.baseline} | ${r.candidate} | ${r.delta} | ${r.rule} | ${r.passed ? "PASS" : "FAIL"} |`
      ),
      "",
      `Context: \`${safeCheckContext}\` · [Inspect side-by-side diffs in EvalGate](${safeFrontendBaseUrl}${buildRunHref(sampleRun.id)})`,
    ];
    return lines.join("\n");
  }, [
    liveChecks,
    branchName,
    safeCheckContext,
    sampleRun,
    safeSuiteName,
    safeSuiteVersion,
    safeFrontendBaseUrl,
  ]);

  const workflowYaml = `name: EvalGate PR Check
on:
  pull_request:
    types: [opened, synchronize, reopened]
  push:
    branches: [${branchName}]
permissions:
  contents: read
  pull-requests: write
  statuses: write
concurrency:
  group: evalgate-\${{ github.workflow }}-\${{ github.event.pull_request.number || github.ref }}
  cancel-in-progress: true
jobs:
  evalgate:
    runs-on: ubuntu-latest
    timeout-minutes: 15
    steps:
      - uses: actions/checkout@d23441a48e516b6c34aea4fa41551a30e30af803 # v6.1.0
        timeout-minutes: 2
        with:
          persist-credentials: false
      - uses: actions/setup-python@ece7cb06caefa5fff74198d8649806c4678c61a1 # v6.3.0
        timeout-minutes: 3
        with:
          python-version: "3.12"
      - name: Run EvalGate suite
        timeout-minutes: 12
        env:
          EVALGATE_API_URL: \${{ vars.EVALGATE_API_URL }}
          EVALGATE_API_KEY: \${{ secrets.EVALGATE_API_KEY }}
          EVALGATE_PROJECT_SLUG: ${projectMeta.fullName}
          SUITE_NAME: ${safeSuiteName}
          PROVIDER: \${{ vars.EVALGATE_PROVIDER || 'mock-deterministic' }}
          MODEL: \${{ vars.EVALGATE_MODEL || 'mock-deterministic' }}
          CONFIG_VARIANT: \${{ vars.EVALGATE_CONFIG_VARIANT || 'default' }}
        run: python3 .github/scripts/evalgate_gate.py`;

  const handleSave = async () => {
    if (saving) return;
    setSaving(true);
    setSaveError(null);
    setSavedNotice(false);

    try {
      const updated = await saveGatePolicyBff({
        ...policy,
        protectedBranch: policy.protectedBranch.trim() || "main",
        statusCheckContext:
          policy.statusCheckContext.trim() || "evalgate / codebase-ai-core",
        triggerEvents:
          policy.triggerEvents.trim() ||
          "pull_request (opened, synchronize, reopened)",
      });
      setSavedPolicy(updated);
      setPolicy(updated);
      if (savedTimerRef.current) clearTimeout(savedTimerRef.current);
      setSavedNotice(true);
      savedTimerRef.current = setTimeout(() => setSavedNotice(false), 2500);
      router.refresh();
    } catch (err) {
      setSaveError(
        err instanceof ApiClientError
          ? err.message
          : "Failed to save gate policy."
      );
    } finally {
      setSaving(false);
    }
  };

  const handleReset = () => {
    setPolicy(savedPolicy);
    setResetSignal((n) => n + 1);
    setSavedNotice(false);
    setSaveError(null);
  };

  const handleCopy = async (kind: "md" | "yaml", text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      if (kind === "md") {
        if (mdTimerRef.current) clearTimeout(mdTimerRef.current);
        setCopiedMd(true);
        mdTimerRef.current = setTimeout(() => setCopiedMd(false), 1500);
      } else {
        if (yamlTimerRef.current) clearTimeout(yamlTimerRef.current);
        setCopiedYaml(true);
        yamlTimerRef.current = setTimeout(() => setCopiedYaml(false), 1500);
      }
    } catch {
      // ignore clipboard errors
    }
  };

  const numericInputClass =
    "w-24 h-9 px-3 text-right rounded-full border border-[var(--ln)] bg-[var(--cd)] font-sans text-[13.5px] font-bold text-[var(--ink)] transition-colors";

  return (
    <div className="wrap">
      {/* Header Row */}
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1>Gate Policy</h1>
          <p className="m mt-2 text-[17px]">
            Merge floors, schema guardrails, and live GitHub PR check behavior.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <AnimatePresence mode="wait">
            {savedNotice ? (
              <motion.span
                key="saved-pill"
                initial={{ opacity: 0, scale: 0.92, y: 2 }}
                animate={{ opacity: 1, scale: 1, y: 0 }}
                exit={{ opacity: 0, scale: 0.94, y: -2 }}
                transition={{ duration: 0.16, ease: EASE_APPLE }}
                className="pill PASS"
              >
                Policy saved
              </motion.span>
            ) : null}
          </AnimatePresence>
          <button
            type="button"
            onClick={handleReset}
            disabled={saving}
            className="btn-pill"
          >
            Revert Changes
          </button>
          <button
            type="button"
            onClick={handleSave}
            disabled={saving}
            className="cta"
          >
            {saving ? "Saving…" : "Save Policy"}
          </button>
        </div>
      </div>

      <AnimatePresence initial={false}>
        {saveError ? (
          <motion.div
            key="policy-save-error"
            role="alert"
            initial={{ opacity: 0, y: -4 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -4 }}
            transition={{ duration: 0.16, ease: EASE_APPLE }}
            className="mt-5 px-4 py-2.5 rounded-[12px] bg-[var(--badb)] text-[13px] font-medium text-[var(--bad)] break-words"
          >
            {saveError}
          </motion.div>
        ) : null}
      </AnimatePresence>

      {/* Two Floating Card Panels */}
      <div className="mt-7 grid grid-cols-1 min-[1180px]:grid-cols-[minmax(0,1.1fr)_minmax(0,1fr)] gap-6 items-start">
        {/* Left Floating Card: Apple-Settings-Style Grouped Policy Controls */}
        <section
          aria-label="Gate policy settings"
          className="card p-[20px] sm:p-[26px] space-y-7 min-w-0 w-full"
        >
          {/* Group 1: Quality & Regression Floors */}
          <div>
            <div className="text-[13px] font-bold text-[var(--mut)] pb-2">
              Quality &amp; Regression Floors
            </div>
            <div className="divide-y divide-[var(--ln)] border-t border-[var(--ln)]">
              <div className="py-3.5 flex items-center justify-between gap-4">
                <div>
                  <div className="font-semibold text-[var(--ink)]">
                    Minimum pass rate floor
                  </div>
                  <div className="m text-[12.5px] mt-0.5">
                    {sampleRun
                      ? `${sampleRun.label} current pass rate: ${sampleRun.passRate.toFixed(1)}%`
                      : "No completed runs yet"}
                  </div>
                </div>
                <div className="flex items-center gap-2 shrink-0">
                  <NumericInput
                    step="0.5"
                    min={0}
                    max={100}
                    ariaLabel="Minimum pass rate floor percentage"
                    value={policy.minPassRatePct}
                    resetSignal={resetSignal}
                    onValueChange={(val) =>
                      setPolicy((p) => ({ ...p, minPassRatePct: val }))
                    }
                    className={numericInputClass}
                  />
                  <span className="w-7 text-[13px] text-[var(--mut)]">%</span>
                </div>
              </div>

              <div className="py-3.5 flex items-center justify-between gap-4">
                <div>
                  <div className="font-semibold text-[var(--ink)]">
                    Max pass-rate drop vs. <code>{branchName}</code>
                  </div>
                  <div className="m text-[12.5px] mt-0.5">
                    {sampleRun
                      ? sampleRun.passRateDelta !== null
                        ? `${sampleRun.label} delta: ${sampleRun.passRateDelta.toFixed(1)}%`
                        : `${sampleRun.label} bootstrap (no baseline delta)`
                      : "Awaiting baseline"}
                  </div>
                </div>
                <div className="flex items-center gap-2 shrink-0">
                  <NumericInput
                    step="0.5"
                    min={0}
                    max={50}
                    ariaLabel="Max pass rate drop percentage"
                    value={policy.maxPassDropPct}
                    resetSignal={resetSignal}
                    onValueChange={(val) =>
                      setPolicy((p) => ({ ...p, maxPassDropPct: val }))
                    }
                    className={numericInputClass}
                  />
                  <span className="w-7 text-[13px] text-[var(--mut)]">%</span>
                </div>
              </div>

              <div className="py-3.5 flex items-center justify-between gap-4">
                <div>
                  <div className="font-semibold text-[var(--ink)]">
                    Minimum average judge score
                  </div>
                  <div className="m text-[12.5px] mt-0.5">
                    1–5 rubric average
                    {sampleRun
                      ? ` (${sampleRun.label}: ${sampleRun.avgJudgeScore.toFixed(2)})`
                      : ""}
                  </div>
                </div>
                <div className="flex items-center gap-2 shrink-0">
                  <NumericInput
                    step="0.1"
                    min={1}
                    max={5}
                    ariaLabel="Minimum average judge score"
                    value={policy.minAvgJudgeScore}
                    resetSignal={resetSignal}
                    onValueChange={(val) =>
                      setPolicy((p) => ({ ...p, minAvgJudgeScore: val }))
                    }
                    className={numericInputClass}
                  />
                  <span className="w-7 text-[13px] text-[var(--mut)]">
                    / 5
                  </span>
                </div>
              </div>

              <div className="py-3.5 flex items-center justify-between gap-4">
                <div>
                  <div className="font-semibold text-[var(--ink)]">
                    Block merge on any critical regression
                  </div>
                  <div className="m text-[12.5px] mt-0.5">
                    Fail check immediately if a Critical case regresses from{" "}
                    <code>{branchName}</code>.
                  </div>
                </div>
                <ToggleSwitch
                  checked={policy.blockOnCriticalRegression}
                  onChange={(checked) =>
                    setPolicy((p) => ({
                      ...p,
                      blockOnCriticalRegression: checked,
                    }))
                  }
                  label="Block merge on critical regression"
                />
              </div>
            </div>
          </div>

          {/* Group 2: Latency & Cost Guardrails */}
          <div>
            <div className="text-[13px] font-bold text-[var(--mut)] pb-2">
              Latency &amp; Cost Guardrails
            </div>
            <div className="divide-y divide-[var(--ln)] border-t border-[var(--ln)]">
              <div className="py-3.5 flex items-center justify-between gap-4">
                <div>
                  <div className="font-semibold text-[var(--ink)]">
                    Max p95 latency ceiling
                  </div>
                  <div className="m text-[12.5px] mt-0.5">
                    {sampleRun
                      ? `${sampleRun.label} p95: ${sampleRun.p95LatencyMs}ms`
                      : "No latency telemetry yet"}
                  </div>
                </div>
                <div className="flex items-center gap-2 shrink-0">
                  <NumericInput
                    step="50"
                    min={100}
                    max={30000}
                    ariaLabel="Max p95 latency ceiling in milliseconds"
                    value={policy.p95LatencyCeilingMs}
                    resetSignal={resetSignal}
                    onValueChange={(val) =>
                      setPolicy((p) => ({ ...p, p95LatencyCeilingMs: val }))
                    }
                    className={numericInputClass}
                  />
                  <span className="w-7 text-[13px] text-[var(--mut)]">ms</span>
                </div>
              </div>

              <div className="py-3.5 flex items-center justify-between gap-4">
                <div>
                  <div className="font-semibold text-[var(--ink)]">
                    Max cost increase per run
                  </div>
                  <div className="m text-[12.5px] mt-0.5">
                    {sampleRun
                      ? sampleRun.costDeltaPct !== null
                        ? `${sampleRun.label} delta: ${sampleRun.costDeltaPct.toFixed(1)}%`
                        : `${sampleRun.label} cost: $${sampleRun.costUsd.toFixed(4)}`
                      : "Awaiting baseline"}
                  </div>
                </div>
                <div className="flex items-center gap-2 shrink-0">
                  <NumericInput
                    step="1"
                    min={0}
                    max={500}
                    ariaLabel="Max cost delta percentage"
                    value={policy.maxCostIncreasePct}
                    resetSignal={resetSignal}
                    onValueChange={(val) =>
                      setPolicy((p) => ({ ...p, maxCostIncreasePct: val }))
                    }
                    className={numericInputClass}
                  />
                  <span className="w-7 text-[13px] text-[var(--mut)]">%</span>
                </div>
              </div>
            </div>
          </div>

          {/* Group 3: Format & Grounding Enforcement */}
          <div>
            <div className="text-[13px] font-bold text-[var(--mut)] pb-2">
              Format &amp; Grounding Enforcement
            </div>
            <div className="divide-y divide-[var(--ln)] border-t border-[var(--ln)]">
              <div className="py-3.5 flex items-center justify-between gap-4">
                <div>
                  <div className="font-semibold text-[var(--ink)]">
                    Strict JSON Schema validation
                  </div>
                  <div className="m text-[12.5px] mt-0.5">
                    Require zero schema errors on JSON-contract test cases.
                  </div>
                </div>
                <ToggleSwitch
                  checked={policy.strictJsonSchema}
                  onChange={(checked) =>
                    setPolicy((p) => ({ ...p, strictJsonSchema: checked }))
                  }
                  label="Strict JSON Schema validation"
                />
              </div>

              <div className="py-3.5 flex items-center justify-between gap-4">
                <div>
                  <div className="font-semibold text-[var(--ink)]">
                    Require grounded file citations
                  </div>
                  <div className="m text-[12.5px] mt-0.5">
                    Verify cited file paths exist in the evaluated git tree.
                  </div>
                </div>
                <ToggleSwitch
                  checked={policy.requireGroundedCitations}
                  onChange={(checked) =>
                    setPolicy((p) => ({
                      ...p,
                      requireGroundedCitations: checked,
                    }))
                  }
                  label="Require grounded file citations"
                />
              </div>
            </div>
          </div>

          {/* Group 4: GitHub PR Integration */}
          <div>
            <div className="text-[13px] font-bold text-[var(--mut)] pb-2">
              GitHub PR Integration
            </div>
            <div className="divide-y divide-[var(--ln)] border-t border-[var(--ln)]">
              <div className="py-3.5 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
                <div className="min-w-0">
                  <div className="font-semibold text-[var(--ink)]">
                    Baseline branch
                  </div>
                  <div className="m text-[12.5px]">
                    Protected branch used for PR baseline comparison
                  </div>
                </div>
                <input
                  type="text"
                  aria-label="Protected baseline branch"
                  value={policy.protectedBranch}
                  onChange={(e) =>
                    setPolicy((p) => ({
                      ...p,
                      protectedBranch: e.target.value,
                    }))
                  }
                  onBlur={() =>
                    setPolicy((p) => ({
                      ...p,
                      protectedBranch: p.protectedBranch.trim() || "main",
                    }))
                  }
                  className="w-full sm:w-44 shrink-0 h-9 px-3 rounded-full border border-[var(--ln)] bg-[var(--cd)] font-mono text-[12.5px] text-[var(--ink)]"
                />
              </div>

              <div className="py-3.5 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
                <div className="min-w-0">
                  <div className="font-semibold text-[var(--ink)]">
                    GitHub check context
                  </div>
                  <div className="m text-[12.5px]">
                    Required status check name in branch protection rules
                  </div>
                </div>
                <input
                  type="text"
                  aria-label="GitHub check context"
                  value={policy.statusCheckContext}
                  onChange={(e) =>
                    setPolicy((p) => ({
                      ...p,
                      statusCheckContext: e.target.value,
                    }))
                  }
                  className="w-full sm:w-64 shrink-0 h-9 px-3 rounded-full border border-[var(--ln)] bg-[var(--cd)] font-mono text-[12.5px] text-[var(--ink)]"
                />
              </div>

              <div className="pt-4 space-y-2.5">
                <div className="flex items-center justify-between gap-2">
                  <code>.github/workflows/evalgate-pr-gate.yml</code>
                  <button
                    type="button"
                    onClick={() => handleCopy("yaml", workflowYaml)}
                    className="inline-flex items-center gap-1.5 text-[12.5px] font-medium text-[var(--mut)] hover:text-[var(--ink)] transition-colors"
                  >
                    <AnimatePresence mode="wait" initial={false}>
                      {copiedYaml ? (
                        <motion.span
                          key="yaml-copied"
                          initial={{ opacity: 0, scale: 0.88 }}
                          animate={{ opacity: 1, scale: 1 }}
                          exit={{ opacity: 0, scale: 0.88 }}
                          transition={{ duration: 0.12, ease: EASE_APPLE }}
                          className="inline-flex items-center gap-1.5"
                        >
                          <CheckIcon className="w-3.5 h-3.5 text-[var(--ok)]" />
                          <span>Copied</span>
                        </motion.span>
                      ) : (
                        <motion.span
                          key="yaml-copy"
                          initial={{ opacity: 0, scale: 0.88 }}
                          animate={{ opacity: 1, scale: 1 }}
                          exit={{ opacity: 0, scale: 0.88 }}
                          transition={{ duration: 0.12, ease: EASE_APPLE }}
                          className="inline-flex items-center gap-1.5"
                        >
                          <CopyIcon className="w-3.5 h-3.5" />
                          <span>Copy workflow</span>
                        </motion.span>
                      )}
                    </AnimatePresence>
                  </button>
                </div>
                <pre className="p-3.5 rounded-[12px] bg-[color-mix(in_srgb,var(--mut)_9%,transparent)] font-mono text-[11.5px] leading-[17px] text-[var(--ink)] overflow-x-auto">
                  {workflowYaml}
                </pre>
              </div>
            </div>
          </div>
        </section>

        {/* Right Sticky Floating Card: Live GitHub PR Comment Preview */}
        <aside
          aria-label="Live GitHub PR comment preview"
          className="card side2 min-w-0 w-full"
        >
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2.5">
              {sampleRun ? (
                <motion.div
                  key={liveChecks.allPassed ? "verdict-pass" : "verdict-fail"}
                  initial={{ opacity: 0.55, y: 2 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={FADE_FAST}
                  className="flex items-center gap-2.5"
                >
                  <StatusPill
                    status={liveChecks.allPassed ? "PASS" : "FAIL"}
                    label={liveChecks.allPassed ? "PASS" : "FAIL · BLOCKED"}
                  />
                  <span className="text-[13px] font-semibold text-[var(--ink)] tabular-nums">
                    {liveChecks.rows.length - liveChecks.failingCount}/
                    {liveChecks.rows.length} checks pass
                  </span>
                </motion.div>
              ) : (
                <StatusPill status="NEUTRAL" label="BOOTSTRAP" />
              )}
            </div>

            <div
              className="seg seg-motion"
              role="tablist"
              aria-label="PR comment format"
            >
              <button
                type="button"
                role="tab"
                aria-selected={previewMode === "rendered"}
                onClick={() => setPreviewMode("rendered")}
                className={previewMode === "rendered" ? "on" : undefined}
              >
                {previewMode === "rendered" ? (
                  <motion.span
                    layoutId="policy-preview-mode"
                    transition={SPRING_SNAPPY}
                    aria-hidden="true"
                    className="absolute inset-0 rounded-full bg-[var(--cd)] shadow-[0_1px_3px_rgba(0,0,0,0.14)]"
                  />
                ) : null}
                <span className="relative z-10">Rendered</span>
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={previewMode === "raw"}
                onClick={() => setPreviewMode("raw")}
                className={previewMode === "raw" ? "on" : undefined}
              >
                {previewMode === "raw" ? (
                  <motion.span
                    layoutId="policy-preview-mode"
                    transition={SPRING_SNAPPY}
                    aria-hidden="true"
                    className="absolute inset-0 rounded-full bg-[var(--cd)] shadow-[0_1px_3px_rgba(0,0,0,0.14)]"
                  />
                ) : null}
                <span className="relative z-10">Markdown</span>
              </button>
            </div>
          </div>

          {!sampleRun ? (
            <div className="mt-5 pt-4 border-t border-[var(--ln)] space-y-2">
              <h2 className="text-[22px] leading-[1.2]">
                Awaiting First Evaluation Run
              </h2>
              <p className="m text-[13.5px] leading-[1.5]">
                No completed runs exist yet for <code>{projectMeta.fullName}</code>.
                Click <b>Run eval</b> to generate your first suite baseline and
                live PR check preview.
              </p>
            </div>
          ) : (
            <>
              <h2 className="mt-4 text-[22px] leading-[1.2]">
                {liveChecks.allPassed
                  ? "EvalGate Check: PASS"
                  : "EvalGate Check: FAIL (Merge Blocked)"}
              </h2>

              <div className="mt-2 flex flex-wrap items-center gap-1.5 text-[13px] text-[var(--mut)]">
                <b className="text-[var(--ink)]">evalgate</b>
                <code>bot</code>
                <span>comparing</span>
                <code>
                  {sampleRun.label}@{sampleRun.commitSha}
                </code>
                <span>to</span>
                {baselineRun && sampleRun.baselineSha ? (
                  <code>
                    {branchName}@{sampleRun.baselineSha}
                  </code>
                ) : (
                  <code>{branchName} (no baseline yet)</code>
                )}
              </div>

              <AnimatePresence mode="wait" initial={false}>
                {previewMode === "rendered" ? (
                  <motion.div
                    key="preview-rendered"
                    initial={{ opacity: 0, y: 5 }}
                    animate={{ opacity: 1, y: 0 }}
                    exit={{ opacity: 0, y: -3 }}
                    transition={FADE_FAST}
                    className="mt-4"
                  >
                  <div className="overflow-x-auto border-t border-[var(--ln)]">
                    <table className="w-full text-left border-collapse text-[13px]">
                      <thead>
                        <tr className="border-b border-[var(--ln)] text-[12px] font-semibold text-[var(--mut)]">
                          <th className="py-2.5 pr-2 font-semibold">Metric</th>
                          <th
                            title={branchName}
                            className="py-2.5 px-1.5 font-semibold text-right whitespace-nowrap max-w-[92px] truncate"
                          >
                            {branchName}
                          </th>
                          <th className="py-2.5 px-1.5 font-semibold text-right whitespace-nowrap">
                            {sampleRun.label}
                          </th>
                          <th className="py-2.5 px-1.5 font-semibold text-right whitespace-nowrap">
                            Delta
                          </th>
                          <th className="py-2.5 pl-1.5 font-semibold text-right whitespace-nowrap">
                            Gate
                          </th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[var(--ln)]">
                        {liveChecks.rows.map((row) => (
                          <tr key={row.name}>
                            <td className="py-2.5 pr-2">
                              <div className="font-semibold text-[var(--ink)]">
                                {row.name}
                              </div>
                              <div className="text-[11.5px] text-[var(--mut)]">
                                {row.rule}
                              </div>
                            </td>
                            <td className="py-2.5 px-1.5 text-right text-[var(--mut)] whitespace-nowrap">
                              {row.baseline}
                            </td>
                            <td className="py-2.5 px-1.5 text-right font-bold text-[var(--ink)] whitespace-nowrap">
                              {row.candidate}
                            </td>
                            <td className="py-2.5 px-1.5 text-right text-[var(--mut)] whitespace-nowrap">
                              {row.delta}
                            </td>
                            <td className="py-2.5 pl-1.5 text-right whitespace-nowrap">
                              <StatusPill status={row.passed ? "PASS" : "FAIL"} />
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>

                  <div className="mt-3 pt-3.5 border-t border-[var(--ln)] flex items-center justify-between gap-2 text-[13px]">
                    <code className="truncate">{policy.statusCheckContext}</code>
                    <Link
                      href={buildRunHref(sampleRun.id)}
                      className="inline-flex items-center gap-1 font-semibold text-[var(--ink)] hover:underline underline-offset-2 shrink-0"
                    >
                      <span>Inspect diffs</span>
                      <ChevronRightIcon className="w-3.5 h-3.5" />
                    </Link>
                  </div>
                </motion.div>
              ) : (
                <motion.div
                  key="preview-raw"
                  initial={{ opacity: 0, y: 5 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, y: -3 }}
                  transition={FADE_FAST}
                  className="mt-4 pt-3.5 border-t border-[var(--ln)] space-y-3"
                >
                  <div className="flex items-center justify-between">
                    <span className="text-[12.5px] font-semibold text-[var(--mut)]">
                      GitHub PR Comment Payload
                    </span>
                    <button
                      type="button"
                      onClick={() => handleCopy("md", markdownSource)}
                      className="inline-flex items-center gap-1.5 text-[12.5px] font-medium text-[var(--mut)] hover:text-[var(--ink)] transition-colors"
                    >
                      <AnimatePresence mode="wait" initial={false}>
                        {copiedMd ? (
                          <motion.span
                            key="md-copied"
                            initial={{ opacity: 0, scale: 0.88 }}
                            animate={{ opacity: 1, scale: 1 }}
                            exit={{ opacity: 0, scale: 0.88 }}
                            transition={{ duration: 0.12, ease: EASE_APPLE }}
                            className="inline-flex items-center gap-1.5"
                          >
                            <CheckIcon className="w-3.5 h-3.5 text-[var(--ok)]" />
                            <span>Copied</span>
                          </motion.span>
                        ) : (
                          <motion.span
                            key="md-copy"
                            initial={{ opacity: 0, scale: 0.88 }}
                            animate={{ opacity: 1, scale: 1 }}
                            exit={{ opacity: 0, scale: 0.88 }}
                            transition={{ duration: 0.12, ease: EASE_APPLE }}
                            className="inline-flex items-center gap-1.5"
                          >
                            <CopyIcon className="w-3.5 h-3.5" />
                            <span>Copy Markdown</span>
                          </motion.span>
                        )}
                      </AnimatePresence>
                    </button>
                  </div>
                  <pre className="p-3.5 rounded-[12px] bg-[color-mix(in_srgb,var(--mut)_9%,transparent)] font-mono text-[11.5px] leading-[17px] text-[var(--ink)] overflow-x-auto whitespace-pre-wrap">
                    {markdownSource}
                  </pre>
                </motion.div>
              )}
              </AnimatePresence>
            </>
          )}
        </aside>
      </div>
    </div>
  );
}

"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { buildRunHref, buildSuiteCaseHref } from "@/lib/path-safety";
import type {
  CaseDiffStatus,
  EvalRun,
  GoldenTestCase,
  ProjectMeta,
  RunFilterCounts,
  RunVerdict,
} from "@/lib/types";
import { ChevronRightIcon, SearchIcon, XIcon } from "./icons";
import { StatusPill } from "./StatusPill";
import { MonochromeSelect } from "./MonochromeSelect";
import { EvalProvider, useEvalContext } from "./EvalContext";

const NAV_ITEMS = [
  {
    href: "/",
    label: "Runs",
    match: (path: string) => path === "/",
  },
  {
    href: "/runs",
    label: "Diff Inspector",
    match: (path: string) => path.startsWith("/runs"),
  },
  {
    href: "/suites",
    label: "Test Suites",
    match: (path: string) => path.startsWith("/suites"),
  },
  {
    href: "/policies",
    label: "Gate Policy",
    match: (path: string) => path.startsWith("/policies"),
  },
];

interface PaletteItem {
  id: string;
  section: "Views" | "Evaluation Runs" | "Golden Suite Cases";
  title: string;
  subtitle: string;
  monoTag?: string;
  status?: RunVerdict | CaseDiffStatus;
  action: () => void;
}

function AppShellInner({
  projectMeta,
  suiteCases,
  children,
}: {
  projectMeta: ProjectMeta;
  suiteCases: GoldenTestCase[];
  children: React.ReactNode;
}) {
  const pathname = usePathname();
  const router = useRouter();
  const evalCtx = useEvalContext();
  const runs = useMemo(() => evalCtx?.runs ?? [], [evalCtx?.runs]);

  const [paletteOpen, setPaletteOpen] = useState(false);
  const [paletteQuery, setPaletteQuery] = useState("");
  const [paletteIdx, setPaletteIdx] = useState(0);
  const paletteInputRef = useRef<HTMLInputElement | null>(null);
  const paletteListRef = useRef<HTMLDivElement | null>(null);
  const paletteNavSourceRef = useRef<"keyboard" | "mouse">("keyboard");

  const [runModalOpen, setRunModalOpen] = useState(false);
  const [evalBranch, setEvalBranch] = useState("canary/gemini-2-pro");
  const [evalModel, setEvalModel] = useState("gemini-2.0-pro-exp");
  const [evalChunking, setEvalChunking] = useState("ast-treesitter");
  const [launching, setLaunching] = useState(false);
  const [launchError, setLaunchError] = useState<string | null>(null);

  const inspectRunId = useMemo(() => {
    const failed = runs.find((r) => r.verdict === "FAIL");
    return failed?.id ?? runs[0]?.id ?? null;
  }, [runs]);

  const openRunModal = useCallback(() => {
    setPaletteOpen(false);
    setLaunchError(null);
    setRunModalOpen(true);
  }, []);

  useEffect(() => {
    const onGlobalKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((prev) => {
          if (!prev) {
            setRunModalOpen(false);
            setPaletteQuery("");
            setPaletteIdx(0);
          }
          return !prev;
        });
      }
    };
    window.addEventListener("keydown", onGlobalKey);
    return () => window.removeEventListener("keydown", onGlobalKey);
  }, []);

  useEffect(() => {
    if (!paletteOpen) return;
    const raf = requestAnimationFrame(() => {
      paletteInputRef.current?.focus();
    });
    return () => cancelAnimationFrame(raf);
  }, [paletteOpen]);

  useEffect(() => {
    if (!runModalOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (
        e.key === "Escape" &&
        !e.defaultPrevented &&
        !document.querySelector('[role="listbox"]')
      ) {
        setRunModalOpen(false);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [runModalOpen]);

  const paletteItems = useMemo<PaletteItem[]>(() => {
    const q = paletteQuery.trim().toLowerCase();
    const diffTargetHref = inspectRunId ? buildRunHref(inspectRunId) : "/";

    const viewItems: PaletteItem[] = [
      {
        id: "view-runs",
        section: "Views",
        title: "Runs",
        subtitle: "Every PR and main build, graded against your golden suite",
        monoTag: "/",
        action: () => {
          setPaletteOpen(false);
          router.push("/");
        },
      },
      {
        id: "view-diff",
        section: "Views",
        title: "Diff Inspector",
        subtitle: "Side-by-side baseline vs. candidate comparison",
        monoTag: diffTargetHref,
        status: runs.find((r) => r.id === inspectRunId)?.verdict,
        action: () => {
          setPaletteOpen(false);
          router.push(diffTargetHref);
        },
      },
      {
        id: "view-suites",
        section: "Views",
        title: "Test Suites",
        subtitle: `${suiteCases.length} golden cases · ${projectMeta.suiteVersion}`,
        monoTag: "/suites",
        action: () => {
          setPaletteOpen(false);
          router.push("/suites");
        },
      },
      {
        id: "view-policies",
        section: "Views",
        title: "Gate Policy",
        subtitle: "Thresholds, schema guardrails, PR check preview",
        monoTag: "/policies",
        action: () => {
          setPaletteOpen(false);
          router.push("/policies");
        },
      },
      {
        id: "action-run-eval",
        section: "Views",
        title: "Run eval…",
        subtitle: "Trigger a suite sweep against a branch & model",
        monoTag: "Action",
        action: () => {
          setPaletteOpen(false);
          setLaunchError(null);
          setRunModalOpen(true);
        },
      },
    ];

    const runItems: PaletteItem[] = runs.map((run) => ({
      id: `run-${run.id}`,
      section: "Evaluation Runs",
      title: `${run.label} · ${run.title}`,
      subtitle: `${run.branch} · ${run.model} · ${run.passRate.toFixed(1)}% pass`,
      monoTag: run.commitSha,
      status: run.verdict,
      action: () => {
        setPaletteOpen(false);
        router.push(buildRunHref(run.id));
      },
    }));

    const caseItems: PaletteItem[] = suiteCases.map((tc) => ({
      id: `case-${tc.id}`,
      section: "Golden Suite Cases",
      title: tc.title,
      subtitle: `${tc.category} · ${tc.contractType} · ${tc.weight}`,
      monoTag: tc.id,
      status: tc.lastPrStatus,
      action: () => {
        setPaletteOpen(false);
        router.push(buildSuiteCaseHref(tc.id));
      },
    }));

    if (!q) {
      return [
        ...viewItems,
        ...runItems.slice(0, 5),
        ...caseItems.slice(0, 6),
      ];
    }

    const matches = (item: PaletteItem) =>
      item.title.toLowerCase().includes(q) ||
      item.subtitle.toLowerCase().includes(q) ||
      (item.monoTag?.toLowerCase().includes(q) ?? false);

    return [
      ...viewItems.filter(matches),
      ...runItems.filter(matches),
      ...caseItems.filter(matches),
    ];
  }, [
    inspectRunId,
    paletteQuery,
    projectMeta.suiteVersion,
    router,
    runs,
    suiteCases,
  ]);

  const clampedPaletteIdx =
    paletteItems.length === 0
      ? 0
      : Math.min(paletteIdx, paletteItems.length - 1);

  useEffect(() => {
    if (!paletteOpen || paletteNavSourceRef.current !== "keyboard") return;
    const container = paletteListRef.current;
    if (!container) return;
    const activeEl = container.querySelector<HTMLElement>(
      `[data-palette-index="${clampedPaletteIdx}"]`
    );
    activeEl?.scrollIntoView({ block: "nearest" });
  }, [paletteOpen, clampedPaletteIdx]);

  const handlePaletteKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (e.key === "Escape") {
      e.preventDefault();
      setPaletteOpen(false);
    } else if (e.key === "ArrowDown") {
      e.preventDefault();
      if (paletteItems.length > 0) {
        paletteNavSourceRef.current = "keyboard";
        setPaletteIdx((prev) => (prev + 1) % paletteItems.length);
      }
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      if (paletteItems.length > 0) {
        paletteNavSourceRef.current = "keyboard";
        setPaletteIdx(
          (prev) => (prev - 1 + paletteItems.length) % paletteItems.length
        );
      }
    } else if (e.key === "Enter") {
      const target = paletteItems[clampedPaletteIdx];
      if (target) {
        e.preventDefault();
        target.action();
      }
    }
  };

  const handleLaunchEval = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!evalCtx || launching) return;
    setLaunching(true);
    setLaunchError(null);

    const res = await evalCtx.launchEvalRun({
      branch: evalBranch,
      model: evalModel,
      chunking: evalChunking,
    });
    setLaunching(false);

    if (!res.ok) {
      setLaunchError(res.error);
      return;
    }

    setRunModalOpen(false);
    if (pathname !== "/") {
      router.push("/");
    }
  };

  const groupedPalette = useMemo(() => {
    const groups: Array<{
      section: PaletteItem["section"];
      entries: Array<{ item: PaletteItem; flatIndex: number }>;
    }> = [];
    const map = new Map<
      PaletteItem["section"],
      Array<{ item: PaletteItem; flatIndex: number }>
    >();

    paletteItems.forEach((item, flatIndex) => {
      const list = map.get(item.section) ?? [];
      list.push({ item, flatIndex });
      if (!map.has(item.section)) {
        map.set(item.section, list);
        groups.push({ section: item.section, entries: list });
      }
    });

    return groups;
  }, [paletteItems]);

  return (
    <div className="min-h-screen flex flex-col">
      {/* Sticky Translucent Apple Light Header (.top) */}
      <header className="top">
        <Link href="/" className="logo">
          EvalGate
        </Link>
        <span className="m top-meta" aria-hidden="true">
          /
        </span>
        <b className="top-meta whitespace-nowrap">{projectMeta.fullName}</b>
        {projectMeta.baselineSha ? (
          <span className="pill PASS top-meta">
            {projectMeta.defaultBranch}@{projectMeta.baselineSha}
          </span>
        ) : (
          <span className="pill NEUTRAL top-meta">
            {projectMeta.defaultBranch} · no baseline
          </span>
        )}

        <nav className="nav no-scrollbar" aria-label="Primary">
          {NAV_ITEMS.map((item) => {
            const active = item.match(pathname);
            const targetHref =
              item.href === "/runs"
                ? inspectRunId
                  ? buildRunHref(inspectRunId)
                  : "/"
                : item.href;
            return (
              <Link
                key={item.href}
                href={targetHref}
                className={active ? "on" : undefined}
              >
                {item.label}
              </Link>
            );
          })}
        </nav>

        <span className="sp" />

        <button type="button" onClick={openRunModal} className="cta">
          Run eval
        </button>
      </header>

      {/* Main Content */}
      <main className="flex-1 min-w-0 w-full">{children}</main>

      {/* Quick Jump Command Palette (⌘K) */}
      {paletteOpen ? (
        <div
          className="fixed inset-0 z-[70] flex items-start justify-center pt-[10vh] sm:pt-[12vh] px-4"
          role="dialog"
          aria-modal="true"
          aria-label="Quick Jump Command Palette"
          onKeyDown={handlePaletteKeyDown}
        >
          <div
            onClick={() => setPaletteOpen(false)}
            className="fixed inset-0 bg-[rgba(20,24,40,0.28)] backdrop-blur-[4px]"
          />

          <div className="relative z-10 w-full max-w-[580px] rounded-[18px] border border-[var(--ln)] bg-[var(--cd)] shadow-[0_24px_60px_rgba(20,24,40,0.16)] overflow-hidden">
            <div className="px-4 py-3.5 border-b border-[var(--ln)] flex items-center gap-3">
              <SearchIcon className="w-4 h-4 text-[var(--mut)] shrink-0" />
              <input
                ref={paletteInputRef}
                type="text"
                value={paletteQuery}
                onChange={(e) => {
                  paletteNavSourceRef.current = "keyboard";
                  setPaletteQuery(e.target.value);
                  setPaletteIdx(0);
                }}
                placeholder="Jump to PR run, commit SHA, TC-ID, or view..."
                aria-label="Command palette search"
                className="flex-1 bg-transparent text-[14px] text-[var(--ink)] placeholder:text-[var(--mut)] focus:outline-none"
              />
              <button
                type="button"
                onClick={() => setPaletteOpen(false)}
                className="px-2 py-0.5 rounded-[6px] bg-[color-mix(in_srgb,var(--mut)_14%,transparent)] font-mono text-[11px] text-[var(--mut)] hover:text-[var(--ink)]"
              >
                ESC
              </button>
            </div>

            <div
              ref={paletteListRef}
              className="max-h-[380px] overflow-y-auto p-2 space-y-2"
            >
              {groupedPalette.length === 0 ? (
                <div className="py-10 text-center text-[13px] text-[var(--mut)]">
                  No runs, cases, or views match &ldquo;{paletteQuery}&rdquo;.
                </div>
              ) : (
                groupedPalette.map((group) => (
                  <div key={group.section}>
                    <div className="px-3 pt-1.5 pb-1 text-[11px] font-semibold text-[var(--mut)]">
                      {group.section}
                    </div>
                    <div className="space-y-0.5">
                      {group.entries.map(({ item, flatIndex }) => {
                        const isActive = flatIndex === clampedPaletteIdx;
                        return (
                          <button
                            key={item.id}
                            type="button"
                            data-palette-index={flatIndex}
                            onMouseEnter={() => {
                              paletteNavSourceRef.current = "mouse";
                              setPaletteIdx(flatIndex);
                            }}
                            onClick={item.action}
                            className={`w-full flex items-center justify-between gap-3 px-3 py-2.5 rounded-[12px] text-left transition-colors duration-100 ${
                              isActive
                                ? "bg-[color-mix(in_srgb,var(--acc)_8%,transparent)]"
                                : "hover:bg-[color-mix(in_srgb,var(--mut)_7%,transparent)]"
                            }`}
                          >
                            <div className="min-w-0 flex-1">
                              <div className="flex items-center gap-2">
                                {item.monoTag ? (
                                  <code className="shrink-0">
                                    {item.monoTag}
                                  </code>
                                ) : null}
                                <span className="text-[13.5px] font-semibold text-[var(--ink)] truncate">
                                  {item.title}
                                </span>
                              </div>
                              <div className="mt-0.5 text-[12px] text-[var(--mut)] truncate">
                                {item.subtitle}
                              </div>
                            </div>

                            <div className="flex items-center gap-2 shrink-0">
                              {item.status ? (
                                <StatusPill status={item.status} />
                              ) : null}
                              <ChevronRightIcon
                                className={`w-3.5 h-3.5 transition-opacity duration-100 ${
                                  isActive
                                    ? "text-[var(--ink)] opacity-100"
                                    : "text-[var(--mut)] opacity-40"
                                }`}
                              />
                            </div>
                          </button>
                        );
                      })}
                    </div>
                  </div>
                ))
              )}
            </div>

            <div className="px-4 py-2.5 bg-[var(--bg)] border-t border-[var(--ln)] flex items-center justify-between text-[12px] text-[var(--mut)]">
              <div className="flex items-center gap-3">
                <span>
                  <code>↑↓</code> Navigate
                </span>
                <span>
                  <code>↵</code> Open
                </span>
                <span>
                  <code>Esc</code> Close
                </span>
              </div>
              <span className="tabular-nums">
                {runs.length} runs · {suiteCases.length} cases
              </span>
            </div>
          </div>
        </div>
      ) : null}

      {/* Trigger Evaluation Run Modal (Pure Apple Light) */}
      {runModalOpen ? (
        <div
          className="fixed inset-0 z-[70] flex items-center justify-center px-4"
          role="dialog"
          aria-modal="true"
          aria-labelledby="run-eval-modal-title"
        >
          <div
            onClick={() => setRunModalOpen(false)}
            className="fixed inset-0 bg-[rgba(20,24,40,0.28)] backdrop-blur-[4px]"
          />

          <form
            onSubmit={handleLaunchEval}
            className="relative z-10 w-full max-w-[470px] rounded-[18px] border border-[var(--ln)] bg-[var(--cd)] shadow-[0_24px_60px_rgba(20,24,40,0.16)] overflow-hidden"
          >
            <div className="px-6 py-5 border-b border-[var(--ln)] flex items-start justify-between gap-4">
              <div>
                <h2
                  id="run-eval-modal-title"
                  className="text-[21px] font-extrabold tracking-[-0.03em] leading-[1.2] text-[var(--ink)]"
                >
                  Run eval
                </h2>
                <p className="text-[13px] text-[var(--mut)] mt-1">
                  Execute {projectMeta.suiteName} ({projectMeta.suiteVersion} ·{" "}
                  {suiteCases.length || 25} cases) against{" "}
                  <code>
                    {projectMeta.defaultBranch}
                    {projectMeta.baselineSha
                      ? `@${projectMeta.baselineSha}`
                      : ""}
                  </code>
                </p>
              </div>
              <button
                type="button"
                onClick={() => setRunModalOpen(false)}
                aria-label="Close evaluation modal"
                className="x2 shrink-0"
              >
                <XIcon className="w-4 h-4" />
              </button>
            </div>

            <div className="p-6 space-y-4">
              {launchError ? (
                <div className="px-4 py-2.5 rounded-[12px] bg-[var(--badb)] text-[13px] font-medium text-[var(--bad)]">
                  {launchError}
                </div>
              ) : null}

              <div className="space-y-1.5">
                <label className="block text-[13px] font-semibold text-[var(--ink)]">
                  Target Branch / Ref
                </label>
                <MonochromeSelect
                  ariaLabel="Target Branch"
                  value={evalBranch}
                  onChange={setEvalBranch}
                  mono
                  fullWidth
                  size="md"
                  options={[
                    {
                      value: "canary/gemini-2-pro",
                      label: "canary/gemini-2-pro",
                      meta: "7b4f91e",
                    },
                    {
                      value: "feat/ast-chunking-flash",
                      label: "feat/ast-chunking-flash",
                      meta: "PR #42",
                    },
                    {
                      value: projectMeta.defaultBranch,
                      label: projectMeta.defaultBranch,
                      meta: projectMeta.baselineSha ?? "bootstrap",
                    },
                  ]}
                />
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div className="space-y-1.5">
                  <label className="block text-[13px] font-semibold text-[var(--ink)]">
                    Candidate Model
                  </label>
                  <MonochromeSelect
                    ariaLabel="Candidate Model"
                    value={evalModel}
                    onChange={setEvalModel}
                    mono
                    fullWidth
                    size="md"
                    options={[
                      {
                        value: "gemini-2.0-pro-exp",
                        label: "gemini-2.0-pro-exp",
                      },
                      { value: "gemini-2.0-flash", label: "gemini-2.0-flash" },
                      { value: "gemini-1.5-pro", label: "gemini-1.5-pro" },
                      {
                        value: "mock-deterministic",
                        label: "mock-deterministic",
                      },
                    ]}
                  />
                </div>

                <div className="space-y-1.5">
                  <label className="block text-[13px] font-semibold text-[var(--ink)]">
                    Chunking Strategy
                  </label>
                  <MonochromeSelect
                    ariaLabel="Chunking Strategy"
                    value={evalChunking}
                    onChange={setEvalChunking}
                    mono
                    fullWidth
                    size="md"
                    options={[
                      { value: "ast-treesitter", label: "ast-treesitter" },
                      { value: "regex-512", label: "regex-512" },
                    ]}
                  />
                </div>
              </div>

              <div className="px-4 py-3 rounded-[14px] border border-[var(--ln)] flex items-center justify-between text-[13px]">
                <span className="text-[var(--mut)]">Est. runtime &amp; cost</span>
                <span className="font-semibold text-[var(--ink)]">
                  {evalModel === "mock-deterministic" ? "~1s" : "~45s"} ·{" "}
                  {evalModel === "gemini-2.0-flash"
                    ? "$0.0257"
                    : evalModel === "mock-deterministic"
                      ? "$0.0000"
                      : "$0.0312"}
                </span>
              </div>

              <div className="pt-2 flex items-center justify-end gap-2.5">
                <button
                  type="button"
                  onClick={() => setRunModalOpen(false)}
                  disabled={launching}
                  className="btn-pill"
                >
                  Cancel
                </button>
                <button type="submit" disabled={launching} className="cta">
                  {launching ? "Starting…" : "Start evaluation"}
                </button>
              </div>
            </div>
          </form>
        </div>
      ) : null}
    </div>
  );
}

export function AppShell({
  projectMeta,
  initialRuns,
  initialCounts,
  initialCases,
  children,
}: {
  projectMeta: ProjectMeta;
  initialRuns: EvalRun[];
  initialCounts: RunFilterCounts | null;
  initialCases: GoldenTestCase[];
  children: React.ReactNode;
}) {
  return (
    <EvalProvider
      initialRuns={initialRuns}
      initialCounts={initialCounts}
      suiteName={projectMeta.suiteName}
      suiteVersion={projectMeta.suiteVersion}
    >
      <AppShellInner projectMeta={projectMeta} suiteCases={initialCases}>
        {children}
      </AppShellInner>
    </EvalProvider>
  );
}

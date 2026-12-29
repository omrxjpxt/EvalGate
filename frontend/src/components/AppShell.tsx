"use client";

import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import Link from "next/link";
import { AnimatePresence, motion } from "framer-motion";
import { usePathname, useRouter } from "next/navigation";
import {
  DROPDOWN_VARIANTS,
  EASE_APPLE,
  MODAL_BACKDROP_VARIANTS,
  MODAL_PANEL_VARIANTS,
  SPRING_SNAPPY,
} from "@/lib/motion";
import {
  ApiClientError,
  fetchProjectsBff,
  fetchProvidersStatusBff,
  switchActiveProjectBff,
} from "@/lib/api-client";
import { buildRunHref, buildSuiteCaseHref } from "@/lib/path-safety";
import { useDialogA11y } from "@/lib/useDialogA11y";
import type {
  CaseDiffStatus,
  CreateProjectResponse,
  EvalRun,
  GoldenTestCase,
  ProjectMeta,
  ProjectSummary,
  ProviderId,
  ProvidersStatusResponse,
  ProviderStatusItem,
  RunFilterCounts,
  RunVerdict,
} from "@/lib/types";
import {
  CheckIcon,
  ChevronDownIcon,
  ChevronRightIcon,
  PlusIcon,
  SearchIcon,
  XIcon,
} from "./icons";
import { StatusPill } from "./StatusPill";
import { MonochromeSelect } from "./MonochromeSelect";
import { NewProjectModal } from "./NewProjectModal";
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

const FALLBACK_PROVIDERS: ProviderStatusItem[] = [
  {
    id: "http-endpoint",
    label: "HTTP Endpoint",
    configured: true,
    simulated: false,
    allowLocalTargets: false,
    missingEnvHint: null,
    defaultBaseUrl: null,
    defaultModel: "http-target",
    supportedModels: [],
  },
  {
    id: "openai-compatible",
    label: "OpenAI-Compatible",
    configured: false,
    simulated: false,
    allowLocalTargets: false,
    missingEnvHint:
      "Set OPENAI_COMPATIBLE_BASE_URL or OPENAI_API_KEY in backend .env.",
    defaultBaseUrl: "https://api.openai.com/v1",
    defaultModel: "gpt-4o-mini",
    supportedModels: ["gpt-4o-mini", "gpt-4o"],
  },
  {
    id: "gemini",
    label: "Gemini",
    configured: false,
    simulated: false,
    allowLocalTargets: false,
    missingEnvHint: "Set GEMINI_API_KEY in repository-root .env.",
    defaultBaseUrl: null,
    defaultModel: "gemini-3.5-flash-lite",
    supportedModels: [
      "gemini-3.5-flash-lite",
      "gemini-helium",
      "gemini-3.8-flash",
      "gemini-4-hydrogen",
    ],
  },
  {
    id: "mock-deterministic",
    label: "Demo (Mock)",
    configured: true,
    simulated: true,
    allowLocalTargets: false,
    missingEnvHint: null,
    defaultBaseUrl: null,
    defaultModel: "mock-deterministic",
    supportedModels: ["mock-deterministic"],
  },
];

const SANDBOX_PROJECT_SLUG = "acme/codebase-ai";
const SAFE_GEMINI_MODEL_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$/;

function isValidGeminiModelId(model: string): boolean {
  const trimmed = model.trim();
  return Boolean(trimmed) && !trimmed.includes("..") && SAFE_GEMINI_MODEL_RE.test(trimmed);
}

function SmoothHeightSlot({ children }: { children: React.ReactNode }) {
  const innerRef = useRef<HTMLDivElement | null>(null);
  const [height, setHeight] = useState<number | "auto">("auto");
  const [animateHeight, setAnimateHeight] = useState(false);

  useLayoutEffect(() => {
    const el = innerRef.current;
    if (!el) return;
    const update = () => {
      const next = el.offsetHeight;
      setHeight((prev) => (prev === next ? prev : next));
    };
    update();
    const rafId = requestAnimationFrame(() => setAnimateHeight(true));
    const observer = new ResizeObserver(update);
    observer.observe(el);
    return () => {
      cancelAnimationFrame(rafId);
      observer.disconnect();
    };
  }, []);

  return (
    <div
      style={{
        height: height === "auto" ? "auto" : `${height}px`,
        transition: animateHeight
          ? "height 180ms cubic-bezier(0.22, 1, 0.36, 1)"
          : undefined,
      }}
      className="!mt-0 overflow-hidden"
    >
      <div ref={innerRef}>{children}</div>
    </div>
  );
}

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
  initialProjects,
  isOperator: initialIsOperator,
  isAuthenticated,
  suiteCases,
  initialProvidersStatus,
  children,
}: {
  projectMeta: ProjectMeta;
  initialProjects: ProjectSummary[];
  isOperator: boolean;
  isAuthenticated: boolean;
  suiteCases: GoldenTestCase[];
  initialProvidersStatus: ProvidersStatusResponse | null;
  children: React.ReactNode;
}) {
  const pathname = usePathname();
  const router = useRouter();
  const evalCtx = useEvalContext();
  const runs = useMemo(() => evalCtx?.runs ?? [], [evalCtx?.runs]);

  const [projects, setProjects] = useState<ProjectSummary[]>(initialProjects);
  const [isOperator, setIsOperator] = useState(initialIsOperator);
  const [switcherOpen, setSwitcherOpen] = useState(false);
  const [switchingSlug, setSwitchingSlug] = useState<string | null>(null);
  const [switchError, setSwitchError] = useState<string | null>(null);
  const [signingOut, setSigningOut] = useState(false);
  const switcherRef = useRef<HTMLDivElement | null>(null);

  const handleSignOut = async () => {
    if (signingOut) return;
    setSigningOut(true);
    try {
      const res = await fetch("/api/auth/logout", { method: "POST" });
      const data = (await res.json().catch(() => null)) as {
        required?: boolean;
      } | null;
      if (data?.required) {
        router.replace("/login");
      }
      router.refresh();
    } finally {
      setSigningOut(false);
    }
  };

  const [newProjectOpen, setNewProjectOpen] = useState(false);

  const [paletteOpen, setPaletteOpen] = useState(false);
  const [paletteQuery, setPaletteQuery] = useState("");
  const [paletteIdx, setPaletteIdx] = useState(0);
  const paletteInputRef = useRef<HTMLInputElement | null>(null);
  const paletteDialogRef = useRef<HTMLDivElement | null>(null);
  const paletteListRef = useRef<HTMLDivElement | null>(null);
  const paletteNavSourceRef = useRef<"keyboard" | "mouse">("keyboard");
  const runModalRef = useRef<HTMLFormElement | null>(null);

  const [providersStatus, setProvidersStatus] =
    useState<ProvidersStatusResponse | null>(initialProvidersStatus);
  const [runModalOpen, setRunModalOpen] = useState(false);
  const [evalProvider, setEvalProvider] = useState<ProviderId>("mock-deterministic");
  const [evalBranch, setEvalBranch] = useState(projectMeta.defaultBranch || "main");
  const [evalModel, setEvalModel] = useState("mock-deterministic");
  const [evalCustomGeminiModel, setEvalCustomGeminiModel] = useState(false);
  const [evalBaseUrl, setEvalBaseUrl] = useState("https://api.openai.com/v1");
  const [evalTargetUrl, setEvalTargetUrl] = useState("");
  const [evalChunking, setEvalChunking] = useState("");
  const [launching, setLaunching] = useState(false);
  const [launchError, setLaunchError] = useState<string | null>(null);

  useEffect(() => {
    setProjects(initialProjects);
  }, [initialProjects]);

  useEffect(() => {
    setIsOperator(initialIsOperator);
  }, [initialIsOperator]);

  useEffect(() => {
    setEvalBranch(projectMeta.defaultBranch || "main");
  }, [projectMeta.defaultBranch, projectMeta.fullName]);

  useEffect(() => {
    if (!switcherOpen) return;
    const onPointer = (e: MouseEvent) => {
      if (
        switcherRef.current &&
        !switcherRef.current.contains(e.target as Node)
      ) {
        setSwitcherOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setSwitcherOpen(false);
      }
    };
    document.addEventListener("mousedown", onPointer);
    window.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onPointer);
      window.removeEventListener("keydown", onKey);
    };
  }, [switcherOpen]);

  const providerItems = useMemo(
    () => providersStatus?.providers ?? FALLBACK_PROVIDERS,
    [providersStatus]
  );

  const allowLocalTargets = providersStatus?.allowLocalTargets ?? false;

  const activeProviderMeta = useMemo(
    () =>
      providerItems.find((p) => p.id === evalProvider) ?? providerItems[0],
    [evalProvider, providerItems]
  );

  const applyProviderDefaults = useCallback(
    (nextId: ProviderId, items: ProviderStatusItem[]) => {
      const meta = items.find((p) => p.id === nextId);
      setEvalProvider(nextId);
      setLaunchError(null);
      if (nextId === "mock-deterministic") {
        setEvalModel("mock-deterministic");
        setEvalCustomGeminiModel(false);
      } else if (nextId === "gemini") {
        setEvalCustomGeminiModel(false);
        setEvalModel(meta?.defaultModel ?? "gemini-3.5-flash-lite");
      } else if (nextId === "openai-compatible") {
        setEvalCustomGeminiModel(false);
        setEvalModel(meta?.defaultModel ?? "gpt-4o-mini");
        if (meta?.defaultBaseUrl) {
          setEvalBaseUrl(meta.defaultBaseUrl);
        }
      } else if (nextId === "http-endpoint") {
        setEvalCustomGeminiModel(false);
        setEvalModel(meta?.defaultModel ?? "http-target");
      }
    },
    []
  );

  const openRunModal = useCallback(() => {
    setPaletteOpen(false);
    setSwitcherOpen(false);
    setLaunchError(null);
    setRunModalOpen(true);

    void fetchProvidersStatusBff()
      .then((res) => {
        setProvidersStatus(res);
        const openai = res.providers.find((p) => p.id === "openai-compatible");
        if (openai?.defaultBaseUrl) {
          setEvalBaseUrl((prev) =>
            prev && prev !== "https://api.openai.com/v1"
              ? prev
              : openai.defaultBaseUrl ?? prev
          );
        }
      })
      .catch(() => {
        // Keep previously loaded provider readiness state.
      });
  }, []);

  const openSwitcher = () => {
    setSwitchError(null);
    setSwitcherOpen((prev) => {
      const next = !prev;
      if (next) {
        void fetchProjectsBff()
          .then((res) => {
            setProjects(res.items);
            setIsOperator(res.isOperator);
          })
          .catch(() => {
            // Keep hydrated project list on transient refresh failure.
          });
      }
      return next;
    });
  };

  const handleSwitchProject = async (slug: string) => {
    if (switchingSlug || slug === projectMeta.fullName) {
      setSwitcherOpen(false);
      return;
    }
    setSwitchingSlug(slug);
    setSwitchError(null);
    try {
      await switchActiveProjectBff(slug);
      setSwitcherOpen(false);
      router.push("/");
      router.refresh();
    } catch (err) {
      setSwitchError(
        err instanceof ApiClientError
          ? err.message
          : "Failed to switch project."
      );
    } finally {
      setSwitchingSlug(null);
    }
  };

  const handleProjectCreated = (result: CreateProjectResponse) => {
    setNewProjectOpen(false);
    setProjects((prev) => [
      ...prev.filter((p) => p.slug !== result.project.slug),
      result.project,
    ]);
    router.push("/");
    router.refresh();
  };

  const inspectRunId = useMemo(() => {
    const failed = runs.find((r) => r.verdict === "FAIL");
    return failed?.id ?? runs[0]?.id ?? null;
  }, [runs]);

  useEffect(() => {
    const onGlobalKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((prev) => {
          if (!prev) {
            setRunModalOpen(false);
            setNewProjectOpen(false);
            setSwitcherOpen(false);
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

  useDialogA11y({
    open: paletteOpen,
    containerRef: paletteDialogRef,
    initialFocusRef: paletteInputRef,
    onClose: () => setPaletteOpen(false),
  });

  useDialogA11y({
    open: runModalOpen,
    containerRef: runModalRef,
    onClose: () => setRunModalOpen(false),
    disableClose: launching,
  });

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
        subtitle: "Trigger a suite sweep against a branch & provider",
        monoTag: "Action",
        action: () => {
          openRunModal();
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
    openRunModal,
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

  const customGeminiModelInvalid =
    evalProvider === "gemini" &&
    evalCustomGeminiModel &&
    evalModel.trim().length > 0 &&
    !isValidGeminiModelId(evalModel);

  const canSubmitRun = useMemo(() => {
    if (suiteCases.length === 0) return false;
    if (!activeProviderMeta.configured) return false;
    if (!evalBranch.trim()) return false;
    if (evalProvider === "http-endpoint" && !evalTargetUrl.trim()) return false;
    if (evalProvider === "openai-compatible" && !evalModel.trim()) return false;
    if (evalProvider === "gemini") {
      if (!evalModel.trim() || !isValidGeminiModelId(evalModel)) return false;
    }
    return true;
  }, [
    activeProviderMeta.configured,
    evalBranch,
    evalModel,
    evalProvider,
    evalTargetUrl,
    suiteCases.length,
  ]);

  const handleLaunchEval = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!evalCtx || launching || !canSubmitRun) return;
    setLaunching(true);
    setLaunchError(null);

    const targetUrl =
      evalProvider === "http-endpoint"
        ? evalTargetUrl.trim()
        : evalProvider === "openai-compatible"
          ? evalBaseUrl.trim() || null
          : null;

    const modelToSend =
      evalProvider === "mock-deterministic"
        ? "mock-deterministic"
        : evalModel.trim() || activeProviderMeta.defaultModel || "default";

    const variantToSend = evalChunking.trim() || "default";

    const res = await evalCtx.launchEvalRun({
      branch: evalBranch.trim() || projectMeta.defaultBranch,
      provider: evalProvider,
      model: modelToSend,
      chunking: variantToSend,
      targetUrl,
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

  const switcherProjects = useMemo(() => {
    if (projects.length > 0) return projects;
    return [
      {
        slug: projectMeta.fullName,
        org: projectMeta.org,
        name: projectMeta.name,
        defaultBranch: projectMeta.defaultBranch,
        defaultSuiteSlug: projectMeta.suiteName,
        suiteVersion: projectMeta.suiteVersion,
        baselineSha: projectMeta.baselineSha,
        runCount: runs.length,
      },
    ];
  }, [projectMeta, projects, runs.length]);

  return (
    <div className="min-h-screen flex flex-col">
      {/* Sticky Translucent Apple Light Header (.top) */}
      <header className="top">
        <Link href="/" className="logo">
          EvalGate
        </Link>
        <span className="m hidden sm:inline" aria-hidden="true">
          /
        </span>

        {/* Project Switcher Dropdown */}
        <div ref={switcherRef} className="relative min-w-0">
          <button
            type="button"
            onClick={openSwitcher}
            aria-haspopup="menu"
            aria-expanded={switcherOpen}
            aria-label="Switch project"
            className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full font-semibold text-[14px] text-[var(--ink)] hover:bg-[color-mix(in_srgb,var(--mut)_10%,transparent)] transition-colors whitespace-nowrap max-w-[180px] sm:max-w-none"
          >
            <span className="truncate">{projectMeta.fullName}</span>
            <motion.span
              className="inline-flex shrink-0"
              animate={{ rotate: switcherOpen ? 180 : 0 }}
              transition={SPRING_SNAPPY}
            >
              <ChevronDownIcon
                className={`w-3.5 h-3.5 transition-colors duration-150 ${
                  switcherOpen ? "text-[var(--ink)]" : "text-[var(--mut)]"
                }`}
              />
            </motion.span>
          </button>

          <AnimatePresence>
            {switcherOpen ? (
              <motion.div
                role="menu"
                aria-label="Projects"
                variants={DROPDOWN_VARIANTS}
                initial="hidden"
                animate="visible"
                exit="hidden"
                style={{ transformOrigin: "top left" }}
                className="absolute left-0 top-full mt-2 z-[60] w-[250px] sm:w-[280px] max-w-[calc(100vw-32px)] rounded-[14px] border border-[var(--ln)] bg-[var(--cd)] p-1.5 shadow-[0_12px_32px_rgba(0,0,0,0.10)]"
              >
                <div className="px-2.5 py-1.5 text-[11px] font-semibold text-[var(--mut)]">
                  Projects
                </div>
                {switchError ? (
                  <div className="mx-1.5 mb-1.5 px-2.5 py-1.5 rounded-[9px] bg-[var(--badb)] text-[12px] text-[var(--bad)]">
                    {switchError}
                  </div>
                ) : null}
                <div className="max-h-[260px] overflow-y-auto space-y-0.5">
                  {switcherProjects.map((proj) => {
                    const isActive = proj.slug === projectMeta.fullName;
                    const isBusy = switchingSlug === proj.slug;
                    return (
                      <button
                        key={proj.slug}
                        type="button"
                        role="menuitem"
                        disabled={isBusy}
                        onClick={() => void handleSwitchProject(proj.slug)}
                        className={`w-full flex items-center justify-between gap-2 px-2.5 py-2 rounded-[9px] text-left transition-colors ${
                          isActive
                            ? "bg-[color-mix(in_srgb,var(--acc)_8%,transparent)]"
                            : "hover:bg-[color-mix(in_srgb,var(--mut)_8%,transparent)]"
                        }`}
                      >
                        <div className="min-w-0">
                          <div className="flex items-center gap-1.5 min-w-0">
                            <span className="text-[13px] font-semibold text-[var(--ink)] truncate">
                              {proj.slug}
                            </span>
                            {proj.slug === SANDBOX_PROJECT_SLUG ? (
                              <span className="inline-flex items-center px-1.5 py-[1px] rounded-full text-[10px] font-semibold tracking-[0.02em] NEUTRAL shrink-0">
                                Sandbox
                              </span>
                            ) : null}
                          </div>
                          <div className="text-[11.5px] text-[var(--mut)] tabular-nums">
                            {proj.runCount}{" "}
                            {proj.runCount === 1 ? "run" : "runs"} ·{" "}
                            {proj.defaultBranch}
                          </div>
                        </div>
                        <CheckIcon
                          className={`w-3.5 h-3.5 shrink-0 transition-opacity duration-150 ${
                            isActive
                              ? "opacity-100 text-[var(--ink)]"
                              : "opacity-0"
                          }`}
                        />
                      </button>
                    );
                  })}
                </div>

                {isOperator ? (
                  <>
                    <div className="my-1.5 border-t border-[var(--ln)]" />
                    <button
                      type="button"
                      role="menuitem"
                      onClick={() => {
                        setSwitcherOpen(false);
                        setNewProjectOpen(true);
                      }}
                      className="w-full flex items-center gap-2 px-2.5 py-2 rounded-[9px] text-left text-[13px] font-semibold text-[var(--ink)] hover:bg-[color-mix(in_srgb,var(--mut)_8%,transparent)] transition-colors"
                    >
                      <PlusIcon className="w-3.5 h-3.5" />
                      <span>New project</span>
                    </button>
                  </>
                ) : null}
              </motion.div>
            ) : null}
          </AnimatePresence>
        </div>

        {projectMeta.baselineSha ? (
          <span className="pill PASS top-meta">
            {projectMeta.defaultBranch}@{projectMeta.baselineSha}
          </span>
        ) : (
          <span className="pill NEUTRAL top-meta">
            {projectMeta.defaultBranch} · no baseline
          </span>
        )}

        <nav className="nav nav-motion no-scrollbar" aria-label="Primary">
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
                {active ? (
                  <motion.span
                    layoutId="nav-active-pill"
                    transition={SPRING_SNAPPY}
                    className="absolute inset-0 rounded-full bg-[var(--ink)]"
                    aria-hidden="true"
                  />
                ) : null}
                <span className="relative z-10">{item.label}</span>
              </Link>
            );
          })}
        </nav>

        <span className="sp" />

        {isAuthenticated ? (
          <button
            type="button"
            onClick={() => void handleSignOut()}
            disabled={signingOut}
            className="btn-pill text-[13px] py-2 px-3.5"
          >
            {signingOut ? "Signing out…" : "Sign out"}
          </button>
        ) : null}

        <button type="button" onClick={openRunModal} className="cta">
          Run eval
        </button>
      </header>

      {/* Main Content */}
      <main className="flex-1 min-w-0 w-full">{children}</main>

      {/* New Project Modal */}
      <NewProjectModal
        open={newProjectOpen}
        onClose={() => setNewProjectOpen(false)}
        onCreated={handleProjectCreated}
      />

      {/* Quick Jump Command Palette (⌘K) */}
      <AnimatePresence>
        {paletteOpen ? (
          <div
            className="fixed inset-0 z-[70] flex items-start justify-center pt-[10vh] sm:pt-[12vh] px-4"
            role="dialog"
            aria-modal="true"
            aria-label="Quick Jump Command Palette"
            onKeyDown={handlePaletteKeyDown}
          >
            <motion.div
              variants={MODAL_BACKDROP_VARIANTS}
              initial="hidden"
              animate="visible"
              exit="hidden"
              onClick={() => setPaletteOpen(false)}
              className="fixed inset-0 bg-[rgba(20,24,40,0.28)] backdrop-blur-[4px]"
            />

            <motion.div
              ref={paletteDialogRef}
              variants={MODAL_PANEL_VARIANTS}
              initial="hidden"
              animate="visible"
              exit="hidden"
              className="relative z-10 w-full max-w-[580px] rounded-[18px] border border-[var(--ln)] bg-[var(--cd)] shadow-[0_24px_60px_rgba(20,24,40,0.16)] overflow-hidden"
            >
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
                {runs.length} {runs.length === 1 ? "run" : "runs"} ·{" "}
                {suiteCases.length}{" "}
                {suiteCases.length === 1 ? "case" : "cases"}
              </span>
            </div>
            </motion.div>
          </div>
        ) : null}
      </AnimatePresence>

      {/* Trigger Evaluation Run Modal (Design A + Live Provider Readiness) */}
      <AnimatePresence>
        {runModalOpen ? (
          <div
            className="fixed inset-0 z-[70] flex items-start justify-center pt-[7vh] sm:pt-[10vh] pb-6 px-4"
            role="dialog"
            aria-modal="true"
            aria-labelledby="run-eval-modal-title"
          >
            <motion.div
              variants={MODAL_BACKDROP_VARIANTS}
              initial="hidden"
              animate="visible"
              exit="hidden"
              onClick={() => {
                if (!launching) setRunModalOpen(false);
              }}
              className="fixed inset-0 bg-[rgba(20,24,40,0.28)] backdrop-blur-[4px]"
            />

            <motion.form
              ref={runModalRef}
              variants={MODAL_PANEL_VARIANTS}
              initial="hidden"
              animate="visible"
              exit="hidden"
              onSubmit={handleLaunchEval}
              className="relative z-10 w-full max-w-[520px] max-h-[86vh] flex flex-col rounded-[18px] border border-[var(--ln)] bg-[var(--cd)] shadow-[0_24px_60px_rgba(20,24,40,0.16)] overflow-hidden"
            >
            <div className="px-6 py-5 border-b border-[var(--ln)] flex items-start justify-between gap-4 shrink-0">
              <div>
                <h2
                  id="run-eval-modal-title"
                  className="text-[21px] font-extrabold tracking-[-0.03em] leading-[1.2] text-[var(--ink)]"
                >
                  Run eval
                </h2>
                <p className="text-[13px] text-[var(--mut)] mt-1">
                  Execute {projectMeta.suiteName} ({projectMeta.suiteVersion} ·{" "}
                  {suiteCases.length}{" "}
                  {suiteCases.length === 1 ? "case" : "cases"}) against{" "}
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
                onClick={() => {
                  if (!launching) setRunModalOpen(false);
                }}
                disabled={launching}
                aria-label="Close evaluation modal"
                className="x2 shrink-0 disabled:opacity-40"
              >
                <XIcon className="w-4 h-4" />
              </button>
            </div>

            <div className="flex-1 overflow-y-auto p-6 space-y-4">
              {launchError ? (
                <div className="px-4 py-2.5 rounded-[12px] bg-[var(--badb)] text-[13px] font-medium text-[var(--bad)]">
                  {launchError}
                </div>
              ) : null}

              {suiteCases.length === 0 ? (
                <div className="px-4 py-2.5 rounded-[12px] bg-[var(--wnb)] text-[13px] font-medium text-[var(--wn)]">
                  This suite has 0 test cases. Add at least one case in{" "}
                  <Link
                    href="/suites"
                    onClick={() => setRunModalOpen(false)}
                    className="underline font-semibold"
                  >
                    Test Suites
                  </Link>{" "}
                  before running an evaluation.
                </div>
              ) : null}

              {/* Provider Selector with Real Backend Status Badges */}
              <div className="space-y-1.5">
                <label className="block text-[13px] font-semibold text-[var(--ink)]">
                  Provider
                </label>
                <div
                  className="grid grid-cols-1 sm:grid-cols-2 gap-2"
                  role="radiogroup"
                  aria-label="Evaluation provider"
                >
                  {providerItems.map((prov) => {
                    const selected = evalProvider === prov.id;
                    return (
                      <button
                        key={prov.id}
                        type="button"
                        role="radio"
                        aria-checked={selected}
                        onClick={() =>
                          applyProviderDefaults(prov.id, providerItems)
                        }
                        className={`relative flex flex-col items-start gap-1.5 px-3.5 py-3 rounded-[12px] border text-left transition-[border-color,background-color,transform] duration-150 ease-out active:scale-[0.985] ${
                          selected
                            ? "border-[var(--ink)] bg-[color-mix(in_srgb,var(--acc)_6%,transparent)]"
                            : "border-[var(--ln)] bg-[var(--cd)] hover:border-[var(--mut)]"
                        }`}
                      >
                        <span className="text-[13px] font-semibold leading-snug text-[var(--ink)] whitespace-nowrap">
                          {prov.label}
                        </span>
                        <span
                          className={`pill ${
                            prov.configured ? "PASS" : "FAIL"
                          } shrink-0`}
                        >
                          {prov.configured ? "Ready" : "Missing API Key"}
                        </span>
                      </button>
                    );
                  })}
                </div>
                <p
                  className={`min-h-[18px] text-[12px] pt-0.5 transition-opacity duration-150 ${
                    !activeProviderMeta.configured &&
                    activeProviderMeta.missingEnvHint
                      ? "text-[var(--bad)] opacity-100"
                      : activeProviderMeta.simulated
                        ? "text-[var(--mut)] opacity-100"
                        : "opacity-0 select-none"
                  }`}
                  aria-hidden={
                    activeProviderMeta.configured &&
                    !activeProviderMeta.simulated
                  }
                >
                  {!activeProviderMeta.configured &&
                  activeProviderMeta.missingEnvHint
                    ? activeProviderMeta.missingEnvHint
                    : activeProviderMeta.simulated
                      ? "Simulated offline provider — no external API calls."
                      : "\u00a0"}
                </p>
              </div>

              {/* Dynamic Provider-Specific Inputs (top-anchored smooth height, zero mode="wait" freeze) */}
              <SmoothHeightSlot>
                {evalProvider === "http-endpoint" ? (
                  <motion.div
                    key="fields-http"
                    initial={{ opacity: 0 }}
                    animate={{ opacity: 1 }}
                    transition={{ duration: 0.14, ease: EASE_APPLE }}
                    className="pt-4 space-y-3"
                  >
                    <div className="space-y-1.5">
                      <label
                        htmlFor="eval-target-url"
                        className="block text-[13px] font-semibold text-[var(--ink)]"
                      >
                        Target URL
                      </label>
                      <input
                        id="eval-target-url"
                        type="url"
                        required
                        value={evalTargetUrl}
                        onChange={(e) => setEvalTargetUrl(e.target.value)}
                        placeholder={
                          allowLocalTargets
                            ? "http://127.0.0.1:8080/eval"
                            : "https://staging.example.com/eval"
                        }
                        className="w-full h-10 px-3.5 rounded-[12px] border border-[var(--ln)] bg-[var(--cd)] font-mono text-[12.5px] text-[var(--ink)] placeholder:text-[var(--mut)] transition-colors"
                      />
                      <p className="text-[11.5px] text-[var(--mut)]">
                        {allowLocalTargets
                          ? "Local loopback targets enabled for dev. Cloud metadata IPs stay blocked."
                          : "Public HTTPS only (SSRF-pinned). Set EVALGATE_ALLOW_LOCAL_TARGETS=true in dev for localhost."}
                      </p>
                    </div>
                    <div className="space-y-1.5">
                      <label
                        htmlFor="eval-http-model"
                        className="block text-[13px] font-semibold text-[var(--ink)]"
                      >
                        Model Label
                      </label>
                      <input
                        id="eval-http-model"
                        type="text"
                        value={evalModel}
                        onChange={(e) => setEvalModel(e.target.value)}
                        placeholder="http-target"
                        className="w-full h-10 px-3.5 rounded-[12px] border border-[var(--ln)] bg-[var(--cd)] font-mono text-[12.5px] text-[var(--ink)] transition-colors"
                      />
                    </div>
                  </motion.div>
                ) : evalProvider === "openai-compatible" ? (
                  <motion.div
                    key="fields-openai"
                    initial={{ opacity: 0 }}
                    animate={{ opacity: 1 }}
                    transition={{ duration: 0.14, ease: EASE_APPLE }}
                    className="pt-4 space-y-3"
                  >
                    <div className="space-y-1.5">
                      <label
                        htmlFor="eval-openai-base"
                        className="block text-[13px] font-semibold text-[var(--ink)]"
                      >
                        Base URL
                      </label>
                      <input
                        id="eval-openai-base"
                        type="url"
                        value={evalBaseUrl}
                        onChange={(e) => setEvalBaseUrl(e.target.value)}
                        placeholder={
                          allowLocalTargets
                            ? "http://127.0.0.1:11434/v1"
                            : "https://api.openai.com/v1"
                        }
                        className="w-full h-10 px-3.5 rounded-[12px] border border-[var(--ln)] bg-[var(--cd)] font-mono text-[12.5px] text-[var(--ink)] placeholder:text-[var(--mut)] transition-colors"
                      />
                      <p className="text-[11.5px] text-[var(--mut)]">
                        {allowLocalTargets
                          ? "Works with OpenAI, Groq, OpenRouter, or local Ollama/vLLM (/v1)."
                          : "Supports HTTPS OpenAI, Groq, OpenRouter, or vLLM gateways (SSRF-pinned)."}
                      </p>
                    </div>
                    <div className="space-y-1.5">
                      <label
                        htmlFor="eval-openai-model"
                        className="block text-[13px] font-semibold text-[var(--ink)]"
                      >
                        Model
                      </label>
                      <input
                        id="eval-openai-model"
                        type="text"
                        required
                        value={evalModel}
                        onChange={(e) => setEvalModel(e.target.value)}
                        placeholder="gpt-4o-mini"
                        className="w-full h-10 px-3.5 rounded-[12px] border border-[var(--ln)] bg-[var(--cd)] font-mono text-[12.5px] text-[var(--ink)] placeholder:text-[var(--mut)] transition-colors"
                      />
                    </div>
                  </motion.div>
                ) : evalProvider === "gemini" ? (
                  <motion.div
                    key="fields-gemini"
                    initial={{ opacity: 0 }}
                    animate={{ opacity: 1 }}
                    transition={{ duration: 0.14, ease: EASE_APPLE }}
                    className="pt-4 space-y-2.5"
                  >
                    <div className="space-y-1.5">
                      <label className="block text-[13px] font-semibold text-[var(--ink)]">
                        Candidate Model
                      </label>
                      <MonochromeSelect
                        ariaLabel="Candidate Model"
                        value={evalCustomGeminiModel ? "__custom__" : evalModel}
                        onChange={(val) => {
                          if (val === "__custom__") {
                            setEvalCustomGeminiModel(true);
                            setEvalModel("");
                          } else {
                            setEvalCustomGeminiModel(false);
                            setEvalModel(val);
                          }
                        }}
                        mono
                        fullWidth
                        size="md"
                        options={[
                          ...(activeProviderMeta.supportedModels.length > 0
                            ? activeProviderMeta.supportedModels
                            : [
                                "gemini-3.5-flash-lite",
                                "gemini-helium",
                                "gemini-3.8-flash",
                                "gemini-4-hydrogen",
                              ]
                          ).map((m) => ({ value: m, label: m })),
                          {
                            value: "__custom__",
                            label: "Custom model ID…",
                          },
                        ]}
                      />
                    </div>
                    {evalCustomGeminiModel ? (
                      <motion.div
                        key="custom-gemini-input"
                        initial={{ opacity: 0 }}
                        animate={{ opacity: 1 }}
                        transition={{ duration: 0.14, ease: EASE_APPLE }}
                        className="space-y-1.5"
                      >
                        <label
                          htmlFor="eval-gemini-custom-model"
                          className="block text-[12.5px] font-semibold text-[var(--ink)]"
                        >
                          Custom Gemini Model ID
                        </label>
                        <input
                          id="eval-gemini-custom-model"
                          type="text"
                          required
                          aria-invalid={customGeminiModelInvalid}
                          value={evalModel}
                          onChange={(e) => {
                            setEvalModel(e.target.value);
                            setLaunchError(null);
                          }}
                          placeholder="e.g. gemini-4-neon, gemini-4-carbon"
                          className={`w-full h-10 px-3.5 rounded-[12px] border bg-[var(--cd)] font-mono text-[12.5px] text-[var(--ink)] placeholder:text-[var(--mut)] transition-colors ${
                            customGeminiModelInvalid
                              ? "border-[var(--bad)]"
                              : "border-[var(--ln)]"
                          }`}
                        />
                        {customGeminiModelInvalid ? (
                          <p
                            role="alert"
                            className="text-[11.5px] text-[var(--bad)]"
                          >
                            Model ID must start with a letter/digit and
                            contain only letters, digits, <code>.</code>,{" "}
                            <code>_</code>, or <code>-</code> (no{" "}
                            <code>..</code>).
                          </p>
                        ) : (
                          <p className="text-[11.5px] text-[var(--mut)]">
                            Letters, digits, <code>.</code>, <code>_</code>,
                            or <code>-</code> only (max 120 chars).
                          </p>
                        )}
                      </motion.div>
                    ) : null}
                  </motion.div>
                ) : null}
              </SmoothHeightSlot>

              {/* Shared Variant & Branch Inputs */}
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div className="space-y-1.5">
                  <label
                    htmlFor="eval-variant"
                    className="block text-[13px] font-semibold text-[var(--ink)]"
                  >
                    Prompt / Config Variant{" "}
                    <span className="font-normal text-[var(--mut)]">
                      (optional)
                    </span>
                  </label>
                  <input
                    id="eval-variant"
                    type="text"
                    maxLength={80}
                    value={evalChunking}
                    onChange={(e) => setEvalChunking(e.target.value)}
                    placeholder="e.g. prompt-v2, ast-treesitter, temp-0.2"
                    className="w-full h-10 px-3.5 rounded-[12px] border border-[var(--ln)] bg-[var(--cd)] font-mono text-[12.5px] text-[var(--ink)] placeholder:text-[var(--mut)]"
                  />
                </div>

                <div className="space-y-1.5">
                  <label
                    htmlFor="eval-branch"
                    className="block text-[13px] font-semibold text-[var(--ink)]"
                  >
                    Target Branch / Ref
                  </label>
                  <input
                    id="eval-branch"
                    type="text"
                    required
                    value={evalBranch}
                    onChange={(e) => setEvalBranch(e.target.value)}
                    placeholder={projectMeta.defaultBranch || "main"}
                    className="w-full h-10 px-3.5 rounded-[12px] border border-[var(--ln)] bg-[var(--cd)] font-mono text-[12.5px] text-[var(--ink)] placeholder:text-[var(--mut)]"
                  />
                </div>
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
                <button
                  type="submit"
                  disabled={launching || !canSubmitRun}
                  className="cta disabled:opacity-45 disabled:cursor-not-allowed"
                >
                  {launching ? "Starting…" : "Start evaluation"}
                </button>
              </div>
            </div>
            </motion.form>
          </div>
        ) : null}
      </AnimatePresence>
    </div>
  );
}

export function AppShell({
  projectMeta,
  initialProjects = [],
  isOperator = false,
  isAuthenticated = false,
  initialRuns,
  initialCounts,
  initialCases,
  initialProvidersStatus = null,
  children,
}: {
  projectMeta: ProjectMeta;
  initialProjects?: ProjectSummary[];
  isOperator?: boolean;
  isAuthenticated?: boolean;
  initialRuns: EvalRun[];
  initialCounts: RunFilterCounts | null;
  initialCases: GoldenTestCase[];
  initialProvidersStatus?: ProvidersStatusResponse | null;
  children: React.ReactNode;
}) {
  return (
    <EvalProvider
      initialRuns={initialRuns}
      initialCounts={initialCounts}
      projectSlug={projectMeta.fullName}
      defaultBranch={projectMeta.defaultBranch}
      suiteName={projectMeta.suiteName}
      suiteVersion={projectMeta.suiteVersion}
    >
      <AppShellInner
        projectMeta={projectMeta}
        initialProjects={initialProjects}
        isOperator={isOperator}
        isAuthenticated={isAuthenticated}
        suiteCases={initialCases}
        initialProvidersStatus={initialProvidersStatus}
      >
        {children}
      </AppShellInner>
    </EvalProvider>
  );
}

"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { useRouter } from "next/navigation";
import {
  ApiClientError,
  createEvalRunBff,
  fetchRunsBff,
  withActiveProjectQuery,
} from "@/lib/api-client";
import { isValidResourceId } from "@/lib/path-safety";
import type {
  CaseOutcomeTick,
  EvalRun,
  ProviderId,
  RunFilterCounts,
} from "@/lib/types";

interface LaunchEvalParams {
  branch: string;
  provider: ProviderId;
  model: string;
  chunking: string;
  targetUrl?: string | null;
}

type LaunchEvalResult =
  | { ok: true; run: EvalRun }
  | { ok: false; error: string };

interface EvalContextValue {
  projectSlug?: string;
  runs: EvalRun[];
  counts: RunFilterCounts | null;
  lastTriggeredRun: EvalRun | null;
  clearLastTriggered: () => void;
  launchEvalRun: (params: LaunchEvalParams) => Promise<LaunchEvalResult>;
  refreshRuns: () => Promise<void>;
  subscribeToRunStream: (runId: string) => void;
}

const EvalContext = createContext<EvalContextValue | null>(null);

function makeShortSha(): string {
  const random =
    typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
      ? crypto.randomUUID().replace(/-/g, "").slice(0, 7)
      : Math.floor(Math.random() * 0xfffffff)
          .toString(16)
          .padStart(7, "0")
          .slice(0, 7);
  return random;
}

function buildPendingTrack(totalCases: number): CaseOutcomeTick[] {
  return Array.from({ length: Math.max(1, totalCases) }, (_, idx) => ({
    caseId: `TC-${String(idx + 1).padStart(3, "0")}`,
    title: "Pending evaluation",
    status: "PENDING",
  }));
}

function applyProgressTick(
  existingTrack: CaseOutcomeTick[] | undefined,
  totalCases: number,
  latestTick: CaseOutcomeTick | undefined
): CaseOutcomeTick[] {
  const base =
    existingTrack && existingTrack.length > 0
      ? [...existingTrack]
      : buildPendingTrack(totalCases);
  if (!latestTick) return base;

  const exactIdx = base.findIndex((t) => t.caseId === latestTick.caseId);
  if (exactIdx >= 0) {
    base[exactIdx] = latestTick;
    return base;
  }

  const pendingIdx = base.findIndex((t) => t.status === "PENDING");
  if (pendingIdx >= 0) {
    base[pendingIdx] = latestTick;
    return base;
  }

  return [...base, latestTick];
}

export function EvalProvider({
  initialRuns = [],
  initialCounts = null,
  projectSlug,
  defaultBranch = "main",
  suiteName = "codebase-ai-core",
  suiteVersion = "v2.4",
  children,
}: {
  initialRuns?: EvalRun[];
  initialCounts?: RunFilterCounts | null;
  projectSlug?: string;
  defaultBranch?: string;
  suiteName?: string;
  suiteVersion?: string;
  children: ReactNode;
}) {
  const router = useRouter();
  const [runs, setRuns] = useState<EvalRun[]>(initialRuns);
  const [counts, setCounts] = useState<RunFilterCounts | null>(initialCounts);
  const [lastTriggeredRun, setLastTriggeredRun] = useState<EvalRun | null>(
    null
  );
  const lastTriggeredRef = useRef<EvalRun | null>(null);
  const activeProjectRef = useRef<string | undefined>(projectSlug);
  const streamsRef = useRef<Map<string, EventSource>>(new Map());
  const retryTimersRef = useRef<Map<string, ReturnType<typeof setTimeout>>>(
    new Map()
  );
  const retryAttemptsRef = useRef<Map<string, number>>(new Map());
  const mountedRef = useRef(true);

  useEffect(() => {
    lastTriggeredRef.current = lastTriggeredRun;
  }, [lastTriggeredRun]);

  useEffect(() => {
    const projectChanged =
      activeProjectRef.current !== undefined &&
      projectSlug !== undefined &&
      activeProjectRef.current !== projectSlug;
    activeProjectRef.current = projectSlug;

    if (projectChanged) {
      streamsRef.current.forEach((es) => es.close());
      streamsRef.current.clear();
      retryTimersRef.current.forEach((t) => clearTimeout(t));
      retryTimersRef.current.clear();
      retryAttemptsRef.current.clear();
      lastTriggeredRef.current = null;
      setLastTriggeredRun(null);
      setRuns(initialRuns);
      setCounts(initialCounts);
      return;
    }

    const active = lastTriggeredRef.current;
    if (
      active &&
      active.verdict === "RUNNING" &&
      !initialRuns.some((r) => r.id === active.id)
    ) {
      setRuns([active, ...initialRuns]);
      setCounts(
        initialCounts
          ? {
              ...initialCounts,
              all: initialCounts.all + 1,
              pr:
                active.prNumber !== null
                  ? initialCounts.pr + 1
                  : initialCounts.pr,
              main:
                active.branch === defaultBranch
                  ? initialCounts.main + 1
                  : initialCounts.main,
            }
          : null
      );
      return;
    }

    setRuns(initialRuns);
    setCounts(initialCounts);
  }, [initialRuns, initialCounts, projectSlug, defaultBranch]);

  useEffect(() => {
    mountedRef.current = true;
    const streams = streamsRef.current;
    const timers = retryTimersRef.current;
    const attempts = retryAttemptsRef.current;
    return () => {
      mountedRef.current = false;
      streams.forEach((es) => es.close());
      streams.clear();
      timers.forEach((t) => clearTimeout(t));
      timers.clear();
      attempts.clear();
    };
  }, []);

  const refreshRuns = useCallback(async () => {
    try {
      const data = await fetchRunsBff({ limit: 50, projectSlug });
      setRuns(data.items);
      setCounts(data.counts);
      setLastTriggeredRun((prev) =>
        prev ? (data.items.find((r) => r.id === prev.id) ?? prev) : null
      );
    } catch {
      // Keep last known runs in state if transient refresh fails.
    }
  }, [projectSlug]);

  const subscribeToRunStream = useCallback(
    (runId: string) => {
      if (typeof EventSource === "undefined") return;
      if (!isValidResourceId(runId)) return;
      if (streamsRef.current.has(runId)) return;

      const existingTimer = retryTimersRef.current.get(runId);
      if (existingTimer) {
        clearTimeout(existingTimer);
        retryTimersRef.current.delete(runId);
      }

      const es = new EventSource(
        withActiveProjectQuery(
          `/api/runs/${encodeURIComponent(runId)}/stream`,
          projectSlug
        )
      );
      streamsRef.current.set(runId, es);

      const closeStream = () => {
        es.close();
        if (streamsRef.current.get(runId) === es) {
          streamsRef.current.delete(runId);
        }
      };

      const clearRetry = () => {
        const timer = retryTimersRef.current.get(runId);
        if (timer) {
          clearTimeout(timer);
          retryTimersRef.current.delete(runId);
        }
        retryAttemptsRef.current.delete(runId);
      };

      es.addEventListener("progress", (ev: MessageEvent<string>) => {
        retryAttemptsRef.current.delete(runId);
        try {
          const data = JSON.parse(ev.data) as {
            evaluatedCases?: number;
            passedCases?: number;
            totalCases?: number;
            completedAt?: string;
            latestTick?: CaseOutcomeTick;
          };

          const updateRun = (run: EvalRun): EvalRun => {
            if (run.id !== runId) return run;
            const total = data.totalCases ?? run.totalCases;
            const evaluated = data.evaluatedCases ?? 0;
            const passed = data.passedCases ?? run.passedCases;
            const nextPassRate =
              evaluated > 0
                ? Number(((passed / evaluated) * 100).toFixed(1))
                : run.passRate;
            return {
              ...run,
              totalCases: total,
              passedCases: passed,
              passRate: nextPassRate,
              completedAt: data.completedAt ?? run.completedAt,
              outcomeTrack: applyProgressTick(
                run.outcomeTrack,
                total,
                data.latestTick
              ),
            };
          };

          setRuns((prev) => prev.map(updateRun));
          setLastTriggeredRun((prev) => (prev ? updateRun(prev) : null));
        } catch {
          // Ignore malformed progress packet.
        }
      });

      const handleTerminal = async () => {
        clearRetry();
        closeStream();
        await refreshRuns();
        router.refresh();
      };

      es.addEventListener("completed", () => {
        void handleTerminal();
      });

      es.addEventListener("cancelled", () => {
        void handleTerminal();
      });

      es.onerror = () => {
        closeStream();
        if (!mountedRef.current) return;
        const attempt = (retryAttemptsRef.current.get(runId) ?? 0) + 1;
        if (attempt <= 4) {
          retryAttemptsRef.current.set(runId, attempt);
          const delayMs = Math.min(10_000, 1000 * 2 ** (attempt - 1));
          const timer = setTimeout(() => {
            retryTimersRef.current.delete(runId);
            if (mountedRef.current) {
              subscribeToRunStream(runId);
            }
          }, delayMs);
          retryTimersRef.current.set(runId, timer);
        } else {
          retryAttemptsRef.current.delete(runId);
          void refreshRuns();
        }
      };
    },
    [projectSlug, refreshRuns, router]
  );

  // Subscribe on mount to any real SSR-loaded RUNNING runs (skip static demo canary).
  useEffect(() => {
    for (const run of initialRuns) {
      if (run.verdict === "RUNNING" && run.id !== "run-canary-43") {
        subscribeToRunStream(run.id);
      }
    }
  }, [initialRuns, subscribeToRunStream]);

  const launchEvalRun = useCallback(
    async ({
      branch,
      provider,
      model,
      chunking,
      targetUrl,
    }: LaunchEvalParams): Promise<LaunchEvalResult> => {
      try {
        const cleanTarget = targetUrl?.trim() ? targetUrl.trim() : null;
        const { run } = await createEvalRunBff(
          {
            branch,
            commitSha: makeShortSha(),
            prNumber: null,
            label: branch === defaultBranch ? "main-manual" : "manual",
            title: `Manual eval sweep: ${model} + ${chunking}`,
            author: "you",
            suiteName,
            suiteVersion,
            provider,
            model,
            chunking,
            targetUrl: cleanTarget,
          },
          projectSlug
        );

        const preparedRun: EvalRun = {
          ...run,
          outcomeTrack:
            run.outcomeTrack && run.outcomeTrack.length > 0
              ? run.outcomeTrack
              : buildPendingTrack(run.totalCases),
          topRegressions: run.topRegressions ?? [],
        };

        setRuns((prev) => [
          preparedRun,
          ...prev.filter((r) => r.id !== preparedRun.id),
        ]);
        setCounts((prev) =>
          prev
            ? {
                ...prev,
                all: prev.all + 1,
                main: branch === defaultBranch ? prev.main + 1 : prev.main,
              }
            : null
        );
        lastTriggeredRef.current = preparedRun;
        setLastTriggeredRun(preparedRun);
        subscribeToRunStream(preparedRun.id);
        return { ok: true, run: preparedRun };
      } catch (err) {
        let message = "Failed to trigger evaluation run.";
        if (err instanceof ApiClientError) {
          if (err.details.length > 0) {
            const detailText = err.details
              .map((d) => {
                if (typeof d === "string") return d;
                if (d && typeof d === "object" && "message" in d) {
                  return String((d as { message?: unknown }).message ?? "");
                }
                return "";
              })
              .filter(Boolean)
              .join(" ");
            message = detailText ? `${err.message} (${detailText})` : err.message;
          } else {
            message = err.message;
          }
        }
        return { ok: false, error: message };
      }
    },
    [defaultBranch, projectSlug, subscribeToRunStream, suiteName, suiteVersion]
  );

  const clearLastTriggered = useCallback(() => {
    lastTriggeredRef.current = null;
    setLastTriggeredRun(null);
  }, []);

  return (
    <EvalContext.Provider
      value={{
        projectSlug,
        runs,
        counts,
        lastTriggeredRun,
        clearLastTriggered,
        launchEvalRun,
        refreshRuns,
        subscribeToRunStream,
      }}
    >
      {children}
    </EvalContext.Provider>
  );
}

export function useEvalContext() {
  return useContext(EvalContext);
}

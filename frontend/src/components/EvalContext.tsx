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
  suiteName = "codebase-ai-core",
  suiteVersion = "v2.4",
  children,
}: {
  initialRuns?: EvalRun[];
  initialCounts?: RunFilterCounts | null;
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
  const streamsRef = useRef<Map<string, EventSource>>(new Map());

  useEffect(() => {
    setRuns(initialRuns);
  }, [initialRuns]);

  useEffect(() => {
    setCounts(initialCounts);
  }, [initialCounts]);

  useEffect(() => {
    const streams = streamsRef.current;
    return () => {
      streams.forEach((es) => es.close());
      streams.clear();
    };
  }, []);

  const refreshRuns = useCallback(async () => {
    try {
      const data = await fetchRunsBff({ limit: 50 });
      setRuns(data.items);
      setCounts(data.counts);
      setLastTriggeredRun((prev) =>
        prev ? (data.items.find((r) => r.id === prev.id) ?? prev) : null
      );
    } catch {
      // Keep last known runs in state if transient refresh fails.
    }
  }, []);

  const subscribeToRunStream = useCallback(
    (runId: string) => {
      if (typeof EventSource === "undefined") return;
      if (!isValidResourceId(runId)) return;
      if (streamsRef.current.has(runId)) return;

      const es = new EventSource(
        `/api/runs/${encodeURIComponent(runId)}/stream`
      );
      streamsRef.current.set(runId, es);

      const closeStream = () => {
        es.close();
        if (streamsRef.current.get(runId) === es) {
          streamsRef.current.delete(runId);
        }
      };

      es.addEventListener("progress", (ev: MessageEvent<string>) => {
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
        void refreshRuns();
      };
    },
    [refreshRuns, router]
  );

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
        const { run } = await createEvalRunBff({
          branch,
          commitSha: makeShortSha(),
          prNumber: null,
          label: branch === "main" ? "main-manual" : "manual",
          title: `Manual eval sweep: ${model} + ${chunking}`,
          author: "you",
          suiteName,
          suiteVersion,
          provider,
          model,
          chunking,
          targetUrl: cleanTarget,
        });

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
                main: branch === "main" ? prev.main + 1 : prev.main,
              }
            : null
        );
        setLastTriggeredRun(preparedRun);
        subscribeToRunStream(preparedRun.id);
        return { ok: true, run: preparedRun };
      } catch (err) {
        const message =
          err instanceof ApiClientError
            ? err.message
            : "Failed to trigger evaluation run.";
        return { ok: false, error: message };
      }
    },
    [subscribeToRunStream, suiteName, suiteVersion]
  );

  const clearLastTriggered = useCallback(() => {
    setLastTriggeredRun(null);
  }, []);

  return (
    <EvalContext.Provider
      value={{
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

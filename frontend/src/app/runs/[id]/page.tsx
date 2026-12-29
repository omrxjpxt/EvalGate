import { notFound, unstable_rethrow } from "next/navigation";
import { BackendUnavailableCard } from "@/components/BackendUnavailableCard";
import { RunDiffInspector } from "@/components/RunDiffInspector";
import {
  BackendFetchError,
  fetchGatePolicy,
  fetchRunDetail,
  getActiveServerProjectSlug,
  requireServerPageAuth,
} from "@/lib/api-server";
import { isValidResourceId } from "@/lib/path-safety";
import type { GatePolicy, RunDetailResponse } from "@/lib/types";

export const dynamic = "force-dynamic";

export default async function RunDetailPage({
  params,
  searchParams,
}: {
  params: Promise<{ id: string }>;
  searchParams: Promise<{ case?: string; project?: string }>;
}) {
  await requireServerPageAuth();
  const { id } = await params;
  if (!isValidResourceId(id)) {
    notFound();
  }
  const { case: initialCaseId, project: queryProject } = await searchParams;

  let detail: RunDetailResponse | null = null;
  let policy: GatePolicy | null = null;

  try {
    const activeSlug = await getActiveServerProjectSlug(queryProject);
    [detail, policy] = await Promise.all([
      fetchRunDetail(id, { projectSlug: activeSlug }),
      fetchGatePolicy(activeSlug),
    ]);
  } catch (err) {
    unstable_rethrow(err);
    const message =
      err instanceof BackendFetchError
        ? err.message
        : "Could not load evaluation diff details from the EvalGate backend.";
    return <BackendUnavailableCard message={message} />;
  }

  if (!detail || !policy) {
    notFound();
  }

  return (
    <RunDiffInspector
      run={detail.run}
      outcomeTrack={detail.outcomeTrack}
      comparisons={detail.comparisons}
      p95LatencyCeilingMs={policy.p95LatencyCeilingMs}
      initialCaseId={initialCaseId}
    />
  );
}

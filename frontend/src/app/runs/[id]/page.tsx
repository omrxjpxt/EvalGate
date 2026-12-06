import { notFound } from "next/navigation";
import { BackendUnavailableCard } from "@/components/BackendUnavailableCard";
import { RunDiffInspector } from "@/components/RunDiffInspector";
import {
  BackendFetchError,
  fetchGatePolicy,
  fetchRunDetail,
} from "@/lib/api-server";
import { isValidResourceId } from "@/lib/path-safety";

export const dynamic = "force-dynamic";

export default async function RunDetailPage({
  params,
  searchParams,
}: {
  params: Promise<{ id: string }>;
  searchParams: Promise<{ case?: string }>;
}) {
  const { id } = await params;
  if (!isValidResourceId(id)) {
    notFound();
  }
  const { case: initialCaseId } = await searchParams;

  try {
    const [detail, policy] = await Promise.all([
      fetchRunDetail(id),
      fetchGatePolicy(),
    ]);

    if (!detail) {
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
  } catch (err) {
    const message =
      err instanceof BackendFetchError
        ? err.message
        : "Could not load evaluation diff details from the EvalGate backend.";
    return <BackendUnavailableCard message={message} />;
  }
}

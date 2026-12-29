import { BackendUnavailableCard } from "@/components/BackendUnavailableCard";
import { RunsExplorer } from "@/components/RunsExplorer";
import {
  BackendFetchError,
  fetchGatePolicy,
  fetchProjectMeta,
  fetchRunsList,
  fetchSuiteCases,
  getActiveServerProjectSlug,
  requireServerPageAuth,
} from "@/lib/api-server";

export const dynamic = "force-dynamic";

export default async function HomePage({
  searchParams,
}: {
  searchParams: Promise<{ project?: string }>;
}) {
  await requireServerPageAuth();
  const { project: queryProject } = await searchParams;
  try {
    const activeSlug = await getActiveServerProjectSlug(queryProject);
    const [meta, runsRes, policy] = await Promise.all([
      fetchProjectMeta(activeSlug),
      fetchRunsList({ limit: 50, projectSlug: activeSlug }),
      fetchGatePolicy(activeSlug),
    ]);
    const casesRes = await fetchSuiteCases(
      meta.suiteName,
      undefined,
      activeSlug
    ).catch(() => ({ items: [] }));

    return (
      <RunsExplorer
        runs={runsRes.items}
        initialCounts={runsRes.counts}
        gatePolicy={policy}
        projectSlug={meta.fullName}
        defaultBranch={meta.defaultBranch}
        caseCount={casesRes.items.length}
      />
    );
  } catch (err) {
    const message =
      err instanceof BackendFetchError
        ? err.message
        : "Could not load evaluation runs from the EvalGate backend.";
    return <BackendUnavailableCard message={message} />;
  }
}

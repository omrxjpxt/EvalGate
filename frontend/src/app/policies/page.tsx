import { BackendUnavailableCard } from "@/components/BackendUnavailableCard";
import { PolicyConfigurator } from "@/components/PolicyConfigurator";
import {
  BackendFetchError,
  fetchGatePolicy,
  fetchProjectMeta,
  fetchRunDetail,
  fetchRunsList,
  getActiveServerProjectSlug,
  getFrontendBaseUrl,
  requireServerPageAuth,
} from "@/lib/api-server";

export const dynamic = "force-dynamic";

export default async function PoliciesPage({
  searchParams,
}: {
  searchParams: Promise<{ project?: string }>;
}) {
  await requireServerPageAuth();
  const { project: queryProject } = await searchParams;
  try {
    const activeSlug = await getActiveServerProjectSlug(queryProject);
    const [projectMeta, policy, runsRes] = await Promise.all([
      fetchProjectMeta(activeSlug),
      fetchGatePolicy(activeSlug),
      fetchRunsList({ limit: 25, projectSlug: activeSlug }),
    ]);

    const runs = runsRes.items;
    const sampleRun =
      runs.find(
        (r) =>
          r.prNumber !== null &&
          r.verdict !== "RUNNING" &&
          r.verdict !== "CANCELLED"
      ) ??
      runs.find((r) => r.verdict !== "RUNNING" && r.verdict !== "CANCELLED") ??
      runs[0] ??
      null;

    let baselineRun = null;
    let ungroundedCitationCount = 0;

    if (sampleRun) {
      const detail = await fetchRunDetail(sampleRun.id, {
        projectSlug: activeSlug,
      });
      if (detail) {
        baselineRun = detail.baselineRun;
        ungroundedCitationCount = detail.ungroundedCitationCount;
      }
    }

    return (
      <PolicyConfigurator
        defaultPolicy={policy}
        sampleRun={sampleRun}
        baselineRun={baselineRun}
        ungroundedCitationCount={ungroundedCitationCount}
        projectMeta={projectMeta}
        frontendBaseUrl={getFrontendBaseUrl()}
      />
    );
  } catch (err) {
    const message =
      err instanceof BackendFetchError
        ? err.message
        : "Could not load gate policy settings from the EvalGate backend.";
    return <BackendUnavailableCard message={message} />;
  }
}

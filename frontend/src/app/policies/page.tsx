import { BackendUnavailableCard } from "@/components/BackendUnavailableCard";
import { PolicyConfigurator } from "@/components/PolicyConfigurator";
import {
  BackendFetchError,
  fetchGatePolicy,
  fetchProjectMeta,
  fetchRunDetail,
  fetchRunsList,
  getFrontendBaseUrl,
} from "@/lib/api-server";

export const dynamic = "force-dynamic";

export default async function PoliciesPage() {
  try {
    const [projectMeta, policy, runsRes] = await Promise.all([
      fetchProjectMeta(),
      fetchGatePolicy(),
      fetchRunsList({ limit: 25 }),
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
      const detail = await fetchRunDetail(sampleRun.id);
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

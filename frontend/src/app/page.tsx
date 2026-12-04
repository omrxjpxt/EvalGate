import { BackendUnavailableCard } from "@/components/BackendUnavailableCard";
import { RunsExplorer } from "@/components/RunsExplorer";
import {
  BackendFetchError,
  fetchGatePolicy,
  fetchRunsList,
} from "@/lib/api-server";

export const dynamic = "force-dynamic";

export default async function HomePage() {
  try {
    const [runsRes, policy] = await Promise.all([
      fetchRunsList({ limit: 50 }),
      fetchGatePolicy(),
    ]);
    return (
      <RunsExplorer
        runs={runsRes.items}
        initialCounts={runsRes.counts}
        gatePolicy={policy}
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

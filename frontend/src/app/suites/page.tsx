import { BackendUnavailableCard } from "@/components/BackendUnavailableCard";
import { SuitesManager } from "@/components/SuitesManager";
import {
  BackendFetchError,
  fetchSuiteCases,
  fetchSuiteVersions,
} from "@/lib/api-server";

export const dynamic = "force-dynamic";

export default async function SuitesPage({
  searchParams,
}: {
  searchParams: Promise<{ case?: string }>;
}) {
  const { case: initialCaseId } = await searchParams;

  try {
    const [versionsRes, casesRes] = await Promise.all([
      fetchSuiteVersions(),
      fetchSuiteCases(),
    ]);

    return (
      <SuitesManager
        suiteMeta={versionsRes.suite}
        initialVersions={versionsRes.versions}
        initialVersion={casesRes.version}
        initialCases={casesRes.items}
        initialSelectedId={initialCaseId}
      />
    );
  } catch (err) {
    const message =
      err instanceof BackendFetchError
        ? err.message
        : "Could not load golden suites from the EvalGate backend.";
    return <BackendUnavailableCard message={message} />;
  }
}

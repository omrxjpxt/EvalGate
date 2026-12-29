import { BackendUnavailableCard } from "@/components/BackendUnavailableCard";
import { SuitesManager } from "@/components/SuitesManager";
import {
  BackendFetchError,
  fetchProjectMeta,
  fetchSuiteCases,
  fetchSuiteVersions,
  getActiveServerProjectSlug,
  requireServerPageAuth,
} from "@/lib/api-server";

export const dynamic = "force-dynamic";

export default async function SuitesPage({
  searchParams,
}: {
  searchParams: Promise<{ case?: string; project?: string }>;
}) {
  await requireServerPageAuth();
  const { case: initialCaseId, project: queryProject } = await searchParams;

  try {
    const activeSlug = await getActiveServerProjectSlug(queryProject);
    const meta = await fetchProjectMeta(activeSlug);
    const [versionsRes, casesRes] = await Promise.all([
      fetchSuiteVersions(meta.suiteName, activeSlug),
      fetchSuiteCases(meta.suiteName, undefined, activeSlug),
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

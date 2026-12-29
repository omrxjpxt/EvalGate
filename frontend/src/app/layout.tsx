import type { Metadata } from "next";
import { Inter, JetBrains_Mono } from "next/font/google";
import "./globals.css";
import { AppShell } from "@/components/AppShell";
import { MotionProvider } from "@/lib/motion";
import {
  fetchProjectMeta,
  fetchProjectsList,
  fetchProvidersStatus,
  fetchRunsList,
  fetchSuiteCases,
  getActiveServerProjectSlug,
  getServerSessionStatus,
} from "@/lib/api-server";
import { FALLBACK_PROJECT_META } from "@/lib/schema-templates";
import type {
  EvalRun,
  GoldenTestCase,
  ProjectMeta,
  ProjectSummary,
  ProvidersStatusResponse,
  RunFilterCounts,
} from "@/lib/types";

export const dynamic = "force-dynamic";

const inter = Inter({
  subsets: ["latin"],
  variable: "--font-sans",
  display: "swap",
});

const jetbrainsMono = JetBrains_Mono({
  subsets: ["latin"],
  variable: "--font-mono",
  display: "swap",
});

export const metadata: Metadata = {
  title: "EvalGate — LLM Regression & Evaluation Gate",
  description:
    "PR-level LLM evaluation, side-by-side baseline diff inspector, golden datasets, and merge gate policies.",
};

export default async function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  const session = await getServerSessionStatus();
  if (session.required && !session.authenticated) {
    return (
      <html lang="en" className={`${inter.variable} ${jetbrainsMono.variable}`}>
        <body className="antialiased">
          <MotionProvider>
            <main className="min-h-screen">{children}</main>
          </MotionProvider>
        </body>
      </html>
    );
  }

  let projectMeta: ProjectMeta = FALLBACK_PROJECT_META;
  let projects: ProjectSummary[] = [];
  let isOperator = false;
  let initialRuns: EvalRun[] = [];
  let initialCounts: RunFilterCounts | null = null;
  let initialCases: GoldenTestCase[] = [];
  let initialProvidersStatus: ProvidersStatusResponse | null = null;

  try {
    const activeSlug = await getActiveServerProjectSlug();
    const [metaRes, projectsRes, providersRes] = await Promise.allSettled([
      fetchProjectMeta(activeSlug),
      fetchProjectsList(),
      fetchProvidersStatus(),
    ]);

    if (metaRes.status === "fulfilled") {
      projectMeta = metaRes.value;
    }
    if (projectsRes.status === "fulfilled") {
      projects = projectsRes.value.items;
      isOperator = projectsRes.value.isOperator;
    }
    if (providersRes.status === "fulfilled") {
      initialProvidersStatus = providersRes.value;
    }

    const [runsRes, casesRes] = await Promise.allSettled([
      fetchRunsList({ limit: 50, projectSlug: activeSlug }),
      fetchSuiteCases(projectMeta.suiteName, undefined, activeSlug),
    ]);
    if (runsRes.status === "fulfilled") {
      initialRuns = runsRes.value.items;
      initialCounts = runsRes.value.counts;
    }
    if (casesRes.status === "fulfilled") {
      initialCases = casesRes.value.items;
    }
  } catch {
    // Allow build-time rendering (/_not-found) cleanly when backend is offline.
  }

  return (
    <html lang="en" className={`${inter.variable} ${jetbrainsMono.variable}`}>
      <body className="antialiased">
        <MotionProvider>
          <AppShell
            projectMeta={projectMeta}
            initialProjects={projects}
            isOperator={isOperator}
            isAuthenticated={session.authenticated}
            initialRuns={initialRuns}
            initialCounts={initialCounts}
            initialCases={initialCases}
            initialProvidersStatus={initialProvidersStatus}
          >
            {children}
          </AppShell>
        </MotionProvider>
      </body>
    </html>
  );
}

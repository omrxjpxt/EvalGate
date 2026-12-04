import type { Metadata } from "next";
import { Inter, JetBrains_Mono } from "next/font/google";
import "./globals.css";
import { AppShell } from "@/components/AppShell";
import {
  fetchProjectMeta,
  fetchRunsList,
  fetchSuiteCases,
} from "@/lib/api-server";
import { FALLBACK_PROJECT_META } from "@/lib/schema-templates";
import type {
  EvalRun,
  GoldenTestCase,
  ProjectMeta,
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
  let projectMeta: ProjectMeta = FALLBACK_PROJECT_META;
  let initialRuns: EvalRun[] = [];
  let initialCounts: RunFilterCounts | null = null;
  let initialCases: GoldenTestCase[] = [];

  try {
    const [meta, runsRes, casesRes] = await Promise.all([
      fetchProjectMeta(),
      fetchRunsList({ limit: 50 }),
      fetchSuiteCases(),
    ]);
    projectMeta = meta;
    initialRuns = runsRes.items;
    initialCounts = runsRes.counts;
    initialCases = casesRes.items;
  } catch {
    // Allow build-time rendering (/_not-found) cleanly when backend is offline.
  }

  return (
    <html lang="en" className={`${inter.variable} ${jetbrainsMono.variable}`}>
      <body className="antialiased">
        <AppShell
          projectMeta={projectMeta}
          initialRuns={initialRuns}
          initialCounts={initialCounts}
          initialCases={initialCases}
        >
          {children}
        </AppShell>
      </body>
    </html>
  );
}

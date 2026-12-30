"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { AnimatePresence, motion } from "framer-motion";
import {
  DRAWER_PANEL_VARIANTS,
  EASE_APPLE,
  MODAL_BACKDROP_VARIANTS,
  SPRING_SNAPPY,
} from "@/lib/motion";
import {
  ApiClientError,
  createSuiteCaseBff,
  fetchSuiteCasesBff,
  importSuiteJsonlBff,
} from "@/lib/api-client";
import {
  CITATION_SCHEMA_V2,
  REFACTOR_PLAN_SCHEMA,
  SECURITY_AUDIT_SCHEMA,
} from "@/lib/schema-templates";
import { useDialogA11y } from "@/lib/useDialogA11y";
import type {
  ContractType,
  DatasetVersionInfo,
  GoldenTestCase,
  SuiteInfo,
  TestCaseCategory,
} from "@/lib/types";
import { StatusPill } from "./StatusPill";
import { MonochromeSelect } from "./MonochromeSelect";
import { CheckIcon, CopyIcon, XIcon } from "./icons";

type DrawerMode = "single" | "jsonl";

const CATEGORIES: Array<"all" | TestCaseCategory> = [
  "all",
  "citations",
  "json-schema",
  "security",
  "rag-grounding",
  "refactor",
];

const SAMPLE_JSONL = `{"title":"Validate Redis pool health endpoint","category":"rag-grounding","weight":"Standard","question":"What status code does GET /readyz return if Redis ping exceeds 200ms?","expectedFacts":["Returns HTTP 503 with dependency='redis' degraded payload"],"contractType":"Grounded Prose","rubric":"5: Exact 503 payload and timeout threshold."}
{"title":"Rate limit header contract check","category":"json-schema","weight":"Critical","question":"Cite the helper that injects X-RateLimit-Remaining headers in CitationPayload.v2 format.","expectedFacts":["Cites attachRateLimitHeaders in src/cache/headers.ts"],"contractType":"JSON Schema","rubric":"Strict CitationPayload.v2 compliance."}`;

export function SuitesManager({
  suiteMeta,
  initialVersions,
  initialVersion,
  initialCases,
  initialSelectedId,
}: {
  suiteMeta: SuiteInfo;
  initialVersions: DatasetVersionInfo[];
  initialVersion: string;
  initialCases: GoldenTestCase[];
  initialSelectedId?: string;
}) {
  const router = useRouter();
  const [versions, setVersions] =
    useState<DatasetVersionInfo[]>(initialVersions);
  const [version, setVersion] = useState<string>(initialVersion);
  const [casesByVersion, setCasesByVersion] = useState<
    Record<string, GoldenTestCase[]>
  >({
    [initialVersion]: initialCases,
  });
  const [loadingVersion, setLoadingVersion] = useState(false);
  const [versionError, setVersionError] = useState<{
    version: string;
    message: string;
  } | null>(null);

  const [categoryFilter, setCategoryFilter] = useState<
    "all" | TestCaseCategory
  >("all");
  const [query, setQuery] = useState("");
  const [selectedId, setSelectedId] = useState<string>(() => {
    if (
      initialSelectedId &&
      initialCases.some((c) => c.id === initialSelectedId)
    ) {
      return initialSelectedId;
    }
    return initialCases[2]?.id ?? initialCases[0]?.id ?? "";
  });
  const [copiedSchema, setCopiedSchema] = useState(false);

  const [drawerOpen, setDrawerOpen] = useState(false);
  const [drawerMode, setDrawerMode] = useState<DrawerMode>("single");
  const [saving, setSaving] = useState(false);

  const [formTitle, setFormTitle] = useState("");
  const [formCategory, setFormCategory] =
    useState<TestCaseCategory>("citations");
  const [formWeight, setFormWeight] = useState<"Critical" | "Standard">(
    "Critical"
  );
  const [formContract, setFormContract] = useState<ContractType>("JSON Schema");
  const [formQuestion, setFormQuestion] = useState("");
  const [formContextHint, setFormContextHint] = useState("src/");
  const [formExpectedFacts, setFormExpectedFacts] = useState("");
  const [formSchema, setFormSchema] = useState(CITATION_SCHEMA_V2);
  const [formRubric, setFormRubric] = useState(
    "5: Accurate citation, grounded facts, and valid contract."
  );
  const [formError, setFormError] = useState<string | null>(null);

  const [jsonlInput, setJsonlInput] = useState("");
  const [jsonlServerError, setJsonlServerError] = useState<string | null>(null);
  const drawerPanelRef = useRef<HTMLDivElement | null>(null);
  const closeButtonRef = useRef<HTMLButtonElement | null>(null);
  const copyTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const lastSyncedInitialIdRef = useRef<string | undefined>(initialSelectedId);

  const activeVersionCases = useMemo(
    () => casesByVersion[version] ?? [],
    [casesByVersion, version]
  );

  useEffect(() => {
    setVersions(initialVersions);
  }, [initialVersions]);

  useEffect(() => {
    setCasesByVersion((prev) => ({
      ...prev,
      [initialVersion]: initialCases,
    }));
  }, [initialCases, initialVersion]);

  useEffect(() => {
    if (!initialSelectedId) {
      lastSyncedInitialIdRef.current = undefined;
      return;
    }
    if (initialSelectedId === lastSyncedInitialIdRef.current) {
      return;
    }
    const baseCases = casesByVersion[initialVersion] ?? [];
    if (baseCases.some((c) => c.id === initialSelectedId)) {
      lastSyncedInitialIdRef.current = initialSelectedId;
      setVersion(initialVersion);
      setCategoryFilter("all");
      setQuery("");
      setSelectedId(initialSelectedId);
    }
  }, [initialSelectedId, initialVersion, casesByVersion]);

  useEffect(() => {
    return () => {
      if (copyTimerRef.current) clearTimeout(copyTimerRef.current);
    };
  }, []);

  useDialogA11y({
    open: drawerOpen,
    containerRef: drawerPanelRef,
    initialFocusRef: closeButtonRef,
    onClose: () => setDrawerOpen(false),
    disableClose: saving,
  });

  const handleSelectVersion = async (nextVersion: string) => {
    setFormError(null);
    setVersionError(null);
    if (casesByVersion[nextVersion]) {
      setVersion(nextVersion);
      return;
    }

    setLoadingVersion(true);
    try {
      const data = await fetchSuiteCasesBff(suiteMeta.slug, nextVersion);
      setCasesByVersion((prev) => ({
        ...prev,
        [nextVersion]: data.items,
      }));
      setVersion(nextVersion);
    } catch (err) {
      setVersionError({
        version: nextVersion,
        message:
          err instanceof ApiClientError
            ? err.message
            : `Failed to load suite version ${nextVersion}.`,
      });
    } finally {
      setLoadingVersion(false);
    }
  };

  const nextBaseId = useMemo(() => {
    return activeVersionCases.reduce((max, tc) => {
      const match = /^TC-(\d+)$/.exec(tc.id);
      const num = match ? Number(match[1]) : 0;
      return num > max ? num : max;
    }, activeVersionCases.length);
  }, [activeVersionCases]);

  const filteredCases = useMemo(() => {
    const q = query.trim().toLowerCase();
    return activeVersionCases.filter((tc) => {
      if (categoryFilter !== "all" && tc.category !== categoryFilter) {
        return false;
      }
      if (!q) return true;
      return (
        tc.id.toLowerCase().includes(q) ||
        tc.title.toLowerCase().includes(q) ||
        tc.question.toLowerCase().includes(q) ||
        tc.expectedFacts.some((f) => f.toLowerCase().includes(q))
      );
    });
  }, [activeVersionCases, categoryFilter, query]);

  const activeCase =
    filteredCases.find((tc) => tc.id === selectedId) ??
    filteredCases[0] ??
    null;

  const jsonlPreview = useMemo(() => {
    const lines = jsonlInput
      .split("\n")
      .map((line, idx) => ({ raw: line.trim(), lineNo: idx + 1 }))
      .filter((item) => item.raw.length > 0);

    const parsed: GoldenTestCase[] = [];
    const errors: string[] = [];

    const allowedKeys = new Set([
      "title",
      "category",
      "weight",
      "version",
      "question",
      "contextHint",
      "expectedFacts",
      "contractType",
      "jsonSchema",
      "rubric",
    ]);
    const allowedCategories = new Set<TestCaseCategory>([
      "citations",
      "json-schema",
      "security",
      "rag-grounding",
      "refactor",
    ]);
    const allowedContracts = new Set<ContractType>([
      "JSON Schema",
      "Grounded Prose",
      "Code Patch",
    ]);

    lines.forEach((item) => {
      try {
        const parsedRaw: unknown = JSON.parse(item.raw);
        if (!parsedRaw || typeof parsedRaw !== "object" || Array.isArray(parsedRaw)) {
          errors.push(`Line ${item.lineNo}: expected a JSON object`);
          return;
        }
        const obj = parsedRaw as Record<string, unknown>;
        const unknownKeys = Object.keys(obj).filter((k) => !allowedKeys.has(k));
        if (unknownKeys.length > 0) {
          errors.push(
            `Line ${item.lineNo}: unknown field(s): ${unknownKeys.join(", ")}`
          );
          return;
        }
        const title = typeof obj.title === "string" ? obj.title.trim() : "";
        const question =
          typeof obj.question === "string" ? obj.question.trim() : "";
        if (!title || !question) {
          errors.push(`Line ${item.lineNo}: requires "title" and "question"`);
          return;
        }
        let category: TestCaseCategory = "rag-grounding";
        if (obj.category !== undefined) {
          if (
            typeof obj.category !== "string" ||
            !allowedCategories.has(obj.category as TestCaseCategory)
          ) {
            errors.push(
              `Line ${item.lineNo}: invalid category "${String(obj.category)}"`
            );
            return;
          }
          category = obj.category as TestCaseCategory;
        }
        let weight: "Critical" | "Standard" = "Standard";
        if (obj.weight !== undefined) {
          if (obj.weight !== "Critical" && obj.weight !== "Standard") {
            errors.push(
              `Line ${item.lineNo}: invalid weight "${String(obj.weight)}" (expected "Critical" or "Standard")`
            );
            return;
          }
          weight = obj.weight;
        }
        let contractType: ContractType = "Grounded Prose";
        if (obj.contractType !== undefined) {
          if (
            typeof obj.contractType !== "string" ||
            !allowedContracts.has(obj.contractType as ContractType)
          ) {
            errors.push(
              `Line ${item.lineNo}: invalid contractType "${String(obj.contractType)}"`
            );
            return;
          }
          contractType = obj.contractType as ContractType;
        }
        let expectedFacts = ["Grounded answer verified against repository files"];
        if (obj.expectedFacts !== undefined) {
          if (
            !Array.isArray(obj.expectedFacts) ||
            obj.expectedFacts.some((f) => typeof f !== "string")
          ) {
            errors.push(
              `Line ${item.lineNo}: expectedFacts must be an array of strings`
            );
            return;
          }
          const cleaned = obj.expectedFacts
            .map((f) => f.trim())
            .filter((f) => f.length > 0);
          if (cleaned.length > 0) expectedFacts = cleaned;
        }

        let resolvedSchema: string | null = null;
        if (contractType === "JSON Schema") {
          if (typeof obj.jsonSchema === "string" && obj.jsonSchema.trim()) {
            try {
              resolvedSchema = JSON.stringify(
                JSON.parse(obj.jsonSchema),
                null,
                2
              );
            } catch {
              errors.push(`Line ${item.lineNo}: invalid jsonSchema JSON syntax`);
              return;
            }
          } else if (
            obj.jsonSchema &&
            typeof obj.jsonSchema === "object" &&
            !Array.isArray(obj.jsonSchema)
          ) {
            resolvedSchema = JSON.stringify(obj.jsonSchema, null, 2);
          } else if (category === "security") {
            resolvedSchema = SECURITY_AUDIT_SCHEMA;
          } else if (category === "refactor") {
            resolvedSchema = REFACTOR_PLAN_SCHEMA;
          } else {
            resolvedSchema = CITATION_SCHEMA_V2;
          }
        }

        const nextNumber = nextBaseId + parsed.length + 1;
        parsed.push({
          id: `TC-${String(nextNumber).padStart(3, "0")}`,
          title,
          category,
          weight,
          version,
          question,
          contextHint:
            typeof obj.contextHint === "string"
              ? obj.contextHint
              : "src/index.ts",
          expectedFacts,
          contractType,
          jsonSchema: resolvedSchema,
          rubric:
            typeof obj.rubric === "string"
              ? obj.rubric
              : "5: Accurate and grounded.",
          lastPrStatus: "PASS",
        });
      } catch {
        errors.push(`Line ${item.lineNo}: invalid JSON syntax`);
      }
    });

    return { parsed, errors, totalNonEmpty: lines.length };
  }, [jsonlInput, nextBaseId, version]);

  const jsonlBytes = useMemo(
    () => new TextEncoder().encode(jsonlInput).length,
    [jsonlInput]
  );
  const jsonlOversized = jsonlBytes > 1024 * 1024;
  const canImportJsonl =
    jsonlPreview.parsed.length > 0 &&
    jsonlPreview.errors.length === 0 &&
    !jsonlOversized &&
    !saving;

  const openDrawer = (mode: DrawerMode) => {
    setDrawerMode(mode);
    setFormError(null);
    setJsonlServerError(null);
    setDrawerOpen(true);
  };

  const handleCreateSingle = async (e: React.FormEvent) => {
    e.preventDefault();
    if (saving) return;
    setFormError(null);

    if (!formTitle.trim() || !formQuestion.trim()) {
      setFormError("Case title and prompt question are required.");
      return;
    }

    let validatedSchema: string | null = null;
    if (formContract === "JSON Schema") {
      try {
        const parsed = JSON.parse(formSchema);
        validatedSchema = JSON.stringify(parsed, null, 2);
      } catch {
        setFormError("JSON Schema must be valid JSON syntax.");
        return;
      }
    }

    const facts = formExpectedFacts
      .split("\n")
      .map((s) => s.trim())
      .filter(Boolean);

    setSaving(true);
    try {
      const { item: createdCase } = await createSuiteCaseBff(suiteMeta.slug, {
        title: formTitle.trim(),
        category: formCategory,
        weight: formWeight,
        version,
        question: formQuestion.trim(),
        contextHint: formContextHint.trim() || "src/",
        expectedFacts:
          facts.length > 0
            ? facts
            : ["Accurately grounded response matching rubric"],
        contractType: formContract,
        jsonSchema: validatedSchema,
        rubric: formRubric.trim() || "5: Accurate and complete.",
      });

      setCasesByVersion((prev) => ({
        ...prev,
        [version]: [...(prev[version] ?? []), createdCase],
      }));
      setVersions((prev) =>
        prev.map((v) =>
          v.version === version ? { ...v, caseCount: v.caseCount + 1 } : v
        )
      );
      setCategoryFilter("all");
      setSelectedId(createdCase.id);
      setFormTitle("");
      setFormQuestion("");
      setFormExpectedFacts("");
      setFormContextHint("src/");
      setFormSchema(CITATION_SCHEMA_V2);
      setFormRubric("5: Accurate citation, grounded facts, and valid contract.");
      setDrawerOpen(false);
      router.refresh();
    } catch (err) {
      setFormError(
        err instanceof ApiClientError
          ? err.message
          : "Failed to save test case."
      );
    } finally {
      setSaving(false);
    }
  };

  const handleImportJsonl = async () => {
    if (!canImportJsonl) return;
    setSaving(true);
    setJsonlServerError(null);

    try {
      const { importedCount, items: importedItems } = await importSuiteJsonlBff(
        suiteMeta.slug,
        {
          jsonl: jsonlInput,
          version,
        }
      );

      setCasesByVersion((prev) => ({
        ...prev,
        [version]: [...(prev[version] ?? []), ...importedItems],
      }));
      setVersions((prev) =>
        prev.map((v) =>
          v.version === version
            ? { ...v, caseCount: v.caseCount + importedCount }
            : v
        )
      );
      setCategoryFilter("all");
      if (importedItems[0]) {
        setSelectedId(importedItems[0].id);
      }
      setJsonlInput("");
      setDrawerOpen(false);
      router.refresh();
    } catch (err) {
      setJsonlServerError(
        err instanceof ApiClientError
          ? err.message
          : "Failed to import JSONL cases."
      );
    } finally {
      setSaving(false);
    }
  };

  const handleCopySchema = async (schemaText: string) => {
    try {
      await navigator.clipboard.writeText(schemaText);
      if (copyTimerRef.current) clearTimeout(copyTimerRef.current);
      setCopiedSchema(true);
      copyTimerRef.current = setTimeout(() => setCopiedSchema(false), 1500);
    } catch {
      setCopiedSchema(false);
    }
  };

  return (
    <div className="wrap">
      {/* Page Heading */}
      <h1>Test Suites</h1>
      <p className="m mt-2 text-[17px]">
        Golden test cases, schema contracts, and grading rubrics for{" "}
        {suiteMeta.slug}.
      </p>

      {/* Toolbar (.bar) */}
      <div className="bar">
        <div
          className="seg seg-motion"
          role="tablist"
          aria-label="Select golden suite version"
        >
          {versions.map((v) => {
            const active = version === v.version;
            return (
              <button
                key={v.version}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => void handleSelectVersion(v.version)}
                className={active ? "on" : undefined}
              >
                {active ? (
                  <motion.span
                    layoutId="suites-version-pill"
                    transition={SPRING_SNAPPY}
                    aria-hidden="true"
                    className="absolute inset-0 rounded-full bg-[var(--cd)] shadow-[0_1px_3px_rgba(0,0,0,0.14)]"
                  />
                ) : null}
                <span className="relative z-10">
                  {v.version} <span className="m">{v.caseCount}</span>
                </span>
              </button>
            );
          })}
        </div>

        <div className="flex flex-wrap items-center gap-2.5 min-w-0 max-w-full">
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search ID, question, or fact"
            aria-label="Search golden test cases"
            className="pill-input w-[250px]"
          />

          <button
            type="button"
            onClick={() => openDrawer("jsonl")}
            className="btn-pill"
          >
            Import JSONL
          </button>

          <button
            type="button"
            onClick={() => openDrawer("single")}
            className="cta"
          >
            Add test case
          </button>
        </div>
      </div>

      {versionError ? (
        <div
          role="alert"
          className="mt-4 px-4 py-2.5 rounded-[12px] bg-[var(--badb)] text-[13px] font-medium text-[var(--bad)] flex flex-wrap items-center justify-between gap-3"
        >
          <span>{versionError.message}</span>
          <div className="flex items-center gap-2 shrink-0">
            <button
              type="button"
              onClick={() => void handleSelectVersion(versionError.version)}
              className="btn-pill text-[12px] py-1 px-3"
            >
              Retry
            </button>
            <button
              type="button"
              onClick={() => setVersionError(null)}
              aria-label="Dismiss version error"
              className="x2"
            >
              <XIcon className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>
      ) : null}

      {/* Category Filter Strip */}
      <div className="mt-3">
        <div
          className="seg seg-motion no-scrollbar"
          role="tablist"
          aria-label="Filter test cases by category"
        >
          {CATEGORIES.map((cat) => {
            const active = categoryFilter === cat;
            return (
              <button
                key={cat}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setCategoryFilter(cat)}
                className={active ? "on" : undefined}
              >
                {active ? (
                  <motion.span
                    layoutId="suites-category-pill"
                    transition={SPRING_SNAPPY}
                    aria-hidden="true"
                    className="absolute inset-0 rounded-full bg-[var(--cd)] shadow-[0_1px_3px_rgba(0,0,0,0.14)]"
                  />
                ) : null}
                <span className="relative z-10">
                  {cat === "all" ? (
                    <>
                      All <span className="m">{activeVersionCases.length}</span>
                    </>
                  ) : (
                    cat
                  )}
                </span>
              </button>
            );
          })}
        </div>
      </div>

      {/* Split Layout: Left Floating Case List Card + Right Sticky Detail Card */}
      <div className="mt-5 grid grid-cols-1 lg:grid-cols-[minmax(0,1fr)_440px] gap-6 items-start">
        {/* Left Floating Card: Case List */}
        <div className="card list" role="list" aria-label="Golden test cases">
          {loadingVersion ? (
            <p className="m p-6">Loading {version} test cases…</p>
          ) : activeVersionCases.length === 0 ? (
            <div className="p-8 space-y-3">
              <div className="text-[15px] font-bold text-[var(--ink)]">
                No golden test cases in {version} yet
              </div>
              <p className="m text-[13.5px] leading-[1.5] max-w-[460px]">
                Add your first test case manually or bulk-import JSONL rows to
                enable evaluations and merge gates for{" "}
                <code>{suiteMeta.slug}</code>.
              </p>
              <div className="pt-1 flex flex-wrap items-center gap-2.5">
                <button
                  type="button"
                  onClick={() => openDrawer("single")}
                  className="cta"
                >
                  Add test case
                </button>
                <button
                  type="button"
                  onClick={() => openDrawer("jsonl")}
                  className="btn-pill"
                >
                  Import JSONL
                </button>
              </div>
            </div>
          ) : filteredCases.length === 0 ? (
            <p className="m p-6">No test cases match this filter.</p>
          ) : (
            filteredCases.map((tc) => {
              const selected = activeCase?.id === tc.id;
              return (
                <div
                  key={tc.id}
                  role="listitem"
                  tabIndex={0}
                  aria-current={selected ? "true" : undefined}
                  onClick={() => setSelectedId(tc.id)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      setSelectedId(tc.id);
                    }
                  }}
                  className={`px-[22px] py-[15px] border-b border-[var(--ln)] last:border-b-0 cursor-pointer transition-colors ${
                    selected
                      ? "bg-[color-mix(in_srgb,var(--acc)_8%,transparent)]"
                      : "hover:bg-[color-mix(in_srgb,var(--mut)_7%,transparent)]"
                  }`}
                >
                  <div className="flex items-center justify-between gap-3">
                    <div className="flex items-center gap-2.5 min-w-0">
                      <code className="shrink-0">{tc.id}</code>
                      <b className="font-bold text-[var(--ink)] truncate">
                        {tc.title}
                      </b>
                    </div>
                    <StatusPill status={tc.lastPrStatus} />
                  </div>

                  <div className="mt-1.5 text-[13px] text-[var(--mut)] line-clamp-1">
                    {tc.question}
                  </div>

                  <div className="mt-2 flex flex-wrap items-center gap-2.5 text-[12px] text-[var(--mut)]">
                    <code>{tc.category}</code>
                    <span>{tc.contractType}</span>
                    <span>·</span>
                    <span>{tc.weight}</span>
                  </div>
                </div>
              );
            })
          )}
        </div>

        {/* Right Sticky Floating Card: Schema & Rubric Inspector */}
        <aside
          aria-label="Test case schema inspector"
          className="card overflow-hidden min-w-0 w-full lg:sticky lg:top-[76px]"
        >
          <div className="p-[20px] sm:p-[26px] lg:max-h-[calc(100vh-104px)] lg:overflow-y-auto">
            {!activeCase ? (
              <p className="m">
                Select a test case to inspect schema &amp; rubric.
              </p>
            ) : (
              <AnimatePresence mode="wait" initial={false}>
                <motion.div
                  key={activeCase.id}
                  initial={{ opacity: 0, y: 4 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, y: -3 }}
                  transition={{ duration: 0.15, ease: EASE_APPLE }}
                >
                <div className="dh">
                  <StatusPill status={activeCase.lastPrStatus} />
                  <code>{activeCase.id}</code>
                  <code>{activeCase.version}</code>
                  <span className="m ml-auto">{activeCase.weight}</span>
                </div>

                <h2 className="mt-3.5 mb-2 text-[25px] leading-[1.15]">
                  {activeCase.title}
                </h2>

                <div className="flex flex-wrap items-center gap-2">
                  <span className="m text-[13px]">Context</span>
                  <code>{activeCase.contextHint}</code>
                  <code>{activeCase.contractType}</code>
                </div>

                <div className="mt-5 pt-4 border-t border-[var(--ln)] space-y-1.5">
                  <div className="font-semibold text-[var(--ink)]">
                    Test question
                  </div>
                  <p className="text-[14px] leading-[1.5] text-[var(--ink)]">
                    {activeCase.question}
                  </p>
                </div>

                <div className="mt-4 pt-4 border-t border-[var(--ln)] space-y-2">
                  <div className="font-semibold text-[var(--ink)]">
                    Expected facts &amp; assertions
                  </div>
                  <ul className="space-y-1.5">
                    {activeCase.expectedFacts.map((fact, idx) => (
                      <li
                        key={`${idx}-${fact}`}
                        className="flex items-start gap-2.5 text-[13.5px] text-[var(--ink)]"
                      >
                        <span
                          aria-hidden="true"
                          className="mt-2 w-1.5 h-1.5 rounded-full bg-[var(--ink)] shrink-0"
                        />
                        <span>{fact}</span>
                      </li>
                    ))}
                  </ul>
                </div>

                <div className="mt-4 pt-4 border-t border-[var(--ln)] space-y-2">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-semibold text-[var(--ink)]">
                      JSON schema contract
                    </span>
                    {activeCase.jsonSchema ? (
                      <button
                        type="button"
                        onClick={() =>
                          handleCopySchema(activeCase.jsonSchema ?? "")
                        }
                        className="inline-flex items-center gap-1.5 text-[12.5px] font-medium text-[var(--mut)] hover:text-[var(--ink)] transition-colors"
                      >
                        {copiedSchema ? (
                          <>
                            <CheckIcon className="w-3.5 h-3.5 text-[var(--ok)]" />
                            <span>Copied</span>
                          </>
                        ) : (
                          <>
                            <CopyIcon className="w-3.5 h-3.5" />
                            <span>Copy schema</span>
                          </>
                        )}
                      </button>
                    ) : null}
                  </div>

                  {activeCase.jsonSchema ? (
                    <pre className="p-3.5 rounded-[12px] bg-[color-mix(in_srgb,var(--mut)_9%,transparent)] font-mono text-[11.5px] leading-[17px] text-[var(--ink)] overflow-x-auto max-h-[250px] tabular-nums">
                      {activeCase.jsonSchema}
                    </pre>
                  ) : (
                    <p className="m text-[13px]">
                      {activeCase.contractType} — evaluated by rubric judge and
                      file citation grounder.
                    </p>
                  )}
                </div>

                <div className="mt-4 pt-4 border-t border-[var(--ln)] space-y-1.5">
                  <div className="font-semibold text-[var(--ink)]">
                    Grading rubric (1–5 scale)
                  </div>
                  <p className="m text-[13.5px] leading-[1.5]">
                    {activeCase.rubric}
                  </p>
                </div>
                </motion.div>
              </AnimatePresence>
            )}
          </div>
        </aside>
      </div>

      {/* Apple-Style Smooth Slide-Over Drawer */}
      <AnimatePresence>
        {drawerOpen ? (
          <div
            className="fixed inset-0 z-[70] flex justify-end"
            role="dialog"
            aria-modal="true"
            aria-labelledby="drawer-title"
          >
            <motion.div
              variants={MODAL_BACKDROP_VARIANTS}
              initial="hidden"
              animate="visible"
              exit="hidden"
              onClick={() => {
                if (!saving) setDrawerOpen(false);
              }}
              className="fixed inset-0 bg-[rgba(20,24,40,0.28)] backdrop-blur-[3px]"
            />

            <motion.div
              ref={drawerPanelRef}
              variants={DRAWER_PANEL_VARIANTS}
              initial="hidden"
              animate="visible"
              exit="hidden"
              className="dr-panel min-w-0 max-w-full overflow-x-hidden"
            >
              <div className="px-5 sm:px-7 py-5 sm:py-6 border-b border-[var(--ln)] flex items-start justify-between gap-4 min-w-0">
                <div className="min-w-0 flex-1">
                  <h2
                    id="drawer-title"
                    className="text-[22px] font-extrabold tracking-[-0.03em] leading-[1.15] text-[var(--ink)] break-words"
                  >
                    Add to Golden Suite ({version})
                  </h2>
                  <p className="m text-[13px] mt-1">
                    New cases run automatically on subsequent PR gates.
                  </p>
                </div>
                <button
                  ref={closeButtonRef}
                  type="button"
                  onClick={() => setDrawerOpen(false)}
                  aria-label="Close drawer"
                  className="x2 shrink-0"
                >
                  <XIcon className="w-4 h-4" />
                </button>
              </div>

              <div className="px-5 sm:px-7 pt-5 min-w-0">
                <div className="seg seg-motion w-full grid grid-cols-2">
                  <button
                    type="button"
                    onClick={() => setDrawerMode("single")}
                    className={drawerMode === "single" ? "on" : undefined}
                  >
                    {drawerMode === "single" ? (
                      <motion.span
                        layoutId="suites-drawer-mode-pill"
                        transition={SPRING_SNAPPY}
                        aria-hidden="true"
                        className="absolute inset-0 rounded-full bg-[var(--cd)] shadow-[0_1px_3px_rgba(0,0,0,0.14)]"
                      />
                    ) : null}
                    <span className="relative z-10">Single Test Case</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => setDrawerMode("jsonl")}
                    className={drawerMode === "jsonl" ? "on" : undefined}
                  >
                    {drawerMode === "jsonl" ? (
                      <motion.span
                        layoutId="suites-drawer-mode-pill"
                        transition={SPRING_SNAPPY}
                        aria-hidden="true"
                        className="absolute inset-0 rounded-full bg-[var(--cd)] shadow-[0_1px_3px_rgba(0,0,0,0.14)]"
                      />
                    ) : null}
                    <span className="relative z-10">Import JSONL</span>
                  </button>
                </div>
              </div>

              <AnimatePresence mode="wait" initial={false}>
                {drawerMode === "single" ? (
                  <motion.form
                    key="drawer-single"
                    initial={{ opacity: 0, y: 6 }}
                    animate={{ opacity: 1, y: 0 }}
                    exit={{ opacity: 0, y: -4 }}
                    transition={{ duration: 0.16, ease: EASE_APPLE }}
                    onSubmit={handleCreateSingle}
                    className="flex-1 flex flex-col min-h-0"
                  >
                <div className="flex-1 overflow-y-auto overflow-x-hidden px-5 sm:px-7 py-5 space-y-4 min-w-0">
                  {formError ? (
                    <div className="px-4 py-2.5 rounded-[12px] bg-[var(--badb)] text-[13px] font-medium text-[var(--bad)]">
                      {formError}
                    </div>
                  ) : null}

                  <div className="space-y-1.5">
                    <label
                      htmlFor="suite-case-title"
                      className="block text-[13px] font-semibold text-[var(--ink)]"
                    >
                      Case Title
                    </label>
                    <input
                      id="suite-case-title"
                      type="text"
                      value={formTitle}
                      onChange={(e) => setFormTitle(e.target.value)}
                      placeholder="e.g., Verify OAuth PKCE code_verifier entropy"
                      className="w-full h-10 px-3.5 rounded-[12px] border border-[var(--ln)] bg-[var(--cd)] text-[13.5px] text-[var(--ink)] placeholder:text-[var(--mut)]"
                    />
                  </div>

                  <div className="grid grid-cols-1 sm:grid-cols-[1.05fr_0.85fr_1.2fr] gap-2.5">
                    <div className="space-y-1.5 min-w-0">
                      <label
                        htmlFor="suite-case-category"
                        className="block text-[13px] font-semibold text-[var(--ink)]"
                      >
                        Category
                      </label>
                      <MonochromeSelect
                        id="suite-case-category"
                        ariaLabel="Test case category"
                        value={formCategory}
                        onChange={(val) =>
                          setFormCategory(val as TestCaseCategory)
                        }
                        mono
                        size="md"
                        fullWidth
                        options={[
                          { value: "citations", label: "citations" },
                          { value: "json-schema", label: "json-schema" },
                          { value: "security", label: "security" },
                          { value: "rag-grounding", label: "rag-grounding" },
                          { value: "refactor", label: "refactor" },
                        ]}
                      />
                    </div>

                    <div className="space-y-1.5 min-w-0">
                      <label
                        htmlFor="suite-case-weight"
                        className="block text-[13px] font-semibold text-[var(--ink)]"
                      >
                        Weight
                      </label>
                      <MonochromeSelect
                        id="suite-case-weight"
                        ariaLabel="Test case weight"
                        value={formWeight}
                        onChange={(val) =>
                          setFormWeight(val as "Critical" | "Standard")
                        }
                        size="md"
                        fullWidth
                        options={[
                          { value: "Critical", label: "Critical" },
                          { value: "Standard", label: "Standard" },
                        ]}
                      />
                    </div>

                    <div className="space-y-1.5 min-w-0">
                      <label
                        htmlFor="suite-case-contract"
                        className="block text-[13px] font-semibold text-[var(--ink)]"
                      >
                        Contract
                      </label>
                      <MonochromeSelect
                        id="suite-case-contract"
                        ariaLabel="Output contract"
                        value={formContract}
                        onChange={(val) => setFormContract(val as ContractType)}
                        size="md"
                        fullWidth
                        menuAlign="right"
                        options={[
                          { value: "JSON Schema", label: "JSON Schema" },
                          { value: "Grounded Prose", label: "Grounded Prose" },
                          { value: "Code Patch", label: "Code Patch" },
                        ]}
                      />
                    </div>
                  </div>

                  <div className="space-y-1.5">
                    <label
                      htmlFor="suite-case-question"
                      className="block text-[13px] font-semibold text-[var(--ink)]"
                    >
                      Question / Prompt
                    </label>
                    <textarea
                      id="suite-case-question"
                      rows={3}
                      value={formQuestion}
                      onChange={(e) => setFormQuestion(e.target.value)}
                      placeholder="Ask the exact repository question or task prompt..."
                      className="w-full p-3.5 rounded-[12px] border border-[var(--ln)] bg-[var(--cd)] text-[13.5px] text-[var(--ink)] placeholder:text-[var(--mut)]"
                    />
                  </div>

                  <div className="space-y-1.5">
                    <label
                      htmlFor="suite-case-facts"
                      className="block text-[13px] font-semibold text-[var(--ink)]"
                    >
                      Expected Facts (one per line)
                    </label>
                    <textarea
                      id="suite-case-facts"
                      rows={3}
                      value={formExpectedFacts}
                      onChange={(e) => setFormExpectedFacts(e.target.value)}
                      placeholder="e.g., Cites src/auth/pkce.ts (one assertion per line)"
                      className="w-full p-3.5 rounded-[12px] border border-[var(--ln)] bg-[var(--cd)] text-[13.5px] text-[var(--ink)] placeholder:text-[var(--mut)]"
                    />
                  </div>

                  <div className="space-y-1.5">
                    <label
                      htmlFor="suite-case-context"
                      className="block text-[13px] font-semibold text-[var(--ink)]"
                    >
                      Target Context Paths
                    </label>
                    <input
                      id="suite-case-context"
                      type="text"
                      value={formContextHint}
                      onChange={(e) => setFormContextHint(e.target.value)}
                      className="w-full h-10 px-3.5 rounded-[12px] border border-[var(--ln)] bg-[var(--cd)] text-[12.5px] font-mono text-[var(--ink)]"
                    />
                  </div>

                  {formContract === "JSON Schema" ? (
                    <div className="space-y-1.5">
                      <label
                        htmlFor="suite-case-schema"
                        className="block text-[13px] font-semibold text-[var(--ink)]"
                      >
                        JSON Schema Contract
                      </label>
                      <textarea
                        id="suite-case-schema"
                        rows={6}
                        value={formSchema}
                        onChange={(e) => setFormSchema(e.target.value)}
                        className="w-full p-3.5 rounded-[12px] border border-[var(--ln)] bg-[color-mix(in_srgb,var(--mut)_6%,var(--cd))] font-mono text-[11.5px] leading-[17px] text-[var(--ink)]"
                      />
                    </div>
                  ) : null}

                  <div className="space-y-1.5">
                    <label
                      htmlFor="suite-case-rubric"
                      className="block text-[13px] font-semibold text-[var(--ink)]"
                    >
                      Judge Rubric
                    </label>
                    <textarea
                      id="suite-case-rubric"
                      rows={2}
                      value={formRubric}
                      onChange={(e) => setFormRubric(e.target.value)}
                      className="w-full p-3.5 rounded-[12px] border border-[var(--ln)] bg-[var(--cd)] text-[13.5px] text-[var(--ink)]"
                    />
                  </div>
                </div>

                <div className="px-5 sm:px-7 py-4 border-t border-[var(--ln)] bg-[var(--cd)] flex flex-wrap items-center justify-end gap-2.5 shrink-0">
                  <button
                    type="button"
                    onClick={() => setDrawerOpen(false)}
                    disabled={saving}
                    className="btn-pill"
                  >
                    Cancel
                  </button>
                  <button type="submit" disabled={saving} className="cta">
                    {saving ? "Saving…" : "Save test case"}
                  </button>
                </div>
              </motion.form>
            ) : (
              <motion.div
                key="drawer-jsonl"
                initial={{ opacity: 0, y: 6 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: -4 }}
                transition={{ duration: 0.16, ease: EASE_APPLE }}
                className="flex-1 flex flex-col min-h-0"
              >
                <div className="flex-1 overflow-y-auto overflow-x-hidden px-5 sm:px-7 py-5 space-y-4 min-w-0">
                  {jsonlServerError ? (
                    <div className="px-4 py-2.5 rounded-[12px] bg-[var(--badb)] text-[13px] font-medium text-[var(--bad)]">
                      {jsonlServerError}
                    </div>
                  ) : null}

                  {jsonlOversized ? (
                    <div
                      role="alert"
                      className="px-4 py-2.5 rounded-[12px] bg-[var(--badb)] text-[13px] font-medium text-[var(--bad)]"
                    >
                      JSONL payload exceeds 1 MiB maximum import size (
                      {(jsonlBytes / 1024).toFixed(0)} KiB).
                    </div>
                  ) : null}

                  {jsonlPreview.errors.length > 0 ? (
                    <div
                      role="alert"
                      className="px-4 py-2.5 rounded-[12px] bg-[var(--wnb)] text-[13px] font-medium text-[var(--wn)]"
                    >
                      Fix {jsonlPreview.errors.length} invalid{" "}
                      {jsonlPreview.errors.length === 1 ? "line" : "lines"}{" "}
                      before importing.
                    </div>
                  ) : null}

                  <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1.5 min-w-0">
                    <label
                      htmlFor="suite-jsonl-input"
                      className="text-[13px] font-semibold text-[var(--ink)]"
                    >
                      Paste JSONL Rows
                    </label>
                    <button
                      type="button"
                      onClick={() => setJsonlInput(SAMPLE_JSONL)}
                      className="text-[12.5px] font-medium text-[var(--mut)] hover:text-[var(--ink)] underline underline-offset-2 whitespace-nowrap shrink-0"
                    >
                      Load 2 sample lines
                    </button>
                  </div>

                  <textarea
                    id="suite-jsonl-input"
                    rows={8}
                    value={jsonlInput}
                    onChange={(e) => {
                      setJsonlInput(e.target.value);
                      setJsonlServerError(null);
                    }}
                    placeholder='{"title":"...","category":"citations","question":"...","expectedFacts":["..."]}'
                    className="w-full p-3.5 rounded-[12px] border border-[var(--ln)] bg-[color-mix(in_srgb,var(--mut)_6%,var(--cd))] font-mono text-[12px] leading-[18px] text-[var(--ink)] placeholder:text-[var(--mut)]"
                  />

                  {jsonlPreview.totalNonEmpty > 0 ? (
                    <div className="p-4 rounded-[14px] border border-[var(--ln)] space-y-2.5">
                      <div className="flex items-center justify-between text-[13px]">
                        <span className="font-semibold text-[var(--ink)]">
                          Parse Preview
                        </span>
                        <span className="text-[12px] font-semibold">
                          <span className="ok">
                            {jsonlPreview.parsed.length} valid
                          </span>
                          {jsonlPreview.errors.length > 0 ? (
                            <span className="bad ml-2">
                              {jsonlPreview.errors.length} invalid
                            </span>
                          ) : null}
                        </span>
                      </div>

                      {jsonlPreview.errors.map((err, idx) => (
                        <div
                          key={`${idx}-${err}`}
                          className="text-[12px] font-mono bad"
                        >
                          {err}
                        </div>
                      ))}

                      {jsonlPreview.parsed.map((item) => (
                        <div
                          key={item.id}
                          className="flex items-center gap-2 py-1.5 border-t border-[var(--ln)] text-[13px] min-w-0"
                        >
                          <code className="shrink-0">{item.id}</code>
                          <span className="min-w-0 truncate">{item.title}</span>
                        </div>
                      ))}
                    </div>
                  ) : null}
                </div>

                <div className="px-5 sm:px-7 py-4 border-t border-[var(--ln)] bg-[var(--cd)] flex flex-wrap items-center justify-end gap-2.5 shrink-0">
                  <button
                    type="button"
                    onClick={() => setDrawerOpen(false)}
                    disabled={saving}
                    className="btn-pill"
                  >
                    Cancel
                  </button>
                  <button
                    type="button"
                    onClick={handleImportJsonl}
                    disabled={!canImportJsonl}
                    className="cta"
                  >
                    {saving
                      ? "Importing…"
                      : jsonlPreview.parsed.length === 1
                        ? "Import 1 case"
                        : jsonlPreview.parsed.length > 1
                          ? `Import ${jsonlPreview.parsed.length} cases`
                          : "Import cases"}
                  </button>
                </div>
              </motion.div>
            )}
              </AnimatePresence>
            </motion.div>
          </div>
        ) : null}
      </AnimatePresence>
    </div>
  );
}

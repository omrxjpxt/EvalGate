"use client";

import { useEffect, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { ApiClientError, createProjectBff } from "@/lib/api-client";
import {
  EASE_APPLE,
  MODAL_BACKDROP_VARIANTS,
  MODAL_PANEL_VARIANTS,
} from "@/lib/motion";
import { isValidProjectSlug } from "@/lib/path-safety";
import { useDialogA11y } from "@/lib/useDialogA11y";
import type { CreateProjectResponse } from "@/lib/types";
import { ArrowRightIcon, CheckIcon, CopyIcon, XIcon } from "./icons";

export function NewProjectModal({
  open,
  onClose,
  onCreated,
}: {
  open: boolean;
  onClose: () => void;
  onCreated: (result: CreateProjectResponse) => void;
}) {
  const [slug, setSlug] = useState("");
  const [name, setName] = useState("");
  const [nameTouched, setNameTouched] = useState(false);
  const [defaultBranch, setDefaultBranch] = useState("main");
  const [suiteSlug, setSuiteSlug] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [created, setCreated] = useState<CreateProjectResponse | null>(null);
  const [copied, setCopied] = useState(false);
  const [copyError, setCopyError] = useState<string | null>(null);
  const copyTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const dialogRef = useRef<HTMLDivElement | null>(null);

  const handleDismiss = () => {
    if (submitting) return;
    if (created) {
      onCreated(created);
    } else {
      onClose();
    }
  };

  useDialogA11y({
    open,
    containerRef: dialogRef,
    onClose: handleDismiss,
    disableClose: submitting,
  });

  useEffect(() => {
    return () => {
      if (copyTimerRef.current) clearTimeout(copyTimerRef.current);
    };
  }, []);

  useEffect(() => {
    if (!open) {
      if (copyTimerRef.current) {
        clearTimeout(copyTimerRef.current);
        copyTimerRef.current = null;
      }
      setSlug("");
      setName("");
      setNameTouched(false);
      setDefaultBranch("main");
      setSuiteSlug("");
      setError(null);
      setCreated(null);
      setCopied(false);
      setCopyError(null);
      setSubmitting(false);
    }
  }, [open]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (submitting) return;
    setError(null);

    const cleanSlug = slug.trim().toLowerCase();
    if (!isValidProjectSlug(cleanSlug)) {
      setError(
        "Repository slug must match owner/repo (lowercase letters, digits, '.', '_', or '-')."
      );
      return;
    }

    const cleanName = name.trim() || cleanSlug.split("/")[1] || cleanSlug;
    const cleanBranch = defaultBranch.trim() || "main";
    const cleanSuite = suiteSlug.trim().toLowerCase();

    setSubmitting(true);
    try {
      const result = await createProjectBff({
        slug: cleanSlug,
        name: cleanName,
        defaultBranch: cleanBranch,
        defaultSuiteSlug: cleanSuite || null,
      });
      setCreated(result);
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? err.message
          : "Failed to create project."
      );
    } finally {
      setSubmitting(false);
    }
  };

  const copyWithFallback = (value: string): boolean => {
    const textarea = document.createElement("textarea");
    textarea.value = value;
    textarea.setAttribute("readonly", "");
    textarea.style.position = "fixed";
    textarea.style.top = "-9999px";
    textarea.style.left = "-9999px";
    document.body.appendChild(textarea);
    textarea.select();
    textarea.setSelectionRange(0, value.length);
    let ok = false;
    try {
      ok = document.execCommand("copy");
    } catch {
      ok = false;
    } finally {
      document.body.removeChild(textarea);
    }
    return ok;
  };

  const handleCopyKey = async (value: string) => {
    let ok = false;
    try {
      if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(value);
        ok = true;
      }
    } catch {
      ok = false;
    }
    if (!ok) {
      ok = copyWithFallback(value);
    }
    if (ok) {
      if (copyTimerRef.current) clearTimeout(copyTimerRef.current);
      setCopyError(null);
      setCopied(true);
      copyTimerRef.current = setTimeout(() => setCopied(false), 2000);
    } else {
      setCopied(false);
      setCopyError(
        "Clipboard unavailable — select the key above and copy manually."
      );
    }
  };

  return (
    <AnimatePresence>
      {open ? (
        <div
          className="fixed inset-0 z-[75] flex items-center justify-center px-4"
          role="dialog"
          aria-modal="true"
          aria-labelledby="new-project-modal-title"
        >
          <motion.div
            variants={MODAL_BACKDROP_VARIANTS}
            initial="hidden"
            animate="visible"
            exit="hidden"
            onClick={handleDismiss}
            className="fixed inset-0 bg-[rgba(20,24,40,0.28)] backdrop-blur-[4px]"
          />

          <motion.div
            ref={dialogRef}
            variants={MODAL_PANEL_VARIANTS}
            initial="hidden"
            animate="visible"
            exit="hidden"
            className="relative z-10 w-full max-w-[490px] max-h-[90vh] flex flex-col rounded-[18px] border border-[var(--ln)] bg-[var(--cd)] shadow-[0_24px_60px_rgba(20,24,40,0.16)] overflow-hidden"
          >
            <div className="px-6 py-5 border-b border-[var(--ln)] flex items-start justify-between gap-4 shrink-0">
              <div>
                <h2
                  id="new-project-modal-title"
                  className="text-[21px] font-extrabold tracking-[-0.03em] leading-[1.2] text-[var(--ink)]"
                >
                  {created ? "Project created" : "New project"}
                </h2>
                <p className="text-[13px] text-[var(--mut)] mt-1">
                  {created ? (
                    <>
                      Workspace ready for <code>{created.project.slug}</code>{" "}
                      with empty <code>{created.project.defaultSuiteSlug}</code>{" "}
                      (<code>v1.0</code>).
                    </>
                  ) : (
                    "Provisions an empty suite (v1.0), default gate policy, and a project-scoped CI key."
                  )}
                </p>
              </div>
              <button
                type="button"
                onClick={() => (created ? onCreated(created) : onClose())}
                aria-label="Close new project modal"
                className="x2 shrink-0"
              >
                <XIcon className="w-4 h-4" />
              </button>
            </div>

            <AnimatePresence mode="wait" initial={false}>
              {created ? (
                <motion.div
                  key="project-created"
                  initial={{ opacity: 0, y: 6 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, y: -4 }}
                  transition={{ duration: 0.16, ease: EASE_APPLE }}
                  className="p-6 space-y-5"
                >
                  <div className="space-y-2">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[13px] font-semibold text-[var(--ink)]">
                        One-time CI API Key
                      </span>
                      <span className="pill RUNNING">Shown once</span>
                    </div>

                    <div className="flex items-center gap-2 p-2.5 rounded-[12px] bg-[color-mix(in_srgb,var(--mut)_10%,transparent)]">
                      <code className="flex-1 min-w-0 !bg-transparent !p-0 text-[12px] break-all select-all text-[var(--ink)]">
                        {created.apiKey}
                      </code>
                      <button
                        type="button"
                        onClick={() => void handleCopyKey(created.apiKey)}
                        aria-live="polite"
                        className="btn-pill !px-3 !py-1.5 text-[12px] inline-flex items-center gap-1.5 shrink-0 min-w-[78px]"
                      >
                        <AnimatePresence mode="wait" initial={false}>
                          {copied ? (
                            <motion.span
                              key="copied"
                              initial={{ opacity: 0, scale: 0.85, y: 2 }}
                              animate={{ opacity: 1, scale: 1, y: 0 }}
                              exit={{ opacity: 0, scale: 0.85, y: -2 }}
                              transition={{ duration: 0.14, ease: EASE_APPLE }}
                              className="inline-flex items-center gap-1.5"
                            >
                              <CheckIcon className="w-3.5 h-3.5 text-[var(--ok)]" />
                              <span>Copied</span>
                            </motion.span>
                          ) : (
                            <motion.span
                              key="copy"
                              initial={{ opacity: 0, scale: 0.85, y: 2 }}
                              animate={{ opacity: 1, scale: 1, y: 0 }}
                              exit={{ opacity: 0, scale: 0.85, y: -2 }}
                              transition={{ duration: 0.14, ease: EASE_APPLE }}
                              className="inline-flex items-center gap-1.5"
                            >
                              <CopyIcon className="w-3.5 h-3.5" />
                              <span>Copy</span>
                            </motion.span>
                          )}
                        </AnimatePresence>
                      </button>
                    </div>

                    {copyError ? (
                      <p role="status" className="text-[12px] text-[var(--bad)]">
                        {copyError}
                      </p>
                    ) : null}

                    <p className="text-[12px] text-[var(--mut)] leading-[1.45]">
                      Store this key as <code>EVALGATE_API_KEY</code> in your
                      repository&apos;s GitHub Actions secrets. EvalGate stores
                      only a salted SHA-256 hash and cannot display it again.
                    </p>
                  </div>

                  <div className="px-4 py-3 rounded-[14px] border border-[var(--ln)] flex items-center justify-between text-[13px]">
                    <span className="text-[var(--mut)]">Initial state</span>
                    <span className="font-semibold text-[var(--ink)]">
                      0 runs · 0 cases · {created.project.defaultBranch}
                    </span>
                  </div>

                  <div className="flex items-center justify-end gap-2.5 pt-1">
                    <button
                      type="button"
                      onClick={() => onCreated(created)}
                      className="cta"
                    >
                      <span>Open {created.project.slug}</span>
                      <ArrowRightIcon className="w-3.5 h-3.5" />
                    </button>
                  </div>
                </motion.div>
              ) : (
                <motion.form
                  key="project-form"
                  initial={{ opacity: 0, y: 6 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, y: -4 }}
                  transition={{ duration: 0.16, ease: EASE_APPLE }}
                  onSubmit={handleSubmit}
                  className="p-6 space-y-4"
                >
                  {error ? (
                    <div className="px-4 py-2.5 rounded-[12px] bg-[var(--badb)] text-[13px] font-medium text-[var(--bad)]">
                      {error}
                    </div>
                  ) : null}

                  <div className="space-y-1.5">
                    <label
                      htmlFor="new-project-slug"
                      className="block text-[13px] font-semibold text-[var(--ink)]"
                    >
                      Repository Slug
                    </label>
                    <input
                      id="new-project-slug"
                      type="text"
                      required
                      value={slug}
                      onChange={(e) => {
                        const val = e.target.value;
                        setSlug(val);
                        if (!nameTouched) {
                          const repoPart = val.includes("/")
                            ? (val.split("/").slice(1).join("/") ?? "")
                            : "";
                          setName(repoPart);
                        }
                      }}
                      placeholder="acme/support-agent"
                      className="w-full h-10 px-3.5 rounded-[12px] border border-[var(--ln)] bg-[var(--cd)] font-mono text-[13px] text-[var(--ink)] placeholder:text-[var(--mut)] transition-colors"
                    />
                  </div>

                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <div className="space-y-1.5">
                      <label
                        htmlFor="new-project-name"
                        className="block text-[13px] font-semibold text-[var(--ink)]"
                      >
                        Display Name
                      </label>
                      <input
                        id="new-project-name"
                        type="text"
                        required
                        value={name}
                        onChange={(e) => {
                          setNameTouched(true);
                          setName(e.target.value);
                        }}
                        placeholder="Support Agent"
                        className="w-full h-10 px-3.5 rounded-[12px] border border-[var(--ln)] bg-[var(--cd)] text-[13.5px] text-[var(--ink)] placeholder:text-[var(--mut)] transition-colors"
                      />
                    </div>

                    <div className="space-y-1.5">
                      <label
                        htmlFor="new-project-branch"
                        className="block text-[13px] font-semibold text-[var(--ink)]"
                      >
                        Default Branch
                      </label>
                      <input
                        id="new-project-branch"
                        type="text"
                        required
                        value={defaultBranch}
                        onChange={(e) => setDefaultBranch(e.target.value)}
                        placeholder="main"
                        className="w-full h-10 px-3.5 rounded-[12px] border border-[var(--ln)] bg-[var(--cd)] font-mono text-[13px] text-[var(--ink)] placeholder:text-[var(--mut)] transition-colors"
                      />
                    </div>
                  </div>

                  <div className="space-y-1.5">
                    <label
                      htmlFor="new-project-suite"
                      className="block text-[13px] font-semibold text-[var(--ink)]"
                    >
                      Default Suite Slug{" "}
                      <span className="font-normal text-[var(--mut)]">
                        (optional)
                      </span>
                    </label>
                    <input
                      id="new-project-suite"
                      type="text"
                      value={suiteSlug}
                      onChange={(e) => setSuiteSlug(e.target.value)}
                      placeholder="Auto-derived (e.g. support-agent-core)"
                      className="w-full h-10 px-3.5 rounded-[12px] border border-[var(--ln)] bg-[var(--cd)] font-mono text-[13px] text-[var(--ink)] placeholder:text-[var(--mut)] transition-colors"
                    />
                  </div>

                  <div className="pt-2 flex items-center justify-end gap-2.5">
                    <button
                      type="button"
                      onClick={onClose}
                      disabled={submitting}
                      className="btn-pill"
                    >
                      Cancel
                    </button>
                    <button type="submit" disabled={submitting} className="cta">
                      {submitting ? "Creating…" : "Create project"}
                    </button>
                  </div>
                </motion.form>
              )}
            </AnimatePresence>
          </motion.div>
        </div>
      ) : null}
    </AnimatePresence>
  );
}

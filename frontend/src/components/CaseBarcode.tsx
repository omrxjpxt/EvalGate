"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { AnimatePresence, motion } from "framer-motion";
import { EASE_APPLE } from "@/lib/motion";
import { buildRunHref } from "@/lib/path-safety";
import type { CaseOutcomeTick } from "@/lib/types";

export function CaseBarcode({
  cases,
  runId,
  selectedCaseId,
  onSelectCase,
  tooltipPlacement = "top",
}: {
  cases: CaseOutcomeTick[];
  runId: string;
  variant?: "hero" | "inline";
  theme?: "light" | "dark";
  fullWidth?: boolean;
  selectedCaseId?: string;
  onSelectCase?: (caseId: string) => void;
  tooltipPlacement?: "top" | "bottom";
}) {
  const [hoveredIdx, setHoveredIdx] = useState<number | null>(null);

  useEffect(() => {
    const dismiss = () => setHoveredIdx(null);
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") dismiss();
    };
    window.addEventListener("evalgate:overlay-open", dismiss);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("evalgate:overlay-open", dismiss);
      window.removeEventListener("keydown", onKey);
    };
  }, []);

  return (
    <div
      className="relative w-full"
      onMouseLeave={() => setHoveredIdx(null)}
    >
      <div
        className="st"
        role="group"
        aria-label={`${cases.length}-case outcome barcode`}
      >
        {cases.map((tick, idx) => {
          const isFail =
            tick.status === "REGRESSED" || tick.status === "FAIL";
          const isImproved = tick.status === "IMPROVED";
          const isPending = tick.status === "PENDING";
          const isSelected = selectedCaseId === tick.caseId;
          const isHovered = hoveredIdx === idx;

          const alignClass =
            idx < 8
              ? "left-0"
              : idx > cases.length - 9
                ? "right-0"
                : "left-1/2 -translate-x-1/2";

          const barBg = isPending
            ? "var(--ln)"
            : isFail
              ? "var(--bad)"
              : isImproved
                ? "var(--ok)"
                : "color-mix(in srgb, var(--ok) 50%, var(--ln))";

          const barScale = isFail
            ? 1
            : isSelected
              ? 0.88
              : isHovered
                ? 0.78
                : 0.55;

          const barInner = (
            <span className="flex items-end w-full h-[34px]">
              <span
                className="block w-full h-full rounded-[2px]"
                style={{
                  transform: `scaleY(${barScale})`,
                  transformOrigin: "bottom",
                  background: barBg,
                  outline: isSelected ? "2px solid var(--acc)" : undefined,
                  outlineOffset: isSelected ? "1px" : undefined,
                  transition:
                    "transform 0.16s cubic-bezier(0.22, 1, 0.36, 1), background-color 0.15s ease",
                }}
              />
            </span>
          );

          return (
            <div key={tick.caseId} className="relative flex-1 min-w-0">
              <AnimatePresence>
                {isHovered ? (
                  <motion.div
                    role="tooltip"
                    initial={{
                      opacity: 0,
                      y: tooltipPlacement === "bottom" ? -4 : 4,
                      scale: 0.96,
                    }}
                    animate={{ opacity: 1, y: 0, scale: 1 }}
                    exit={{
                      opacity: 0,
                      y: tooltipPlacement === "bottom" ? -3 : 3,
                      scale: 0.97,
                    }}
                    transition={{ duration: 0.12, ease: EASE_APPLE }}
                    className={`pointer-events-none absolute ${
                      tooltipPlacement === "bottom"
                        ? "top-full mt-2"
                        : "bottom-full mb-2"
                    } z-30 ${alignClass} w-max max-w-[220px] rounded-[10px] bg-[var(--ink)] text-[var(--bg)] px-2.5 py-2 shadow-[0_12px_30px_rgba(0,0,0,0.18)]`}
                  >
                    <div className="flex items-center justify-between gap-2.5 whitespace-nowrap">
                      <div className="flex items-center gap-1.5">
                        <span className="font-mono text-[11px] font-semibold tabular-nums">
                          {tick.caseId}
                        </span>
                        <span className="opacity-45">·</span>
                        <span
                          className="text-[10.5px] font-bold tracking-[0.04em] uppercase"
                          style={{
                            color: isFail
                              ? "#ff8a8a"
                              : isImproved
                                ? "#6ee7b7"
                                : isPending
                                  ? "#fcd34d"
                                  : "rgba(255,255,255,0.85)",
                          }}
                        >
                          {tick.status}
                        </span>
                      </div>
                      {!onSelectCase ? (
                        <span className="text-[10px] opacity-65">
                          click to inspect
                        </span>
                      ) : null}
                    </div>
                    <div className="mt-1 text-[11.5px] font-medium leading-[15px] line-clamp-2">
                      {tick.title}
                    </div>
                    {typeof tick.latencyMs === "number" &&
                    typeof tick.judgeScore === "number" ? (
                      <div className="mt-1 text-[10.5px] opacity-70 tabular-nums">
                        {tick.latencyMs}ms · Judge {tick.judgeScore.toFixed(1)}
                        /5.0
                      </div>
                    ) : null}
                  </motion.div>
                ) : null}
              </AnimatePresence>

              {onSelectCase ? (
                <button
                  type="button"
                  aria-label={`${tick.caseId}: ${tick.title} (${tick.status})`}
                  onMouseEnter={() => setHoveredIdx(idx)}
                  onFocus={() => setHoveredIdx(idx)}
                  onBlur={() => setHoveredIdx(null)}
                  onClick={() => onSelectCase(tick.caseId)}
                  className="block w-full rounded-[2px] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--acc)] focus-visible:outline-offset-2"
                >
                  {barInner}
                </button>
              ) : (
                <Link
                  href={buildRunHref(runId, tick.caseId)}
                  aria-label={`${tick.caseId}: ${tick.title} (${tick.status})`}
                  onMouseEnter={() => setHoveredIdx(idx)}
                  onFocus={() => setHoveredIdx(idx)}
                  onBlur={() => setHoveredIdx(null)}
                  className="block w-full rounded-[2px] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--acc)] focus-visible:outline-offset-2"
                >
                  {barInner}
                </Link>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}

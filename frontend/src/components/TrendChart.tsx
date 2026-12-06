"use client";

import { useEffect, useId, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { buildRunHref } from "@/lib/path-safety";
import type { EvalRun } from "@/lib/types";

type MetricMode = "passRate" | "p95Latency";

interface PlotPoint {
  run: EvalRun;
  idx: number;
  x: number;
  y: number;
  val: number;
}

/**
 * Fritsch-Carlson monotone cubic spline SVG path so the curve glides smoothly
 * through every run point without overshooting bounds.
 */
function buildMonotonePath(pts: PlotPoint[]): string {
  if (pts.length === 0) return "";
  if (pts.length === 1) {
    return `M ${pts[0].x.toFixed(1)} ${pts[0].y.toFixed(1)}`;
  }
  if (pts.length === 2) {
    return `M ${pts[0].x.toFixed(1)} ${pts[0].y.toFixed(1)} L ${pts[1].x.toFixed(1)} ${pts[1].y.toFixed(1)}`;
  }

  const n = pts.length;
  const dx: number[] = [];
  const dy: number[] = [];
  const slopes: number[] = [];

  for (let i = 0; i < n - 1; i++) {
    const dX = pts[i + 1].x - pts[i].x;
    const dY = pts[i + 1].y - pts[i].y;
    dx.push(dX);
    dy.push(dY);
    slopes.push(dX !== 0 ? dY / dX : 0);
  }

  const tangents: number[] = new Array(n).fill(0);
  tangents[0] = slopes[0];
  tangents[n - 1] = slopes[n - 2];

  for (let i = 1; i < n - 1; i++) {
    if (slopes[i - 1] * slopes[i] <= 0) {
      tangents[i] = 0;
    } else {
      const common = dx[i - 1] + dx[i];
      tangents[i] =
        (3 * common) /
        ((common + dx[i]) / slopes[i - 1] + (common + dx[i - 1]) / slopes[i]);
    }
  }

  let path = `M ${pts[0].x.toFixed(1)} ${pts[0].y.toFixed(1)}`;
  for (let i = 0; i < n - 1; i++) {
    const h = dx[i] / 3;
    const cp1x = pts[i].x + h;
    const cp1y = pts[i].y + h * tangents[i];
    const cp2x = pts[i + 1].x - h;
    const cp2y = pts[i + 1].y - h * tangents[i + 1];
    path += ` C ${cp1x.toFixed(1)} ${cp1y.toFixed(1)}, ${cp2x.toFixed(1)} ${cp2y.toFixed(1)}, ${pts[i + 1].x.toFixed(1)} ${pts[i + 1].y.toFixed(1)}`;
  }
  return path;
}

export function TrendChart({
  runs,
  compact = false,
  selectedRunId,
}: {
  runs: EvalRun[];
  compact?: boolean;
  selectedRunId?: string;
}) {
  const router = useRouter();
  const gradientId = useId();
  const containerRef = useRef<HTMLDivElement | null>(null);
  const [svgWidth, setSvgWidth] = useState<number>(compact ? 420 : 1136);
  const [mode, setMode] = useState<MetricMode>("passRate");
  const [hoveredIdx, setHoveredIdx] = useState<number | null>(null);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    const updateWidth = () => {
      const next = Math.max(260, Math.round(el.clientWidth));
      setSvgWidth(next);
    };

    updateWidth();
    const ro = new ResizeObserver(updateWidth);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const height = compact ? 128 : 228;
  const padLeft = compact ? 36 : 44;
  const padRight = compact ? 14 : 28;
  const padTop = compact ? 14 : 20;
  const padBottom = compact ? 24 : 32;
  const plotW = Math.max(120, svgWidth - padLeft - padRight);
  const plotH = height - padTop - padBottom;

  const isPass = mode === "passRate";
  const minY = isPass ? 76 : 550;
  const maxY = isPass ? 100 : 1200;
  const threshold = isPass ? 95.0 : 1000;
  const yTicks = isPass ? [80, 90, 95, 100] : [600, 800, 1000, 1200];

  const points = useMemo<PlotPoint[]>(() => {
    const getX = (index: number) => {
      if (runs.length <= 1) return padLeft + plotW / 2;
      return padLeft + (index / (runs.length - 1)) * plotW;
    };

    const getY = (val: number) => {
      const clamped = Math.max(minY, Math.min(maxY, val));
      const ratio = (clamped - minY) / (maxY - minY);
      return padTop + plotH - ratio * plotH;
    };

    return runs.map((run, idx) => {
      const rawVal = isPass ? run.passRate : run.p95LatencyMs;
      const val = Number.isFinite(rawVal) ? rawVal : minY;
      return {
        run,
        idx,
        x: getX(idx),
        y: getY(val),
        val,
      };
    });
  }, [runs, plotW, plotH, padLeft, padTop, minY, maxY, isPass]);

  const linePath = useMemo(() => buildMonotonePath(points), [points]);

  const areaPath = useMemo(() => {
    if (points.length === 0) return "";
    const baselineY = (padTop + plotH).toFixed(1);
    return `${linePath} L ${points[points.length - 1].x.toFixed(1)} ${baselineY} L ${points[0].x.toFixed(1)} ${baselineY} Z`;
  }, [linePath, points, padTop, plotH]);

  const thresholdY = useMemo(() => {
    const clamped = Math.max(minY, Math.min(maxY, threshold));
    const ratio = (clamped - minY) / (maxY - minY);
    return padTop + plotH - ratio * plotH;
  }, [minY, maxY, threshold, padTop, plotH]);

  const activePoint =
    hoveredIdx !== null ? (points[hoveredIdx] ?? null) : null;

  const handleSvgMouseMove = (e: React.MouseEvent<SVGSVGElement>) => {
    if (points.length === 0) return;
    const rect = e.currentTarget.getBoundingClientRect();
    const relX = e.clientX - rect.left;

    let bestIdx = 0;
    let bestDist = Infinity;
    for (let i = 0; i < points.length; i++) {
      const dist = Math.abs(points[i].x - relX);
      if (dist < bestDist) {
        bestDist = dist;
        bestIdx = i;
      }
    }
    setHoveredIdx(bestIdx);
  };

  const pillLabel = isPass ? "95% floor" : "1,000ms ceiling";
  const pillW = isPass ? 64 : 92;
  const pillX = isPass
    ? Math.max(
        padLeft + 6,
        Math.min(
          svgWidth - padRight - pillW - 4,
          padLeft + plotW * 0.56 - pillW / 2
        )
      )
    : padLeft + 8;
  const pillY = isPass ? thresholdY + 4 : thresholdY - 21;

  const tooltipW = compact ? 196 : 224;
  const tooltipLeft = activePoint
    ? activePoint.x + 12 + tooltipW <= svgWidth - 6
      ? activePoint.x + 12
      : Math.max(6, activePoint.x - 12 - tooltipW)
    : 0;

  return (
    <section
      aria-label="Gate trend chart"
      className="card"
    >
      {/* Header row with segmented switch */}
      <div
        className={`${
          compact ? "px-4 py-3" : "px-6 py-4"
        } border-b border-[var(--ln)] flex items-center justify-between gap-2`}
      >
        <div className="flex items-center gap-2 min-w-0">
          <h2
            className={`${
              compact ? "text-[14px]" : "text-[16px]"
            } font-bold tracking-[-0.02em] text-[var(--ink)] whitespace-nowrap`}
          >
            Gate Trend
          </h2>
          <span className="m" aria-hidden="true">
            ·
          </span>
          <span className="text-[12px] text-[var(--mut)] tabular-nums truncate">
            {compact ? `Last ${runs.length} runs` : `Last ${runs.length} completed runs`}
          </span>
        </div>

        {/* Segmented Metric Switch */}
        <div
          className="seg shrink-0"
          role="tablist"
          aria-label="Trend metric"
        >
          <button
            type="button"
            role="tab"
            aria-selected={isPass}
            onClick={() => setMode("passRate")}
            className={isPass ? "on text-[12px]" : "text-[12px]"}
          >
            Pass Rate
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={!isPass}
            onClick={() => setMode("p95Latency")}
            className={!isPass ? "on text-[12px]" : "text-[12px]"}
          >
            p95
          </button>
        </div>
      </div>

      {/* Full-bleed responsive SVG plot */}
      <div
        ref={containerRef}
        className={`relative w-full ${compact ? "pt-1.5 pb-1" : "pt-2 pb-2.5"} select-none`}
        onMouseLeave={() => setHoveredIdx(null)}
      >
        {/* Floating Hover Tooltip */}
        {activePoint ? (
          <div
            role="tooltip"
            style={{
              width: `${tooltipW}px`,
              top: compact
                ? `${Math.max(4, Math.min(height - 96, activePoint.y - 42))}px`
                : `${Math.max(8, Math.min(height - 114, activePoint.y - 46))}px`,
              left: `${tooltipLeft}px`,
            }}
            className="pointer-events-none absolute z-30 rounded-[12px] bg-[var(--ink)] text-[var(--bg)] px-3 py-2.5 shadow-[0_16px_38px_rgba(0,0,0,0.18)] transition-[left,top] duration-150"
          >
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-1.5 min-w-0">
                <span
                  className={`w-1.5 h-1.5 rounded-full shrink-0 ${
                    activePoint.run.verdict === "FAIL"
                      ? "bg-[#ff8a8a]"
                      : "bg-[#6ee7b7]"
                  }`}
                />
                <span className="text-[11.5px] font-semibold text-white truncate">
                  {activePoint.run.label}
                </span>
              </div>
              <span className="px-1.5 py-0.5 rounded-[4px] bg-white/10 font-mono text-[10px] text-white/90 tabular-nums shrink-0">
                {activePoint.run.commitSha}
              </span>
            </div>

            <div className="mt-0.5 font-mono text-[10px] text-white/65 truncate">
              {activePoint.run.branch}
            </div>

            <div className="mt-1.5 pt-1.5 border-t border-white/15 grid grid-cols-3 gap-1.5 text-[10.5px] tabular-nums">
              <div>
                <div className="text-[9px] uppercase tracking-[0.04em] text-white/65">
                  Pass Rate
                </div>
                <div className="font-sans font-semibold text-white">
                  {activePoint.run.passRate.toFixed(1)}%
                </div>
              </div>
              <div>
                <div className="text-[9px] uppercase tracking-[0.04em] text-white/65">
                  p95
                </div>
                <div className="font-sans font-semibold text-white">
                  {activePoint.run.p95LatencyMs.toLocaleString()}ms
                </div>
              </div>
              <div>
                <div className="text-[9px] uppercase tracking-[0.04em] text-white/65">
                  Cost
                </div>
                <div className="font-sans font-semibold text-white">
                  ${activePoint.run.costUsd.toFixed(4)}
                </div>
              </div>
            </div>
          </div>
        ) : null}

        <svg
          viewBox={`0 0 ${svgWidth} ${height}`}
          style={{ height: `${height}px` }}
          className="w-full block overflow-visible"
          role="group"
          onMouseMove={handleSvgMouseMove}
          onClick={() => {
            if (activePoint) {
              router.push(buildRunHref(activePoint.run.id));
            }
          }}
          aria-label={
            isPass
              ? "Evaluation pass rate trend across recent runs"
              : "p95 latency trend across recent runs"
          }
        >
          <defs>
            <linearGradient id={gradientId} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="#1d1d1f" stopOpacity="0.065" />
              <stop offset="100%" stopColor="#1d1d1f" stopOpacity="0" />
            </linearGradient>
          </defs>

          {/* Horizontal hairline grid lines */}
          {yTicks.map((tick) => {
            const clamped = Math.max(minY, Math.min(maxY, tick));
            const ratio = (clamped - minY) / (maxY - minY);
            const y = padTop + plotH - ratio * plotH;
            const isThreshold = tick === threshold;
            return (
              <g key={tick}>
                <line
                  x1={padLeft}
                  y1={y}
                  x2={svgWidth - padRight}
                  y2={y}
                  stroke={
                    isThreshold ? "rgba(29, 29, 31, 0.24)" : "rgba(29, 29, 31, 0.055)"
                  }
                  strokeWidth="1"
                  strokeDasharray={isThreshold ? "3 3" : undefined}
                />
                <text
                  x={padLeft - 6}
                  y={y + 3}
                  textAnchor="end"
                  className="fill-[#86868b] font-sans text-[10px] tabular-nums"
                >
                  {isPass ? `${tick}%` : `${tick}`}
                </text>
              </g>
            );
          })}

          {/* Monochrome vertical gradient area fill */}
          {areaPath ? <path d={areaPath} fill={`url(#${gradientId})`} /> : null}

          {/* 1.75px monochrome ink curve */}
          {linePath ? (
            <path
              d={linePath}
              fill="none"
              stroke="#1d1d1f"
              strokeWidth="1.75"
              strokeLinejoin="round"
              strokeLinecap="round"
            />
          ) : null}

          {/* Threshold pill callout on dashed floor/ceiling line */}
          <g transform={`translate(${pillX}, ${pillY})`}>
            <rect
              width={pillW}
              height={17}
              rx={8.5}
              fill="#ffffff"
              stroke="#e8e8ed"
              strokeWidth="1"
            />
            <text
              x={pillW / 2}
              y={11.5}
              textAnchor="middle"
              className="fill-[#86868b] font-sans font-medium text-[9.5px] tabular-nums"
            >
              {pillLabel}
            </text>
          </g>

          {/* Vertical cursor crosshair */}
          {activePoint ? (
            <line
              x1={activePoint.x}
              y1={padTop}
              x2={activePoint.x}
              y2={padTop + plotH}
              stroke="rgba(0, 0, 0, 0.24)"
              strokeWidth="1"
              strokeDasharray="2 2"
            />
          ) : null}

          {/* Data nodes + interactive hit targets */}
          {points.map((p, i) => {
            const isFail = p.run.verdict === "FAIL";
            const isActive = p.idx === hoveredIdx;
            const isSelected = p.run.id === selectedRunId;
            const showLabel =
              svgWidth >= 560 ||
              i === 0 ||
              i === points.length - 1 ||
              (svgWidth >= 340 && i === Math.floor(points.length / 2)) ||
              isActive;

            return (
              <g
                key={p.run.id}
                role="button"
                tabIndex={0}
                aria-label={`${p.run.label}: ${p.run.passRate.toFixed(1)}% pass rate, ${p.run.p95LatencyMs}ms p95, ${p.run.verdict}`}
                className="cursor-pointer focus:outline-none"
                onMouseEnter={() => setHoveredIdx(p.idx)}
                onFocus={() => setHoveredIdx(p.idx)}
                onBlur={() => setHoveredIdx(null)}
                onClick={(e) => {
                  e.stopPropagation();
                  router.push(buildRunHref(p.run.id));
                }}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    router.push(buildRunHref(p.run.id));
                  }
                }}
              >
                {/* Selected / Active ring halo */}
                {isActive || isSelected ? (
                  <circle
                    cx={p.x}
                    cy={p.y}
                    r={isActive ? 6 : 5}
                    fill={isFail ? "#d70015" : "#1d1d1f"}
                    fillOpacity={isActive ? "0.14" : "0.09"}
                  />
                ) : null}

                {/* Node marker */}
                <circle
                  cx={p.x}
                  cy={p.y}
                  r={isActive ? 3.75 : isSelected ? 3.25 : 2.75}
                  fill={isFail ? "#ffffff" : "#1d1d1f"}
                  stroke={isFail ? "#d70015" : "#ffffff"}
                  strokeWidth={isFail ? "1.75" : "1.5"}
                />

                {/* X-axis run label */}
                {showLabel ? (
                  <text
                    x={p.x}
                    y={height - 6}
                    textAnchor={
                      i === 0
                        ? "start"
                        : i === points.length - 1
                          ? "end"
                          : "middle"
                    }
                    className={`font-mono text-[9.5px] ${
                      isActive || isSelected
                        ? "fill-[#1d1d1f] font-semibold"
                        : "fill-[#86868b]"
                    }`}
                  >
                    {p.run.label}
                  </text>
                ) : null}
              </g>
            );
          })}
        </svg>
      </div>
    </section>
  );
}

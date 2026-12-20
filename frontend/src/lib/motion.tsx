"use client";

import { useEffect, useRef, useState } from "react";
import {
  animate,
  motion,
  MotionConfig,
  useMotionValue,
  type Transition,
  type Variants,
} from "framer-motion";

/**
 * Shared Apple-calibrated motion physics for EvalGate (Design A).
 * Crisp, fast, and GPU-composited — never bouncy or sluggish.
 */
export const EASE_APPLE = [0.22, 1, 0.36, 1] as const;

export const SPRING_SNAPPY: Transition = {
  type: "spring",
  stiffness: 520,
  damping: 38,
  mass: 0.7,
};

export const SPRING_OVERLAY: Transition = {
  type: "spring",
  stiffness: 380,
  damping: 34,
  mass: 0.8,
};

export const FADE_FAST: Transition = {
  duration: 0.16,
  ease: EASE_APPLE,
};

export const FADE_PANEL: Transition = {
  duration: 0.18,
  ease: EASE_APPLE,
};

export const TAP_SCALE = 0.98;
export const TAP_SCALE_CARD = 0.985;

export const DROPDOWN_VARIANTS: Variants = {
  hidden: {
    opacity: 0,
    y: -6,
    scale: 0.98,
    transition: { duration: 0.12, ease: EASE_APPLE },
  },
  visible: {
    opacity: 1,
    y: 0,
    scale: 1,
    transition: { duration: 0.16, ease: EASE_APPLE },
  },
};

export const MODAL_BACKDROP_VARIANTS: Variants = {
  hidden: {
    opacity: 0,
    transition: { duration: 0.14, ease: EASE_APPLE },
  },
  visible: {
    opacity: 1,
    transition: { duration: 0.18, ease: EASE_APPLE },
  },
};

export const MODAL_PANEL_VARIANTS: Variants = {
  hidden: {
    opacity: 0,
    y: 8,
    scale: 0.96,
    transition: { duration: 0.13, ease: EASE_APPLE },
  },
  visible: {
    opacity: 1,
    y: 0,
    scale: 1,
    transition: SPRING_OVERLAY,
  },
};

export const DRAWER_PANEL_VARIANTS: Variants = {
  hidden: {
    x: "100%",
    transition: { duration: 0.22, ease: EASE_APPLE },
  },
  visible: {
    x: 0,
    transition: SPRING_OVERLAY,
  },
};

/**
 * Root motion configuration respecting the user's reduced-motion preference.
 */
export function MotionProvider({ children }: { children: React.ReactNode }) {
  return <MotionConfig reducedMotion="user">{children}</MotionConfig>;
}

function formatMetricNumber(
  value: number,
  decimals: number,
  prefix: string,
  suffix: string
): string {
  return `${prefix}${value.toFixed(decimals)}${suffix}`;
}

/**
 * Hydration-safe animated numeric display for KPI readouts (pass rate, latency, cost).
 * Renders the exact server value on initial mount and smoothly interpolates on updates.
 */
export function AnimatedNumber({
  value,
  decimals = 0,
  prefix = "",
  suffix = "",
  className,
}: {
  value: number;
  decimals?: number;
  prefix?: string;
  suffix?: string;
  className?: string;
}) {
  const motionValue = useMotionValue(value);
  const [display, setDisplay] = useState(() =>
    formatMetricNumber(value, decimals, prefix, suffix)
  );
  const hasMountedRef = useRef(false);

  useEffect(() => {
    const formatted = formatMetricNumber(value, decimals, prefix, suffix);
    if (!hasMountedRef.current) {
      hasMountedRef.current = true;
      motionValue.set(value);
      setDisplay(formatted);
      return;
    }

    const controls = animate(motionValue, value, {
      duration: 0.28,
      ease: EASE_APPLE,
      onUpdate: (latest) => {
        setDisplay(formatMetricNumber(latest, decimals, prefix, suffix));
      },
      onComplete: () => {
        setDisplay(formatted);
      },
    });

    return () => {
      controls.stop();
    };
  }, [value, decimals, prefix, suffix, motionValue]);

  return <span className={className}>{display}</span>;
}

/**
 * Subtle GPU-composited pulse indicator for active/streaming runs.
 */
export function LivePulseDot({
  tone = "warn",
  className = "",
}: {
  tone?: "warn" | "ok" | "bad";
  className?: string;
}) {
  const colorVar =
    tone === "ok"
      ? "var(--ok)"
      : tone === "bad"
        ? "var(--bad)"
        : "var(--wn)";

  return (
    <span
      aria-hidden="true"
      className={`relative inline-flex h-2 w-2 shrink-0 items-center justify-center ${className}`}
    >
      <motion.span
        className="absolute inline-flex h-full w-full rounded-full"
        style={{ backgroundColor: colorVar }}
        initial={{ scale: 1, opacity: 0.5 }}
        animate={{ scale: 2.1, opacity: 0 }}
        transition={{
          duration: 1.5,
          repeat: Infinity,
          ease: "easeOut",
        }}
      />
      <span
        className="relative inline-flex h-2 w-2 rounded-full"
        style={{ backgroundColor: colorVar }}
      />
    </span>
  );
}

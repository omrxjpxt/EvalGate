"use client";

import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { AnimatePresence, motion } from "framer-motion";
import { DROPDOWN_VARIANTS, SPRING_SNAPPY } from "@/lib/motion";
import { CheckIcon, ChevronDownIcon } from "./icons";

export interface MonochromeSelectOption {
  value: string;
  label: string;
  meta?: string;
}

interface MenuCoords {
  top?: number;
  bottom?: number;
  left: number;
  minWidth: number;
  maxHeight: number;
  openUp: boolean;
}

export function MonochromeSelect({
  id,
  value,
  onChange,
  options,
  ariaLabel,
  className = "",
  menuAlign = "left",
  mono = false,
  size = "sm",
  fullWidth = false,
}: {
  id?: string;
  value: string;
  onChange: (value: string) => void;
  options: MonochromeSelectOption[];
  ariaLabel: string;
  className?: string;
  menuAlign?: "left" | "right";
  mono?: boolean;
  size?: "xs" | "sm" | "md";
  fullWidth?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [mounted, setMounted] = useState(false);
  const [coords, setCoords] = useState<MenuCoords | null>(null);
  const [activeIndex, setActiveIndex] = useState(() =>
    Math.max(
      0,
      options.findIndex((o) => o.value === value)
    )
  );
  const rootRef = useRef<HTMLDivElement | null>(null);
  const buttonRef = useRef<HTMLButtonElement | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);
  const listboxId = useId();

  useEffect(() => {
    setMounted(true);
  }, []);

  const selectedOption =
    options.find((o) => o.value === value) ?? options[0] ?? null;

  const updateCoords = useCallback(() => {
    const btn = buttonRef.current;
    if (!btn) return;
    const rect = btn.getBoundingClientRect();
    const viewportH = window.innerHeight;
    const viewportW = window.innerWidth;
    const estimatedMenuH = Math.min(280, options.length * 38 + 14);
    const spaceBelow = viewportH - rect.bottom - 10;
    const spaceAbove = rect.top - 10;
    const openUp = spaceBelow < estimatedMenuH && spaceAbove > spaceBelow;
    const minWidth = Math.max(rect.width, 160);
    const maxMenuW = Math.min(290, viewportW - 16);
    const preferredLeft =
      menuAlign === "right" ? rect.right - Math.max(rect.width, Math.min(240, maxMenuW)) : rect.left;
    const clampedLeft = Math.max(
      8,
      Math.min(preferredLeft, viewportW - Math.min(minWidth, maxMenuW) - 8)
    );
    const maxHeight = Math.max(120, Math.min(280, openUp ? spaceAbove : spaceBelow));

    setCoords(
      openUp
        ? {
            bottom: viewportH - rect.top + 6,
            left: clampedLeft,
            minWidth: Math.min(minWidth, maxMenuW),
            maxHeight,
            openUp: true,
          }
        : {
            top: rect.bottom + 6,
            left: clampedLeft,
            minWidth: Math.min(minWidth, maxMenuW),
            maxHeight,
            openUp: false,
          }
    );
  }, [menuAlign, options.length]);

  useLayoutEffect(() => {
    if (!open) return;
    updateCoords();
  }, [open, updateCoords]);

  useEffect(() => {
    if (!open) return;

    const handlePointerDown = (e: MouseEvent) => {
      const target = e.target as Node;
      if (rootRef.current?.contains(target)) return;
      if (menuRef.current?.contains(target)) return;
      setOpen(false);
    };

    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        e.stopImmediatePropagation();
        setOpen(false);
        buttonRef.current?.focus();
      }
    };

    const handleReposition = () => updateCoords();

    document.addEventListener("mousedown", handlePointerDown);
    window.addEventListener("keydown", handleKeyDown, true);
    window.addEventListener("resize", handleReposition);
    window.addEventListener("scroll", handleReposition, true);
    return () => {
      document.removeEventListener("mousedown", handlePointerDown);
      window.removeEventListener("keydown", handleKeyDown, true);
      window.removeEventListener("resize", handleReposition);
      window.removeEventListener("scroll", handleReposition, true);
    };
  }, [open, updateCoords]);

  const heightCls =
    size === "xs"
      ? "h-8 px-3"
      : size === "md"
        ? "h-10 px-3.5"
        : "h-9 px-3";

  const openMenu = () => {
    const idx = options.findIndex((o) => o.value === value);
    setActiveIndex(idx >= 0 ? idx : 0);
    setOpen(true);
  };

  const commitSelection = (option: MonochromeSelectOption) => {
    onChange(option.value);
    setOpen(false);
    buttonRef.current?.focus();
  };

  const handleButtonKeyDown = (e: React.KeyboardEvent<HTMLButtonElement>) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      if (!open) {
        openMenu();
      } else {
        setActiveIndex((prev) => (prev + 1) % options.length);
      }
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      if (!open) {
        openMenu();
      } else {
        setActiveIndex((prev) => (prev - 1 + options.length) % options.length);
      }
    } else if (e.key === "Enter" || e.key === " ") {
      if (open && options[activeIndex]) {
        e.preventDefault();
        commitSelection(options[activeIndex]);
      }
    } else if (e.key === "Tab" && open) {
      setOpen(false);
    }
  };

  const originY = coords?.openUp ? "bottom" : "top";
  const originX = menuAlign === "right" ? "right" : "left";

  return (
    <div
      ref={rootRef}
      className={`relative ${fullWidth ? "w-full" : "inline-block"} ${className}`}
    >
      <button
        ref={buttonRef}
        id={id}
        type="button"
        aria-label={ariaLabel}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={listboxId}
        onClick={() => (open ? setOpen(false) : openMenu())}
        onKeyDown={handleButtonKeyDown}
        className={`${heightCls} ${
          fullWidth ? "w-full" : ""
        } inline-flex items-center justify-between gap-2.5 rounded-[12px] border bg-[var(--cd)] text-[13px] text-[var(--ink)] transition-colors duration-150 ${
          open
            ? "border-[var(--acc)]"
            : "border-[var(--ln)] hover:border-[var(--mut)]"
        }`}
      >
        <span
          className={`truncate ${
            mono ? "font-mono text-[12px]" : "font-medium"
          }`}
        >
          {selectedOption?.label ?? ""}
        </span>
        <motion.span
          className="inline-flex shrink-0"
          animate={{ rotate: open ? 180 : 0 }}
          transition={SPRING_SNAPPY}
        >
          <ChevronDownIcon
            className={`w-3.5 h-3.5 transition-colors duration-150 ${
              open ? "text-[var(--ink)]" : "text-[var(--mut)]"
            }`}
          />
        </motion.span>
      </button>

      {mounted
        ? createPortal(
            <AnimatePresence>
              {open && coords ? (
                <motion.div
                  ref={menuRef}
                  id={listboxId}
                  role="listbox"
                  aria-label={ariaLabel}
                  variants={DROPDOWN_VARIANTS}
                  initial="hidden"
                  animate="visible"
                  exit="hidden"
                  style={{
                    position: "fixed",
                    top: coords.top,
                    bottom: coords.bottom,
                    left: coords.left,
                    minWidth: coords.minWidth,
                    maxWidth: "min(290px, calc(100vw - 16px))",
                    maxHeight: coords.maxHeight,
                    transformOrigin: `${originY} ${originX}`,
                    zIndex: 90,
                  }}
                  className="overflow-y-auto rounded-[14px] border border-[var(--ln)] bg-[var(--cd)] p-1.5 shadow-[0_12px_32px_rgba(0,0,0,0.12)]"
                >
                  {options.map((opt, idx) => {
                    const isSelected = opt.value === value;
                    const isHighlighted = idx === activeIndex;
                    return (
                      <button
                        key={opt.value}
                        type="button"
                        role="option"
                        aria-selected={isSelected}
                        onMouseEnter={() => setActiveIndex(idx)}
                        onClick={() => commitSelection(opt)}
                        className={`w-full flex items-center justify-between gap-3 px-2.5 py-2 rounded-[9px] text-left text-[13px] transition-colors duration-100 ${
                          isHighlighted
                            ? "bg-[color-mix(in_srgb,var(--mut)_9%,transparent)]"
                            : "hover:bg-[color-mix(in_srgb,var(--mut)_9%,transparent)]"
                        } ${
                          isSelected
                            ? "text-[var(--ink)] font-semibold"
                            : "text-[var(--ink)]"
                        }`}
                      >
                        <span className="flex items-center gap-2 min-w-0">
                          <span
                            className={`truncate ${
                              mono ? "font-mono text-[12px]" : ""
                            }`}
                          >
                            {opt.label}
                          </span>
                          {opt.meta ? (
                            <span className="text-[11px] font-mono text-[var(--mut)] shrink-0">
                              {opt.meta}
                            </span>
                          ) : null}
                        </span>
                        <CheckIcon
                          className={`w-3.5 h-3.5 shrink-0 transition-opacity duration-100 ${
                            isSelected
                              ? "opacity-100 text-[var(--ink)]"
                              : "opacity-0"
                          }`}
                        />
                      </button>
                    );
                  })}
                </motion.div>
              ) : null}
            </AnimatePresence>,
            document.body
          )
        : null}
    </div>
  );
}

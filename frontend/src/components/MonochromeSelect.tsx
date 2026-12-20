"use client";

import { useEffect, useId, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { DROPDOWN_VARIANTS, SPRING_SNAPPY } from "@/lib/motion";
import { CheckIcon, ChevronDownIcon } from "./icons";

export interface MonochromeSelectOption {
  value: string;
  label: string;
  meta?: string;
}

export function MonochromeSelect({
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
  const [activeIndex, setActiveIndex] = useState(() =>
    Math.max(
      0,
      options.findIndex((o) => o.value === value)
    )
  );
  const rootRef = useRef<HTMLDivElement | null>(null);
  const buttonRef = useRef<HTMLButtonElement | null>(null);
  const listboxId = useId();

  const selectedOption =
    options.find((o) => o.value === value) ?? options[0] ?? null;

  useEffect(() => {
    if (!open) return;

    const handlePointerDown = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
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

    document.addEventListener("mousedown", handlePointerDown);
    window.addEventListener("keydown", handleKeyDown, true);
    return () => {
      document.removeEventListener("mousedown", handlePointerDown);
      window.removeEventListener("keydown", handleKeyDown, true);
    };
  }, [open]);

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

  return (
    <div
      ref={rootRef}
      className={`relative ${fullWidth ? "w-full" : "inline-block"} ${className}`}
    >
      <button
        ref={buttonRef}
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

      <AnimatePresence>
        {open ? (
          <motion.div
            id={listboxId}
            role="listbox"
            aria-label={ariaLabel}
            variants={DROPDOWN_VARIANTS}
            initial="hidden"
            animate="visible"
            exit="hidden"
            style={{
              transformOrigin: menuAlign === "right" ? "top right" : "top left",
            }}
            className={`absolute top-full mt-1.5 z-40 min-w-full w-max max-w-[290px] rounded-[14px] border border-[var(--ln)] bg-[var(--cd)] p-1.5 shadow-[0_12px_32px_rgba(0,0,0,0.10)] ${
              menuAlign === "right" ? "right-0" : "left-0"
            }`}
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
                      isSelected ? "opacity-100 text-[var(--ink)]" : "opacity-0"
                    }`}
                  />
                </button>
              );
            })}
          </motion.div>
        ) : null}
      </AnimatePresence>
    </div>
  );
}

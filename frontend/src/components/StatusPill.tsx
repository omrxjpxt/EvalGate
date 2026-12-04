import type { CaseDiffStatus, RunVerdict } from "@/lib/types";

export type PillStatus =
  | RunVerdict
  | CaseDiffStatus
  | "BASELINE"
  | "NEUTRAL";

export function StatusPill({
  status,
  label,
  className = "",
}: {
  status: PillStatus;
  label?: string;
  className?: string;
}) {
  return (
    <span className={`pill ${status} ${className}`}>{label ?? status}</span>
  );
}

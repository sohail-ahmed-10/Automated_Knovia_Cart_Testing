import type { ComponentType, SVGProps } from "react";
import { AlertIcon, CheckIcon, ClockIcon, MinusIcon, SkipIcon, XIcon } from "../components/icons";
import type { StageStatus, Verdict } from "./types";

type IconType = ComponentType<SVGProps<SVGSVGElement>>;

// Status colours follow HealthBadge (emerald / amber / red) and always come with an icon
// and a label, so the state never depends on colour alone.
export const STAGE_STATUS: Record<StageStatus, { label: string; className: string; Icon: IconType | null }> = {
  ready: { label: "Ready", className: "bg-emerald-50 text-emerald-700 ring-emerald-200", Icon: CheckIcon },
  missing: { label: "Missing", className: "bg-amber-50 text-amber-800 ring-amber-200", Icon: AlertIcon },
  pending: { label: "Waiting", className: "bg-slate-50 text-slate-500 ring-slate-200", Icon: ClockIcon },
  running: { label: "Running", className: "bg-brand-50 text-brand-700 ring-brand-200", Icon: null },
  done: { label: "Done", className: "bg-emerald-50 text-emerald-700 ring-emerald-200", Icon: CheckIcon },
  failed: { label: "Failed", className: "bg-red-50 text-red-700 ring-red-200", Icon: XIcon },
  skipped: { label: "Reused", className: "bg-slate-50 text-slate-500 ring-slate-200", Icon: SkipIcon },
};

export const VERDICT_STYLE: Record<
  Verdict,
  { label: string; badge: string; cell: string; bar: string; Icon: IconType }
> = {
  pass: {
    label: "Pass",
    badge: "bg-emerald-50 text-emerald-700 ring-emerald-200",
    cell: "bg-emerald-50 text-emerald-800 ring-emerald-300",
    bar: "bg-emerald-500",
    Icon: CheckIcon,
  },
  partial: {
    label: "Partial",
    badge: "bg-amber-50 text-amber-800 ring-amber-200",
    cell: "bg-amber-50 text-amber-900 ring-amber-300",
    bar: "bg-amber-400",
    Icon: MinusIcon,
  },
  fail: {
    label: "Fail",
    badge: "bg-red-50 text-red-700 ring-red-200",
    cell: "bg-red-50 text-red-800 ring-red-300",
    bar: "bg-red-500",
    Icon: XIcon,
  },
};

export function Spinner({ className = "size-3" }: { className?: string }) {
  return (
    <span
      aria-hidden="true"
      className={`${className} inline-block shrink-0 animate-spin rounded-full border-2 border-brand-200 border-t-brand-600`}
    />
  );
}

export function StageStatusBadge({ status }: { status: StageStatus }) {
  const style = STAGE_STATUS[status];
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium ring-1 ${style.className}`}
    >
      {style.Icon ? <style.Icon className="size-3" /> : <Spinner />}
      {style.label}
    </span>
  );
}

export function VerdictBadge({ verdict, score }: { verdict: Verdict; score?: number }) {
  const style = VERDICT_STYLE[verdict];
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium ring-1 ${style.badge}`}
    >
      <style.Icon className="size-3" />
      {style.label}
      {typeof score === "number" && <span className="font-normal opacity-80">· {score.toFixed(2)}</span>}
    </span>
  );
}

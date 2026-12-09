import { formatPercent } from "./logic";
import { RUN_CONTEXT } from "./mockData";
import { VERDICT_STYLE } from "./StatusBadges";
import type { RunSummary, Verdict } from "./types";

interface Props {
  summary: RunSummary;
  baseline: RunSummary | null;
  source: "known" | "simulated" | null;
}

/** Headline numbers of one run, compared with the previous run of the same shop. */
export function ResultPanel({ summary, baseline, source }: Props) {
  const passDelta = baseline ? (summary.passRate - baseline.passRate) * 100 : null;
  const scoreDelta = baseline ? summary.avgScore - baseline.avgScore : null;
  const allPassAtThreshold = summary.pass > 0 && summary.medianScore <= RUN_CONTEXT.evaluatorThresholds.pass;

  return (
    <div className="space-y-4">
      <dl className="grid gap-3 sm:grid-cols-3">
        <Tile
          delay={0}
          label="Pass rate"
          value={formatPercent(summary.passRate)}
          detail={`${summary.pass} of ${summary.turns} turns`}
          delta={passDelta === null ? null : `${signed(passDelta, 1)} pts`}
          deltaTone={tone(passDelta, 1)}
        />
        <Tile
          delay={80}
          label="Average score"
          value={summary.avgScore.toFixed(2)}
          detail={`median ${summary.medianScore.toFixed(2)}`}
          delta={scoreDelta === null ? null : signed(scoreDelta, 2)}
          deltaTone={tone(scoreDelta, 2)}
        />
        <div
          className="kc-fade-up rounded-xl bg-white p-4 ring-1 ring-slate-200 transition hover:shadow-md hover:ring-brand-200"
          style={{ animationDelay: "160ms" }}
        >
          <dt className="text-xs font-medium text-slate-500">Verdicts</dt>
          <dd className="mt-2">
            <VerdictBar summary={summary} />
          </dd>
        </div>
      </dl>

      <div className="space-y-1.5 text-xs text-slate-500">
        {baseline && <p>Compared with the previous run of this shop (shown in Run history).</p>}
        {allPassAtThreshold && (
          <p>
            Passing turns score exactly {RUN_CONTEXT.evaluatorThresholds.pass.toFixed(2)} (the judge sets the
            verdict), so the average can't rise inside “pass”. Compare the verdict counts, not only the
            average.
          </p>
        )}
        {source && (
          <p className="font-medium text-amber-800">
            {source === "known"
              ? "Demo run: verdicts copied from the real 2026-12-08 evaluation; times are simulated."
              : "Demo run: verdicts and times are simulated."}
          </p>
        )}
      </div>
    </div>
  );
}

function Tile(props: {
  delay: number;
  label: string;
  value: string;
  detail: string;
  delta: string | null;
  deltaTone: "up" | "down" | "flat";
}) {
  const deltaClass =
    props.deltaTone === "up" ? "text-emerald-700" : props.deltaTone === "down" ? "text-red-700" : "text-slate-500";
  return (
    <div
      className="kc-fade-up rounded-xl bg-white p-4 ring-1 ring-slate-200 transition hover:shadow-md hover:ring-brand-200"
      style={{ animationDelay: `${props.delay}ms` }}
    >
      <dt className="text-xs font-medium text-slate-500">{props.label}</dt>
      <dd className="mt-1">
        <span className="text-2xl font-semibold text-slate-900 tabular-nums">{props.value}</span>
        <span className="mt-0.5 flex flex-wrap items-baseline gap-x-2 text-xs text-slate-500">
          {props.detail}
          {props.delta && (
            <span className={`font-medium tabular-nums ${deltaClass}`}>
              {props.deltaTone === "up" ? "▲" : props.deltaTone === "down" ? "▼" : "•"} {props.delta}
            </span>
          )}
        </span>
      </dd>
    </div>
  );
}

/** Stacked bar of pass / partial / fail with labelled counts underneath. */
function VerdictBar({ summary }: { summary: RunSummary }) {
  const verdicts: Verdict[] = ["pass", "partial", "fail"];
  return (
    <div>
      <div className="kc-grow-x flex h-3 gap-0.5 overflow-hidden rounded" role="img" aria-label={barLabel(summary)}>
        {verdicts.map((verdict) =>
          summary[verdict] > 0 ? (
            <div
              key={verdict}
              className={`${VERDICT_STYLE[verdict].bar} transition-opacity first:rounded-l last:rounded-r hover:opacity-80`}
              style={{ flexGrow: summary[verdict] }}
              title={`${VERDICT_STYLE[verdict].label}: ${summary[verdict]}`}
            />
          ) : null,
        )}
      </div>
      <ul className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-xs text-slate-600">
        {verdicts.map((verdict) => {
          const style = VERDICT_STYLE[verdict];
          return (
            <li key={verdict} className="flex items-center gap-1">
              <style.Icon className="size-3" />
              {style.label} <span className="font-semibold text-slate-900 tabular-nums">{summary[verdict]}</span>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

function barLabel(summary: RunSummary): string {
  return `${summary.pass} pass, ${summary.partial} partial, ${summary.fail} fail`;
}

function signed(value: number, digits: number): string {
  if (Math.abs(value) < 0.5 * 10 ** -digits) return `±${(0).toFixed(digits)}`;
  const fixed = value.toFixed(digits);
  return value > 0 ? `+${fixed}` : fixed;
}

/** Same rounding as the shown delta, so "±0.00" is never drawn as a fall. */
function tone(value: number | null, digits: number): "up" | "down" | "flat" {
  if (value === null || Math.abs(value) < 0.5 * 10 ** -digits) return "flat";
  return value > 0 ? "up" : "down";
}

import { formatPercent } from "./logic";
import { VERDICT_STYLE } from "./StatusBadges";
import type { Comparison, Evaluation, Verdict } from "./types";

interface Props {
  evaluation: Evaluation;
  comparison: Comparison | null;
}

const TREND: Record<Comparison["trend"], string> = {
  better: "better than",
  worse: "worse than",
  same: "the same as",
  "within noise": "about the same as (within the judge's noise)",
};

/** Headline numbers of one run, compared with the previous run of the same shop. */
export function ResultPanel({ evaluation, comparison }: Props) {
  const change = comparison ? comparison.pass_rate_change * 100 : null;
  return (
    <div className="space-y-3">
      <dl className="grid gap-3 sm:grid-cols-3">
        <Tile
          delay={0}
          label="Pass rate"
          value={formatPercent(evaluation.pass_rate)}
          detail={`${evaluation.pass} of ${evaluation.turns} turns`}
          delta={change === null ? null : `${change >= 0 ? "+" : ""}${change.toFixed(1)} pts`}
          tone={change === null || Math.abs(change) < 0.05 ? "flat" : change > 0 ? "up" : "down"}
        />
        <Tile
          delay={80}
          label="Average score"
          value={evaluation.avg_score === null ? "–" : evaluation.avg_score.toFixed(2)}
          detail={evaluation.median_score === null ? "" : `median ${evaluation.median_score.toFixed(2)}`}
          delta={null}
          tone="flat"
        />
        <div
          className="kc-fade-up rounded-xl bg-white p-4 ring-1 ring-slate-200"
          style={{ animationDelay: "160ms" }}
        >
          <dt className="text-xs font-medium text-slate-500">Verdicts</dt>
          <dd className="mt-2">
            <VerdictBar evaluation={evaluation} />
          </dd>
        </div>
      </dl>
      <p className="text-xs text-slate-500">
        {comparison
          ? `This run is ${TREND[comparison.trend]} the previous run with the same Q&A file (${comparison.run_id}).`
          : "No earlier run of this shop with the same Q&A file to compare with."}
      </p>
    </div>
  );
}

function Tile(props: {
  delay: number;
  label: string;
  value: string;
  detail: string;
  delta: string | null;
  tone: "up" | "down" | "flat";
}) {
  const deltaClass =
    props.tone === "up" ? "text-emerald-700" : props.tone === "down" ? "text-red-700" : "text-slate-500";
  return (
    <div
      className="kc-fade-up rounded-xl bg-white p-4 ring-1 ring-slate-200"
      style={{ animationDelay: `${props.delay}ms` }}
    >
      <dt className="text-xs font-medium text-slate-500">{props.label}</dt>
      <dd className="mt-1">
        <span className="text-2xl font-semibold text-slate-900 tabular-nums">{props.value}</span>
        <span className="mt-0.5 flex flex-wrap items-baseline gap-x-2 text-xs text-slate-500">
          {props.detail}
          {props.delta && (
            <span className={`font-medium tabular-nums ${deltaClass}`}>
              {props.tone === "up" ? "▲" : props.tone === "down" ? "▼" : "•"} {props.delta}
            </span>
          )}
        </span>
      </dd>
    </div>
  );
}

export function VerdictBar({ evaluation }: { evaluation: Evaluation }) {
  const verdicts: Verdict[] = ["pass", "partial", "fail"];
  return (
    <div>
      <div
        className="kc-grow-x flex h-3 gap-0.5 overflow-hidden rounded"
        role="img"
        aria-label={`${evaluation.pass} pass, ${evaluation.partial} partial, ${evaluation.fail} fail`}
      >
        {verdicts.map((verdict) =>
          evaluation[verdict] > 0 ? (
            <div
              key={verdict}
              className={VERDICT_STYLE[verdict].bar}
              style={{ flexGrow: evaluation[verdict] }}
              title={`${VERDICT_STYLE[verdict].label}: ${evaluation[verdict]}`}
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
              {style.label} <span className="font-semibold text-slate-900 tabular-nums">{evaluation[verdict]}</span>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

import { CheckIcon, ExternalLinkIcon } from "../components/icons";
import { EVAL_TYPICAL, evalPhaseSteps, evalSecondsLeft, formatDuration } from "./logic";
import { Spinner } from "./StatusBadges";
import type { EvalProgress } from "./types";

interface Props {
  progress: EvalProgress;
  /** When step 6 started (epoch seconds). */
  started: number | null;
  now: number;
  /** The evaluator's address, for the link to it. */
  evaluatorUrl: string | null;
  /** Step 6 is over and step 7 (Report) is writing the summary. */
  reporting: boolean;
}

/** Step 6 while it runs: where the evaluator is, how far, and about how long is left. */
export function EvalProgressPanel({ progress, started, now, evaluatorUrl, reporting }: Props) {
  const percent = reporting ? 100 : Math.min(100, Math.max(0, progress.percent));
  const left = reporting ? null : evalSecondsLeft(progress, now);
  const steps = evalPhaseSteps(reporting ? { ...progress, phase: "export", saved: true } : progress);

  return (
    <div className="kc-fade-up space-y-3" role="status" aria-live="polite">
      <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
        <p className="flex items-center gap-2 text-sm font-semibold text-slate-900">
          <Spinner />
          {reporting ? "Writing the report…" : `Evaluating · ${percent}%`}
        </p>
        <p className="text-xs text-slate-500 tabular-nums">
          {started !== null && `${formatDuration(now - started)} elapsed`}
          {!reporting && (left !== null ? ` · about ${formatLeft(left)} left` : ` · ${EVAL_TYPICAL}`)}
        </p>
      </div>

      <div
        className="h-2 overflow-hidden rounded-full bg-slate-100"
        role="progressbar"
        aria-label="Evaluation progress"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={percent}
      >
        <div
          className="kc-shimmer relative h-full overflow-hidden rounded-full bg-brand-500 transition-[width] duration-700 ease-out"
          style={{ width: `${percent}%` }}
        />
      </div>

      <ol className="flex flex-wrap gap-x-4 gap-y-1.5 text-xs">
        {steps.map((step) => (
          <li
            key={step.id}
            aria-current={step.state === "active" ? "step" : undefined}
            className={`flex items-center gap-1.5 ${
              step.state === "done" ? "text-emerald-700" : step.state === "active" ? "font-medium text-brand-700" : "text-slate-400"
            }`}
          >
            {step.state === "done" ? (
              <CheckIcon className="size-3.5" />
            ) : step.state === "active" ? (
              <span className="size-2 rounded-full bg-brand-500 animate-pulse motion-reduce:animate-none" />
            ) : (
              <span className="size-2 rounded-full ring-1 ring-slate-300" />
            )}
            {step.label}
            {step.count && <span className="tabular-nums">{step.count}</span>}
          </li>
        ))}
      </ol>

      {(progress.run_id || progress.message) && (
        <p className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-500">
          {progress.run_id &&
            (evaluatorUrl ? (
              <a
                href={evaluatorUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1 text-brand-700 hover:underline"
                title={`Open the evaluator: ${evaluatorUrl}`}
              >
                Evaluator run <code>{progress.run_id}</code>
                <ExternalLinkIcon className="size-3" />
              </a>
            ) : (
              <span>
                Evaluator run <code>{progress.run_id}</code>
              </span>
            ))}
          {progress.message && !reporting && <span>“{progress.message}”</span>}
        </p>
      )}
    </div>
  );
}

function formatLeft(seconds: number): string {
  if (seconds < 60) return "less than a minute";
  const minutes = Math.round(seconds / 60);
  return minutes === 1 ? "1 min" : `${minutes} min`;
}

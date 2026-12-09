import { AlertIcon, CheckIcon, ClockIcon } from "../components/icons";
import { pauseSecondsLeft } from "./logic";
import { Spinner, VERDICT_STYLE, VerdictBadge } from "./StatusBadges";
import type { ChatPause, Turn, Verdict } from "./types";

interface Props {
  turns: Turn[];
  activeTurn: number | null;
  selected: number | null;
  onSelect: (index: number) => void;
  /** A run is going: the progress bar shimmers. */
  running?: boolean;
  /** A rate-limit cool-down is going on. */
  pause?: ChatPause | null;
  /** Epoch seconds, ticking while a run is going (for the cool-down countdown). */
  now?: number;
}

const PROBLEM: Partial<Record<Turn["status"], string>> = {
  rate_limited: "refused by a rate limit (not tested)",
  timeout: "no answer in time",
  failed: "the chat app returned an error",
};

/** One cell per turn: waiting → answering → answered → verdict after the evaluator. */
export function TurnGrid({ turns, activeTurn, selected, onSelect, running, pause, now }: Props) {
  const answered = turns.filter((t) => t.status !== "pending" && t.status !== "running").length;
  const evaluated = turns.some((t) => t.verdict);
  const current = selected ?? activeTurn;
  const shown = current !== null ? turns[current] : undefined;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm text-slate-600">
          <span className="font-semibold text-slate-900 tabular-nums">{answered}</span> of {turns.length} questions
          asked
        </p>
        <Legend evaluated={evaluated} notTested={turns.some((t) => PROBLEM[t.status])} />
      </div>

      <div
        className="h-1.5 overflow-hidden rounded-full bg-slate-100"
        role="progressbar"
        aria-label="Questions asked"
        aria-valuemin={0}
        aria-valuemax={turns.length}
        aria-valuenow={answered}
      >
        <div
          className={`relative h-full overflow-hidden rounded-full transition-[width,background-color] duration-500 ease-out ${
            evaluated ? "bg-emerald-500" : "bg-brand-500"
          } ${running && answered > 0 && answered < turns.length ? "kc-shimmer" : ""}`}
          style={{ width: `${turns.length ? (answered / turns.length) * 100 : 0}%` }}
        />
      </div>

      {pause && <PauseNote pause={pause} now={now ?? Date.now() / 1000} />}

      <ol className="grid grid-cols-[repeat(auto-fill,minmax(2.75rem,1fr))] gap-1.5">
        {turns.map((turn, index) => {
          const isActive = activeTurn === index;
          return (
            <li key={turn.number}>
              <button
                type="button"
                onClick={() => onSelect(index)}
                aria-pressed={current === index}
                aria-label={`Turn ${turn.number}: ${cellLabel(turn)}`}
                title={`Turn ${turn.number}: ${turn.customer}`}
                style={turn.verdict ? { transitionDelay: `${index * 25}ms` } : undefined}
                className={`flex h-11 w-full flex-col items-center justify-center rounded-lg text-xs font-medium ring-1 transition duration-300 ease-out hover:-translate-y-0.5 hover:shadow-md focus-visible:outline-2 focus-visible:outline-brand-500 active:translate-y-0 motion-reduce:transition-none motion-reduce:hover:translate-y-0 ${cellClass(
                  turn,
                  isActive,
                )} ${current === index ? "outline-2 outline-offset-1 outline-slate-900" : ""}`}
              >
                <span className="tabular-nums">{turn.number}</span>
                <CellIcon turn={turn} active={isActive} />
              </button>
            </li>
          );
        })}
      </ol>

      {shown && (
        <div
          key={selected ?? "following"}
          className="kc-fade-up rounded-xl bg-slate-50 px-4 py-3 text-sm ring-1 ring-slate-200"
        >
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-semibold text-slate-900">Turn {shown.number}</span>
            {shown.verdict && <VerdictBadge verdict={shown.verdict} score={shown.score ?? undefined} />}
            {shown.status === "answered" && shown.seconds !== null && (
              <span className="inline-flex items-center gap-1 text-xs text-slate-500">
                <ClockIcon className="size-3" /> answered in {shown.seconds.toFixed(1)} s
              </span>
            )}
            {PROBLEM[shown.status] && (
              <span className="inline-flex items-center gap-1 text-xs text-amber-800">
                <AlertIcon className="size-3" /> {PROBLEM[shown.status]}
              </span>
            )}
            {shown.status === "running" && (
              <span className="inline-flex items-center gap-1.5 text-xs text-brand-700">
                <Spinner /> waiting for the answer…
              </span>
            )}
          </div>
          <p className="mt-1.5 text-slate-700">
            <span className="text-slate-500">Customer: </span>
            {shown.customer}
          </p>
          {shown.reason && (
            <p className="mt-1.5 text-slate-600">
              <span className="text-slate-500">Evaluator: </span>
              {shown.reason}
            </p>
          )}
        </div>
      )}
    </div>
  );
}

function cellLabel(turn: Turn): string {
  if (turn.verdict) return `${VERDICT_STYLE[turn.verdict].label}, score ${(turn.score ?? 0).toFixed(2)}`;
  if (turn.status === "running") return "answering";
  if (PROBLEM[turn.status]) return PROBLEM[turn.status]!;
  if (turn.status === "answered") return turn.seconds !== null ? `answered in ${turn.seconds.toFixed(1)} s` : "answered";
  return "waiting";
}

/** After a rate-limit refusal the runner waits before the next question: say so, with a countdown. */
function PauseNote({ pause, now }: { pause: ChatPause; now: number }) {
  const left = pauseSecondsLeft(pause, now);
  return (
    <p
      role="status"
      className="kc-fade-up flex flex-wrap items-center gap-x-2 gap-y-1 rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-900 ring-1 ring-amber-200"
    >
      <ClockIcon className="size-3.5 shrink-0" />
      <span className="font-medium">Rate limit hit: cooling down.</span>
      <span>
        {left > 0 ? (
          <>
            Next question in <span className="font-semibold tabular-nums">{left} s</span>
          </>
        ) : (
          "Sending the next question…"
        )}
        {pause.limit ? ` · now at most ${pause.limit} per minute` : ""}
      </span>
    </p>
  );
}

function cellClass(turn: Turn, active: boolean): string {
  if (turn.verdict) return VERDICT_STYLE[turn.verdict].cell;
  if (active) return "kc-pulse-ring bg-brand-50 text-brand-700 ring-2 ring-brand-500";
  if (PROBLEM[turn.status]) return "bg-amber-50 text-amber-900 ring-amber-300";
  if (turn.status === "answered") return "bg-white text-slate-700 ring-brand-200 hover:ring-brand-400";
  return "bg-slate-50 text-slate-400 ring-slate-200 hover:bg-white hover:text-slate-600";
}

function CellIcon({ turn, active }: { turn: Turn; active: boolean }) {
  if (turn.verdict) {
    const Icon = VERDICT_STYLE[turn.verdict].Icon;
    return (
      <span key="verdict" className="kc-pop">
        <Icon className="size-3" />
      </span>
    );
  }
  if (active) return <Spinner className="size-2.5" />;
  if (PROBLEM[turn.status]) return <AlertIcon className="size-3" />;
  if (turn.status === "answered") {
    return (
      <span key="answered" className="kc-pop">
        <CheckIcon className="size-3 text-brand-500" />
      </span>
    );
  }
  return <span className="size-3" />;
}

function Legend({ evaluated, notTested }: { evaluated: boolean; notTested: boolean }) {
  const verdicts: Verdict[] = ["pass", "partial", "fail"];
  return (
    <ul className="flex flex-wrap items-center gap-3 text-xs text-slate-600">
      {evaluated ? (
        verdicts.map((verdict) => {
          const style = VERDICT_STYLE[verdict];
          return (
            <li key={verdict} className="flex items-center gap-1.5">
              <span className={`flex size-4 items-center justify-center rounded ring-1 ${style.cell}`}>
                <style.Icon className="size-2.5" />
              </span>
              {style.label}
            </li>
          );
        })
      ) : (
        <>
          <li className="flex items-center gap-1.5">
            <span className="size-4 rounded bg-slate-50 ring-1 ring-slate-200" /> Waiting
          </li>
          <li className="flex items-center gap-1.5">
            <span className="size-4 rounded bg-brand-50 ring-2 ring-brand-500" /> Answering
          </li>
          <li className="flex items-center gap-1.5">
            <span className="flex size-4 items-center justify-center rounded bg-white ring-1 ring-brand-200">
              <CheckIcon className="size-2.5 text-brand-500" />
            </span>
            Answered
          </li>
          {notTested && (
            <li className="flex items-center gap-1.5">
              <span className="flex size-4 items-center justify-center rounded bg-amber-50 ring-1 ring-amber-300">
                <AlertIcon className="size-2.5 text-amber-900" />
              </span>
              Not tested
            </li>
          )}
        </>
      )}
    </ul>
  );
}

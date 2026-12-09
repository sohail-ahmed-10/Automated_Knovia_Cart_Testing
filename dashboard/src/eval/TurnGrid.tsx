import { CheckIcon, ClockIcon } from "../components/icons";
import { Spinner, VERDICT_STYLE, VerdictBadge } from "./StatusBadges";
import type { TurnState, Verdict } from "./types";

interface Props {
  customerTurns: string[];
  turns: TurnState[];
  activeTurn: number | null;
  selected: number | null;
  onSelect: (index: number) => void;
  /** A run is going: the progress bar shimmers. */
  running?: boolean;
}

/** One cell per turn: waiting → answering → answered → verdict after the evaluator. */
export function TurnGrid({ customerTurns, turns, activeTurn, selected, onSelect, running }: Props) {
  const answered = turns.filter((t) => t.seconds !== undefined).length;
  const evaluated = turns.some((t) => t.outcome);
  const current = selected ?? activeTurn;
  const shown = current !== null ? turns[current] : undefined;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm text-slate-600">
          <span className="font-semibold text-slate-900 tabular-nums">{answered}</span> of{" "}
          {customerTurns.length} turns answered
        </p>
        <Legend evaluated={evaluated} />
      </div>

      <div
        className="h-1.5 overflow-hidden rounded-full bg-slate-100"
        role="progressbar"
        aria-label="Turns answered"
        aria-valuemin={0}
        aria-valuemax={customerTurns.length}
        aria-valuenow={answered}
      >
        <div
          className={`relative h-full overflow-hidden rounded-full transition-[width,background-color] duration-500 ease-out ${
            evaluated ? "bg-emerald-500" : "bg-brand-500"
          } ${running && answered > 0 && answered < customerTurns.length ? "kc-shimmer" : ""}`}
          style={{ width: `${customerTurns.length ? (answered / customerTurns.length) * 100 : 0}%` }}
        />
      </div>

      <ol className="grid grid-cols-[repeat(auto-fill,minmax(2.75rem,1fr))] gap-1.5">
        {customerTurns.map((text, index) => {
          const turn = turns[index] ?? {};
          const isActive = activeTurn === index;
          const isSelected = current === index;
          return (
            <li key={index}>
              <button
                type="button"
                onClick={() => onSelect(index)}
                aria-pressed={isSelected}
                aria-label={`Turn ${index + 1}: ${cellLabel(turn, isActive)}`}
                title={`Turn ${index + 1}: ${text}`}
                // Verdicts arrive together; a small delay per cell makes them sweep across the grid.
                style={turn.outcome ? { transitionDelay: `${index * 25}ms` } : undefined}
                className={`flex h-11 w-full flex-col items-center justify-center rounded-lg text-xs font-medium ring-1 transition duration-300 ease-out hover:-translate-y-0.5 hover:shadow-md focus-visible:outline-2 focus-visible:outline-brand-500 active:translate-y-0 motion-reduce:transition-none motion-reduce:hover:translate-y-0 ${cellClass(
                  turn,
                  isActive,
                )} ${isSelected ? "outline-2 outline-offset-1 outline-slate-900" : ""}`}
              >
                <span className="tabular-nums">{index + 1}</span>
                <CellIcon turn={turn} active={isActive} delay={index * 25} />
              </button>
            </li>
          );
        })}
      </ol>

      {current !== null && (
        // Animates when the user picks a turn; following the active turn just updates in place,
        // so fast turns don't keep it half-faded.
        <div
          key={selected ?? "following"}
          className="kc-fade-up rounded-xl bg-slate-50 px-4 py-3 text-sm ring-1 ring-slate-200"
        >
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-semibold text-slate-900">Turn {current + 1}</span>
            {shown?.outcome && <VerdictBadge verdict={shown.outcome.verdict} score={shown.outcome.score} />}
            {shown?.seconds !== undefined && (
              <span className="inline-flex items-center gap-1 text-xs text-slate-500">
                <ClockIcon className="size-3" /> answered in {shown.seconds.toFixed(1)} s
              </span>
            )}
            {activeTurn === current && (
              <span className="inline-flex items-center gap-1.5 text-xs text-brand-700">
                <Spinner /> waiting for the answer…
              </span>
            )}
          </div>
          <p className="mt-1.5 text-slate-700">
            <span className="text-slate-500">Customer: </span>
            {customerTurns[current]}
          </p>
        </div>
      )}
    </div>
  );
}

function cellLabel(turn: TurnState, active: boolean): string {
  if (turn.outcome) return `${VERDICT_STYLE[turn.outcome.verdict].label}, score ${turn.outcome.score.toFixed(2)}`;
  if (active) return "answering";
  if (turn.seconds !== undefined) return `answered in ${turn.seconds.toFixed(1)} s`;
  return "waiting";
}

function cellClass(turn: TurnState, active: boolean): string {
  if (turn.outcome) return VERDICT_STYLE[turn.outcome.verdict].cell;
  if (active) return "kc-pulse-ring bg-brand-50 text-brand-700 ring-2 ring-brand-500";
  if (turn.seconds !== undefined) return "bg-white text-slate-700 ring-brand-200 hover:ring-brand-400";
  return "bg-slate-50 text-slate-400 ring-slate-200 hover:bg-white hover:text-slate-600";
}

function CellIcon({ turn, active, delay }: { turn: TurnState; active: boolean; delay: number }) {
  if (turn.outcome) {
    const Icon = VERDICT_STYLE[turn.outcome.verdict].Icon;
    // Keyed so the pop plays when the verdict replaces the "answered" check.
    return (
      <span key="verdict" className="kc-pop" style={{ animationDelay: `${delay}ms` }}>
        <Icon className="size-3" />
      </span>
    );
  }
  if (active) return <Spinner className="size-2.5" />;
  if (turn.seconds !== undefined) {
    return (
      <span key="answered" className="kc-pop">
        <CheckIcon className="size-3 text-brand-500" />
      </span>
    );
  }
  return <span className="size-3" />;
}

function Legend({ evaluated }: { evaluated: boolean }) {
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
        </>
      )}
    </ul>
  );
}

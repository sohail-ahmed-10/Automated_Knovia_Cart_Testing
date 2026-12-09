import type { ReactNode } from "react";
import { CheckIcon, FileIcon, XIcon } from "../components/icons";
import { formatDuration } from "./logic";
import { STAGES } from "./mockData";
import { StageStatusBadge } from "./StatusBadges";
import type { StageDef, StageId, StageState, StageStatus } from "./types";

interface Props {
  stages: Record<StageId, StageState>;
  selected: StageId;
  onSelect: (id: StageId) => void;
}

const FINISHED: StageStatus[] = ["done", "ready", "skipped"];

/** The six stages of one run: dataset (Sohail's scripts) → handover → conversation runner (Kazi). */
export function PipelineStages({ stages, selected, onSelect }: Props) {
  const dataset = STAGES.filter((s) => s.owner === "Sohail");
  const runner = STAGES.filter((s) => s.owner === "Kazi");
  const handover = connectorState(stages.qa.status, stages.load.status);

  const cards = (list: StageDef[]) =>
    list.map((stage, i) => {
      const next = list[i + 1];
      return (
        <StageCard
          key={stage.id}
          stage={stage}
          state={stages[stage.id]}
          selected={selected === stage.id}
          onSelect={onSelect}
          connector={next ? connectorState(stages[stage.id].status, stages[next.id].status) : null}
        />
      );
    });

  return (
    <div className="overflow-x-auto pb-1">
      <div className="flex min-w-max items-stretch gap-3 lg:min-w-0">
        <Group title="Dataset" owner="Sohail" note="his scripts" narrow active={isActive(stages, dataset)}>
          {cards(dataset)}
        </Group>

        <div className="flex w-16 shrink-0 flex-col items-center justify-center text-center">
          <span
            className={`text-[11px] font-medium tracking-wide uppercase transition-colors duration-500 ${
              handover === "flowing" ? "text-brand-600" : handover === "passed" ? "text-emerald-600" : "text-slate-400"
            }`}
          >
            Handover
          </span>
          <Connector state={handover} className="my-1 w-full" />
          <span className="text-[11px] text-slate-500">qa.txt + CSV</span>
        </div>

        <Group title="Conversation runner" owner="Kazi" note="#661550" active={isActive(stages, runner)}>
          {cards(runner)}
        </Group>
      </div>
    </div>
  );
}

type ConnectorState = "idle" | "flowing" | "passed" | "blocked";

/**
 * A connector flows while the stage after it runs, and turns green once the run has
 * passed it. Before a run ("ready" → "pending") it stays grey.
 */
function connectorState(from: StageStatus, to: StageStatus): ConnectorState {
  const fromDone = FINISHED.includes(from);
  if (to === "running" && fromDone) return "flowing";
  if (from === "failed" || to === "failed") return "blocked";
  if (from === "done" || from === "skipped") return to === "pending" ? "idle" : "passed";
  return "idle";
}

function isActive(stages: Record<StageId, StageState>, list: StageDef[]): boolean {
  return list.some((s) => stages[s.id].status === "running");
}

function Connector({ state, className = "" }: { state: ConnectorState; className?: string }) {
  return (
    <span aria-hidden="true" className={`relative block h-0.5 overflow-hidden rounded-full ${className}`}>
      <span className="absolute inset-0 bg-slate-200" />
      {/* Green fill sweeps in from the left once the step is passed. */}
      <span
        className={`absolute inset-0 origin-left bg-emerald-400 transition-transform duration-500 ease-out motion-reduce:transition-none ${
          state === "passed" ? "scale-x-100" : "scale-x-0"
        }`}
      />
      {state === "flowing" && <span className="kc-flow absolute inset-0 text-brand-500" />}
      {state === "blocked" && <span className="absolute inset-0 bg-red-300" />}
    </span>
  );
}

function Group(props: {
  title: string;
  owner: string;
  note: string;
  /** Two stages instead of four: half the width on large screens. */
  narrow?: boolean;
  /** A stage of this group is running: tint the group. */
  active: boolean;
  children: ReactNode;
}) {
  return (
    <section
      aria-label={`${props.title} (${props.owner})`}
      className={`flex flex-col rounded-2xl border p-3 transition-colors duration-500 ${
        props.active ? "border-brand-200 bg-brand-50/50" : "border-slate-200 bg-slate-50/60"
      } ${props.narrow ? "lg:flex-[2]" : "lg:flex-[4]"}`}
    >
      <p className="mb-2 flex items-baseline gap-2 px-1 text-xs">
        <span className="font-semibold tracking-wide text-slate-700 uppercase">{props.title}</span>
        <span className="text-slate-500">
          {props.owner} · {props.note}
        </span>
      </p>
      <ol className="flex flex-1 items-stretch">{props.children}</ol>
    </section>
  );
}

function StageCard(props: {
  stage: StageDef;
  state: StageState;
  selected: boolean;
  onSelect: (id: StageId) => void;
  connector: ConnectorState | null;
}) {
  const { stage, state } = props;
  const duration =
    state.startedAt !== undefined && state.endedAt !== undefined
      ? formatDuration(state.endedAt - state.startedAt)
      : null;
  const running = state.status === "running";

  const frame = running
    ? "kc-pulse-ring ring-2 ring-brand-500"
    : state.status === "failed"
      ? "ring-1 ring-red-300"
      : state.status === "done"
        ? "ring-1 ring-emerald-200"
        : "ring-1 ring-slate-200";

  return (
    <li className="flex flex-1 items-center">
      <button
        type="button"
        onClick={() => props.onSelect(stage.id)}
        aria-pressed={props.selected}
        aria-current={running ? "step" : undefined}
        className={`group flex h-full w-44 flex-col gap-2 rounded-xl p-3 text-left transition duration-200 ease-out hover:-translate-y-0.5 hover:shadow-md hover:ring-brand-300 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand-500 active:translate-y-0 lg:w-auto lg:flex-1 motion-reduce:transition-none motion-reduce:hover:translate-y-0 ${frame} ${
          props.selected ? "bg-brand-50 shadow-sm" : "bg-white"
        }`}
      >
        <span className="flex items-center gap-2">
          <StepNumber step={stage.step} status={state.status} />
          <span className="min-w-0 truncate text-sm font-medium text-slate-900 transition-colors group-hover:text-brand-700">
            {stage.title}
          </span>
        </span>
        <span className="text-xs text-slate-500">{stage.summary}</span>
        <span className="flex items-start gap-1 text-[11px] text-slate-500">
          <FileIcon className="mt-px size-3 shrink-0" />
          <code className="break-words">{stage.output.replace("datasets/<shop>/", "")}</code>
        </span>
        <span className="mt-auto flex items-center justify-between gap-2 pt-1">
          {/* Re-keyed on status so the badge animates in each time the state changes. */}
          <span key={state.status} className="kc-fade-up">
            <StageStatusBadge status={state.status} />
          </span>
          {duration && (
            <span key={duration} className="kc-fade-up text-[11px] text-slate-500 tabular-nums">
              {duration}
            </span>
          )}
        </span>
      </button>
      {props.connector && <Connector state={props.connector} className="mx-1 w-4 shrink-0" />}
    </li>
  );
}

/** The step number; becomes a check (pop) when done, an X when failed, pings while running. */
function StepNumber({ step, status }: { step: number; status: StageStatus }) {
  const base =
    "flex size-6 shrink-0 items-center justify-center rounded-full text-xs font-semibold transition-colors duration-300";
  if (status === "done") {
    return (
      <span key="done" className={`${base} kc-pop bg-emerald-600 text-white`}>
        <CheckIcon className="size-3.5" />
      </span>
    );
  }
  if (status === "failed") {
    return (
      <span key="failed" className={`${base} kc-pop bg-red-600 text-white`}>
        <XIcon className="size-3.5" />
      </span>
    );
  }
  const tone =
    status === "running"
      ? "bg-brand-600 text-white"
      : status === "ready"
        ? "bg-emerald-600 text-white"
        : "bg-slate-200 text-slate-600 group-hover:bg-brand-100 group-hover:text-brand-700";
  return (
    <span className={`relative ${base} ${tone}`}>
      {status === "running" && (
        <span className="absolute inset-0 animate-ping rounded-full bg-brand-500/40 motion-reduce:animate-none" />
      )}
      <span className="relative">{step}</span>
    </span>
  );
}

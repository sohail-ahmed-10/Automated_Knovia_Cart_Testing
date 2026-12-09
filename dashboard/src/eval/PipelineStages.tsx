import type { ReactNode } from "react";
import { CheckIcon, FileIcon, XIcon } from "../components/icons";
import { STAGES, evalPhaseLabel, formatDuration, stageSeconds } from "./logic";
import { StageStatusBadge } from "./StatusBadges";
import type { StageDef, StageId, StageState, StageStatus } from "./types";

interface Props {
  stages: Record<StageId, StageState>;
  selected: StageId | null;
  onSelect: (id: StageId) => void;
  /** Unix seconds, for the time a running stage has taken so far. */
  now: number;
}

/** The seven stages of one shop: build the dataset (1–4), then test the chatbot (5–7). */
export function PipelineStages({ stages, selected, onSelect, now }: Props) {
  const dataset = STAGES.filter((s) => s.part === "dataset");
  const test = STAGES.filter((s) => s.part === "test");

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
          now={now}
          connector={next ? connectorState(stages[stage.id].status, stages[next.id].status) : null}
        />
      );
    });

  return (
    <div className="overflow-x-auto pb-1">
      <div className="flex min-w-max items-stretch gap-2 lg:min-w-0">
        <Group title="Build the dataset" note="your scraper + Q&A generator" active={isActive(stages, dataset)} grow={4}>
          {cards(dataset)}
        </Group>
        <div className="flex w-8 shrink-0 items-center">
          <Connector state={connectorState(stages.load.status, stages.chat.status)} className="w-full" />
        </div>
        <Group title="Test the chatbot" note="runner + evaluator" active={isActive(stages, test)} grow={3}>
          {cards(test)}
        </Group>
      </div>
    </div>
  );
}

type ConnectorState = "idle" | "flowing" | "passed" | "blocked";

function connectorState(from: StageStatus, to: StageStatus): ConnectorState {
  if (to === "running" && from === "done") return "flowing";
  if (from === "failed" || to === "failed" || from === "stopped" || to === "stopped") return "blocked";
  if (from === "done") return to === "pending" || to === "skipped" ? "idle" : "passed";
  return "idle";
}

function isActive(stages: Record<StageId, StageState>, list: StageDef[]): boolean {
  return list.some((s) => stages[s.id].status === "running");
}

function Connector({ state, className = "" }: { state: ConnectorState; className?: string }) {
  return (
    <span aria-hidden="true" className={`relative block h-0.5 overflow-hidden rounded-full ${className}`}>
      <span className="absolute inset-0 bg-slate-200" />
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

function Group(props: { title: string; note: string; active: boolean; grow: number; children: ReactNode }) {
  return (
    <section
      aria-label={props.title}
      style={{ flexGrow: props.grow }}
      className={`flex basis-0 flex-col rounded-2xl border p-3 transition-colors duration-500 ${
        props.active ? "border-brand-200 bg-brand-50/50" : "border-slate-200 bg-slate-50/60"
      }`}
    >
      <p className="mb-2 flex items-baseline gap-2 px-1 text-xs">
        <span className="font-semibold tracking-wide text-slate-700 uppercase">{props.title}</span>
        <span className="text-slate-500">{props.note}</span>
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
  now: number;
  connector: ConnectorState | null;
}) {
  const { stage, state } = props;
  const seconds = stageSeconds(state.started, state.finished, props.now);
  const running = state.status === "running";
  // Step 6 while the evaluator works: its phase instead of the output files, and a bar.
  const progress = running && state.progress ? state.progress : null;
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
        title={state.error ?? state.note ?? stage.summary}
        className={`group flex h-full w-40 flex-col gap-1.5 rounded-xl p-3 text-left transition duration-200 ease-out hover:-translate-y-0.5 hover:shadow-md focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand-500 active:translate-y-0 lg:w-auto lg:flex-1 motion-reduce:transition-none motion-reduce:hover:translate-y-0 ${frame} ${
          props.selected ? "bg-brand-50 shadow-sm" : "bg-white"
        }`}
      >
        <span className="flex items-center gap-2">
          <StepNumber step={stage.step} status={state.status} />
          <span className="min-w-0 truncate text-sm font-medium text-slate-900 group-hover:text-brand-700">
            {stage.title}
          </span>
        </span>
        <span className="text-xs text-slate-500">{stage.summary}</span>
        {progress ? (
          <span className="flex flex-col gap-1">
            <span className="flex items-baseline justify-between gap-2 text-[11px] font-medium text-brand-700">
              <span key={progress.phase} className="kc-fade-up min-w-0 truncate">
                {evalPhaseLabel(progress)}
              </span>
              <span className="tabular-nums">{progress.percent}%</span>
            </span>
            <span className="h-1 overflow-hidden rounded-full bg-brand-100" aria-hidden="true">
              <span
                className="block h-full rounded-full bg-brand-500 transition-[width] duration-700 ease-out"
                style={{ width: `${Math.min(100, Math.max(0, progress.percent))}%` }}
              />
            </span>
          </span>
        ) : (
          <span className="flex items-start gap-1 text-[11px] text-slate-500">
            <FileIcon className="mt-px size-3 shrink-0" />
            <code className="break-words">{state.note ?? stage.output}</code>
          </span>
        )}
        <span className="mt-auto flex items-center justify-between gap-2 pt-1">
          <span key={state.status} className="kc-fade-up">
            <StageStatusBadge status={state.status} />
          </span>
          {seconds !== null && (
            <span className="text-[11px] text-slate-500 tabular-nums">{formatDuration(seconds)}</span>
          )}
        </span>
      </button>
      {props.connector && <Connector state={props.connector} className="mx-1 w-3 shrink-0" />}
    </li>
  );
}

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
  const tone = status === "running" ? "bg-brand-600 text-white" : "bg-slate-200 text-slate-600";
  return (
    <span className={`relative ${base} ${tone}`}>
      {status === "running" && (
        <span className="absolute inset-0 animate-ping rounded-full bg-brand-500/40 motion-reduce:animate-none" />
      )}
      <span className="relative">{step}</span>
    </span>
  );
}

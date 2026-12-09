import { useCallback, useEffect, useReducer, useRef } from "react";
import { ALL_STAGES, DEFAULT_STEP_MS, type ScriptStep, buildDemoScript, hashString, summarize } from "./logic";
import { demoGeneratedTurns } from "./mockData";
import type {
  Dataset,
  LogLine,
  RunOptions,
  RunStatus,
  RunSummary,
  StageId,
  StageState,
  TurnOutcome,
  TurnState,
} from "./types";

/** Files of one run folder, in the order they are written. */
export const RUN_FILES = [
  "run.json",
  "conversation.json",
  "evaluation.json",
  "evaluation.csv",
  "evaluation_report.pdf",
  "summary.json",
  "run.log",
] as const;
export type RunFile = (typeof RUN_FILES)[number];

const FILE_OF_STAGE: Partial<Record<StageId, RunFile[]>> = {
  load: ["run.json"],
  chat: ["conversation.json"],
  evaluate: ["evaluation.json", "evaluation.csv", "evaluation_report.pdf"],
  report: ["summary.json", "run.log"],
};

export interface RunState {
  status: RunStatus;
  datasetId: string;
  /** Simulated milliseconds since the run started. */
  clock: number;
  startedAt: Date | null;
  stages: Record<StageId, StageState>;
  /** Customer lines of qa.txt: the dataset's, or the ones stage 2 generated in this run. */
  customerTurns: string[] | null;
  turns: TurnState[];
  /** Index of the turn being answered, while the chat stage runs. */
  activeTurn: number | null;
  log: LogLine[];
  files: Partial<Record<RunFile, "written" | "reused">>;
  outcomesSource: "known" | "simulated" | null;
  summary: RunSummary | null;
}

export function initialRunState(dataset: Dataset): RunState {
  return {
    status: "idle",
    datasetId: dataset.id,
    clock: 0,
    startedAt: null,
    stages: {
      scrape: { status: dataset.products > 0 ? "ready" : "missing" },
      qa: { status: dataset.customerTurns ? "ready" : "missing" },
      load: { status: "pending" },
      chat: { status: "pending" },
      evaluate: { status: "pending" },
      report: { status: "pending" },
    },
    customerTurns: dataset.customerTurns,
    turns: (dataset.customerTurns ?? []).map(() => ({})),
    activeTurn: null,
    log: [],
    files: {},
    outcomesSource: null,
    summary: null,
  };
}

export type RunAction =
  | { type: "reset"; dataset: Dataset }
  | { type: "begin"; dataset: Dataset; options: RunOptions; startedAt: Date }
  | { type: "step"; step: ScriptStep }
  | { type: "stop" };

export function runReducer(state: RunState, action: RunAction): RunState {
  switch (action.type) {
    case "reset":
      return initialRunState(action.dataset);

    case "begin": {
      const next = initialRunState(action.dataset);
      const first = ALL_STAGES.indexOf(action.options.startFrom);
      const files: RunState["files"] = {};
      ALL_STAGES.forEach((stage, index) => {
        if (index < first) {
          next.stages[stage] = { status: "skipped" };
          FILE_OF_STAGE[stage]?.forEach((file) => (files[file] = "reused"));
        } else {
          next.stages[stage] = { status: "pending" };
        }
      });
      return {
        ...next,
        status: "running",
        startedAt: action.startedAt,
        files,
        outcomesSource: action.dataset.knownOutcomes ? "known" : "simulated",
      };
    }

    case "stop": {
      if (state.status !== "running") return state;
      const stages = { ...state.stages };
      for (const id of Object.keys(stages) as StageId[]) {
        if (stages[id].status === "running") {
          stages[id] = { ...stages[id], status: "failed", endedAt: state.clock, error: "Stopped by user" };
        }
      }
      return {
        ...state,
        status: "stopped",
        stages,
        activeTurn: null,
        log: [...state.log, { at: state.clock, stage: "report", text: "Run stopped by user", tone: "error" }],
      };
    }

    case "step":
      return applyStep(state, action.step);
  }
}

function applyStep(state: RunState, step: ScriptStep): RunState {
  const at = state.clock;
  const clock = at + (step.ms ?? DEFAULT_STEP_MS);
  const stages = { ...state.stages };
  const log = [...state.log];

  switch (step.kind) {
    case "start":
      stages[step.stage] = { status: "running", startedAt: at };
      log.push({ at, stage: step.stage, text: step.text });
      return {
        ...state,
        clock,
        stages,
        log,
        activeTurn: step.stage === "chat" ? 0 : state.activeTurn,
      };

    case "log":
      log.push({ at, stage: step.stage, text: step.text });
      return { ...state, clock, log };

    case "turn": {
      const turns = state.turns.slice();
      turns[step.index] = { ...turns[step.index], seconds: step.seconds };
      log.push({ at, stage: "chat", text: `Turn ${step.index + 1} answered in ${step.seconds.toFixed(1)} s` });
      const nextTurn = step.index + 1 < turns.length ? step.index + 1 : null;
      return { ...state, clock, turns, log, activeTurn: nextTurn };
    }

    case "end": {
      stages[step.stage] = { ...stages[step.stage], status: "done", endedAt: clock };
      log.push({ at: clock, stage: step.stage, text: step.text, tone: "ok" });
      const files = { ...state.files };
      FILE_OF_STAGE[step.stage]?.forEach((file) => (files[file] = "written"));
      const customerTurns = step.customerTurns ?? state.customerTurns;
      const base: TurnState[] = step.customerTurns ? step.customerTurns.map(() => ({})) : state.turns;
      const turns = step.outcomes ? withOutcomes(base, step.outcomes) : base;
      const done = step.stage === "report";
      return {
        ...state,
        clock,
        stages,
        log,
        files,
        customerTurns,
        turns,
        activeTurn: step.stage === "chat" ? null : state.activeTurn,
        status: done ? "completed" : state.status,
        summary: done ? summarize(turns.flatMap((t) => (t.outcome ? [t.outcome] : []))) : state.summary,
      };
    }

    case "fail":
      stages[step.stage] = { status: "failed", startedAt: at, endedAt: at, error: step.text };
      log.push({ at, stage: step.stage, text: step.text, tone: "error" });
      return { ...state, clock: at, stages, log, status: "failed", activeTurn: null };
  }
}

function withOutcomes(turns: TurnState[], outcomes: TurnOutcome[]): TurnState[] {
  return turns.map((turn, index) => ({ ...turn, outcome: outcomes[index] }));
}

/** Plays a simulated run back on timers. No network calls. */
export function useDemoRun(dataset: Dataset) {
  const [state, dispatch] = useReducer(runReducer, dataset, initialRunState);
  const timer = useRef<number | null>(null);
  const runCount = useRef(0);

  const clear = () => {
    if (timer.current !== null) window.clearTimeout(timer.current);
    timer.current = null;
  };

  useEffect(() => clear, []);

  // Another dataset picked while idle: show its stages.
  useEffect(() => {
    clear();
    dispatch({ type: "reset", dataset });
  }, [dataset]);

  const start = useCallback(
    (options: RunOptions) => {
      clear();
      runCount.current += 1;
      const script = buildDemoScript(
        dataset,
        options,
        hashString(dataset.id) + runCount.current,
        demoGeneratedTurns,
      );
      dispatch({ type: "begin", dataset, options, startedAt: new Date() });
      let index = 0;
      const tick = () => {
        const step = script[index++];
        if (!step) return;
        dispatch({ type: "step", step });
        if (index < script.length && step.kind !== "fail") {
          timer.current = window.setTimeout(tick, step.kind === "turn" ? 280 : 450);
        }
      };
      timer.current = window.setTimeout(tick, 300);
    },
    [dataset],
  );

  const stop = useCallback(() => {
    clear();
    dispatch({ type: "stop" });
  }, []);

  const reset = useCallback(() => {
    clear();
    dispatch({ type: "reset", dataset });
  }, [dataset]);

  return { state, start, stop, reset };
}

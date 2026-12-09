// Types for the evaluation pipeline dashboard. UI only for now: nothing here talks to the runner.

export type Verdict = "pass" | "partial" | "fail";

/** The six pipeline stages. Stages 1–2 build the dataset; 3–6 are the conversation runner. */
export type StageId = "scrape" | "qa" | "load" | "chat" | "evaluate" | "report";

export type StageStatus =
  | "ready" // input exists (dataset stages)
  | "missing" // input not there yet (dataset stages)
  | "pending"
  | "running"
  | "done"
  | "failed"
  | "skipped";

export interface StageDef {
  id: StageId;
  step: number;
  title: string;
  /** Which half of the pipeline the stage belongs to. */
  part: "dataset" | "runner";
  /** One line under the title. */
  summary: string;
  input: string;
  output: string;
  how: string;
}

export interface TurnOutcome {
  verdict: Verdict;
  score: number;
}

export interface Dataset {
  id: string;
  shop: string;
  label: string;
  products: number;
  variants: number;
  /** Customer lines from a reviewed qa.txt; null while the Q&A file does not exist yet. */
  customerTurns: string[] | null;
  /** How many turns stage 2 would generate when there is no qa.txt (demo). */
  generateTurns: number;
  /** Real evaluator results for this Q&A file, when a run was evaluated. */
  knownOutcomes?: TurnOutcome[];
}

export interface StageState {
  status: StageStatus;
  /** Milliseconds since the run started. */
  startedAt?: number;
  endedAt?: number;
  error?: string;
}

export interface TurnState {
  /** Seconds the bot took to answer; set once answered. */
  seconds?: number;
  outcome?: TurnOutcome;
}

export type RunStatus = "idle" | "running" | "completed" | "failed" | "stopped";

/** Where a run starts. "scrape" is the full one-button run (dataset stages + runner stages). */
export type StartStage = Exclude<StageId, "report">;

export interface RunOptions {
  datasetId: string;
  delaySeconds: number;
  startFrom: StartStage;
}

export interface LogLine {
  at: number;
  stage: StageId;
  text: string;
  tone?: "info" | "ok" | "error";
}

export interface RunSummary {
  turns: number;
  pass: number;
  partial: number;
  fail: number;
  passRate: number;
  avgScore: number;
  medianScore: number;
}

export interface HistoryRow {
  id: string;
  date: string;
  shop: string;
  source: "manual" | "demo";
  ref: string;
  summary: RunSummary;
}

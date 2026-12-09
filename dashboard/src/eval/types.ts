// Types of the server's API (server/app.py, server/jobs.py). The server runs each shop URL
// through the dataset part (stages 1–4) and the runner (stages 5–7).

export type Verdict = "pass" | "partial" | "fail";

/** The seven stages, in run order. */
export type StageId = "scrape" | "format" | "qa" | "load" | "chat" | "evaluate" | "report";

export type StageStatus = "pending" | "running" | "done" | "failed" | "skipped" | "stopped";

export interface StageDef {
  id: StageId;
  step: number;
  title: string;
  part: "dataset" | "test";
  /** What the stage does, in one line. */
  summary: string;
  /** What it produces. */
  output: string;
}

export interface StageState {
  status: StageStatus;
  /** Unix seconds. */
  started: number | null;
  finished: number | null;
  note: string | null;
  error: string | null;
}

export type TurnStatus = "pending" | "running" | "answered" | "rate_limited" | "timeout" | "failed";

export interface Turn {
  number: number;
  customer: string;
  status: TurnStatus;
  seconds: number | null;
  verdict: Verdict | null;
  score: number | null;
  reason: string | null;
}

export interface LogLine {
  t: number;
  stage: StageId;
  text: string;
  tone: "info" | "error";
}

/** The evaluator's numbers for one run (summary.json → evaluation). */
export interface Evaluation {
  turns: number;
  pass: number;
  partial: number;
  fail: number;
  pass_rate: number;
  avg_score: number | null;
  median_score: number | null;
}

/** summary.json → comparison: the previous run of the same shop with the same answer key. */
export interface Comparison {
  run_id: string;
  pass_rate_before: number;
  pass_rate_change: number;
  net_steps: number;
  trend: "same" | "within noise" | "better" | "worse";
}

export type ShopStatus = "queued" | "running" | "done" | "failed" | "stopped" | "skipped";

export interface ShopRun {
  url: string;
  store: string;
  dataset: string;
  status: ShopStatus;
  error: string | null;
  stages: Record<StageId, StageState>;
  log: LogLine[];
  /** Label → path under data/, served at /files/<path>. */
  files: Record<string, string>;
  facts: { products?: number; in_stock?: number; qa_turns?: number; qa_source?: string };
  run_id: string | null;
  turns: Turn[];
  result: { evaluation: Evaluation | null; comparison: Comparison | null } | null;
}

export type JobStatus = "running" | "done" | "partial" | "failed" | "stopped";

export interface Job {
  id: string;
  status: JobStatus;
  options: JobOptions;
  started: number;
  finished: number | null;
  stop_requested: boolean;
  shops: ShopRun[];
}

export interface JobOptions {
  max_products: number;
  /** Chat only the first N turns; null = all. */
  turns: number | null;
  headed: boolean;
  new_qa: boolean;
}

export interface Status {
  chat: {
    ui_url: string;
    api_url: string;
    reachable: boolean;
    model: string | null;
    model_ready: boolean | null;
    catalog_active: boolean;
    products: number | null;
  };
  gemini: { configured: boolean; model: string };
  evaluator: { configured: boolean; url: string | null; reachable: boolean };
}

export interface HistoryRow {
  dataset: string;
  run_id: string;
  status: string;
  started_at: string | null;
  error: string | null;
  turns: number;
  evaluation: Evaluation | null;
  files: Record<string, string>;
}

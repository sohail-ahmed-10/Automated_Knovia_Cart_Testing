// Pure helpers for the evaluation pipeline page: the simulated run script and the summary
// maths. A real runner will replace buildDemoScript; summarize stays.

import type {
  Dataset,
  RunOptions,
  RunSummary,
  StageId,
  TurnOutcome,
  Verdict,
} from "./types";

/**
 * One step of a simulated run. The page plays them back one per tick; `ms` is how much
 * simulated time the step takes (default 1.5 s), so stage durations look realistic.
 */
export type ScriptStep = { ms?: number } & (
  | { kind: "start"; stage: StageId; text: string }
  | { kind: "log"; stage: StageId; text: string }
  | { kind: "turn"; stage: "chat"; index: number; seconds: number }
  | {
      kind: "end";
      stage: StageId;
      text: string;
      /** Set by stage 2: the customer lines of qa.txt. */
      customerTurns?: string[];
      /** Set by stage 5: the evaluator's verdicts. */
      outcomes?: TurnOutcome[];
    }
  | { kind: "fail"; stage: StageId; text: string }
);

export const DEFAULT_STEP_MS = 1500;

/** All stages in run order. One button runs them all; "Start from" skips the first ones. */
export const ALL_STAGES: StageId[] = ["scrape", "qa", "load", "chat", "evaluate", "report"];

/** Files the evaluator gives back (stage 5). */
export const EVALUATOR_FILES = ["evaluation.json", "evaluation.csv", "evaluation_report.pdf"] as const;

/** Small seeded PRNG so a demo run looks the same every time for the same seed. */
export function seededRandom(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export function hashString(text: string): number {
  let h = 2166136261;
  for (let i = 0; i < text.length; i++) h = Math.imul(h ^ text.charCodeAt(i), 16777619);
  return h >>> 0;
}

function simulatedOutcomes(count: number, random: () => number): TurnOutcome[] {
  return Array.from({ length: count }, () => {
    const r = random();
    if (r < 0.6) return { verdict: "pass" as Verdict, score: 0.75 };
    if (r < 0.8) return { verdict: "partial" as Verdict, score: round2(0.5 + random() * 0.24) };
    return { verdict: "fail" as Verdict, score: round2(0.2 + random() * 0.29) };
  });
}

function round2(value: number): number {
  return Math.round(value * 100) / 100;
}

/**
 * The steps of one run for this dataset and these options. The full run starts at the
 * scraper; stage 2 keeps a reviewed qa.txt and only generates one when it is missing.
 * Starting after stage 2 without a qa.txt fails: there are no questions to ask.
 */
export function buildDemoScript(
  dataset: Dataset,
  options: RunOptions,
  seed: number,
  generatedTurns: (count: number) => string[],
): ScriptStep[] {
  const random = seededRandom(seed);
  const first = ALL_STAGES.indexOf(options.startFrom);
  const runs = (stage: StageId) => ALL_STAGES.indexOf(stage) >= first;
  const steps: ScriptStep[] = [];

  if (runs("scrape")) {
    const pages = Math.max(1, Math.ceil(dataset.products / 250));
    steps.push(
      { kind: "start", stage: "scrape", text: `https://${dataset.shop}/robots.txt allows /products.json` },
      {
        kind: "log",
        stage: "scrape",
        text: `Fetched ${pages} page${pages > 1 ? "s" : ""} of /products.json (${dataset.products} products)`,
        ms: pages * 2000,
      },
      { kind: "log", stage: "scrape", text: "Converting to the upload format (id, category, product_name, …)" },
      {
        kind: "end",
        stage: "scrape",
        text: `products.csv (${dataset.products} rows) and variants.csv (${dataset.variants.toLocaleString()} rows) saved`,
      },
    );
  }

  let turns = dataset.customerTurns;
  if (runs("qa")) {
    if (turns) {
      steps.push(
        { kind: "start", stage: "qa", text: "Checking datasets/" + dataset.id + "/qa.txt" },
        {
          kind: "end",
          stage: "qa",
          text: `Reviewed qa.txt found (${turns.length} turns), kept`,
          customerTurns: turns,
        },
      );
    } else {
      turns = generatedTurns(dataset.generateTurns);
      steps.push(
        { kind: "start", stage: "qa", text: "No qa.txt yet → drafting questions from the catalog" },
        { kind: "log", stage: "qa", text: "Writing correct answers from products.csv", ms: 60_000 },
        {
          kind: "end",
          stage: "qa",
          text: `qa.txt generated (${turns.length} turns), not reviewed yet`,
          customerTurns: turns,
        },
      );
    }
  } else if (!turns) {
    return [
      {
        kind: "fail",
        stage: "qa",
        text: `datasets/${dataset.id}/qa.txt not found. Start from stage 1 or 2 so the Q&A file is generated.`,
      },
    ];
  }

  if (runs("load")) {
    const indexSeconds = Math.round(20 + random() * 40);
    steps.push(
      { kind: "start", stage: "load", text: `Upload catalog (CSV) → products.csv (${dataset.products} rows)` },
      { kind: "log", stage: "load", text: "Validating rows, embedding and indexing…" },
      { kind: "log", stage: "load", text: "Waiting for “…is now the active catalog”" },
      {
        kind: "end",
        stage: "load",
        text: `Catalog active: ${dataset.products} products, indexed in ${indexSeconds} s`,
        ms: indexSeconds * 1000,
      },
    );
  }

  if (runs("chat")) {
    steps.push({ kind: "start", stage: "chat", text: "Fresh browser context → chat UI → New chat" });
    turns.forEach((_, index) => {
      const seconds = round1(4 + random() * 10);
      // The answer time plus the wait before the next turn (rate limit).
      steps.push({ kind: "turn", stage: "chat", index, seconds, ms: (seconds + options.delaySeconds) * 1000 });
    });
    steps.push({
      kind: "end",
      stage: "chat",
      text: `Downloaded conversation.json (${turns.length} turns)`,
    });
  }

  // Real verdicts only belong to the reviewed qa.txt they were measured on.
  const outcomes =
    dataset.knownOutcomes && turns === dataset.customerTurns
      ? dataset.knownOutcomes
      : simulatedOutcomes(turns.length, random);
  steps.push(
    {
      kind: "start",
      stage: "evaluate",
      text: runs("chat") ? "Uploading conversation.json" : "Reusing the saved conversation.json",
    },
    { kind: "log", stage: "evaluate", text: "Uploading qa.txt" },
    { kind: "log", stage: "evaluate", text: "Evaluator running…", ms: 120_000 },
    { kind: "log", stage: "evaluate", text: "Evaluator running…", ms: 120_000 },
    { kind: "log", stage: "evaluate", text: "Completed → downloading JSON, CSV and PDF" },
    {
      kind: "end",
      stage: "evaluate",
      text: "evaluation.json, evaluation.csv, evaluation_report.pdf saved",
      outcomes,
    },
    { kind: "start", stage: "report", text: "Summarising evaluation.json" },
    { kind: "end", stage: "report", text: "summary.json saved" },
  );
  return steps;
}

function round1(value: number): number {
  return Math.round(value * 10) / 10;
}

export function summarize(outcomes: TurnOutcome[]): RunSummary {
  const count = (verdict: Verdict) => outcomes.filter((o) => o.verdict === verdict).length;
  const scores = outcomes.map((o) => o.score).sort((a, b) => a - b);
  const turns = outcomes.length;
  const mid = Math.floor(turns / 2);
  const median = turns === 0 ? 0 : turns % 2 ? scores[mid] : (scores[mid - 1] + scores[mid]) / 2;
  return {
    turns,
    pass: count("pass"),
    partial: count("partial"),
    fail: count("fail"),
    passRate: turns ? count("pass") / turns : 0,
    avgScore: turns ? scores.reduce((sum, s) => sum + s, 0) / turns : 0,
    medianScore: median,
  };
}

/** Folder name of a run: date_time_commit, as in data/runs/<shop>/<run>/ (commit = the chat UI's M1 commit). */
export function runFolderName(date: Date, commit: string): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}_${pad(
    date.getHours(),
  )}${pad(date.getMinutes())}_${commit}`;
}

export function formatPercent(value: number): string {
  return `${(value * 100).toFixed(1)} %`;
}

export function formatDuration(ms: number): string {
  const total = Math.max(0, Math.round(ms / 1000));
  const minutes = Math.floor(total / 60);
  const seconds = total % 60;
  return minutes ? `${minutes} min ${seconds} s` : `${seconds} s`;
}

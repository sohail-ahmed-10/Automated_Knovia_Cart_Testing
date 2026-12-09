import { describe, expect, it } from "vitest";
import { buildDemoScript, formatDuration, runFolderName, summarize } from "./logic";
import { BASELINE_HISTORY, DATASETS, demoGeneratedTurns } from "./mockData";
import type { RunOptions } from "./types";
import { initialRunState, runReducer } from "./useDemoRun";

const kanademono = DATASETS.find((d) => d.id === "kanademono_design")!;
const kurand = DATASETS.find((d) => d.id === "kurand_jp")!;
const yz = DATASETS.find((d) => d.id === "yz-store_com")!;

const options = (over: Partial<RunOptions> = {}): RunOptions => ({
  datasetId: kanademono.id,
  delaySeconds: 3,
  startFrom: "scrape",
  ...over,
});

function play(dataset = kanademono, opts = options()) {
  let state = runReducer(initialRunState(dataset), {
    type: "begin",
    dataset,
    options: opts,
    startedAt: new Date(2026, 11, 9, 14, 30),
  });
  for (const step of buildDemoScript(dataset, opts, 1, demoGeneratedTurns)) {
    state = runReducer(state, { type: "step", step });
  }
  return state;
}

describe("summarize", () => {
  it("matches the real KANADEMONO evaluation of 2026-12-08", () => {
    const summary = summarize(kanademono.knownOutcomes!);
    expect(summary).toMatchObject({ turns: 29, pass: 16, partial: 5, fail: 8, medianScore: 0.75 });
    expect(summary.passRate).toBeCloseTo(BASELINE_HISTORY.summary.passRate, 6);
    expect(summary.avgScore).toBeCloseTo(0.602, 2);
  });

  it("handles no turns and an even count", () => {
    expect(summarize([])).toMatchObject({ turns: 0, passRate: 0, avgScore: 0, medianScore: 0 });
    expect(
      summarize([
        { verdict: "fail", score: 0.2 },
        { verdict: "pass", score: 0.8 },
      ]).medianScore,
    ).toBeCloseTo(0.5);
  });
});

describe("demo run", () => {
  it("one button runs all six stages and keeps the reviewed KANADEMONO qa.txt", () => {
    const state = play();
    expect(state.status).toBe("completed");
    for (const stage of ["scrape", "qa", "load", "chat", "evaluate", "report"] as const) {
      expect(state.stages[stage].status).toBe("done");
    }
    expect(state.customerTurns).toBe(kanademono.customerTurns);
    expect(state.turns.every((t) => t.seconds !== undefined && t.outcome)).toBe(true);
    expect(state.summary).toMatchObject({ pass: 16, partial: 5, fail: 8 });
    expect(state.outcomesSource).toBe("known");
    expect(state.files).toMatchObject({
      "run.json": "written",
      "evaluation.json": "written",
      "evaluation.csv": "written",
      "evaluation_report.pdf": "written",
    });
  });

  it("simulates verdicts for a shop without an evaluation", () => {
    const state = play(kurand, options({ datasetId: kurand.id }));
    expect(state.status).toBe("completed");
    expect(state.outcomesSource).toBe("simulated");
    expect(state.summary?.turns).toBe(28);
  });

  it("generates qa.txt when it is missing and runs to the end", () => {
    const state = play(yz, options({ datasetId: yz.id }));
    expect(state.status).toBe("completed");
    expect(state.customerTurns).toHaveLength(yz.generateTurns);
    expect(state.summary?.turns).toBe(yz.generateTurns);
    expect(state.outcomesSource).toBe("simulated");
  });

  it("fails when starting after stage 2 without a qa.txt", () => {
    const state = play(yz, options({ datasetId: yz.id, startFrom: "load" }));
    expect(state.status).toBe("failed");
    expect(state.stages.qa.status).toBe("failed");
    expect(state.stages.qa.error).toContain("qa.txt");
    expect(state.stages.load.status).toBe("pending");
  });

  it("starting from evaluate reuses the earlier files", () => {
    const state = play(kanademono, options({ startFrom: "evaluate" }));
    expect(state.stages.scrape.status).toBe("skipped");
    expect(state.stages.load.status).toBe("skipped");
    expect(state.stages.chat.status).toBe("skipped");
    expect(state.files["conversation.json"]).toBe("reused");
    expect(state.status).toBe("completed");
  });

  it("stop marks the running stage as failed", () => {
    const opts = options();
    let state = runReducer(initialRunState(kanademono), {
      type: "begin",
      dataset: kanademono,
      options: opts,
      startedAt: new Date(),
    });
    const script = buildDemoScript(kanademono, opts, 1, demoGeneratedTurns);
    const chatStart = script.findIndex((s) => s.kind === "start" && s.stage === "chat");
    for (const step of script.slice(0, chatStart + 3)) state = runReducer(state, { type: "step", step });
    expect(state.stages.chat.status).toBe("running");
    state = runReducer(state, { type: "stop" });
    expect(state.status).toBe("stopped");
    expect(state.stages.chat.status).toBe("failed");
    expect(state.activeTurn).toBeNull();
  });
});

describe("helpers", () => {
  it("names the run folder date_time_commit", () => {
    expect(runFolderName(new Date(2026, 11, 9, 14, 5), "2b8e930")).toBe("2026-12-09_1405_2b8e930");
  });

  it("formats durations", () => {
    expect(formatDuration(42_000)).toBe("42 s");
    expect(formatDuration(125_000)).toBe("2 min 5 s");
  });
});

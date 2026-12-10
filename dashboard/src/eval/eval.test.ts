import { describe, expect, it } from "vitest";
import {
  STAGES,
  activeTurnIndex,
  currentStage,
  defaultShopIndex,
  documentTitle,
  evalPercent,
  evalPhaseLabel,
  evalPhaseSteps,
  evalSecondsLeft,
  formatDuration,
  maxProductsProblem,
  parseUrls,
  pauseSecondsLeft,
  stageSeconds,
  stagesDone,
  turnsProblem,
} from "./logic";
import type { EvalProgress, Job, ShopRun, StageId, StageStatus, Turn } from "./types";

function shop(statuses: Partial<Record<StageId, StageStatus>> = {}, status: ShopRun["status"] = "running"): ShopRun {
  const stages = Object.fromEntries(
    STAGES.map((s) => [s.id, { status: statuses[s.id] ?? "pending", started: null, finished: null, note: null, error: null }]),
  ) as ShopRun["stages"];
  return { url: "https://kurand.jp", store: "kurand.jp", dataset: "kurand", status, error: null, stages, log: [], files: {}, facts: {}, run_id: null, turns: [], result: null };
}

function turn(number: number, status: Turn["status"]): Turn {
  return { number, customer: `q${number}`, status, seconds: null, verdict: null, score: null, reason: null };
}

describe("stages", () => {
  it("lists the seven stages in run order, dataset first", () => {
    expect(STAGES.map((s) => s.id)).toEqual(["scrape", "format", "qa", "load", "chat", "evaluate", "report"]);
    expect(STAGES.map((s) => s.step)).toEqual([1, 2, 3, 4, 5, 6, 7]);
    expect(STAGES.filter((s) => s.part === "dataset").map((s) => s.id)).toEqual(["scrape", "format", "qa", "load"]);
  });

  it("finds the running stage, else the one that failed or stopped", () => {
    expect(currentStage(shop({ scrape: "done", format: "running" }))?.id).toBe("format");
    expect(currentStage(shop({ scrape: "done", format: "done", qa: "done", load: "done", chat: "done", evaluate: "failed" }))?.id).toBe("evaluate");
    expect(currentStage(shop({ scrape: "done" }))).toBeNull();
  });

  it("counts finished stages", () => {
    expect(stagesDone(shop({ scrape: "done", format: "done", qa: "running" }))).toBe(2);
  });
});

describe("turns", () => {
  it("finds the turn being answered", () => {
    expect(activeTurnIndex([turn(1, "answered"), turn(2, "running"), turn(3, "pending")])).toBe(1);
    expect(activeTurnIndex([turn(1, "answered")])).toBeNull();
  });

  it("follows the latest turn if an earlier one was left answering", () => {
    expect(activeTurnIndex([turn(1, "running"), turn(2, "answered"), turn(3, "running")])).toBe(2);
    expect(activeTurnIndex([turn(1, "rate_limited"), turn(2, "running")])).toBe(1);
  });

  it("counts down a rate-limit cool-down in whole seconds", () => {
    const pause = { until: 1_000 };
    expect(pauseSecondsLeft(pause, 941.2)).toBe(59);
    expect(pauseSecondsLeft(pause, 999.9)).toBe(1);
    expect(pauseSecondsLeft(pause, 1_005)).toBe(0);
    expect(pauseSecondsLeft(null, 1_000)).toBe(0);
  });
});

describe("defaultShopIndex", () => {
  const job = (shops: ShopRun[]): Job => ({
    id: "j", status: "running", options: { max_products: 200, turns: null, headed: false, new_qa: false },
    started: 0, finished: null, stop_requested: false, shops,
  });

  it("follows the running shop", () => {
    expect(defaultShopIndex(job([shop({}, "done"), shop({}, "running"), shop({}, "queued")]))).toBe(1);
  });

  it("shows the last shop that ran once the job is over", () => {
    expect(defaultShopIndex(job([shop({}, "done"), shop({}, "failed"), shop({}, "skipped")]))).toBe(1);
    expect(defaultShopIndex(job([shop({}, "queued")]))).toBe(0);
  });
});

describe("parseUrls", () => {
  it("splits on lines, spaces and commas, and drops blanks and repeats", () => {
    expect(parseUrls("https://kurand.jp\n\n https://a.com, https://kurand.jp b.com ")).toEqual([
      "https://kurand.jp",
      "https://a.com",
      "b.com",
    ]);
  });
});

describe("durations", () => {
  it("formats seconds", () => {
    expect(formatDuration(42.4)).toBe("42 s");
    expect(formatDuration(125)).toBe("2 min 5 s");
  });

  it("uses now for a stage that is still running", () => {
    expect(stageSeconds(100, 130, 500)).toBe(30);
    expect(stageSeconds(100, null, 160)).toBe(60);
    expect(stageSeconds(null, null, 160)).toBeNull();
  });
});

function progress(over: Partial<EvalProgress> = {}): EvalProgress {
  return {
    phase: "judge", state: "running", percent: 36, message: "LLM judge graded 6/20 turns", done: 6, total: 20,
    turns: 20, upload_id: "up1", run_id: "a104f7c5c31d", first_at: 1_000, first_percent: 15, updated: 1_035, saved: false,
    ...over,
  };
}

describe("evaluation progress", () => {
  it("lists the phases: done before the current one, which shows its count", () => {
    const steps = evalPhaseSteps(progress());
    expect(steps.map((s) => s.state)).toEqual(["done", "done", "active", "pending", "pending"]);
    expect(steps[2].count).toBe("6/20");
    expect(evalPhaseLabel(progress())).toBe("LLM judge 6/20");
  });

  it("shows a finished judge phase as n/n while scoring", () => {
    const steps = evalPhaseSteps(progress({ phase: "score", done: 11, message: "Scored 11/20 turns", percent: 79 }));
    expect(steps[2]).toMatchObject({ state: "done", count: "20/20" });
    expect(steps[3]).toMatchObject({ state: "active", count: "11/20" });
  });

  it("marks every phase done once the files are saved", () => {
    const steps = evalPhaseSteps(progress({ phase: "export", saved: true, percent: 100, done: null, total: null }));
    expect(steps.every((s) => s.state === "done")).toBe(true);
    expect(evalPhaseLabel(progress({ phase: "upload", percent: 0, done: null }))).toBe("Upload conversation");
  });

  it("estimates the time left from the pace since the first percentage", () => {
    // 15% → 51% in 72 s = 0.5 %/s; 49 points left = 98 s, minus 2 s since the last update.
    expect(evalSecondsLeft(progress({ percent: 51, updated: 1_072 }), 1_074)).toBe(96);
    expect(evalSecondsLeft(progress({ percent: 51, updated: 1_072 }), 2_000)).toBe(0);
  });

  it("gives no estimate until the percentage has moved enough", () => {
    expect(evalSecondsLeft(progress({ percent: 20, updated: 1_030 }), 1_030)).toBeNull(); // only 5 points
    expect(evalSecondsLeft(progress({ percent: 40, updated: 1_010 }), 1_010)).toBeNull(); // only 10 s
    expect(evalSecondsLeft(progress({ first_at: null, first_percent: null }), 1_100)).toBeNull();
    expect(evalSecondsLeft(progress({ saved: true }), 1_100)).toBeNull();
  });
});

describe("documentTitle", () => {
  const BASE = "Knovia Cart · Test pipeline";
  const evaluating = () => {
    const s = shop({ scrape: "done", format: "done", qa: "done", load: "done", chat: "done", evaluate: "running" });
    s.stages.evaluate.progress = progress({ percent: 62 });
    return s;
  };
  const job = (status: Job["status"], shops: ShopRun[]): Job => ({ id: "j", status, options: {} as Job["options"], started: 0, finished: null, stop_requested: false, shops });

  it("shows the evaluator's percentage, else the step", () => {
    expect(documentTitle(job("running", [evaluating()]), BASE)).toBe(`(62%) ${BASE}`);
    expect(evalPercent(evaluating())).toBe(62);
    expect(documentTitle(job("running", [shop({ scrape: "done", format: "running" })]), BASE)).toBe(`(step 2/7) ${BASE}`);
  });

  it("names the shop with several shops, and the outcome at the end", () => {
    expect(documentTitle(job("running", [shop({}, "done"), evaluating(), shop({}, "queued")]), BASE)).toBe(`(2/3 · 62%) ${BASE}`);
    expect(documentTitle(job("done", [shop({}, "done")]), BASE)).toBe(`✓ Done · ${BASE}`);
    expect(documentTitle(job("failed", [shop({}, "failed")]), BASE)).toBe(`✗ Failed · ${BASE}`);
    expect(documentTitle(null, BASE)).toBe(BASE);
  });
});

describe("maxProductsProblem", () => {
  it("refuses an empty box", () => {
    expect(maxProductsProblem("")).toBe("Enter how many products to take from each shop.");
  });

  it("refuses 0, also written as 00", () => {
    expect(maxProductsProblem("0")).toBe("Products per shop cannot be 0.");
    expect(maxProductsProblem("00")).toBe("Products per shop cannot be 0.");
  });

  it("accepts any positive count", () => {
    expect(maxProductsProblem("1")).toBeNull();
    expect(maxProductsProblem("20")).toBeNull();
    expect(maxProductsProblem("2000")).toBeNull();
  });
});

describe("turnsProblem", () => {
  it("accepts an empty box, which means all questions", () => {
    expect(turnsProblem("")).toBeNull();
  });

  it("refuses 0, also written as 00", () => {
    expect(turnsProblem("0")).toBe("Questions to ask cannot be 0. Leave it empty to ask all questions.");
    expect(turnsProblem("00")).toBe("Questions to ask cannot be 0. Leave it empty to ask all questions.");
  });

  it("accepts any positive count", () => {
    expect(turnsProblem("5")).toBeNull();
  });
});

import { describe, expect, it } from "vitest";
import {
  STAGES,
  activeTurnIndex,
  currentStage,
  defaultShopIndex,
  formatDuration,
  parseUrls,
  stageSeconds,
  stagesDone,
} from "./logic";
import type { Job, ShopRun, StageId, StageStatus, Turn } from "./types";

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

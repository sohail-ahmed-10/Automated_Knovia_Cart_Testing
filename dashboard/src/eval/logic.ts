// Pure helpers for the pipeline page: the stage list and small calculations on the server's data.

import type { EvalPhase, EvalProgress, Job, ShopRun, StageDef, StageId, Turn } from "./types";

/** Every shop URL goes through these seven stages, then the next URL starts. */
export const STAGES: StageDef[] = [
  { id: "scrape", step: 1, title: "Scrape", part: "dataset", summary: "Shop website → raw products", output: "raw/KNOVIA_CART_products.csv" },
  { id: "format", step: 2, title: "Format", part: "dataset", summary: "Chat app's catalog format", output: "KNOVIA_CART_<shop>.csv" },
  { id: "qa", step: 3, title: "Q&A file", part: "dataset", summary: "Questions + correct answers", output: "KNOVIA_CART_<shop>_qa.txt" },
  { id: "load", step: 4, title: "Activate catalog", part: "dataset", summary: "Upload and activate in the chat app", output: "active catalog" },
  { id: "chat", step: 5, title: "Chat", part: "test", summary: "Ask every question in the chat UI", output: "KNOVIA_CART_conversation.json" },
  { id: "evaluate", step: 6, title: "Evaluate", part: "test", summary: "Evaluator scores each answer", output: "PDF, CSV, JSON" },
  { id: "report", step: 7, title: "Report", part: "test", summary: "Pass rate, compared with last run", output: "KNOVIA_CART_summary.json" },
];

export const STAGE_BY_ID = Object.fromEntries(STAGES.map((s) => [s.id, s])) as Record<StageId, StageDef>;

/** The stage a shop is working on (or stopped at), if any. */
export function currentStage(shop: ShopRun): StageDef | null {
  const active = STAGES.find((s) => shop.stages[s.id].status === "running");
  if (active) return active;
  return STAGES.find((s) => ["failed", "stopped"].includes(shop.stages[s.id].status)) ?? null;
}

/** Stages finished, for a progress count ("3 of 7"). */
export function stagesDone(shop: ShopRun): number {
  return STAGES.filter((s) => shop.stages[s.id].status === "done").length;
}

/** Index of the turn being answered right now, or null. */
export function activeTurnIndex(turns: Turn[]): number | null {
  // The latest one: an earlier turn left "running" by mistake must not hold the highlight.
  for (let i = turns.length - 1; i >= 0; i--) if (turns[i].status === "running") return i;
  return null;
}

/** Whole seconds left of a rate-limit cool-down (0 once it is over). */
export function pauseSecondsLeft(pause: { until: number } | null | undefined, now: number): number {
  return pause ? Math.max(0, Math.ceil(pause.until - now)) : 0;
}

// --- step 6: the evaluator's progress -------------------------------------------------------

export const EVAL_PHASES: { id: EvalPhase; label: string }[] = [
  { id: "upload", label: "Upload conversation" },
  { id: "model", label: "Load model" },
  { id: "judge", label: "LLM judge" },
  { id: "score", label: "Scoring" },
  { id: "export", label: "Save PDF / CSV / JSON" },
];

export interface EvalPhaseStep {
  id: EvalPhase;
  label: string;
  state: "done" | "active" | "pending";
  /** "12/20" for the judge and score phases. */
  count: string | null;
}

/** The phase list for the progress panel: done up to the current phase, which is active. */
export function evalPhaseSteps(progress: EvalProgress): EvalPhaseStep[] {
  const current = EVAL_PHASES.findIndex((p) => p.id === progress.phase);
  return EVAL_PHASES.map((p, i) => {
    const state = i < current || (progress.saved && i === current) ? "done" : i === current ? "active" : "pending";
    const total = progress.total ?? progress.turns;
    let count: string | null = null;
    if (i === current && progress.done !== null && total) count = `${progress.done}/${total}`;
    else if (state === "done" && (p.id === "judge" || p.id === "score") && total) count = `${total}/${total}`;
    return { ...p, state, count };
  });
}

/** One short line for the current phase, e.g. "LLM judge 12/20" (the step card, the shop line). */
export function evalPhaseLabel(progress: EvalProgress): string {
  const step = evalPhaseSteps(progress).find((s) => s.state === "active");
  if (!step) return "Saving results";
  return step.count ? `${step.label} ${step.count}` : step.label;
}

/** Typical length of an evaluation, shown until there is enough progress to estimate. */
export const EVAL_TYPICAL = "usually 5–7 min";

/**
 * Seconds left, from how fast the percentage has moved since it first went above 0; null until
 * it has moved at least 10 points over 20 s (the model loading at the start says little).
 */
export function evalSecondsLeft(progress: EvalProgress, now: number): number | null {
  const { first_at, first_percent, percent, updated } = progress;
  if (first_at === null || first_percent === null || progress.saved) return null;
  const gained = percent - first_percent;
  const took = updated - first_at;
  if (gained < 10 || took < 20 || percent >= 100) return null;
  const left = ((100 - percent) * took) / gained - Math.max(0, now - updated);
  return Math.max(0, Math.round(left));
}

/** Step 6's percentage while the evaluator works, else null (for the shop line and the tab). */
export function evalPercent(shop: ShopRun): number | null {
  const ev = shop.stages.evaluate;
  return shop.status === "running" && ev.status === "running" && ev.progress ? ev.progress.percent : null;
}

/**
 * The browser tab's title, so a run can be followed from another tab:
 * "(62%) …" while evaluating, "(step 5/7) …" on the other steps, "✓ / ✗ …" when finished.
 * With several shops the shop number comes first: "(2/3 · 62%) …".
 */
export function documentTitle(job: Job | null, base: string): string {
  if (!job) return base;
  switch (job.status) {
    case "running": {
      const index = job.shops.findIndex((s) => s.status === "running");
      if (index === -1) return base;
      const shop = job.shops[index];
      const percent = evalPercent(shop);
      const stage = currentStage(shop);
      const where = percent !== null ? `${percent}%` : stage ? `step ${stage.step}/7` : "starting";
      const prefix = job.shops.length > 1 ? `${index + 1}/${job.shops.length} · ${where}` : where;
      return `(${prefix}) ${base}`;
    }
    case "done":
      return `✓ Done · ${base}`;
    case "partial":
      return `⚠ Finished with problems · ${base}`;
    case "failed":
      return `✗ Failed · ${base}`;
    case "stopped":
      return `Stopped · ${base}`;
  }
}

/** The shop to show: the one running, else the last one that started. */
export function defaultShopIndex(job: Job): number {
  const running = job.shops.findIndex((s) => s.status === "running");
  if (running !== -1) return running;
  const started = job.shops.map((s) => s.status !== "queued" && s.status !== "skipped");
  const last = started.lastIndexOf(true);
  return last === -1 ? 0 : last;
}

/** One URL per line (or separated by spaces or commas); blanks and repeats removed. */
export function parseUrls(text: string): string[] {
  return [...new Set(text.split(/[\s,]+/).map((u) => u.trim()).filter(Boolean))];
}

/** Why the "Products per shop" value can't start a run, or null when it can. */
export function maxProductsProblem(value: string): string | null {
  if (value.trim() === "") return "Enter how many products to take from each shop.";
  if (Number(value) === 0) return "Products per shop cannot be 0.";
  return null;
}

/** Why the "Questions to ask" value can't start a run, or null when it can (empty = all). */
export function turnsProblem(value: string): string | null {
  if (value.trim() !== "" && Number(value) === 0) {
    return "Questions to ask cannot be 0. Leave it empty to ask all questions.";
  }
  return null;
}

export function formatPercent(value: number): string {
  return `${(value * 100).toFixed(1)} %`;
}

export function formatDuration(seconds: number): string {
  const total = Math.max(0, Math.round(seconds));
  const minutes = Math.floor(total / 60);
  const rest = total % 60;
  return minutes ? `${minutes} min ${rest} s` : `${rest} s`;
}

/** Seconds a stage took, or has taken so far when it is still running. */
export function stageSeconds(started: number | null, finished: number | null, now: number): number | null {
  if (started === null) return null;
  return (finished ?? now) - started;
}

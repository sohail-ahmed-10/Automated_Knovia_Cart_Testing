// Pure helpers for the pipeline page: the stage list and small calculations on the server's data.

import type { Job, ShopRun, StageDef, StageId, Turn } from "./types";

/** Every shop URL goes through these seven stages, then the next URL starts. */
export const STAGES: StageDef[] = [
  { id: "scrape", step: 1, title: "Scrape", part: "dataset", summary: "Shop website → raw products", output: "raw/products.csv" },
  { id: "format", step: 2, title: "Format", part: "dataset", summary: "Chat app's catalog format", output: "<shop>.csv" },
  { id: "qa", step: 3, title: "Q&A file", part: "dataset", summary: "Questions + correct answers", output: "<shop>_qa.txt" },
  { id: "load", step: 4, title: "Activate catalog", part: "dataset", summary: "Upload and activate in the chat app", output: "active catalog" },
  { id: "chat", step: 5, title: "Chat", part: "test", summary: "Ask every question in the chat UI", output: "conversation.json" },
  { id: "evaluate", step: 6, title: "Evaluate", part: "test", summary: "Evaluator scores each answer", output: "PDF, CSV, JSON" },
  { id: "report", step: 7, title: "Report", part: "test", summary: "Pass rate, compared with last run", output: "summary.json" },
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
  const index = turns.findIndex((t) => t.status === "running");
  return index === -1 ? null : index;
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

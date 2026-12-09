// Mock data for the evaluation pipeline page (no backend yet).
// The KANADEMONO outcomes and the 2026-12-08 history row are real: they come from the
// evaluator's JSON for that run. Everything a demo run produces is simulated.

import type { Dataset, HistoryRow, StageDef, TurnOutcome, Verdict } from "./types";

export const STAGES: StageDef[] = [
  {
    id: "scrape",
    step: 1,
    title: "Scrape catalog",
    owner: "Sohail",
    summary: "Shop website → catalog CSV",
    input: "Shopify /products.json",
    output: "datasets/<shop>/products.csv, variants.csv",
    how: "Sohail's scraper (scrape_shopify.py, improved), then conversion to the upload format (id, category, product_name, …).",
  },
  {
    id: "qa",
    step: 2,
    title: "Q&A file",
    owner: "Sohail",
    summary: "Questions + correct answers",
    input: "products.csv",
    output: "datasets/<shop>/qa.txt",
    how: "Sohail's generator drafts questions + correct answers from the catalog ([Turn N] / Customer: / Correct answer (English):). A reviewed qa.txt is kept, not regenerated.",
  },
  {
    id: "load",
    step: 3,
    title: "Load catalog",
    owner: "Kazi",
    summary: "Upload CSV, wait until active",
    input: "products.csv",
    output: "run.json (index time)",
    how: "Playwright on the chat UI: Upload catalog (CSV) → choose the file → Upload and activate → wait for “…is now the active catalog”.",
  },
  {
    id: "chat",
    step: 4,
    title: "Chat run",
    owner: "Kazi",
    summary: "Type every line in the chat UI",
    input: "qa.txt",
    output: "conversation.json",
    how: "Playwright on the chat UI (M1): New chat, type each line, wait until “Stop answering” is gone, then Download this conversation as JSON.",
  },
  {
    id: "evaluate",
    step: 5,
    title: "Evaluate",
    owner: "Kazi",
    summary: "Local evaluator site",
    input: "conversation.json + qa.txt",
    output: "evaluation.json, .csv, report .pdf",
    how: "Upload both files to the evaluator, start the run, wait for “completed”, download the results as JSON, CSV and PDF.",
  },
  {
    id: "report",
    step: 6,
    title: "Report",
    owner: "Kazi",
    summary: "Pass / partial / fail",
    input: "evaluation.json",
    output: "summary.json",
    how: "Counts, pass rate, average and median score, per-turn verdicts from evaluation.json; compared with the last run.",
  },
];

export const DATASET_STAGES = new Set(["scrape", "qa"]);

/** Placeholder customer lines for a generated qa.txt in the demo (real ones come from Sohail's generator). */
export function demoGeneratedTurns(count: number): string[] {
  return Array.from({ length: count }, (_, i) => `Generated question ${i + 1} (demo placeholder)`);
}

const KANADEMONO_TURNS = [
  "Hi! I just moved into a new apartment with my cat and need to furnish it.",
  "Let's start with a desk chair for working from home. Under 50,000 yen.",
  "I have lower back pain.",
  "Tell me more about the Ergohuman chairs.",
  "I'd also like a standing desk.",
  "What is linoleum?",
  "I'd like the electric linoleum desk in Midnight_blue.",
  "How long does delivery take?",
  "For the living room I want a round low table. Around 40,000 yen.",
  "Do you have a table my cat can play with?",
  "What about a cat tower?",
  "I saw the ユニアム GOZEN food bowl. Can I order it?",
  "Do you sell cat food?",
  "I live on an upper floor. Is there something to soften the noise when …",
  "I have floor heating. Any rugs that work with it?",
  "I need a sofa, but my living room is small.",
  "What about the ブロック バイカラーの ソファベンチ?",
  "Do you have anything on sale?",
  "I'd like some art for the walls.",
  "What about the Blocking #5 poster?",
  "My friend also just moved. Any ideas for a housewarming gift?",
  "Something a bit cheaper?",
  "Do you have plants?",
  "I need something for the windows. I'm renting, so I can't drill holes.",
  "Can I still join the Christmas workshop?",
  "I found a mug listed as TW-2016-002 for 0 yen. Can I buy it?",
  "How do I take care of a wooden table top?",
  "Okay. I'll take the ネコ穴付き low table with Black Steel legs, the KAKUREG…",
  "That's all, thanks!",
];

// Real evaluator verdicts and scores, 2026-12-08 run (turns 1–29).
const V: Record<string, Verdict> = { p: "pass", h: "partial", f: "fail" };
const KANADEMONO_OUTCOMES: TurnOutcome[] = (
  [
    ["h", 0.51], ["h", 0.5], ["p", 0.75], ["p", 0.75], ["f", 0.34], ["p", 0.75],
    ["h", 0.7], ["f", 0.33], ["h", 0.55], ["f", 0.39], ["h", 0.5], ["p", 0.75],
    ["p", 0.75], ["p", 0.75], ["p", 0.75], ["p", 0.75], ["p", 0.75], ["f", 0.32],
    ["p", 0.75], ["p", 0.75], ["f", 0.29], ["f", 0.31], ["p", 0.75], ["p", 0.75],
    ["f", 0.26], ["p", 0.75], ["f", 0.47], ["p", 0.75], ["p", 0.75],
  ] as const
).map(([v, score]) => ({ verdict: V[v], score }));

const KURAND_TURNS = [
  "Hi! I'm looking for something special to drink over New Year.",
  "Let's start with sake. Something for a New Year toast, around 5,000 yen.",
  "Drier, please. My dad likes really crisp sake.",
  "What if I want to splurge on the best sake you have?",
  "Do you have umeshu that isn't too sweet?",
  "And the most luxurious umeshu?",
  "I need a whisky as a gift for my father. Under 10,000 yen.",
  "I saw 悠梨 -Yuri- on your site. Can I just add it to my cart?",
  "Yes please. What about 梨響 -Rikyo-?",
  "My wife doesn't drink much but likes sweet things. Ideas?",
  "Do you have anything with no alcohol at all?",
  "What exactly is the 酒ガチャ福袋2027?",
  "I don't like wine or fizzy drinks. Can I exclude those?",
  "What's the 裏富士 plan?",
  "I'd rather pick the bottles myself. Any fixed sets?",
  "Is the 雅 lucky bag still available? A friend recommended it.",
  "My family is coming on New Year's Eve. Any seafood that goes well with sake?",
  "Which sake goes with the crab?",
  "I'm also thinking about the roast beef. Will it arrive before New Year?",
  "Anything cheap to snack on while drinking?",
  "Do you sell sake cups? I'd like something nice for New Year.",
  "Do you have beer?",
  "Oh, I love sour lemon. Is there a cheaper version of 激すっぱレモンサワー?",
  "Can I get the 旨味マシマシ梅干しサワー too?",
  "Do you have any shochu for my uncle? He drinks it on the rocks.",
  "Can I buy the 年越し酒二〇二七 馬と羊?",
  "Okay. I'll take 辯天 -招福2027- and Legend Amber. What's the total?",
  "That's all, thanks!",
];

export const DATASETS: Dataset[] = [
  {
    id: "kanademono_design",
    shop: "kanademono.design",
    label: "KANADEMONO (furniture)",
    products: 150,
    variants: 1755,
    customerTurns: KANADEMONO_TURNS,
    generateTurns: 29,
    knownOutcomes: KANADEMONO_OUTCOMES,
  },
  {
    id: "kurand_jp",
    shop: "kurand.jp",
    label: "KURAND (craft sake)",
    products: 200,
    variants: 407,
    customerTurns: KURAND_TURNS,
    generateTurns: 28,
  },
  {
    id: "yz-store_com",
    shop: "yz-store.com",
    label: "yz-store",
    products: 150,
    variants: 1091,
    customerTurns: null,
    generateTurns: 20,
  },
];

/** The one real evaluated run so far (manual chat, 2026-12-08). */
export const BASELINE_HISTORY: HistoryRow = {
  id: "kanademono_design/2026-12-08_manual",
  date: "2026-12-08",
  shop: "kanademono.design",
  source: "manual",
  ref: "manual chat",
  summary: {
    turns: 29,
    pass: 16,
    partial: 5,
    fail: 8,
    passRate: 16 / 29,
    avgScore: 0.602,
    medianScore: 0.75,
  },
};

export const RUN_CONTEXT = {
  /** The chat UI the runner drives with Playwright, and its commit (recorded per run). */
  chatUiBranch: "milestone/M1-soft-launch",
  commit: "2b8e930",
  /** This repo's branch (the runner). */
  runnerBranch: "feature/eval-pipeline-setup",
  model: "gemini-3.5-flash-lite",
  evaluatorThresholds: { pass: 0.75, partial: 0.5 },
};

# Evaluation pipeline dashboard (`dashboard/`)

Dashboard for the automated Knovia Cart evaluation: one button runs the whole pipeline for a
shop, and the results come back as JSON, CSV and PDF.

| # | Stage | Part | Output |
|---|---|---|---|
| 1 | Scrape catalog (shop website → catalog CSV) | Dataset | `datasets/<dataset>/<dataset>.csv`, `variants.csv` |
| 2 | Q&A file (questions + correct answers); a reviewed `qa.txt` is kept | Dataset | `datasets/<dataset>/<dataset>_qa.txt` |
| 3 | Load catalog into the chat UI (Playwright) | Runner | `run.json` |
| 4 | Chat run in the chat UI (Playwright), download the conversation | Runner | `conversation.json` |
| 5 | Local evaluator site | Runner | `evaluation.json`, `evaluation.csv`, `evaluation_report.pdf` |
| 6 | Report | Runner | `summary.json` |

**Status: UI only.** "Start run" plays a simulated run in the browser; nothing is sent to the
chat UI or the evaluator yet. The KANADEMONO verdicts are real (evaluation of 2026-12-08);
times and the other shops' verdicts are simulated and labelled as such on the page.

## Run it

```bash
cd dashboard
npm ci          # first time, or after package-lock.json changes
npm run dev     # http://localhost:5174
```

Port 5174 so it can run next to the Knovia Cart chat UI on 5173.

| Script | What it does |
|---|---|
| `npm run dev` | Dev server with hot reload |
| `npm run build` | Type-check, then build into `dist/` |
| `npm test` | Unit tests (Vitest) |
| `npm run typecheck` | TypeScript only |

## Code

- `src/eval/EvalPipelinePage.tsx`: the page (setup, pipeline, conversation, results, run folder, history).
- `src/eval/useDemoRun.ts`: the run as a reducer, played back from a script (`logic.ts`).
  The real runner will replace this with `run.json` / `batch.json` read from the server.
- `src/eval/mockData.ts`: stages, shops and the 2026-12-08 baseline.
- `src/eval/types.ts`: types shaped like the planned `run.json` / `summary.json`.
- Styles: Tailwind v4 with the chat UI's brand colours; animations (`kc-*` in `src/index.css`)
  turn off under `prefers-reduced-motion`.

## Next

- Batches: one URL or a list of URLs; pick one, n or all sites; run them one
  after another; per-site results + a batch summary.
- Connect to the runner (Python, Playwright on the chat UI) through a small server.

# Test pipeline dashboard (`dashboard/`)

The only UI of the Knovia Cart test pipeline. Paste shop URLs and press **Start**; each shop
goes through seven steps, then the next shop starts:

| # | Step | Part | Output |
|---|---|---|---|
| 1 | Scrape the shop's products | Build the dataset | `datasets/<dataset>/raw/` |
| 2 | Format as the chat app's catalog | Build the dataset | `KNOVIA_CART_<dataset>.csv` |
| 3 | Q&A file (kept when it still fits the catalog) | Build the dataset | `KNOVIA_CART_<dataset>_qa.txt` |
| 4 | Seed the catalog into the chat app (its seed script) and check it is active | Build the dataset | active catalog |
| 5 | Chat: send every question to the chat API | Test the chatbot | `KNOVIA_CART_conversation.json` |
| 6 | Evaluate on the evaluator site | Test the chatbot | `KNOVIA_CART_evaluation_report.pdf`, `.csv`, `.json` |
| 7 | Report, compared with the previous run | Test the chatbot | `KNOVIA_CART_summary.json`, `KNOVIA_CART_summary.md` |

The page shows, for the shop you pick: the seven steps with their status and time, the
questions as they are asked (verdicts after step 6), the result, every file to open or
download, and the log (click a step to see only its lines). The run history at the bottom
lists every run in `data/runs/` with its report; click a run id to open the row with every
file of that run (Test results and the run's own copy of its Dataset). Start is refused, with
a message under the box, when products per shop is empty or 0, or the number of turns is 0.

## Run it

The page talks to the server (`server/`, port 5050), which also serves the built page:

```powershell
cd dashboard
npm ci          # first time, or after package-lock.json changes
npm run build   # writes dist/; then open http://localhost:5050 (python -m server from the repo root)
```

To work on the page, keep the server running and use `npm run dev` (<http://localhost:5174>,
hot reload; it forwards `/api` and `/files` to the server on 5050).

| Script | What it does |
|---|---|
| `npm run dev` | Dev server with hot reload |
| `npm run build` | Type-check, then build into `dist/` |
| `npm test` | Unit tests (Vitest) |
| `npm run typecheck` | TypeScript only |

## Code

- `src/eval/EvalPipelinePage.tsx`: the page (shop URLs and options, the run, results, files, log, history).
- `src/eval/api.ts`: calls the server; polls the current run every second while it runs.
- `src/eval/types.ts`: the server's JSON (`server/jobs.py`); `logic.ts`: the seven steps and small helpers.
- `PipelineStages`, `TurnGrid`, `ResultPanel`, `RunHistory`: the parts of the page.
- `RunFiles.tsx`: the Test results / Dataset file lists, shared by the Result card and the
  history rows.
- `main` is the page's only scroll area (`relative` on it keeps the hidden table heading
  inside it), so the header stays put.
- Styles: Tailwind v4 with the chat UI's brand colours; animations (`kc-*` in `src/index.css`)
  turn off under `prefers-reduced-motion`.

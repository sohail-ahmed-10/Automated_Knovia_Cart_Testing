# Automated Knovia Cart Testing

Automated evaluation of the **Knovia Cart** shopping chatbot. You paste shop URLs in the
dashboard and press **Start**. For each shop, one after another, the pipeline:

1. scrapes the shop's products;
2. formats them as a catalog for the chat app (missing values filled with synthetic data);
3. writes a question-and-answer file: customer questions with the correct answers;
4. seeds the catalog into the chat app with the chat app's own seed script and checks it is active;
5. has the customer conversation with the bot through its chat API (module contract v1);
6. sends the conversation to the local evaluator site;
7. returns the evaluator's results as **PDF, CSV and JSON**, plus a short summary compared
   with the previous run.

Then the next URL starts at step 1. Every run keeps its files, so runs can be compared over time.

> **Status (2026-12-10):** both parts are connected. The dashboard runs all seven steps for
> real through a small server (`server/`) and follows each run live: every question's state
> (including rate-limit refusals and cool-downs) and the evaluator's progress. Each run keeps
> its own copy of the dataset it was tested with; the run history lists every file of a run,
> and runs can be deleted. Step 6 rides out short network drops to the evaluator. Every file
> the pipeline saves, sends or downloads starts with `KNOVIA_CART_`. See [Status](#status).

---

## Contents

- [How it works](#how-it-works)
- [Status](#status)
- [Repository layout](#repository-layout)
- [Requirements](#requirements)
- [Quick start](#quick-start)
- [Using the dashboard](#using-the-dashboard)
- [Running the runner](#running-the-runner)
- [Dataset hand-over](#dataset-hand-over)
- [Data and file formats](#data-and-file-formats)
- [Configuration](#configuration)
- [Development workflow](#development-workflow)
- [Data handling rules](#data-handling-rules)
- [Troubleshooting](#troubleshooting)
- [Roadmap](#roadmap)

---

## How it works

```
 dashboard (one page)  ──►  server/  ──►  for each URL, one after another:

            DATASET PART (Automate_upto_catalog/)                    RUNNER (runner/)
  ┌────────────────────────────────────────────────────┐  hand-  ┌──────────────────────────────────────┐
  │ 1 Scrape ─► 2 Format ─► 3 Q&A file ─► 4 Activate   │  over ─►│ 5 Chat ─► 6 Evaluate ─► 7 Report     │ ─► next URL
  │   (Shopify   (catalog     (Gemini or    catalog    │         │  (chat API  (evaluator    (summary,  │
  │   products)   CSV)         offline)     (Cart's    │         │  /v1/chat)   HTTP API)    compared)  │
  │                                         seed script│         │                                      │
  └────────────────────────────────────────────────────┘         └──────────────────────────────────────┘
   data/datasets/<dataset>/ + active catalog                       data/runs/<dataset>/<run_id>/
```

| # | Stage | Part | Input | Output |
|---|---|---|---|---|
| 1 | **Scrape**: the shop's `/products.json` (`data scraping/scrape_shopify.py`) | Dataset | shop URL | `raw/<store>/KNOVIA_CART_products.csv`, `KNOVIA_CART_variants.csv` |
| 2 | **Format**: the chat app's catalog upload format; missing values filled with synthetic data | Dataset | raw `KNOVIA_CART_products.csv` | `KNOVIA_CART_<dataset>.csv` |
| 3 | **Q&A file**: 15–20 customer questions with the correct answers, checked against the catalog. An existing file that still fits the catalog is kept (it may be reviewed, and runs compare only with the same answer key) | Dataset | `KNOVIA_CART_<dataset>.csv` | `KNOVIA_CART_<dataset>_qa.txt` |
| 4 | **Activate catalog**: run the chat app repo's `scripts/seed_catalog.py --file KNOVIA_CART_<dataset>.csv` (new index, alias swap), then check `GET /v1/categories` lists it | Dataset | `KNOVIA_CART_<dataset>.csv` | active catalog in the chat app |
| 5 | **Chat**: send every customer line to `POST /v1/chat` in one conversation, time each answer, save the conversation | Runner | `KNOVIA_CART_<dataset>_qa.txt` | `KNOVIA_CART_conversation.json` |
| 6 | **Evaluate**: send the conversation and the Q&A file (as the answer key) to the evaluator through its HTTP API, wait, download its results | Runner | `KNOVIA_CART_conversation.json`, `KNOVIA_CART_<dataset>_qa.txt` | `KNOVIA_CART_evaluation.json`, `KNOVIA_CART_evaluation.csv`, `KNOVIA_CART_evaluation_report.pdf` |
| 7 | **Report**: pass / partial / fail, pass rate, average and median score, seconds per turn, the turns to look at with the judge's reason, compared with the previous run | Runner | `KNOVIA_CART_run.json`, `KNOVIA_CART_evaluation.json` | `KNOVIA_CART_summary.json`, `KNOVIA_CART_summary.md` |

`server/` runs steps 1–4 by calling the dataset part's functions, then steps 5–7 by starting
the runner (`python -m runner run <dataset> --from chat`). The runner's own `KNOVIA_CART_run.json` keeps
its six stage ids (`scrape`, `qa`, `load` are recorded as handed over; `chat`, `evaluate`,
`report` are the ones it runs).

Design decisions:

- **Tests go through the chat app's API.** Step 5 calls `POST /v1/chat` with the module
  contract v1 body, as Knovia core does; step 4 seeds the catalog with the chat app's own
  `scripts/seed_catalog.py`. The chat app's test web UI (`ui/web`) no longer matches its
  backend since contract v1 (9 Dec), so nothing here depends on it. The runner writes the
  conversation in the format the evaluator accepts.
- **Files, not a database.** Every run is a folder of plain files (`KNOVIA_CART_run.json`,
  `KNOVIA_CART_conversation.json`, the evaluator's results). They're easy to open, compare and archive.
- **Shops run one after another.** The chat app has one active catalog, and loading the
  next shop (step 4) replaces it. Running one shop at a time also keeps within the LLM's rate limits. A failed
  shop is recorded and the batch goes on to the next one.
- **Every run records what it tested:** the chat app's URL, model and active catalog,
  the runner's commit, the options used, and timings per stage and per turn.

---

## Status

| Part | State |
|---|---|
| `dashboard/`: the only UI: shop URLs, Start / Stop, the 7 steps per shop, live questions, evaluation progress, result, files, log, run history (rows open to every file of the run) | ✅ connected to the server; no simulated data; 24 tests. See [Using the dashboard](#using-the-dashboard) |
| `server/`: runs every URL through steps 1–7, one shop after another; a failed shop doesn't stop the next; follows the runner live; keeps a copy of each run's dataset; deletes runs from the history | ✅ built, 29 tests; tested on the real chat app 2026-12-09 (kurand.jp, yz-store end to end; a non-Shopify URL fails cleanly at step 1) |
| Steps 1–4: dataset part (`Automate_upto_catalog/`: scraper, formatter, Q&A generator, catalog seeding) | ✅ built; step 4 runs the chat app repo's seed script (`KC_CART_REPO`) and checks the catalog through the API |
| `runner/`: command line, Q&A file reader, run folder, `KNOVIA_CART_run.json`, active-catalog check, rerun of steps 6 and 7, `rename-files` | ✅ built, 73 tests |
| Step 5: Chat (chat API, contract v1) | ✅ built; calls `POST /v1/chat` directly (until 14 Dec it typed in the chat UI with Playwright); pacing for the chat app's rate limit, refused turns marked `rate_limited`, tokens per turn recorded |
| Step 6: Evaluate (evaluator HTTP API) | ✅ built; first full automatic run 2026-12-09 (29 turns, 58.6% pass); uploads named `KNOVIA_CART_<dataset>_<run_id>_conversation.json` so they can be told apart on the evaluator; rides out short network drops (see [Step 6 and network drops](#step-6-and-network-drops)) |
| Step 7: Report | ✅ built; `KNOVIA_CART_summary.json` + `KNOVIA_CART_summary.md`, compared with the previous run |
| Results site shared by link on the LAN | ⏳ planned (see [Roadmap](#roadmap)); today the server listens on this PC only |

---

## Repository layout

```
Automated_Knovia_Cart_Testing/
├── README.md                 this file
├── requirements.txt          Python packages for everything (server, dataset part, runner)
├── .gitignore                keeps data/, venvs, node_modules, build output, .env files out of Git
├── dashboard/                React + Vite + Tailwind web page: the only UI
│   ├── README.md
│   └── src/eval/             the pipeline page, its API client and tests
├── server/                   Flask app on 127.0.0.1:5050: the dashboard's API and the built dashboard
│   ├── app.py                /api/status, /api/jobs, /api/runs (list, delete), /files/...
│   ├── jobs.py               runs each URL through steps 1–7, follows the runner's progress, deletes runs
│   ├── config.py             paths, settings from the two .env files
│   └── tests/                job loop tests (fake dataset part, fake runner)
├── Automate_upto_catalog/    the dataset part (steps 1–4)
│   ├── data scraping/        scrape_shopify.py
│   └── pipeline_app/         formatter, Q&A generator (Gemini or offline), catalog seeding (chat app's seed script)
├── runner/                   Python package: the conversation runner (steps 5–7)
│   ├── README.md
│   ├── pyproject.toml
│   ├── src/runner/
│   │   ├── __main__.py       command line (python -m runner ...)
│   │   ├── config.py         settings from environment variables
│   │   ├── paths.py          data/ folder layout, run ids
│   │   ├── qa.py             Q&A file reader, --turns selection
│   │   ├── run_record.py     KNOVIA_CART_run.json (written after every change)
│   │   ├── chat_api.py       read-only checks on the chat app (/health, /v1/categories)
│   │   ├── pipeline.py       runs the stages in order, records success / failure
│   │   ├── errors.py
│   │   ├── evaluator_api.py  client for the evaluator's HTTP API
│   │   ├── pacing.py         keeps sends under the chat app's rate limit
│   │   └── stages/           chat_run, evaluate, report
│   └── tests/
└── data/                     git-ignored: datasets and run results (created locally)
    ├── datasets/<dataset>/     KNOVIA_CART_<dataset>.csv, KNOVIA_CART_<dataset>_qa.txt, raw/ (from the dataset part)
    └── runs/<shop>/<run_id>/   one run's files, and dataset/: the dataset it was tested with
```

---

## Requirements

| Tool | Version | Used by |
|---|---|---|
| Python | 3.12 or newer (developed on 3.12 and 3.14) | server, dataset part, runner |
| Node.js + npm | Node 20 or newer | dashboard |
| **Knovia Cart chat app** | branch `milestone/M1-soft-launch` of the chatbot repo, cloned on this PC (`KC_CART_REPO`) | steps 4–5 |
| Knovia Chatbot Evaluator | on the team's LAN (address in `runner/.env`) | step 6 |

The chat app is a separate repository and runs on its own:

| Service | URL | Start (from the chatbot repo, Windows) |
|---|---|---|
| OpenSearch + Redis (Docker) | `http://localhost:9200` | `.\scripts\stack.ps1 up` |
| API (FastAPI) | `http://localhost:8000` | `.\scripts\dev.ps1 run` (sets the local dev tenant) |

Its web UI (`ui/web`) is not needed. Step 4 runs `scripts/seed_catalog.py` with the chat app
repo's own `.venv` (`.\scripts\dev.ps1 setup` once), so the catalog goes to the tenant and
OpenSearch that the running chat app reads.

It needs a working LLM key in its own `.env`. Check it with
`http://localhost:8000/health`: `"model": {"ready": true}`.

---

## Quick start

All commands are Windows PowerShell, run from the repository root unless a `cd` says
otherwise.

### 1. Set up (once)

```powershell
python -m pip install -r requirements.txt        # server, dataset part and runner (installs runner/ in editable mode)
cd dashboard; npm ci; npm run build; cd ..       # builds the page the server shows (again after dashboard changes)
```

A virtual environment works too (`py -3.12 -m venv .venv`, then use `.\.venv\Scripts\python.exe`).

### 2. Settings

Two `.env` files, both git-ignored. Copy each `.env.example` next to it and fill it in:

| File | Setting | Without it |
|---|---|---|
| `Automate_upto_catalog/.env` | `GEMINI_API_KEY` (free tier works), `GEMINI_MODEL` | Q&A files come from the offline generator |
| `runner/.env` | `KC_EVALUATOR_URL=http://<evaluator-host>:8090` | runs stop after step 5 (Chat) |

They are read again on every run: no restart needed after editing them.

### 3. Run

Start the chat app (see [Requirements](#requirements)), then:

```powershell
python -m server
```

Open <http://localhost:5050>, paste shop URLs, press **Start**. The chips at the top say
whether the chat app, Gemini and the evaluator are ready. Keep the terminal open: **Ctrl+C**
stops the server, and with it a run that is going.

**Working on the dashboard:** keep `python -m server` running and use `cd dashboard; npm run dev`
(<http://localhost:5174>, hot reload; it forwards `/api` and `/files` to the server).

### After pulling or changing code

| What changed | What to do |
|---|---|
| `server/` | Restart the server (Ctrl+C, `python -m server`), **when no run is going**. Until then the page may call routes the running server doesn't have yet (for example `405 METHOD NOT ALLOWED`). |
| `dashboard/` | `cd dashboard; npm run build`, then reload the page with **Ctrl+F5**. No restart needed: the server reads the built files on every request. |
| `runner/` | Nothing: the server starts a new runner process for every shop. |
| `Automate_upto_catalog/` | Restart the server (it imports the dataset part). |
| `.env` files | Nothing: they are read again on every run. |

### 4. Tests

```powershell
python -m pytest server/tests                       # 29 tests: job loop, live progress, dataset copy, deleting runs
cd runner; python -m pytest; cd ..                  # 73 tests: the runner (incl. evaluator network drops)
cd dashboard; npm run typecheck; npm test; cd ..    # 24 tests: the page's helpers
```

None of them use the real chat app, Gemini or the evaluator: fakes stand in for them.

---

## Using the dashboard

| Part of the page | What it shows |
|---|---|
| Chips at the top | Chat app (active catalog size), Q&A generator (Gemini or offline), evaluator. The evaluator chip links to the evaluator's own site. |
| **Test shops** | Shop URLs (one per line), max products, number of turns, show the browser, write a new Q&A file; **Start** / **Stop**. Start is refused, with a red message under the box, when products per shop is empty or 0, or the number of turns is 0 (empty = all turns). |
| Pipeline | The 7 steps of the selected shop: status, time, output. During step 6 its card shows the evaluator's phase ("LLM judge 12/20") and a progress bar. |
| **Conversation** | One cell per question: waiting → answering → answered → pass / partial / fail after the evaluation. Amber = **not tested** (refused by a rate limit, no answer in time, or not sent). After a rate-limit refusal an amber note counts down the 60 s cool-down and shows the new pace. |
| **Result** | During step 6: the evaluator's progress (percentage, phases, time elapsed and about how long is left, a link to the evaluator run). Then pass rate, verdicts and the comparison with the previous run, with the run's files: **Test results** (evaluation PDF / CSV / JSON, summary, conversation, answer key, log) and **Dataset** (catalog CSV, Q&A file, raw scrape), each to open or download. |
| Log | The runner's and the dataset part's log lines, per step. |
| **Run history** | Every run in `data/runs/`, newest first, with its PDF / CSV / JSON. Click the run id (chevron) to open the row: the same Test results / Dataset lists as the Result card, from the run's own folder, so they are still there after a reload or a server restart. Runs made before 2026-12-10 have no dataset copy and say so. The trash icon deletes a run folder after a confirmation (not the run that is going). |
| Downloads | Named `KNOVIA_CART_<name>`; a run's files also carry the dataset and run id, e.g. `KNOVIA_CART_ippodo-tea_2026-12-10_075804_conversation.json`. |
| Browser tab | Follows the run: `(step 5/7)`, `(62%)` while evaluating, `(2/3 · 62%)` with several shops, `✓ Done` / `✗ Failed` at the end. |

**Deleting a run** removes its whole folder (conversation, evaluation files, summary, log and
its dataset copy) and can't be undone (it doesn't go to the Recycle Bin); the evaluator keeps its own copy of the upload. The next run of that dataset
is then compared with the latest run that is left. If a file of the run is open in another
program (a PDF viewer, Excel), the delete is refused and the run stays complete.

---

## Running the runner

The dashboard starts the runner for you. On its own, from `runner/`, it reruns or checks a
shop whose dataset is ready and whose catalog is active (for example a dry run:
`python -m runner run kurand --from chat --dry-run`).

```
python -m runner run <shop> [--from chat|evaluate|report] [--run RUN_ID] [--turns SPEC] [--headed] [--dry-run]
python -m runner list
python -m runner rename-files   # once: files saved before the KNOVIA_CART_ prefix get it (datasets, runs, runs' dataset copies)
```

| Option | Meaning |
|---|---|
| `--from chat` | Default. Start at step 5 (Chat) with the catalog the dataset part left active, then evaluate. The run records the active catalog (size, categories). **The runner can't check that this catalog matches the Q&A file**, so check it yourself in the log. |
| `--from evaluate --run 2026-12-09_105208` | Evaluate an existing run's `KNOVIA_CART_conversation.json` again, then write its report (same folder; `KNOVIA_CART_run.json` notes the rerun). |
| `--from report --run 2026-12-09_120424` | Write an existing run's `KNOVIA_CART_summary.json` / `KNOVIA_CART_summary.md` again. Reads files only: no chat app, no evaluator. |
| `--turns 1-5` | Send only these turns. `1,3,7-9` also works. Default: all. Use a few turns to test the setup before a full run. |
| `--headed` | No effect since the chat step calls the API (no browser); kept so old commands still run. |
| `--dry-run` | Check the inputs and create the run record, then stop. |

Exit codes: `0` success, `1` the run failed (see `KNOVIA_CART_run.json` → `error`), `2` bad input
(missing file, Q&A file format error, bad option).

Example output of a dry run:

```
run kanademono/2026-12-09_101718: 29 of 29 turns, from stage 'chat'
active catalog: 150 products (LOW TABLE, TABLEWARE, Table, NEKODAMONO, ART, ...)
check that this catalog matches qa.txt: the runner cannot tell
  turn  1: Hi! I just moved into a new apartment with my cat and need to furnish it.
  ...
OK: dry run: 29 turns, nothing sent
run folder: ...\data\runs\kanademono\2026-12-09_101718
```

More detail: [runner/README.md](runner/README.md).

---

## Dataset hand-over

This section is the contract between the **dataset part** (steps 1–4: scrape, format, Q&A file,
activate catalog) and the **runner** (steps 5–7: chat, evaluate, report). Output that
follows it can be used by the runner with no other changes.

### What the dataset part delivers

| # | Deliverable | Where / how | Rule |
|---|---|---|---|
| 1 | Catalog | `data/datasets/<dataset>/KNOVIA_CART_<dataset>.csv` | the chat app's catalog upload format |
| 2 | Q&A file | `data/datasets/<dataset>/KNOVIA_CART_<dataset>_qa.txt` | the format in [Data and file formats](#data-and-file-formats) |
| 3 | Active catalog | in the chat app (API on `:8000`) | the catalog from (1) is seeded, indexed and **active** before a run starts |

- `<dataset>` is the folder name: lower-case letters, digits, `-` and `_`, e.g. `kanademono`.
- The files are named `KNOVIA_CART_` + the folder name. Other names (`qa.txt`, `kanademono.csv`
  without the prefix, `KNOVIA_CART_Kanademono.csv`) are **not read**; `python -m runner rename-files`
  renames files saved before the prefix.
- `data/` is git-ignored: datasets are internal and are never committed.

```
data/datasets/kanademono/
├── KNOVIA_CART_kanademono.csv
└── KNOVIA_CART_kanademono_qa.txt
```

### What the runner does with it

| Deliverable | Runner | If it is wrong or missing |
|---|---|---|
| `KNOVIA_CART_<dataset>_qa.txt` | reads every turn, sends the `Customer:` lines to the chat API, sends the file to the evaluator as the answer key | the run stops before anything is sent; the error names the file and line |
| `KNOVIA_CART_<dataset>.csv` | only notes whether it exists (stage 1 `ready` / `missing` in `KNOVIA_CART_run.json`) | nothing; the run goes on |
| Active catalog | asks the chat app's API which catalog is active, records its size and categories in `KNOVIA_CART_run.json` | no active catalog → the run fails before chatting |

### Checklist before handing over

1. `data/datasets/<dataset>/KNOVIA_CART_<dataset>.csv` exists.
2. `data/datasets/<dataset>/KNOVIA_CART_<dataset>_qa.txt` exists: turns numbered `[Turn 1]`, `[Turn 2]`, …
   with no gaps, each with a `Customer:` line and an indented `Correct answer (English):` block.
3. The catalog is seeded in the chat app and active.
4. The self-check below passes.

### Self-check (no chatting, no LLM calls)

With the chat app running:

```powershell
cd runner
.\.venv\Scripts\python.exe -m runner run <dataset> --dry-run
```

It reads the Q&A file, checks the active catalog and creates a run folder with `KNOVIA_CART_run.json`,
without sending a message. `OK: dry run: N turns, nothing sent` means the hand-over works.
A Q&A error names the line, for example `KNOVIA_CART_kanademono_qa.txt:14: expected [Turn 3], found [Turn 4]`.

### How the server connects the two parts

- **One button runs everything:** `server/jobs.py` calls the dataset part's functions for steps
  1–4 (`pipeline_app/pipeline.py`), then starts `python -m runner run <dataset> --from chat`
  for steps 5–7 and follows its output line by line: stages, each question and how it
  ended (answered, rate-limited, timed out, not sent), rate-limit cool-downs, and the
  evaluator's progress. At the start of each question the finished questions are also read
  from the runner's `KNOVIA_CART_run.json`, so a missed line is corrected one question later (the runner
  retries its save if Windows reports the file busy). `KNOVIA_CART_summary.json` is read once the runner
  has finished.
- **Catalog and Q&A file match:** both come from the same run's step 2. Step 4 checks that
  the chat app reports as many active products as the CSV has, and warns in the log if not.
- **Reviewed Q&A files:** step 3 keeps an existing `KNOVIA_CART_<dataset>_qa.txt` as long as it still fits
  the catalog (every product code, name and price checked), so a reviewed file is never
  overwritten by accident and runs stay comparable. **Write a new Q&A file** in the dashboard
  forces a new one; the old file is kept as `KNOVIA_CART_<dataset>_qa.<time>.bak.txt`.

---

## Data and file formats

### `KNOVIA_CART_<dataset>_qa.txt` (input, from step 3)

One block per turn, numbered from 1 with no gaps. The runner types the `Customer:`
line, and the evaluator compares the bot's answer with the correct answer.

```
[Turn 1]
Customer: Hi! I just moved into a new apartment with my cat and need to furnish it.

Correct answer (English):
    Welcome! We carry made-to-order tables, desk chairs, rugs ...
    Prices start at 390 JPY. What would you like to start with?

[Turn 2]
Customer: Let's start with a desk chair for working from home. Under 50,000 yen.

Correct answer (English):
    Here are some desk chairs under 50,000 JPY:
    - ...
```

- Windows (`CRLF`) or Unix line endings, UTF-8, with or without a BOM.
- The answer block is indented. The indent is removed, and line breaks are kept.
- Errors name the file and line, for example `KNOVIA_CART_kanademono_qa.txt:14: expected [Turn 3], found [Turn 4]`.

### `KNOVIA_CART_<dataset>.csv` (input, from step 2)

The chat app's catalog upload format. The chat app checks it on upload.

### Run folder (output)

```
data/runs/<shop>/<run_id>/         run_id = YYYY-MM-DD_HHMMSS (a second run in the same second gets -2)
├── KNOVIA_CART_run.json                       the run record (below), rewritten after every change
├── KNOVIA_CART_run.log                        timestamped log
├── KNOVIA_CART_conversation.json              step 5: the conversation, in the evaluator's format
├── KNOVIA_CART_evaluation.json / .csv         step 6: from the evaluator
├── KNOVIA_CART_evaluation_report.pdf          step 6: from the evaluator
├── KNOVIA_CART_answer_key.txt                 step 6: the answer key sent to the evaluator
│                                  (on the evaluator both files are named KNOVIA_CART_<dataset>_<run_id>_conversation.json
│                                   and KNOVIA_CART_<dataset>_<run_id>_answer_key.txt; KNOVIA_CART_run.json → uploaded_as)
├── KNOVIA_CART_summary.json                   step 7: the run's summary (below), for the dashboard
├── KNOVIA_CART_summary.md                     step 7: the same, for people to read
└── dataset/                                   the dataset this run used, copied by the server after the run
    ├── KNOVIA_CART_<shop>.csv, KNOVIA_CART_<shop>_qa.txt
    ├── raw/KNOVIA_CART_products.csv, raw/KNOVIA_CART_variants.csv
```

`data/datasets/<shop>/` is overwritten by the next scrape of the same shop; `dataset/` keeps
what this run was tested with. Runs made before 2026-12-10 have no `dataset/` folder.

### `KNOVIA_CART_summary.json` (step 7)

One file per run, written after step 6 (or again with `--from report --run <run_id>`).
`KNOVIA_CART_summary.md` has the same content as a page to read.

```jsonc
{
  "schema_version": 1, "dataset": "kanademono", "run_id": "2026-12-09_120424",
  "stages":     { "chat": { "status": "done", "duration_s": 609.2 }, "evaluate": { ... } },
  "chat":       { "turns": 29, "answered": 29, "rate_limited": 0, "timeout": 0, "failed": 0,
                  "seconds": { "mean": 9.84, "median": 9.08, "max": 27.65 } },
  "evaluation": { "evaluator_run_id": "6c3d611c26d2", "turns": 29, "pass": 17, "partial": 10, "fail": 2,
                  "pass_rate": 0.5862, "avg_score": 0.643, "median_score": 0.75, "flow_score": 0.8983 },
  "turns":      [ { "number": 8, "customer": "How long does delivery take?", "chat_status": "answered",
                    "seconds": 4.0, "verdict": "fail", "score": 0.32, "reason": "The chatbot stated ...",
                    "gates": ["contradiction", "judge:incorrect"] }, ... ],
  "look_at":    [ ...the fail and partial turns, same fields... ],
  "comparison": { "run_id": "2026-12-09_105208", "pass_rate_before": 0.5172, "pass_rate_change": 0.069,
                  "better": [ { "number": 21, "before": "fail", "now": "pass" }, ... ], "worse": [ ... ],
                  "net_steps": 6, "trend": "better", "still_failing": [8, 18] }
}
```

- `number` is the turn's number in the Q&A file (also for a `--turns` run).
- `reason` is the evaluator's LLM judge's reason, cut to 300 characters (full text in `KNOVIA_CART_evaluation.json`).
- **Comparison:** with the latest earlier run of the same dataset that used the same
  answer key (`KNOVIA_CART_answer_key.txt` byte for byte); `null` when there is none. Each verdict step
  counts (fail → partial = +1, fail → pass = +2). `trend` is `same`, `within noise`
  (net within ±3: the evaluator's judge alone flips 1–3 verdicts on the same
  conversation), `better` or `worse`.

### `KNOVIA_CART_run.json`

The dashboard reads this file. Its stage ids and status values are the same as in
`dashboard/src/eval/types.ts`.

```json
{
  "schema_version": 1,
  "shop": "kanademono",
  "run_id": "2026-12-09_101718",
  "status": "dry_run",
  "started_at": "2026-12-09T10:17:18+06:00",
  "finished_at": "2026-12-09T10:17:18+06:00",
  "error": null,
  "options": { "start_from": "chat", "turns": "all", "headed": false, "dry_run": true },
  "context": {
    "runner_version": "0.1.0", "runner_commit": "a775186", "python": "3.14.10",
    "chat_ui_url": "http://localhost:5173", "api_url": "http://localhost:8000",
    "evaluator_url": null, "turn_timeout_s": 120.0, "turn_gap_s": 4.0,
    "active_catalog": {
      "model": "gemini-3.5-flash-lite", "model_ready": true, "catalog_active": true,
      "total_products": 150,
      "categories": [ { "category": "LOW TABLE", "products": 50 } ]
    }
  },
  "stages": {
    "scrape":   { "status": "missing" },
    "qa":       { "status": "ready", "note": "29 turns in KNOVIA_CART_kanademono_qa.txt" },
    "load":     { "status": "skipped", "note": "skipped (--from chat)" },
    "chat":     { "status": "pending" },
    "evaluate": { "status": "pending" },
    "report":   { "status": "pending" }
  },
  "turns": [
    { "number": 1, "customer": "Hi! I just moved into ...", "status": "pending", "seconds": null, "error": null }
  ]
}
```

(Shortened. Every stage also has `started_at`, `finished_at`, `duration_s`, `outputs`,
`error` and `details`.)

| Field | Values |
|---|---|
| `status` (run) | `running`, `completed`, `failed`, `stopped`, `dry_run` |
| `stages.*.status` | `ready` / `missing` (dataset stages), `pending`, `running`, `done`, `failed`, `skipped` |
| `turns.*.status` | `pending`, `running`, `answered`, `rate_limited` (refused by a rate limit: not tested), `timeout`, `failed` |

---

## Configuration

The runner reads environment variables. The defaults fit a local setup.

| Variable | Default | Meaning |
|---|---|---|
| `KC_API_URL` | `http://localhost:8000` | chat app API: `/health`, `/v1/categories`, `/v1/chat` |
| `KC_CART_REPO` | none | the chat app repo's folder; step 4 runs its `scripts/seed_catalog.py` (dashboard only) |
| `KC_TENANT_ID` | none | sent as `X-Knovia-Tenant-Id`; leave it out locally (the chat app's dev tenant is used) |
| `KC_CHAT_UI_URL` | `http://localhost:5173` | no longer used by the steps (kept for old settings files) |
| `KC_EVALUATOR_URL` | none | the evaluator, e.g. `http://<host>:8090` (put it in `runner/.env`) |
| `KC_EVAL_TIMEOUT_S` | `1200` | longest wait for an evaluation |
| `KC_EVAL_POLL_S` | `5` | how often to ask the evaluator for progress |
| `KC_EVAL_CONNECT_TIMEOUT_S` | `5` | longest wait for a connection to the evaluator to open (a live one connects in milliseconds) |
| `KC_EVAL_RETRY_WINDOW_S` | `120` | how long to keep retrying a safe evaluator call that fails on the network or with a 5xx |
| `KC_DATA_DIR` | `<repo>/data` | datasets and runs |
| `KC_TURN_TIMEOUT_S` | `120` | longest wait for one answer |
| `KC_TURN_GAP_S` | `4` | shortest pause between turns |
| `KC_MAX_TURNS_PER_MIN` | `5` | most lines sent in any rolling 60 s (the chat app refuses a 7th within 60 s); `0` = no limit |
| `KC_RATE_LIMIT_COOLDOWN_S` | `60` | wait after a rate-limited answer before the next line (the runner also slows down by one line per minute) |

Example for one PowerShell window:

```powershell
$env:KC_TURN_GAP_S = "6"
.\.venv\Scripts\python.exe -m runner run kanademono --from chat --turns 1-5
```

Secrets don't belong in this repo. The runner needs none: the LLM key lives in the
chat app's own `.env`.

### Step 6 and network drops

The evaluator is another machine on the LAN, and it can drop off for a while (asleep, new
IP, route between subnets down). Step 6 handles that like this:

| Call | On a network error or 5xx |
|---|---|
| Health check, JSON / CSV / PDF downloads | Tried again after 2, 4, 8, 16, then every 30 s (±20 %), for up to `KC_EVAL_RETRY_WINDOW_S` (120 s) |
| Progress checks while the evaluator grades | Tried again the same way until the evaluation deadline (`KC_EVAL_TIMEOUT_S`): the evaluator keeps working while we can't reach it |
| Upload, answer key, start | **Sent once.** A repeat could make a second upload or evaluation on the evaluator, so the step fails instead |
| 4xx, an answer that isn't JSON | Not retried: asking again gives the same answer |

A dead connection is noticed after `KC_EVAL_CONNECT_TIMEOUT_S` (5 s) instead of the ~21 s
Windows waits on its own. The log shows each try (`evaluator not reachable (health check,
try 2): …; trying again in 4 s, 114 s left`) and `evaluator reachable again …`. A longer
outage still fails the step; the conversation is kept, so
`python -m runner run <shop> --from evaluate --run <run_id>` evaluates it later.

---

## Development workflow

- **Branches:** branch from an up-to-date `main` (`feature/<short-name>` or
  `fix/<short-name>`, without task IDs) and merge into `main` through pull requests.
  `server/` and `Automate_upto_catalog/` are shared code: tell their author about changes.
- **Staging:** stage files by name (`git add path/to/file`), never `git add .`, and check
  `git diff --cached --stat` before committing.
- **Commit messages:** [Conventional Commits](https://www.conventionalcommits.org/) with a
  scope, for example `feat(runner): ...` or `fix(dashboard): ...`. In Windows
  PowerShell 5.1, keep double quotes out of `git commit -m` messages, or use
  `git commit -F <file>` (see [Troubleshooting](#troubleshooting)).
- **Checks before a commit:**

  ```powershell
  python -m pytest server/tests
  cd dashboard; npm run typecheck; npm test; cd ..
  cd runner;    .\.venv\Scripts\python.exe -m pytest; cd ..
  ```

- **`KNOVIA_CART_run.json` is the contract** between the runner and the dashboard. If a field
  changes, update `runner/src/runner/run_record.py` and `dashboard/src/eval/types.ts`
  together, and raise `schema_version` for breaking changes.
- **The runner's log lines are a contract too:** `server/jobs.py` (`_RunnerOutput`) reads
  lines such as `turn N/M (qa turn K): …`, `  answered in X s`, `  refused by a rate limit…`,
  `  cooling down N s…` and `  evaluator: running 62% …`. If you change one in
  `runner/src/runner/stages/`, change the pattern in `server/jobs.py` and its test. Step 6's
  retry lines (`evaluator not reachable …`) deliberately don't start with `  evaluator:`, so
  the dashboard doesn't read them as progress.
- **Adding a stage:** put the function in `runner/src/runner/stages/` (it receives a
  `RunContext` and returns details for `KNOVIA_CART_run.json`), then register it in
  `stages/__init__.py`. Raise `StageFailed("reason")` for an expected failure. The pipeline
  records it and stops the run.

---

## Data handling rules

- **`data/` is never committed.** It's in `.gitignore`. Scraped catalogs, Q&A files,
  conversations and evaluation results stay on the machine that made them.
- **Scraped shop data belongs to other companies.** It's used for internal testing only.
  Don't publish it, share it outside the team, or put it in issues, pull requests or test
  fixtures.
- **Test fixtures are made up.** `runner/tests/fixtures/` holds small invented examples,
  never real shop data.
- **The results site is LAN only.** Anyone with its link can read the conversations and
  results, like the evaluator's link. Share the link inside the team only, and never
  expose it to the internet (no tunnel, no port forwarding).
- **No secrets in Git:** `.env` files are ignored, and only an `.env.example` may be committed.

---

## Troubleshooting

| Problem | Cause and fix |
|---|---|
| `Activate.ps1 cannot be loaded because running scripts is disabled` (also `npm.ps1`) | PowerShell's script policy. Use `.\.venv\Scripts\python.exe ...` (or `npm.cmd ...`) directly, or allow scripts for the window: `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass`. Permanent: `Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned`. |
| `No module named runner` / `No module named pytest` | The system Python ran instead of the venv. Activate the venv or call `.\.venv\Scripts\python.exe`. |
| `Port 5174 is already in use` | An old dev server is still running. Close its terminal, or find it with `Get-NetTCPConnection -LocalPort 5174` and stop its process. |
| `chat API not reachable at http://localhost:8000` | The chat app's API isn't running, or runs on another port (set `KC_API_URL`). |
| `no catalog is active in the chat app` | Step 4 (Activate catalog) hasn't run or failed: see its log in the dashboard. |
| `no evaluator address: set KC_EVALUATOR_URL` | Copy `runner/.env.example` to `runner/.env` and fill in the evaluator's address. |
| `evaluator not reachable (…, try n) … trying again` in the log | A network drop to the evaluator: step 6 retries by itself (see [Step 6 and network drops](#step-6-and-network-drops)). Nothing to do unless it gives up. |
| `evaluator (...): ... failed (gave up after N tries)` | The evaluator stayed unreachable for the whole retry window: the machine is off, asleep or has a new address. Check `http://<host>:8090/api/health` and `KC_EVALUATOR_URL`, then `python -m runner run <shop> --from evaluate --run <run_id>` (the conversation is kept). |
| `evaluator (...): POST /api/upload ... failed` | Uploads aren't retried (a repeat could upload twice). Check the evaluator's upload list before rerunning with `--from evaluate`. |
| Run history empty, or the dataset part can't find its files, after updating | Files saved before the `KNOVIA_CART_` prefix: run `python -m runner rename-files` once (safe to repeat), then restart the server. |
| `git commit -m $msg` fails with `pathspec ... did not match` | Windows PowerShell 5.1 breaks double quotes inside a native command's argument. Remove them from the message, or write it to a file and use `git commit -F <file>`. |
| `LF will be replaced by CRLF` on `git add` | Harmless Windows line-ending notice (`core.autocrlf`). |
| Answers like "Please wait a moment before sending another message." or "The AI provider is rate limiting requests" | A rate limit: the chat app allows 6 messages per 60 s, and the AI provider has its own limit. The runner paces itself (`KC_MAX_TURNS_PER_MIN`, default 5), marks refused turns `rate_limited`, waits 60 s and slows down by one line per minute. **On a free AI key** each chat turn makes several AI calls, so start with `$env:KC_MAX_TURNS_PER_MIN = "2"`. If every turn is refused, the key's daily quota is probably used up: try again after it resets. |
| Japanese text shows as `?` in an old console | The runner prints UTF-8. Use Windows Terminal or the VS Code terminal. |
| `405 METHOD NOT ALLOWED` (for example on **Delete**), or a new feature doesn't show | The running server is older than the page. Restart it when no run is going (see [After pulling or changing code](#after-pulling-or-changing-code)) and reload with Ctrl+F5. |
| Delete says a file "may be open in another program" | Close the run's PDF / CSV / JSON in its viewer or editor and delete again. Nothing was deleted. |
| `python -m server` returns to the prompt straight away | Check `$LASTEXITCODE` and the lines above the prompt. Port 5050 may be taken by another server: `Get-NetTCPConnection -LocalPort 5050`. |
| A question stays on "answering" | Fixed on 2026-12-09: refused, timed-out and unsent questions now turn amber. If it still happens, the server is older than that fix: restart it. |

---

## Roadmap

1. ~~Stage 4: chat run~~ (built; full 29-turn KANADEMONO run accepted by the evaluator).
2. ~~Stage 5: evaluate~~ (built: evaluator HTTP API).
3. ~~Full automatic run~~ (done 2026-12-09: chat → evaluate in one command, 29/29 answered, 58.6% pass).
4. ~~Stage 6: report~~ (built: `KNOVIA_CART_summary.json` + `KNOVIA_CART_summary.md`, compared with the previous run).
5. ~~Start button~~ (done 2026-12-09: the dashboard runs all seven steps through `server/`;
   it listens on `127.0.0.1` only).
6. ~~Batches~~ (done: paste any number of URLs; they run one after another, and a failed
   shop doesn't stop the next).
7. ~~Dataset stages connected~~ (done: steps 1–4 run from the same Start button; a Q&A file
   that still fits the catalog is kept).
8. ~~Live progress~~ (done 2026-12-09: every question's state including rate-limit
   refusals and cool-downs; the evaluator's progress in the Result card, the step 6 card
   and the browser tab; runs deletable from the history).
9. **Results site, shared by link on the LAN (decided 2026-12-09, next):** like the
   evaluator's link, one address on the team LAN (`http://<this-pc>:<port>/`) where anyone
   with the link can see the run history, open a run in detail (stages, every turn with
   verdict, score and the judge's reason, comparison with the previous run) and download its
   PDF, CSV and JSON. Builds on `server/`: listen on the LAN with **read-only** access for
   others (history, run detail, a fixed list of files), while starting, stopping and
   deleting runs stay on this PC only. Each run gets its own link (`#/runs/<dataset>/<run_id>`)
   to paste in a chat. Docker for the site. LAN only, never on the internet.
10. **Batch results:** one summary for a batch of shops (pass rate per shop, links to each
    shop's files).
11. ~~Run history keeps every file~~ (done 2026-12-10: each run copies its dataset into
    `dataset/`; history rows open to all of a run's files).
12. ~~Evaluator network drops~~ (done 2026-12-10: retries with growing waits, short connect
    timeout, uploads sent once).
13. ~~`KNOVIA_CART_` prefix~~ (done 2026-12-10: every saved, sent and downloaded file;
    `rename-files` for older ones).

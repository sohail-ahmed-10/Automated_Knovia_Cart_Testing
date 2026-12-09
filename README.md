# Automated Knovia Cart Testing

Automated evaluation of the **Knovia Cart** shopping chatbot. For each shop the
pipeline:

1. builds a test dataset: the product catalog and a question-and-answer file;
2. loads the catalog into the chat app;
3. has a full customer conversation with the bot through its real web UI;
4. sends the conversation to the local evaluator site;
5. returns the evaluator's results as **JSON, CSV and PDF**, plus a short summary.

One button runs it for one shop or a batch of shops. Every run keeps its files, so
runs can be compared over time.

> **Status (2026-12-09): early build.** The dashboard works with a *simulated* run.
> The runner chats with the real chat app (stage 4) and evaluates the conversation on the
> evaluator (stage 5), then writes a short report of the run (stage 6), recording every
> run. The dashboard connection and batches are next. See [Status](#status).

---

## Contents

- [How it works](#how-it-works)
- [Status](#status)
- [Repository layout](#repository-layout)
- [Requirements](#requirements)
- [Quick start](#quick-start)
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
                    DATASET PART                                CONVERSATION RUNNER PART
         ┌──────────────────────────────────────┐        ┌───────────────────────────────────────┐
shop URL │ 1 Scrape ──► 2 Q&A file ──► 3 Load   │ hand-  │ 4 Chat run ──► 5 Evaluate ──► 6 Report│
 ──────► │   catalog      (qa.txt)      catalog  │ over ─►│   (Playwright   (evaluator    summary │
         │   (CSV)                      into the │        │   in the chat   HTTP API)     .json   │
         │                              chat app │        │   UI)                                 │
         └──────────────────────────────────────┘        └───────────────────────────────────────┘
          data/datasets/<shop>/ + active catalog          data/runs/<shop>/<run_id>/
```

| # | Stage | Part | Input | Output |
|---|---|---|---|---|
| 1 | **Scrape catalog**: shop website → catalog in the chat app's upload format | Dataset | shop URL | `<dataset>.csv` (+ `variants.csv`) |
| 2 | **Q&A file**: customer questions with the correct answers; a reviewed file is kept, not regenerated | Dataset | `<dataset>.csv` | `<dataset>_qa.txt` |
| 3 | **Load catalog**: upload `<dataset>.csv` to the chat app, which indexes and embeds it and makes it the active catalog | Dataset | `<dataset>.csv` | active catalog in the chat app |
| 4 | **Chat run**: type every customer line in the chat UI, time each answer, download the conversation | Runner | `<dataset>_qa.txt` | `conversation.json` |
| 5 | **Evaluate**: send the conversation and the Q&A file (as the answer key) to the evaluator through its HTTP API, wait, download its results | Runner | `conversation.json`, `<dataset>_qa.txt` | `evaluation.json`, `evaluation.csv`, `evaluation_report.pdf` |
| 6 | **Report**: pass / partial / fail, pass rate, average and median score, seconds per turn, the turns to look at with the judge's reason, compared with the previous run | Runner | `run.json`, `evaluation.json` | `summary.json`, `summary.md` |

Design decisions:

- **Tests go through the real web UI.** Stages 3–4 use [Playwright](https://playwright.dev/python/)
  to click and type in the chat app, as a customer would. The conversation is saved with
  the UI's own **Download this conversation as JSON** button, which gives exactly the
  format the evaluator accepts.
- **Files, not a database.** Every run is a folder of plain files (`run.json`,
  `conversation.json`, the evaluator's results). They're easy to open, compare and archive.
- **Shops run one after another.** The chat app has one active catalog, and loading the
  next shop (stage 3) replaces it. Running one shop at a time also keeps within the LLM's rate limits. A failed
  shop is recorded and the batch goes on to the next one.
- **Every run records what it tested:** the chat app's URL, model and active catalog,
  the runner's commit, the options used, and timings per stage and per turn.

---

## Status

| Part | State |
|---|---|
| `dashboard/`: pipeline page (stages, live turn grid, results, run history) | ✅ UI built; plays a **simulated** run. Not connected to the runner yet. |
| `runner/`: command line, Q&A file reader, run folder, `run.json`, active-catalog check, rerun of stages 5 and 6 | ✅ built, 62 tests in total |
| Stage 4: Chat run (Playwright) | ✅ built; ran all 29 KANADEMONO turns on the real chat app; pacing for the chat app's rate limit (5 lines/min) added after that run |
| Stage 5: Evaluate (evaluator HTTP API) | ✅ built; tested against a fake evaluator; first full automatic run 2026-12-09 (29 turns, 58.6% pass) |
| Stage 6: Report | ✅ built; `summary.json` + `summary.md`, compared with the previous run |
| Stages 1–3: dataset part (scraper, Q&A generator, catalog upload) | ⏳ in progress separately; will be called by the same Start button |
| Server: dashboard ↔ runner, Start button runs for real | ⏳ planned |
| Batches: one URL, n of them or all | ⏳ planned (designed, see [Roadmap](#roadmap)) |

The dashboard's KANADEMONO verdicts are real: the evaluation from 2026-12-08, 29 turns,
16 pass, 5 partial, 8 fail, 55.2% pass rate. Everything else a demo run shows is
simulated and labelled as such.

---

## Repository layout

```
Automated_Knovia_Cart_Testing/
├── README.md                 this file
├── .gitignore                keeps data/, venvs, node_modules, build output, .env files out of Git
├── dashboard/                React + Vite + Tailwind web page (port 5174)
│   ├── README.md
│   └── src/eval/             the pipeline page, its demo run and tests
├── runner/                   Python package: the conversation runner (stages 3–6)
│   ├── README.md
│   ├── pyproject.toml
│   ├── src/runner/
│   │   ├── __main__.py       command line (python -m runner ...)
│   │   ├── config.py         settings from environment variables
│   │   ├── paths.py          data/ folder layout, run ids
│   │   ├── qa.py             Q&A file reader, --turns selection
│   │   ├── run_record.py     run.json (written after every change)
│   │   ├── chat_api.py       read-only checks on the chat app (/health, /v1/categories)
│   │   ├── pipeline.py       runs the stages in order, records success / failure
│   │   ├── errors.py
│   │   ├── evaluator_api.py  client for the evaluator's HTTP API
│   │   ├── pacing.py         keeps sends under the chat app's rate limit
│   │   └── stages/           chat_run, evaluate, report
│   └── tests/
└── data/                     git-ignored: datasets and run results (created locally)
    ├── datasets/<dataset>/     <dataset>.csv, <dataset>_qa.txt (from the dataset part)
    ├── runs/<shop>/<run_id>/
    └── batches/<batch_id>/   (planned)
```

Planned: `server/`, a small FastAPI app between the dashboard and the runner.

---

## Requirements

| Tool | Version | Used by |
|---|---|---|
| Python | 3.12 or newer (developed on 3.14) | runner |
| Node.js + npm | Node 20 or newer | dashboard |
| Playwright Chromium | installed by `python -m playwright install chromium` | runner, stages 3–4 |
| **Knovia Cart chat app** | branch `milestone/M1-soft-launch` of the chatbot repo | stages 3–4 |
| Knovia Chatbot Evaluator | on the team's LAN (address in `runner/.env`) | stage 5 |

The chat app is a separate repository and runs on its own:

| Service | URL | Start (from the chatbot repo, Windows) |
|---|---|---|
| API (FastAPI) | `http://localhost:8000` | `.\.venv\Scripts\uvicorn.exe app.main:app --reload --port 8000` |
| Web UI | `http://localhost:5173` | `cd ui/web` then `npm run dev` |

It needs a working LLM key in its own `.env`. Check it with
`http://localhost:8000/health`: `"model": {"ready": true}`.

---

## Quick start

All commands are Windows PowerShell, run from the repository root unless a `cd` says
otherwise.

### 1. Dashboard

```powershell
cd dashboard
npm ci            # first time, or after package-lock.json changes
npm run dev       # http://localhost:5174
```

### 2. Runner

```powershell
cd runner
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m playwright install chromium   # once; needed for stage 4
.\.venv\Scripts\python.exe -m pytest                        # 62 tests
```

You can activate the venv instead of typing the full path (see
[Troubleshooting](#troubleshooting) if PowerShell blocks it):

```powershell
.\.venv\Scripts\Activate.ps1
python -m pytest
```

### 3. A dataset

Put the shop's files in `data/datasets/<dataset>/`. The dataset name is the folder name
(lower-case letters, digits, `-` and `_`), and the files are named after it:

```
data/datasets/kanademono/
├── kanademono_qa.txt    required: questions and correct answers (<dataset>_qa.txt)
└── kanademono.csv       the catalog from the dataset part (<dataset>.csv; the runner only notes whether it exists)
```

Other names (for example `qa.txt` or `products.csv`) are not read. The full rules are in
[Dataset hand-over](#dataset-hand-over).

### 4. A dry run

With the chat app running:

```powershell
cd runner
.\.venv\Scripts\python.exe -m runner list
.\.venv\Scripts\python.exe -m runner run kanademono --from chat --dry-run
```

It reads `<dataset>_qa.txt`, checks which catalog is active in the chat app, creates the run folder
with `run.json` and `run.log`, lists the turns, and stops. It opens no browser and
makes no LLM calls.

---

## Running the runner

```
python -m runner run <shop> [--from chat|evaluate|report] [--run RUN_ID] [--turns SPEC] [--headed] [--dry-run]
python -m runner list
```

| Option | Meaning |
|---|---|
| `--from chat` | Default. Start at stage 4 with the catalog the dataset part left active, then evaluate. The run records the active catalog (size, categories). **The runner can't check that this catalog matches the Q&A file**, so check it yourself in the log. |
| `--from evaluate --run 2026-12-09_105208` | Evaluate an existing run's `conversation.json` again, then write its report (same folder; `run.json` notes the rerun). |
| `--from report --run 2026-12-09_120424` | Write an existing run's `summary.json` / `summary.md` again. Reads files only: no chat app, no evaluator. |
| `--turns 1-5` | Type only these turns. `1,3,7-9` also works. Default: all. Use a few turns to test the browser steps before a full run. |
| `--headed` | Show the browser while it works (maximized window). |
| `--dry-run` | Check the inputs and create the run record, then stop. |

Exit codes: `0` success, `1` the run failed (see `run.json` → `error`), `2` bad input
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

This section is the contract between the **dataset part** (stages 1–3: scrape, Q&A file,
load catalog) and the **runner** (stages 4–6: chat run, evaluate, report). Output that
follows it can be used by the runner with no other changes.

### What the dataset part delivers

| # | Deliverable | Where / how | Rule |
|---|---|---|---|
| 1 | Catalog | `data/datasets/<dataset>/<dataset>.csv` | the chat app's catalog upload format |
| 2 | Q&A file | `data/datasets/<dataset>/<dataset>_qa.txt` | the format in [Data and file formats](#data-and-file-formats) |
| 3 | Active catalog | in the chat app (API on `:8000`) | the catalog from (1) is uploaded, indexed and embedded, and **active** before a run starts |

- `<dataset>` is the folder name: lower-case letters, digits, `-` and `_`, e.g. `kanademono`.
- The files are named after the folder. Other names (`qa.txt`, `products.csv`, `Kanademono.csv`)
  are **not read**.
- `data/` is git-ignored: datasets are internal and are never committed.

```
data/datasets/kanademono/
├── kanademono.csv
└── kanademono_qa.txt
```

### What the runner does with it

| Deliverable | Runner | If it is wrong or missing |
|---|---|---|
| `<dataset>_qa.txt` | reads every turn, types the `Customer:` lines in the chat UI, sends the file to the evaluator as the answer key | the run stops before anything is sent; the error names the file and line |
| `<dataset>.csv` | only notes whether it exists (stage 1 `ready` / `missing` in `run.json`) | nothing; the run goes on |
| Active catalog | asks the chat app's API which catalog is active, records its size and categories in `run.json` | no active catalog → the run fails before chatting |

### Checklist before handing over

1. `data/datasets/<dataset>/<dataset>.csv` exists.
2. `data/datasets/<dataset>/<dataset>_qa.txt` exists: turns numbered `[Turn 1]`, `[Turn 2]`, …
   with no gaps, each with a `Customer:` line and an indented `Correct answer (English):` block.
3. The catalog is uploaded in the chat app and active.
4. The self-check below passes.

### Self-check (no chatting, no LLM calls)

With the chat app running:

```powershell
cd runner
.\.venv\Scripts\python.exe -m runner run <dataset> --dry-run
```

It reads the Q&A file, checks the active catalog and creates a run folder with `run.json`,
without sending a message. `OK: dry run: N turns, nothing sent` means the hand-over works.
A Q&A error names the line, for example `kanademono_qa.txt:14: expected [Turn 3], found [Turn 4]`.

### Still to agree (dataset part + runner)

- **How the one-button run calls stages 1–3:** a command, a Python function, or by hand
  before the run (today: by hand).
- **Matching the catalog with the Q&A file:** the runner can't yet tell whether the active
  catalog is the one the Q&A file was written for. Option: a small file next to the CSV with
  the product count (or catalog name), which the runner compares with what the chat app reports.
- **Reviewed Q&A files:** how a reviewed `<dataset>_qa.txt` is marked, so it is kept and
  never generated again.

---

## Data and file formats

### `<dataset>_qa.txt` (input, from stage 2)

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
- Errors name the file and line, for example `kanademono_qa.txt:14: expected [Turn 3], found [Turn 4]`.

### `<dataset>.csv` (input, from stage 1)

The chat app's catalog upload format. The chat app checks it on upload.

### Run folder (output)

```
data/runs/<shop>/<run_id>/         run_id = YYYY-MM-DD_HHMMSS (a second run in the same second gets -2)
├── run.json                       the run record (below), rewritten after every change
├── run.log                        timestamped log
├── conversation.json              stage 4: the chat UI's own export
├── evaluation.json / .csv         stage 5: from the evaluator
├── evaluation_report.pdf          stage 5: from the evaluator
├── answer_key.txt                 stage 5: the answer key sent to the evaluator
├── summary.json                   stage 6: the run's summary (below), for the dashboard
└── summary.md                     stage 6: the same, for people to read
```

### `summary.json` (stage 6)

One file per run, written after stage 5 (or again with `--from report --run <run_id>`).
`summary.md` has the same content as a page to read.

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
- `reason` is the evaluator's LLM judge's reason, cut to 300 characters (full text in `evaluation.json`).
- **Comparison:** with the latest earlier run of the same dataset that used the same
  answer key (`answer_key.txt` byte for byte); `null` when there is none. Each verdict step
  counts (fail → partial = +1, fail → pass = +2). `trend` is `same`, `within noise`
  (net within ±3: the evaluator's judge alone flips 1–3 verdicts on the same
  conversation), `better` or `worse`.

### `run.json`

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
    "qa":       { "status": "ready", "note": "29 turns in kanademono_qa.txt" },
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
| `KC_CHAT_UI_URL` | `http://localhost:5173` | chat app web UI |
| `KC_API_URL` | `http://localhost:8000` | chat app API (read-only checks) |
| `KC_EVALUATOR_URL` | none | the evaluator, e.g. `http://<host>:8090` (put it in `runner/.env`) |
| `KC_EVAL_TIMEOUT_S` | `1200` | longest wait for an evaluation |
| `KC_EVAL_POLL_S` | `5` | how often to ask the evaluator for progress |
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

---

## Development workflow

- **Branches:** work on `feature/<short-name>` branches, without task IDs, and merge into
  `main` through pull requests. Current branches: `feature/eval-pipeline-setup` (dashboard)
  and `feature/conversation-runner` (runner).
- **Staging:** stage files by name (`git add path/to/file`), never `git add .`, and check
  `git diff --cached --stat` before committing.
- **Commit messages:** [Conventional Commits](https://www.conventionalcommits.org/) with a
  scope, for example `feat(runner): ...` or `fix(dashboard): ...`. In Windows
  PowerShell 5.1, keep double quotes out of `git commit -m` messages, or use
  `git commit -F <file>` (see [Troubleshooting](#troubleshooting)).
- **Checks before a commit:**

  ```powershell
  cd dashboard; npm run typecheck; npm test; cd ..
  cd runner;    .\.venv\Scripts\python.exe -m pytest; cd ..
  ```

- **`run.json` is the contract** between the runner and the dashboard. If a field
  changes, update `runner/src/runner/run_record.py` and `dashboard/src/eval/types.ts`
  together, and raise `schema_version` for breaking changes.
- **Adding a stage:** put the function in `runner/src/runner/stages/` (it receives a
  `RunContext` and returns details for `run.json`), then register it in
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
| `no catalog is active in the chat app` | The dataset part (stage 3) hasn't loaded the shop's catalog yet: upload it in the chat UI. |
| `no evaluator address: set KC_EVALUATOR_URL` | Copy `runner/.env.example` to `runner/.env` and fill in the evaluator's address. |
| `evaluator (...): ... failed` | The evaluator machine is off or unreachable; check `http://<host>:8090/api/health`. |
| `git commit -m $msg` fails with `pathspec ... did not match` | Windows PowerShell 5.1 breaks double quotes inside a native command's argument. Remove them from the message, or write it to a file and use `git commit -F <file>`. |
| `LF will be replaced by CRLF` on `git add` | Harmless Windows line-ending notice (`core.autocrlf`). |
| Answers like "Please wait a moment before sending another message." or "The AI provider is rate limiting requests" | A rate limit: the chat app allows 6 messages per 60 s, and the AI provider has its own limit. The runner paces itself (`KC_MAX_TURNS_PER_MIN`, default 5), marks refused turns `rate_limited`, waits 60 s and slows down by one line per minute. **On a free AI key** each chat turn makes several AI calls, so start with `$env:KC_MAX_TURNS_PER_MIN = "2"`. If every turn is refused, the key's daily quota is probably used up: try again after it resets. |
| Japanese text shows as `?` in an old console | The runner prints UTF-8. Use Windows Terminal or the VS Code terminal. |

---

## Roadmap

1. ~~Stage 4: chat run~~ (built; full 29-turn KANADEMONO run accepted by the evaluator).
2. ~~Stage 5: evaluate~~ (built: evaluator HTTP API).
3. ~~Full automatic run~~ (done 2026-12-09: chat → evaluate in one command, 29/29 answered, 58.6% pass).
4. ~~Stage 6: report~~ (built: `summary.json` + `summary.md`, compared with the previous run).
5. **Results site, shared by link (decided 2026-12-09):** like the evaluator's link, one
   address on the team LAN (`http://<this-pc>:<port>/`) where anyone with the link can see
   the run history, open a run in detail (stages, every turn with verdict, score and the
   judge's reason, comparison with the previous run) and download its PDF, CSV and JSON.
   A small FastAPI app (`server/`) serves the built dashboard and a read-only API:
   list runs, one run (`run.json` + `summary.json`), and its files (a fixed list of names
   only: `evaluation_report.pdf`, `evaluation.csv`, `evaluation.json`, `summary.md`,
   `summary.json`, `conversation.json`). Each run has its own link
   (`#/runs/<dataset>/<run_id>`) to paste in a chat. LAN only, never on the internet.
6. **Start button:** starts a run from the dashboard; only on the PC that runs it
   (`localhost`), so people with the link can look and download but can't start runs
   (each run uses the chat app's Gemini quota).
7. **Batches:** paste or upload a list of shop URLs, pick one, n or all, and run them one
   after another. Each shop gets its own results, with one summary per batch in
   `data/batches/<batch_id>/`.
8. **Dataset stages connected:** the Start button calls the scraper, the Q&A generator and
   the catalog upload for each URL. A reviewed `<dataset>_qa.txt` is kept, not regenerated.

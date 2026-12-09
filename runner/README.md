# Conversation runner

Python runner for steps 5–7 of the Knovia Cart evaluation pipeline. The dashboard starts it
for each shop (`server/jobs.py`) after the dataset steps; it also runs on its own:

| # | Stage | Status | Output |
|---|---|---|---|
| 5 | Chat run: type every `Customer:` line of `<dataset>_qa.txt` in the chat UI, download the conversation (Playwright) | **built** | `conversation.json` |
| 6 | Evaluate through the evaluator's HTTP API | **built** | `evaluation.json`, `.csv`, `_report.pdf` |
| 7 | Report: the run's summary, compared with the previous run | **built** | `summary.json`, `summary.md` |

Steps 1–4 (scrape, format, Q&A file, activate catalog) are the dataset part (`Automate_upto_catalog/`). They hand over
`data/datasets/<dataset>/<dataset>_qa.txt` (and `<dataset>.csv`, e.g.
`kanademono/kanademono_qa.txt` and `kanademono/kanademono.csv`) and leave the shop's catalog active in
the chat app; the rules and a self-check are in the root README's
[Dataset hand-over](../README.md#dataset-hand-over). Copy `.env.example` to `.env` and set `KC_EVALUATOR_URL`.

## Set up (Windows PowerShell)

```powershell
cd runner
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
python -m playwright install chromium   # needed for step 5 (chat)
```

## Run

The chat app must be running: API on `:8000`, UI on `:5173`.

```powershell
python -m runner list                                         # datasets under data/datasets/
python -m runner run kanademono --from chat --dry-run         # check inputs, no browser, no LLM calls
python -m runner run kanademono --from chat --turns 1-5 --headed
```

| Option | Meaning |
|---|---|
| `--from chat` | default: chat with the active catalog (recorded from `/health`, `/v1/categories`), then evaluate |
| `--from evaluate --run ID` | evaluate an existing run's `conversation.json` again, then write its report |
| `--from report --run ID` | write an existing run's `summary.json` / `summary.md` again (files only, no calls) |
| `--turns 1-5` | only these turns (`1,3,7-9` works too); default all |
| `--headed` | show the browser |
| `--dry-run` | read the Q&A file, create the run folder and `run.json`, then stop |

With `--from chat` the runner can't check that the active catalog matches
the Q&A file. Check it yourself: the run log prints the catalog's size and categories.

## Files

```
data/datasets/<dataset>/         input (git-ignored): <dataset>.csv, <dataset>_qa.txt
data/runs/<shop>/<run_id>/       one run (git-ignored): run.json, run.log, conversation.json,
                                 evaluation.json / .csv / _report.pdf, answer_key.txt,
                                 summary.json, summary.md
```

`run.json` is rewritten after every change, and the dashboard reads it. Its stage ids
and status values match `dashboard/src/eval/types.ts`.

## Step 5: chat run

- A fresh browser context per run (chats live in `localStorage`). Headless: page size
  1440×900, so the sidebar's **New chat** is visible. `--headed`: a maximized window
  using the real window size, so display scaling can't push the message box off screen.
- It waits until the **Message** box is enabled. A disabled box means the chat API is
  offline, and the stage fails with that message after 30 s.
- For each turn it fills **Message**, presses Enter, waits for **Stop answering** to appear
  (15 s) and disappear (`KC_TURN_TIMEOUT_S`), and records the seconds in `run.json`.
- A timed-out turn is stopped with the UI's Stop button and recorded as `timeout`, and the
  run goes on so the turns stay in line with the Q&A file. After 3 failed turns in a row the
  stage stops (rate-limited turns count too), saves `chat_failure.png` and the turns typed so
  far as a partial `conversation.json` (for reading; it is not evaluated). An error answer in the export is recorded as `failed`.
- **Rate limits:** the chat app refuses a 7th message within 60 s ("Please wait a moment
  …") and passes on the AI provider's limit ("The AI provider is rate limiting requests
  …"). The runner sends at most `KC_MAX_TURNS_PER_MIN` lines per rolling minute. A refused
  turn is recorded as `rate_limited`, the runner waits `KC_RATE_LIMIT_COOLDOWN_S` and
  sends one line per minute fewer for the rest of the run. The refusal is spotted in
  English or Japanese, after the UI has finished typing the answer out. On a free AI key,
  start with `KC_MAX_TURNS_PER_MIN=2`. It doesn't resend, because an extra turn would no longer line up
  with the Q&A file.
- At the end it clicks **Download this conversation as JSON**. The file is saved as
  `conversation.json` and its turn count is checked.
- On failure it saves a screenshot as `chat_failure.png` in the run folder.
- Tests use `tests/fixtures/fake_chat.html`, a stand-in page with the same labels. They
  never contact the real chat app.

## Step 6: evaluate

Calls the evaluator's HTTP API (described at `<evaluator>/openapi.json`), no browser:
`GET /api/health` → `POST /api/upload` (`conversation.json`) → `POST /api/uploads/{id}/answer-key`
(the Q&A file) → `POST /api/evaluate/{id}` → `GET /api/runs/{run_id}` every `KC_EVAL_POLL_S`
until `completed` → `GET /api/results/{run_id}/export?format=json|csv|pdf`.

- For a `--turns` run, the answer key holds only those turns, numbered 1..n like the
  conversation (`answer_key.txt` in the run folder).
- `run.json` records the evaluator's upload and run ids, pass rate, average score, flow
  score and the pass / partial / fail counts.
- Rate-limited turns count as fails on the evaluator; the log names them.
- Tests use a fake evaluator (`httpx.MockTransport`) and never contact the real one.

## Step 7: report

Reads `run.json` and `evaluation.json` (no calls) and writes `summary.json` (for the
dashboard) and `summary.md` (to read): the result, the chat counts and answer times, every
turn with its verdict, score and the judge's reason, the fail / partial turns to look at,
and a comparison with the latest earlier run of the dataset that used the same answer key
(better / worse turns, still failing, `trend`: same, within noise (±3 verdict steps), better,
worse). The log ends with one line, e.g.
`summary: 17 pass / 10 partial / 2 fail (58.6%); better vs 2026-12-09_105208 (net +6 verdict steps)`.
Format: the root README, `summary.json`. A missing `evaluation.json` fails the stage.

## Settings (environment variables)

| Variable | Default |
|---|---|
| `KC_CHAT_UI_URL` | `http://localhost:5173` |
| `KC_API_URL` | `http://localhost:8000` |
| `KC_EVALUATOR_URL` | none (set it in `runner/.env`) |
| `KC_EVAL_TIMEOUT_S` | `1200` |
| `KC_EVAL_POLL_S` | `5` |
| `KC_DATA_DIR` | `<repo>/data` |
| `KC_TURN_TIMEOUT_S` | `120` (longest wait for one answer) |
| `KC_TURN_GAP_S` | `4` (shortest pause between turns) |
| `KC_MAX_TURNS_PER_MIN` | `5` (lines per rolling 60 s; the chat app refuses a 7th; `0` = off) |
| `KC_RATE_LIMIT_COOLDOWN_S` | `60` (wait after a rate-limited answer) |

## Tests

```powershell
python -m pytest
```

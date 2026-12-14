# Conversation runner

Python runner for steps 5–7 of the Knovia Cart evaluation pipeline. The dashboard starts it
for each shop (`server/jobs.py`) after the dataset steps; it also runs on its own:

| # | Stage | Status | Output |
|---|---|---|---|
| 5 | Chat run: send every `Customer:` line of `KNOVIA_CART_<dataset>_qa.txt` to the Knovia Cart API (`POST /v1/chat`), save the conversation | **built** | `KNOVIA_CART_conversation.json` |
| 6 | Evaluate through the evaluator's HTTP API | **built** | `KNOVIA_CART_evaluation.json`, `.csv`, `_report.pdf` |
| 7 | Report: the run's summary, compared with the previous run | **built** | `KNOVIA_CART_summary.json`, `KNOVIA_CART_summary.md` |

Steps 1–4 (scrape, format, Q&A file, activate catalog) are the dataset part (`Automate_upto_catalog/`). They hand over
`data/datasets/<dataset>/KNOVIA_CART_<dataset>_qa.txt` (and `KNOVIA_CART_<dataset>.csv`, e.g.
`kanademono/KNOVIA_CART_kanademono_qa.txt` and `kanademono/KNOVIA_CART_kanademono.csv`) and leave the shop's catalog active in
the chat app; the rules and a self-check are in the root README's
[Dataset hand-over](../README.md#dataset-hand-over). Copy `.env.example` to `.env` and set `KC_EVALUATOR_URL`.

## Set up (Windows PowerShell)

```powershell
cd runner
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
```

## Run

The Knovia Cart API must be running (`make run` in the Cart repo, `:8000`). The test chat UI is not needed.

```powershell
python -m runner list                                         # datasets under data/datasets/
python -m runner rename-files                                 # give files saved before the KNOVIA_CART_ prefix their new name (datasets, runs, runs' dataset/ copies; safe to repeat)
python -m runner run kanademono --from chat --dry-run         # check inputs, no LLM calls
python -m runner run kanademono --from chat --turns 1-5
```

| Option | Meaning |
|---|---|
| `--from chat` | default: chat with the active catalog (recorded from `/health`, `/v1/categories`), then evaluate |
| `--from evaluate --run ID` | evaluate an existing run's `KNOVIA_CART_conversation.json` again, then write its report |
| `--from report --run ID` | write an existing run's `KNOVIA_CART_summary.json` / `KNOVIA_CART_summary.md` again (files only, no calls) |
| `--turns 1-5` | only these turns (`1,3,7-9` works too); default all |
| `--headed` | no effect on the runner any more (the chat stage has no browser); kept so the dashboard's jobs still work |
| `--dry-run` | read the Q&A file, create the run folder and `KNOVIA_CART_run.json`, then stop |

With `--from chat` the runner can't check that the active catalog matches
the Q&A file. Check it yourself: the run log prints the catalog's size and categories.

## Files

```
data/datasets/<dataset>/         input (git-ignored): KNOVIA_CART_<dataset>.csv, KNOVIA_CART_<dataset>_qa.txt
data/runs/<shop>/<run_id>/       one run (git-ignored): KNOVIA_CART_run.json, KNOVIA_CART_run.log, KNOVIA_CART_conversation.json,
                                 KNOVIA_CART_evaluator_conversation.json (what the evaluator got),
                                 KNOVIA_CART_evaluation.json / .csv / _report.pdf, KNOVIA_CART_answer_key.txt,
                                 KNOVIA_CART_summary.json, KNOVIA_CART_summary.md,
                                 dataset/ (the dataset the run used; copied by the dashboard's server)
```

`KNOVIA_CART_run.json` is rewritten after every change, and the dashboard reads it. Its stage ids
and status values match `dashboard/src/eval/types.ts`.

## Step 5: chat run

The runner calls the Knovia Cart API directly, the way Knovia core does (module contract v1,
`POST /v1/chat` in JSON mode; `src/runner/chat_api.py`). No browser: the old test chat UI
(`ui/web` in the Cart repo) speaks the API from before contract v1 and no longer works.

- Before the chat it checks `/health` and `/v1/categories`: on OpenSearch `/health` has no
  `catalog.active`, so a catalog counts as active when `/v1/categories` lists products.
- Every line is one `POST /v1/chat` with `{message, conversation_id, context: {cart: []}}`.
  The first answer's `conversation_id` goes with every later line (one conversation), and
  `X-Knovia-End-User` is `kc-runner-<shop>-<run_id>`. Locally (`make run`) Cart serves its
  dev tenant; set `KC_TENANT_ID` to send `X-Knovia-Tenant-Id` for another tenant. Each answer
  is timed in `KNOVIA_CART_run.json`.
- The answers are saved as `KNOVIA_CART_conversation.json` in the format the chat UI used to
  export (turn, input, output: status, text, english, japanese, products, web_sources,
  request_id), so step 6 and the evaluator read it as before. **Cart answers in one language,
  the store's** (locally without core: Japanese), so one of `english` / `japanese` is `null`.
  Contract products become the cards (`product_id`, `title`, `price`, `stock`), and each
  product's source snippet becomes its `evidence`. The contract has no product notes and no
  clarifying-question options.
- A turn without an answer within `KC_TURN_TIMEOUT_S` is recorded as `timeout`, an error answer
  or an HTTP error as `failed`. Every sent line keeps its place in the conversation, so the
  turns stay in line with the Q&A file. After 3 failed turns in a row the stage stops
  (rate-limited turns count too) and saves the turns sent so far as a partial
  `KNOVIA_CART_conversation.json` (for reading; it is not evaluated).
- **Rate limits:** Cart passes on the AI provider's limit as an error answer ("The AI provider
  is rate limiting requests …", in English or Japanese). The runner sends at most
  `KC_MAX_TURNS_PER_MIN` lines per rolling minute. A refused turn is recorded as
  `rate_limited`, the runner waits `KC_RATE_LIMIT_COOLDOWN_S` and sends one line per minute
  fewer for the rest of the run. On a free AI key, start with `KC_MAX_TURNS_PER_MIN=2`. It
  doesn't resend, because an extra turn would no longer line up with the Q&A file.
- The stage's details in `KNOVIA_CART_run.json` include the run's tokens (`tokens.input`,
  `tokens.output`, `tokens.model`) from each answer's `usage`.
- Tests use `tests/fake_cart_api.py`, a local stand-in for Cart's contract v1 API. They never
  contact the real chat app.

## Step 6: evaluate

Calls the evaluator's HTTP API (described at `<evaluator>/openapi.json`), no browser:
`GET /api/health` → `POST /api/upload` (`KNOVIA_CART_conversation.json`) → `POST /api/uploads/{id}/answer-key`
(the Q&A file) → `POST /api/evaluate/{id}` → `GET /api/runs/{run_id}` every `KC_EVAL_POLL_S`
until `completed` → `GET /api/results/{run_id}/export?format=json|csv|pdf`.

- **Card prices go with each reply.** The chatbot keeps prices and stock out of its
  sentences; the widget shows them on a product card for each product in the reply's
  `products`. The evaluator grades the reply text only, so it would mark every price
  answer as missing the price. The runner therefore uploads a copy of the conversation in
  which each reply ends with its cards' lines, written as the chatbot writes them
  (`- Title: note` / `  Price: 99 JPY / Stock: 10`, and `価格 … / 在庫 …` in Japanese). A product
  already listed in the reply (a cart reply) is not added again. Each product also gets an
  evidence entry `Catalog price: 218 JPY (this store's catalog prices are in Japanese yen). Stock: 10.`:
  without it the judge sees a bare price and calls "JPY" a made-up currency. The copy is kept as
  `KNOVIA_CART_evaluator_conversation.json`; `KNOVIA_CART_conversation.json` stays as the chat app exported it.
- For a `--turns` run, the answer key holds only those turns, numbered 1..n like the
  conversation (`KNOVIA_CART_answer_key.txt` in the run folder).
- The evaluator lists uploads by file name, so both files are sent named after the dataset
  and the run: `KNOVIA_CART_<dataset>_<run_id>_conversation.json` and
  `KNOVIA_CART_<dataset>_<run_id>_answer_key.txt` (e.g.
  `KNOVIA_CART_kurand_2026-12-09_151413_conversation.json`). The files in the run folder keep
  their own names; `KNOVIA_CART_run.json` records the upload name (`uploaded_as`).
- **Network drops** (`_retry` in `stages/evaluate.py`): the connection gets
  `KC_EVAL_CONNECT_TIMEOUT_S` (5 s) to open. A network error or 5xx on the health check or a
  download is tried again after 2, 4, 8, 16, then every 30 s (±20 %), for up to
  `KC_EVAL_RETRY_WINDOW_S` (120 s); progress checks keep trying until `KC_EVAL_TIMEOUT_S`, as
  the evaluator goes on grading. Upload, answer key and start are **sent once** (a repeat could
  make a second upload or evaluation). 4xx answers aren't retried. Each try is logged as
  `evaluator not reachable (…, try n): …; trying again in x s, y s left` (not
  `  evaluator: …`, which the dashboard reads as progress).
- `KNOVIA_CART_run.json` records the evaluator's upload and run ids, pass rate, average score, flow
  score and the pass / partial / fail counts.
- Rate-limited turns count as fails on the evaluator; the log names them.
- Tests use a fake evaluator (`httpx.MockTransport`) and never contact the real one.

## Step 7: report

Reads `KNOVIA_CART_run.json` and `KNOVIA_CART_evaluation.json` (no calls) and writes `KNOVIA_CART_summary.json` (for the
dashboard) and `KNOVIA_CART_summary.md` (to read): the result, the chat counts and answer times, every
turn with its verdict, score and the judge's reason, the fail / partial turns to look at,
and a comparison with the latest earlier run of the dataset that used the same answer key
(better / worse turns, still failing, `trend`: same, within noise (±3 verdict steps), better,
worse). The log ends with one line, e.g.
`summary: 17 pass / 10 partial / 2 fail (58.6%); better vs 2026-12-09_105208 (net +6 verdict steps)`.
Format: the root README, `KNOVIA_CART_summary.json`. A missing `KNOVIA_CART_evaluation.json` fails the stage.

## Settings (environment variables)

| Variable | Default |
|---|---|
| `KC_API_URL` | `http://localhost:8000` (the Knovia Cart API) |
| `KC_TENANT_ID` | none (Cart's dev tenant on a local run; else sent as `X-Knovia-Tenant-Id`) |
| `KC_CHAT_UI_URL` | `http://localhost:5173` (not used by the runner; the dataset part's catalog upload still reads it) |
| `KC_EVALUATOR_URL` | none (set it in `runner/.env`) |
| `KC_EVAL_TIMEOUT_S` | `1200` |
| `KC_EVAL_POLL_S` | `5` |
| `KC_EVAL_CONNECT_TIMEOUT_S` | `5` (longest wait for a connection to the evaluator) |
| `KC_EVAL_RETRY_WINDOW_S` | `120` (how long to retry a safe evaluator call after a network error or 5xx) |
| `KC_DATA_DIR` | `<repo>/data` |
| `KC_TURN_TIMEOUT_S` | `120` (longest wait for one answer) |
| `KC_TURN_GAP_S` | `4` (shortest pause between turns) |
| `KC_MAX_TURNS_PER_MIN` | `5` (lines per rolling 60 s, to stay under the AI provider's limit; `0` = off) |
| `KC_RATE_LIMIT_COOLDOWN_S` | `60` (wait after a rate-limited answer) |

## Tests

```powershell
python -m pytest   # 91 tests; fakes only: no chat app, LLM or evaluator
```

The evaluator tests run on a fake clock (no real waiting): network drops, an evaluator down
for the whole window, drops while it grades, retried downloads, an upload never sent twice.

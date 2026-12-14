# Dataset part (`pipeline_app`)

Steps 1–4 of the test pipeline (see the root README). The dashboard runs them for each shop
URL through the server (`server/jobs.py`), then hands over to the runner for steps 5–7:

1. **Scrape** the shop with `data scraping/scrape_shopify.py` (Shopify shops only).
2. **Format** the scraped `KNOVIA_CART_products.csv` into the chat app's catalog upload format. It fills
   any missing values with synthetic data.
3. **Write the Q&A file**: a test conversation of 15–20 turns, with the correct answer for each.
   An existing Q&A file that still fits the catalog is kept.
4. **Activate the catalog**: run the Knovia Cart repo's own seed script,
   `<KC_CART_REPO>\.venv\Scripts\python.exe scripts/seed_catalog.py --file KNOVIA_CART_<dataset>.csv`,
   from that repo's folder. It reads the Cart repo's `.env` (tenant, OpenSearch, embedder),
   builds a new index version and swaps the alias, so the running chat app serves the new
   catalog at once. The step then checks `GET /v1/categories` on the chat API and fails if the
   catalog isn't listed; rows the script skipped are counted in the step's note. Needs
   `KC_CART_REPO` in `runner/.env`, the Cart repo's `.venv` (`.\scripts\dev.ps1 setup`),
   OpenSearch (`.\scripts\stack.ps1 up`) and the chat app (`.\scripts\dev.ps1 run`).
   (Until 14 Dec this step uploaded the file in the chat app's test UI with Playwright; that
   UI no longer matches the backend. `uploader.py` is kept but unused.)

The steps are plain functions in `pipeline.py` (`scrape`, `format_dataset`, `write_qa`,
`load_into_chat_app`). What they write follows the **dataset hand-over** in the root README.
Setup and running: the root README's Quick start (`python -m server`, then
<http://localhost:5050>).

## Output: the dataset hand-over

`data/datasets/<dataset>/` at the repository root. `data/` is git-ignored and is never
committed.

| File | What it is |
|---|---|
| `KNOVIA_CART_<dataset>.csv` | The catalog in the chat app's upload format. This is the file step 4 seeds. |
| `KNOVIA_CART_<dataset>_qa.txt` | The Q&A file the runner reads: `[Turn N]`, `Customer:`, `Correct answer (English):`. |
| `KNOVIA_CART_<dataset>_qa.<time>.bak.txt` | The previous Q&A file, kept when a run writes a new one, in case it was reviewed. |
| `raw/<store>/KNOVIA_CART_products.csv`, `KNOVIA_CART_variants.csv` | The raw scrape. |

`<dataset>` is the shop's name from its address: `kurand.jp` → `kurand`,
`kanademono.design` → `kanademono`, `shop.ippodo-tea.co.jp` → `ippodo-tea`.

Afterwards, check the hand-over with the runner's self-check (no chatting):

```powershell
cd runner
.\.venv\Scripts\python.exe -m runner run <dataset> --dry-run
```

## How the formatting works

| Column | Source | Filled with when missing |
|---|---|---|
| `id` | Shopify product id | A stable 14-digit number made from a hash. |
| `category` | `product_type` | The first useful tag, or `その他` / `General`. |
| `product_name` | `title` | `<vendor> <category> NNN` |
| `product_code` | Store prefix + row number, e.g. `KR0001` | — |
| `jan_cd` | In-store EAN-13 `2…` + check digit | — |
| `search_word` | vendor, category, useful tags, option values (`|`-separated) | The store name is used when the vendor is missing. |
| `description` | Scraped text + `ブランド:` and option lines, plus `価格帯` / `在庫切れ` / `セール中` lines when they apply | A templated description built from name, category, vendor and options. |
| `price` | Lowest variant price | The category's median price ±20%, rounded to ¥10. |
| `stock` | `10` if in stock, `0` if not | — |

Internal Shopify tags (for example `在庫あり`, `Hidden recommendation`, `recommend-…`,
`collection-…`) are removed from `search_word`. When it was tested on a kurand scrape, the
formatter reproduced the team's hand-made upload file exactly for 196 of 200 rows. The other
4 differ by one keyword in `search_word`.

## Q&A files

- **With Gemini (free tier works)**: get a key at <https://aistudio.google.com/apikey> and put
  it in `Automate_upto_catalog/.env`. That file is gitignored; `.env.example` is a template:

  ```
  GEMINI_API_KEY=your-key
  GEMINI_MODEL=gemini-3.5-flash-lite
  ```

  The app re-reads `.env` on every run, so you don't need to restart the server after
  editing it. If the free-tier rate limit is hit, it waits 30 seconds and tries again once.
  Gemini writes a new scenario each time. `examples/format_example_qa.txt` (an invented shop)
  shows it the layout. One request is made per store, plus one more if the draft needs fixing.
- **Offline** (when there's no key): picks a random shopper scenario, then a random mix of
  question types. The types are browse, budget, premium, details, an out-of-stock item with an
  alternative, compare, a price or stock check, sets, gift wrapping, a question the catalog
  can't answer, sale items, keyword search, options, price range, a second person's taste, and
  cart total.

The correct answers are written the way the current Knovia Cart assistant replies, so the
evaluator compares like with like:

- customers ask like real shoppers, by a short product name or a description, never by product
  code;
- answers are one to three short, warm sentences, usually followed by one question; they name
  products in English (a translated name or a short description, as the assistant does) and
  show no codes or lists (the chat UI shows a product card for each product);
- a price, stock status or size appears only when the customer asks for it, written `3,990 JPY`;
- a cart or total request gets the assistant's block: `Totals:`, one `- <name> x 1: 2,970 JPY`
  line per product, and `Subtotal: … JPY (tax, discounts and shipping not included)`;
- delivery, wrapping and other things the catalog doesn't say get
  "I don't have that information in the store catalog."

Every file is checked before it's saved:

- it follows the runner's Q&A rules: it starts at `[Turn 1]`, turns are numbered with no gaps,
  and each turn has one `Customer:` line and an answer;
- no product codes anywhere;
- every price in an answer is a real catalog price (or a difference between two, or a total);
- every `Totals:` line is the catalog price × quantity, and the `Subtotal` adds up;
- answers have no lists or markdown, stay short (at most 90 words outside a `Totals:` block),
  and contain no left-over draft text such as "let's use" or "wait,".

An existing `KNOVIA_CART_<dataset>_qa.txt` that fails these checks (for example an older file with product
codes) is kept as `KNOVIA_CART_<dataset>_qa.<time>.bak.txt`, and a new one is written.

If a Gemini draft fails a check, Gemini gets one chance to fix it. If it still fails, or the
key or model is rejected, the app uses the offline generator, and the log says why.

## Data handling

Scraped shop data belongs to other companies and is for internal testing only. It stays in
`data/` (git-ignored) and in `data scraping/data/` (also git-ignored). Don't commit it or put
it in issues or pull requests. See *Data handling rules* in the root README.

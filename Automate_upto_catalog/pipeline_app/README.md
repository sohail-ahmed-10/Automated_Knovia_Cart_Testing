# Knovia Catalog Pipeline

This is the **dataset part** of the repository (stages 1–3 in the root README). It's a small
web app that runs these steps for each store URL you enter, one store at a time:

1. **Scrape** the store with `data scraping/scrape_shopify.py` (Shopify stores only).
2. **Format** the scraped `products.csv` into the chat app's catalog upload format. It fills
   any missing values with synthetic data.
3. **Write the Q&A file**: a test conversation of 15–20 turns, with the correct answer for each.
4. **Upload** the catalog in the Knovia Cart UI with Playwright, click
   **Upload and activate**, and wait until the catalog is active.

What it writes follows the **dataset hand-over** in the root README, so the runner can use
it without changes.

## Setup (once)

```powershell
pip install -r pipeline_app/requirements.txt
python -m playwright install chromium
```

## Run

From the `Automate_upto_catalog` folder:

```powershell
python -m pipeline_app.server
```

Open <http://localhost:5050>. Paste one store URL per line and click **Run pipeline**.
The page shows progress for each store, with step status and a live log. Download links
appear as each file is ready. Files from earlier runs are listed at the bottom.

Knovia Cart must be running at `http://localhost:5173`. You can change that URL in the page.

## Output: the dataset hand-over

`data/datasets/<dataset>/` at the repository root. `data/` is git-ignored and is never
committed.

| File | What it is |
|---|---|
| `<dataset>.csv` | The catalog in the chat app's upload format. This is the file that gets uploaded. |
| `<dataset>_qa.txt` | The Q&A file the runner reads: `[Turn N]`, `Customer:`, `Correct answer (English):`. |
| `<dataset>_qa.<time>.bak.txt` | The previous Q&A file, kept when a run writes a new one, in case it was reviewed. |
| `raw/<store>/products.csv`, `variants.csv` | The raw scrape. |
| `upload_result.png` / `upload_error.png` | A screenshot of the upload dialog at the end. |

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
  alternative, compare, product-code lookup, sets, gift wrapping, sale items, keyword search,
  options, price range, a second person's taste, and cart total.

Every file is checked before it's saved:

- it follows the runner's Q&A rules: it starts at `[Turn 1]`, turns are numbered with no gaps,
  and each turn has one `Customer:` line and an answer;
- every product code exists, and every `(CODE, ¥price)` matches the catalog;
- each `(CODE` sits next to that product's own name;
- no answer contains left-over draft text such as "let's use" or "wait,".

If a Gemini draft fails a check, Gemini gets one chance to fix it. If it still fails, or the
key or model is rejected, the app uses the offline generator, and the log says why.

## Data handling

Scraped shop data belongs to other companies and is for internal testing only. It stays in
`data/` (git-ignored) and in `data scraping/data/` (also git-ignored). Don't commit it or put
it in issues or pull requests. See *Data handling rules* in the root README.

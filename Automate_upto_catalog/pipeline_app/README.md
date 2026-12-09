# Knovia Catalog Pipeline

A small web app that runs these steps for each store URL you enter, one store at a time:

1. **Scrape** the store with `data scraping/scrape_shopify.py` (Shopify stores only).
2. **Format** the scraped `products.csv` into the Knovia upload layout used by
   `kurand_products_upload.csv`. It fills any missing values with synthetic data.
3. **Generate a test conversation** of 15–20 turns, laid out like
   `kurand_new_year_conversation.txt`.
4. **Upload** the formatted CSV in the Knovia Cart UI with Playwright, click
   **Upload and activate**, and wait until the catalog is active.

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

## Output

`output/<store>/`

| File | What it is |
|---|---|
| `<store>_products_upload.csv` | The formatted catalog that gets uploaded. |
| `<store>_conversation.txt` | The test conversation, with the correct answer for each turn. |
| `raw/<store>/products.csv`, `variants.csv` | The raw scrape. |
| `upload_result.png` / `upload_error.png` | A screenshot of the upload dialog at the end. |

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
`collection-…`) are removed from `search_word`. When it was run on the original kurand scrape,
the formatter reproduced `kurand_products_upload.csv` exactly for 196 of 200 rows. The other 4
differ by one keyword in `search_word`.

## Conversations

- **With Gemini (free tier works)**: get a key at <https://aistudio.google.com/apikey> and put
  it in `Automate_upto_catalog/.env`. That file is gitignored; `.env.example` is a template:

  ```
  GEMINI_API_KEY=your-key
  GEMINI_MODEL=gemini-3.5-flash-lite
  ```

  The app re-reads `.env` on every run, so you don't need to restart the server after
  editing it. If the free-tier rate limit is hit, it waits 30 seconds and tries again once.
  If the checker finds wrong codes or prices, Gemini gets one chance to fix them. If they're
  still wrong, or the key or model is rejected, the app uses the offline generator and the
  log says why. Gemini writes a new scenario each time, using the kurand script only as a
  format example. One request is made per store.
- **Offline** (the default when there are no credentials): picks a random shopper scenario,
  then a random mix of question types. The types are browse, budget, premium, details, an
  out-of-stock item with an alternative, compare, product-code lookup, sets, gift wrapping,
  sale items, keyword search, options, price range, a second person's taste, and cart total.

Every script is checked afterwards. Each product code it mentions must exist, and each
`(CODE, ¥price)` must match the catalog. Any problems are shown in the UI.

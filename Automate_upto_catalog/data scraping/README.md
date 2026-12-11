# Shopify catalog scraper (Knovia Cart test data)

Pulls a Shopify store's public product catalog into CSV for testing the chatbot.
Default store: **KURAND (kurand.jp)**, an online craft-sake shop.

## Setup
```
pip install requests
```

## Run
```
python scrape_shopify.py                              # kurand.jp, 200 products
python scrape_shopify.py --store yz-store.com --max 150
python scrape_shopify.py --store kanademono.design --max 150
```

Output goes to `data/<store>/`:
- `KNOVIA_CART_products.csv`: one row per product (load this into the chatbot)
- `KNOVIA_CART_variants.csv`: one row per size, volume or color, with price and stock

### KNOVIA_CART_products.csv columns
store, product_id, handle, title, vendor, product_type, tags,
price_min_jpy, price_max_jpy, compare_at_price_jpy, on_sale, available,
variant_count, options, description, url, image_url, published_at, updated_at

## How it behaves
- Checks robots.txt first and stops if `/products.json` is disallowed.
- Waits 2 seconds between pages and backs off when rate-limited.
- Exits with a clear message if a store isn't on Shopify.
- Writes UTF-8 with a BOM so Japanese text opens correctly in Excel.

## Offline mode
If a site blocks the script, open `https://<store>/products.json?limit=250` in a browser,
save the page as JSON, then run:
```
python scrape_shopify.py --store kurand.jp --input-json saved.json
```

## Usage note
This is other companies' data. Use it for internal testing only. Don't republish it,
and don't show it publicly as a demo without the store's permission.
Change `USER_AGENT` in the script to include your real contact email.

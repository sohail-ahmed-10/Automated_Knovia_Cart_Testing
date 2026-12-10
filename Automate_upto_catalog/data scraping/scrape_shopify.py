#!/usr/bin/env python3
"""
Scrape a Shopify store's public product catalog into a flat CSV.

Uses the public /products.json endpoint that Shopify storefronts expose.
Default target: KURAND (kurand.jp), a Japanese craft-sake online shop.

Usage:
    python scrape_shopify.py                       # kurand.jp, up to 200 products
    python scrape_shopify.py --store yz-store.com --max 150
    python scrape_shopify.py --input-json saved.json   # offline: parse a saved products.json

Output (in ./data/<store>/):
    KNOVIA_CART_products.csv   one row per product  (main file for the chatbot)
    KNOVIA_CART_variants.csv   one row per variant  (size / volume / color level detail)
"""

import argparse
import csv
import html
import json
import re
import sys
import time
import urllib.robotparser
from html.parser import HTMLParser
from pathlib import Path

import requests

USER_AGENT = "KnoviaCartResearchBot/0.1 (internal testing; contact: you@example.com)"
PAGE_SIZE = 250          # Shopify max per page
DELAY_SECONDS = 2.0      # be polite between requests
TIMEOUT = 20
#: Every file the pipeline saves starts with this.
FILE_PREFIX = "KNOVIA_CART_"


# ---------------------------------------------------------------- helpers

class _TextExtractor(HTMLParser):
    """Turn product body_html into readable plain text, keeping line breaks."""
    BLOCK_TAGS = {"p", "br", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6"}

    def __init__(self):
        super().__init__()
        self.parts = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        elif tag in self.BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip:
            self._skip -= 1
        elif tag in self.BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def html_to_text(raw: str) -> str:
    if not raw:
        return ""
    p = _TextExtractor()
    p.feed(raw)
    text = html.unescape("".join(p.parts))
    text = text.replace("　", " ")                 # full-width space
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text)
    return text.strip()


def to_int_price(value):
    """Shopify prices are strings like '3300.00'. JPY has no decimals."""
    if value in (None, ""):
        return None
    try:
        return int(round(float(value)))
    except ValueError:
        return None


def normalize_store(store: str) -> str:
    store = store.strip().lower()
    store = re.sub(r"^https?://", "", store)
    return store.rstrip("/")


# ---------------------------------------------------------------- fetching

def check_robots(base: str, session: requests.Session) -> bool:
    rp = urllib.robotparser.RobotFileParser()
    try:
        r = session.get(f"{base}/robots.txt", timeout=TIMEOUT)
        rp.parse(r.text.splitlines() if r.ok else [])
    except requests.RequestException:
        print("  ! could not read robots.txt, continuing carefully")
        return True
    allowed = rp.can_fetch(USER_AGENT, f"{base}/products.json")
    print(f"  robots.txt allows /products.json: {allowed}")
    return allowed


def fetch_products(store: str, max_products: int) -> list:
    base = f"https://{store}"
    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json"})

    if not check_robots(base, session):
        sys.exit("Stopped: robots.txt disallows /products.json for this store.")

    products, page = [], 1
    while len(products) < max_products:
        url = f"{base}/products.json?limit={PAGE_SIZE}&page={page}"
        print(f"  GET {url}")
        try:
            r = session.get(url, timeout=TIMEOUT)
        except requests.RequestException as e:
            sys.exit(f"Request failed: {e}")

        if r.status_code == 429:
            print("  rate-limited, waiting 30s...")
            time.sleep(30)
            continue
        if r.status_code != 200:
            sys.exit(f"HTTP {r.status_code} — this store may not be on Shopify "
                     f"or has disabled the public catalog.")
        try:
            batch = r.json().get("products", [])
        except ValueError:
            sys.exit("Response was not JSON — probably not a Shopify store.")

        if not batch:
            break
        products.extend(batch)
        page += 1
        time.sleep(DELAY_SECONDS)

    return products[:max_products]


# ---------------------------------------------------------------- flattening

def flatten(products: list, store: str):
    product_rows, variant_rows = [], []

    for p in products:
        variants = p.get("variants") or []
        options = p.get("options") or []
        images = p.get("images") or []

        prices = [to_int_price(v.get("price")) for v in variants]
        prices = [x for x in prices if x is not None]
        compare = [to_int_price(v.get("compare_at_price")) for v in variants]
        compare = [x for x in compare if x]

        # e.g. "容量: 720ml / 1800ml | 種類: 単品 / ギフト箱"
        option_summary = " | ".join(
            f"{o.get('name')}: {' / '.join(map(str, o.get('values', [])))}"
            for o in options
            if o.get("values") and o.get("values") != ["Default Title"]
        )

        tags = p.get("tags") or []
        if isinstance(tags, str):
            tags = [t.strip() for t in tags.split(",") if t.strip()]

        product_rows.append({
            "store": store,
            "product_id": p.get("id"),
            "handle": p.get("handle"),
            "title": (p.get("title") or "").strip(),
            "vendor": p.get("vendor") or "",
            "product_type": p.get("product_type") or "",
            "tags": ", ".join(tags),
            "price_min_jpy": min(prices) if prices else "",
            "price_max_jpy": max(prices) if prices else "",
            "compare_at_price_jpy": max(compare) if compare else "",
            "on_sale": bool(compare and prices and max(compare) > min(prices)),
            "available": any(v.get("available") for v in variants),
            "variant_count": len(variants),
            "options": option_summary,
            "description": html_to_text(p.get("body_html") or ""),
            "url": f"https://{store}/products/{p.get('handle')}",
            "image_url": images[0].get("src") if images else "",
            "published_at": p.get("published_at") or "",
            "updated_at": p.get("updated_at") or "",
        })

        for v in variants:
            variant_rows.append({
                "store": store,
                "product_id": p.get("id"),
                "variant_id": v.get("id"),
                "product_title": (p.get("title") or "").strip(),
                "variant_title": v.get("title") if v.get("title") != "Default Title" else "",
                "option1": v.get("option1") or "",
                "option2": v.get("option2") or "",
                "option3": v.get("option3") or "",
                "sku": v.get("sku") or "",
                "price_jpy": to_int_price(v.get("price")) or "",
                "compare_at_price_jpy": to_int_price(v.get("compare_at_price")) or "",
                "available": bool(v.get("available")),
                "requires_shipping": v.get("requires_shipping"),
                "grams": v.get("grams") or "",
            })

    return product_rows, variant_rows


def write_csv(path: Path, rows: list):
    if not rows:
        print(f"  (no rows for {path.name})")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    # utf-8-sig so Japanese opens correctly in Excel
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print(f"  wrote {len(rows):>4} rows -> {path}")


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser(description="Scrape a Shopify store catalog to CSV")
    ap.add_argument("--store", default="kurand.jp", help="store domain (default: kurand.jp)")
    ap.add_argument("--max", type=int, default=200, help="max products to keep (default: 200)")
    ap.add_argument("--out", default="data", help="output folder (default: ./data)")
    ap.add_argument("--input-json", help="parse a saved products.json instead of fetching")
    args = ap.parse_args()

    store = normalize_store(args.store)
    print(f"Store: {store}")

    if args.input_json:
        products = json.loads(Path(args.input_json).read_text(encoding="utf-8")).get("products", [])
        products = products[: args.max]
    else:
        products = fetch_products(store, args.max)

    print(f"  fetched {len(products)} products")
    product_rows, variant_rows = flatten(products, store)

    out_dir = Path(args.out) / store.replace(".", "_")
    write_csv(out_dir / f"{FILE_PREFIX}products.csv", product_rows)
    write_csv(out_dir / f"{FILE_PREFIX}variants.csv", variant_rows)

    available = sum(1 for r in product_rows if r["available"])
    with_desc = sum(1 for r in product_rows if r["description"])
    print(f"Done. {available}/{len(product_rows)} in stock, "
          f"{with_desc}/{len(product_rows)} have descriptions.")


if __name__ == "__main__":
    main()

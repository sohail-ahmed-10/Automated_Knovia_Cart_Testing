"""
Turn the scraper's products.csv into the Knovia Cart upload format
(same layout as kurand_products_upload.csv):

    id, category, product_name, product_code, jan_cd, search_word,
    description, price, stock

Missing values are filled with synthetic data, and every filled cell is
recorded so the UI can show what was invented.
"""

import csv
import hashlib
import io
import random
import re
import statistics
from pathlib import Path

UPLOAD_COLUMNS = ["id", "category", "product_name", "product_code", "jan_cd",
                  "search_word", "description", "price", "stock"]

IN_STOCK_QTY = 10
MAX_OPTION_WORD = 20
OUT_OF_STOCK_TAGS = {"在庫なし", "out of stock", "sold out", "soldout"}     # long option labels (bundle names) are left out of search_word

# Shopify tags that are internal flags rather than useful search words.
STOP_TAGS = {
    "hidden recommendation", "在庫あり", "在庫なし", "売切", "販売中", "定期便追加不可",
    "ラッピング指定不可", "飲食店割引対象", "p2c", "クーポン適用可能", "メンバーシップ対象商品",
    "一般販売", "基本送料無料配送可能", "送料無料配送可能", "高単価商品", "予約商品同梱不可",
    "e-gift不可", "同梱不可", "代引不可", "配送遅延", "one_time_buy", "同梱限定", "複数購入不可",
    "outlet-product", "appify:restock", "label__new", "sale", "in stock", "out of stock",
}
STOP_TAG_PATTERNS = [
    re.compile(p, re.I) for p in (
        r"^recommend-", r"^collection", r"^\|?sh_", r"^label__", r"^appify:", r"^kakutei",
        r" - ",                       # "<title> - 720ml" variant echoes
        r"^\d{4}\s*単発$", r"^\d{4}/\dQ単発$", r"^\d{4}年\d{1,2}月",
        r"^[a-z0-9]+(?:[-_][a-z0-9]+)+$",   # slug-like ids: ys-new, tipo-sync
        r"ranking$", r"^weekl?y", r"^\w+\d{8}$",
    )
]

JA_RE = re.compile(r"[぀-ヿ一-鿿]")


def _parses_as_full_row(line: str) -> bool:
    """True when this one physical line reads as a complete upload row by itself."""
    try:
        parsed = list(csv.reader([line], strict=True))
    except csv.Error:
        return False
    return len(parsed) == 1 and len(parsed[0]) == len(UPLOAD_COLUMNS)


def guard_multiline_description(row: dict) -> dict:
    """Keep the chat app's CSV reader from splitting a multi-line description.

    While reading a quoted multi-line cell, the chat app treats any later line that
    parses as a full row on its own (8 commas, so 9 columns) as the start of a new row,
    and rejects the upload. A description sentence with exactly 8 commas triggers that.
    For each such line, the last comma becomes a semicolon, which keeps the text readable.
    """
    for _ in range(100):
        buf = io.StringIO()
        csv.DictWriter(buf, fieldnames=UPLOAD_COLUMNS).writerow(row)
        record_lines = buf.getvalue().splitlines()
        bad = next((ln for ln in record_lines[1:] if _parses_as_full_row(ln)), None)
        if bad is None:
            return row
        desc_lines = row["description"].split("\n")
        for j in range(1, len(desc_lines)):
            text = desc_lines[j]
            if "," in text and bad.startswith(text.replace('"', '""')):
                cut = text.rindex(",")
                desc_lines[j] = text[:cut] + ";" + text[cut + 1:]
                break
        else:
            return row          # not inside the description; leave it for the app to report
        row["description"] = "\n".join(desc_lines)
    return row


def is_japanese(rows) -> bool:
    sample = " ".join((r.get("title") or "") + (r.get("description") or "")[:200] for r in rows[:50])
    return len(JA_RE.findall(sample)) > len(sample) * 0.1


def code_prefix(store: str) -> str:
    """kurand.jp -> KR, yz-store.com -> YZ, kanademono.design -> KN."""
    name = re.sub(r"[^a-z]", "", store.lower().split(".")[0]) or "xx"
    first = name[0]
    rest = [c for c in name[1:] if c not in "aeiou"] or list(name[1:]) or ["x"]
    return (first + rest[0]).upper()


def ean13(index: int) -> str:
    """In-store EAN-13: '2' + 11-digit sequence + check digit (matches the sample)."""
    body = f"2{index:011d}"
    total = sum(int(d) * (3 if i % 2 else 1) for i, d in enumerate(body))
    return body + str((10 - total % 10) % 10)


def keep_tag(tag: str, category: str, vendor: str) -> bool:
    low = tag.lower()
    if not tag or low in STOP_TAGS or tag in (category, vendor):
        return False
    return not any(p.search(tag) for p in STOP_TAG_PATTERNS)


def parse_options(options: str):
    """'容量: 720ml / 1800ml | 種類: 単品' -> [('容量', ['720ml', '1800ml']), ...]"""
    out = []
    for part in (options or "").split(" | "):
        if ":" not in part:
            continue
        name, values = part.split(":", 1)
        vals = [v.strip() for v in values.split(" / ") if v.strip()]
        if vals:
            out.append((name.strip(), vals))
    return out


def to_int(value):
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return None


def truthy(value) -> bool:
    return str(value).strip().lower() in ("true", "1", "yes")


def guess_category(row, tags, ja: bool) -> str:
    for t in tags:
        if keep_tag(t, "", row.get("vendor") or "") and len(t) <= 20:
            return t
    return "その他" if ja else "General"


def synth_description(name, category, vendor, options, ja: bool) -> str:
    opt = "、".join(f"{n}（{' / '.join(v)}）" for n, v in options) if ja else \
        "; ".join(f"{n}: {', '.join(v)}" for n, v in options)
    if ja:
        text = f"{vendor}がお届けする{category}「{name}」です。品質と使いやすさにこだわった人気の商品で、ご自宅用にも贈り物にもおすすめです。"
        if opt:
            text += f"{opt}からお選びいただけます。"
    else:
        text = (f"{name} is a {category.lower()} item from {vendor}. "
                f"Carefully made and easy to enjoy, it works well for yourself or as a gift.")
        if opt:
            text += f" Available options: {opt}."
    return text


def format_catalog(products_csv: Path, out_csv: Path, store: str, seed: int = 7):
    """Returns (rows, report). report lists synthesized cells per column."""
    rng = random.Random(seed)
    with products_csv.open(encoding="utf-8-sig", newline="") as f:
        src = list(csv.DictReader(f))
    if not src:
        raise ValueError(f"{products_csv} has no products")

    ja = is_japanese(src)
    prefix = code_prefix(store)
    store_name = store.split(".")[0]
    report = {c: 0 for c in UPLOAD_COLUMNS}
    report["examples"] = []

    def note(col, name, value):
        report[col] += 1
        if len(report["examples"]) < 30:
            report["examples"].append({"column": col, "product": name, "value": str(value)[:80]})

    # price fallback per category: median of real prices
    by_cat = {}
    for r in src:
        p = to_int(r.get("price_min_jpy"))
        if p:
            by_cat.setdefault((r.get("product_type") or "").strip(), []).append(p)
    all_prices = [p for ps in by_cat.values() for p in ps]
    overall = int(statistics.median(all_prices)) if all_prices else 3000

    rows, seen_ids = [], set()
    for i, r in enumerate(src, start=1):
        tags = [t.strip() for t in (r.get("tags") or "").split(",") if t.strip()]
        vendor = (r.get("vendor") or "").strip()
        name = (r.get("title") or "").strip()
        category = (r.get("product_type") or "").strip()
        options = parse_options(r.get("options") or "")

        if not vendor:
            vendor = store_name
            note("search_word", name or f"#{i}", f"vendor -> {vendor}")
        if not category:
            category = guess_category(r, tags, ja)
            note("category", name or f"#{i}", category)
        if not name:
            name = f"{vendor} {category} {i:03d}"
            note("product_name", name, name)

        pid = (r.get("product_id") or "").strip()
        if not pid or pid in seen_ids:
            pid = str(int(hashlib.sha1(f"{store}:{name}:{i}".encode()).hexdigest()[:12], 16))[:14]
            note("id", name, pid)
        seen_ids.add(pid)

        price_min, price_max = to_int(r.get("price_min_jpy")), to_int(r.get("price_max_jpy"))
        if price_min is None:          # empty cell -> synthesize; a real 0 is kept
            base = by_cat.get(category) or [overall]
            price_min = max(100, int(round(statistics.median(base) * rng.uniform(0.8, 1.2), -1)))
            price_max = price_min
            note("price", name, price_min)

        # Shopify's flag, overridden by an explicit "out of stock" tag
        available = truthy(r.get("available")) and not (
            {t.lower() for t in tags} & OUT_OF_STOCK_TAGS)
        compare_at = to_int(r.get("compare_at_price_jpy"))

        # description: scraped text + structured facts, like the sample file
        desc = (r.get("description") or "").strip()
        if not desc:
            desc = synth_description(name, category, vendor, options, ja)
            note("description", name, desc)
        lines = [desc, f"{'ブランド' if ja else 'Brand'}: {vendor}"]
        lines += [f"{n}: {' / '.join(v)}" for n, v in options]
        if price_max and price_max != price_min:
            lines.append(f"価格帯: {price_min:,}円〜{price_max:,}円" if ja
                         else f"Price range: ¥{price_min:,}–¥{price_max:,}")
        if not available:
            lines.append("在庫切れ" if ja else "Out of stock")
        if compare_at and compare_at > price_min:
            lines.append(f"セール中 (通常価格 {compare_at}円)" if ja
                         else f"On sale (regular price ¥{compare_at:,})")

        words = [vendor, category] + [t for t in tags if keep_tag(t, category, vendor)]
        for _, vals in options:
            words += [v for v in vals if len(v) <= MAX_OPTION_WORD]
        search_word = "|".join(dict.fromkeys(w for w in words if w))

        rows.append(guard_multiline_description({
            "id": pid,
            "category": category,
            "product_name": name,
            "product_code": f"{prefix}{i:04d}",
            "jan_cd": ean13(i),
            "search_word": search_word,
            "description": "\n".join(lines),
            "price": price_min,
            "stock": IN_STOCK_QTY if available else 0,
        }))

    out_csv.parent.mkdir(parents=True, exist_ok=True)
    with out_csv.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=UPLOAD_COLUMNS)
        w.writeheader()
        w.writerows(rows)
    report["language"] = "ja" if ja else "en"
    report["total"] = len(rows)
    return rows, report

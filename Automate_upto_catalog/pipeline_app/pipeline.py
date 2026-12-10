"""
The dataset part of the pipeline for one shop, as four steps the server calls in order:

    scrape -> format -> Q&A file -> load catalog (upload and activate in the chat app)

They write the dataset hand-over (see the root README):
data/datasets/<dataset>/KNOVIA_CART_<dataset>.csv and KNOVIA_CART_<dataset>_qa.txt, and leave the catalog active in the chat app. data/ is git-ignored.
Every step takes a `log` function and raises an exception with a readable message on failure.
"""

import os
import re
import subprocess
import sys
import time
from pathlib import Path

from . import settings
from .conversation import format_errors, generate_conversation, is_minor, load_catalog, validate
from .formatter import format_catalog

ROOT = Path(__file__).resolve().parent.parent          # Automate_upto_catalog/
REPO = ROOT.parent                                      # repository root
SCRAPER = ROOT / "data scraping" / "scrape_shopify.py"
DATASETS = REPO / "data" / "datasets"
EXAMPLE_CONVERSATION = Path(__file__).resolve().parent / "examples" / "format_example_qa.txt"

#: Every file the pipeline saves, sends or receives starts with this.
FILE_PREFIX = "KNOVIA_CART_"
#: The scraper's output in data/datasets/<dataset>/raw/<store>/.
RAW_PRODUCTS_CSV = f"{FILE_PREFIX}products.csv"

HOST_PREFIXES = ("www", "shop", "store", "online", "onlinestore", "jp", "en")


def normalize_store(url: str) -> str:
    """https://www.kurand.jp/collections/x -> kurand.jp"""
    s = url.strip().lower()
    s = re.sub(r"^https?://", "", s)
    s = s.split("/")[0].split("?")[0]
    return s[4:] if s.startswith("www.") else s


def dataset_name(store: str) -> str:
    """Dataset folder name: lower-case letters, digits, - and _ (kurand.jp -> kurand,
    shop.ippodo-tea.co.jp -> ippodo-tea)."""
    labels = store.split(".")
    while len(labels) > 2 and labels[0] in HOST_PREFIXES:
        labels = labels[1:]
    return re.sub(r"[^a-z0-9_-]+", "-", labels[0]).strip("-_") or "shop"


def dataset_dir(dataset: str) -> Path:
    path = DATASETS / dataset
    path.mkdir(parents=True, exist_ok=True)
    # data/ must never be committed. The root .gitignore covers it; this file keeps it out
    # of Git even on a branch without that rule (it ignores everything, including itself).
    guard = REPO / "data" / ".gitignore"
    if not guard.exists():
        guard.write_text("*\n", encoding="utf-8")
    return path


# --- 1. scrape ---------------------------------------------------------------------------

def scrape(store: str, dataset: str, max_products: int, log, on_process=None) -> Path:
    """Runs data scraping/scrape_shopify.py; returns the raw KNOVIA_CART_products.csv.

    on_process(proc) receives the scraper's process, so the caller can stop it."""
    raw_dir = dataset_dir(dataset) / "raw"
    cmd = [sys.executable, "-u", str(SCRAPER), "--store", store, "--max", str(max_products),
           "--out", str(raw_dir)]
    log(f"scrape_shopify.py --store {store} --max {max_products}")
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    proc = subprocess.Popen(cmd, cwd=SCRAPER.parent, stdout=subprocess.PIPE, env=env,
                            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
    if on_process:
        on_process(proc)
    last = ""
    for line in proc.stdout:
        if line.strip():
            last = line.strip()
            log(line.rstrip())
    if proc.wait() != 0:
        raise RuntimeError(last or "the scraper stopped with an error (see the log)")
    found = sorted(raw_dir.glob(f"*/{RAW_PRODUCTS_CSV}"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not found:
        raise RuntimeError(f"the scraper wrote no {RAW_PRODUCTS_CSV}")
    return found[0]


# --- 2. format ---------------------------------------------------------------------------

def format_dataset(products_csv: Path, store: str, dataset: str, log) -> dict:
    """Writes data/datasets/<dataset>/KNOVIA_CART_<dataset>.csv in the chat app's upload format."""
    catalog_csv = dataset_dir(dataset) / f"{FILE_PREFIX}{dataset}.csv"
    rows, report = format_catalog(products_csv, catalog_csv, store)
    filled = {k: v for k, v in report.items() if isinstance(v, int) and v and k != "total"}
    in_stock = sum(1 for r in rows if r["stock"])
    log(f"Formatted {len(rows)} products ({report['language']}), {in_stock} in stock; "
        f"filled with synthetic data: {filled or 'nothing'}")
    return {"catalog_csv": catalog_csv, "products": len(rows), "in_stock": in_stock, "synthetic": filled}


# --- 3. Q&A file -------------------------------------------------------------------------

def write_qa(catalog_csv: Path, store: str, dataset: str, log, new: bool = False) -> dict:
    """Writes data/datasets/<dataset>/KNOVIA_CART_<dataset>_qa.txt.

    An existing Q&A file is kept when it still fits the catalog (names and prices) and the
    assistant's answer style (see conversation.py): it may have been reviewed, and runs can
    only be compared when they use the same answer key. new=True (or a file that no longer fits) writes a new one; the old file is
    kept as KNOVIA_CART_<dataset>_qa.<time>.bak.txt."""
    qa_txt = dataset_dir(dataset) / f"{FILE_PREFIX}{dataset}_qa.txt"
    if qa_txt.exists():
        text = qa_txt.read_text(encoding="utf-8-sig")
        problems = [i for i in validate(text, load_catalog(catalog_csv)) if not is_minor(i)]
        if not new and not problems:
            turns = len(re.findall(r"^\[Turn \d+\]", text, re.M))
            log(f"Kept the existing {qa_txt.name} ({turns} turns): it still fits the catalog")
            return {"qa_txt": qa_txt, "turns": turns, "generator": "existing file", "issues": [],
                    "kept": True}
        if problems and not new:
            log(f"The existing {qa_txt.name} no longer fits the catalog or the answer style ({problems[0]}); writing a new one")
        backup = qa_txt.with_name(f"{FILE_PREFIX}{dataset}_qa.{time.strftime('%Y%m%d_%H%M%S')}.bak.txt")
        qa_txt.replace(backup)
        log(f"Previous Q&A file kept as {backup.name}")

    info = generate_conversation(catalog_csv, qa_txt, store, EXAMPLE_CONVERSATION, use_llm=True,
                                 api_key=settings.gemini_api_key(), model=settings.gemini_model(),
                                 log=log)
    if format_errors(qa_txt.read_text(encoding="utf-8")):
        raise RuntimeError(f"{qa_txt.name} does not follow the Q&A format")
    log(f"Q&A file: {info['turns']} turns via {info['generator']}"
        + (f"; warnings: {info['issues']}" if info["issues"] else "; prices, totals and answer style checked"))
    return {"qa_txt": qa_txt, **info, "kept": False}


# --- 4. load catalog ---------------------------------------------------------------------

def load_into_chat_app(catalog_csv: Path, products: int, chat_ui_url: str, headless: bool, log) -> dict:
    """Uploads the catalog in the chat UI, clicks Upload and activate, waits until it is active."""
    from .uploader import upload_catalog          # Playwright: imported only when needed

    res = upload_catalog(catalog_csv, base_url=chat_ui_url, headless=headless, skip_invalid=False,
                         screenshot_dir=catalog_csv.parent, log=log)
    log(f"Upload result: {res['message']}")
    if not res["ok"]:
        raise RuntimeError(res["message"])
    active = res.get("products")
    if active is not None and active != products:
        log(f"Warning: the chat app reports {active} active products; the catalog has {products}")
    return res

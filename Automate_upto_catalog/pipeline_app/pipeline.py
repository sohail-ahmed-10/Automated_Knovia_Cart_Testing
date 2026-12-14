"""
The dataset part of the pipeline for one shop, as four steps the server calls in order:

    scrape -> format -> Q&A file -> load catalog (the Cart repo's seed script, checked through the chat API)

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

#: The seed script's summary line: "Seeded tenant 'dev': 200 products, 600 chunks -> ...".
SEEDED_LINE = re.compile(r"Seeded tenant '([^']+)': (\d+) products, (\d+) chunks")
SEED_TIMEOUT_S = 900


def cart_python(repo: Path) -> Path:
    """The Python of the Cart repo's .venv (Windows or Linux layout)."""
    for candidate in (repo / ".venv" / "Scripts" / "python.exe", repo / ".venv" / "bin" / "python"):
        if candidate.is_file():
            return candidate
    raise RuntimeError(f"{repo} has no .venv: set it up once in that folder with .\\scripts\\dev.ps1 setup "
                       "(Linux/macOS: make setup)")


def _run_seed(cmd: list[str], cwd: Path, log) -> tuple[int, list[str]]:
    """Runs the seed script, logs each line it prints, returns (exit code, lines)."""
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding="utf-8", errors="replace")
    lines: list[str] = []
    started = time.monotonic()
    assert proc.stdout is not None
    for raw in proc.stdout:
        line = raw.rstrip()
        lines.append(line)
        if line:
            log(line)
        if time.monotonic() - started > SEED_TIMEOUT_S:
            proc.kill()
            lines.append(f"no result within {SEED_TIMEOUT_S} s; stopped")
            break
    return proc.wait(), lines


def _active_products(api_url: str, attempts: int = 3) -> int | None:
    """total_products from the chat API's GET /v1/categories, or None (503: no active catalog)."""
    import json
    import urllib.error
    import urllib.request

    url = f"{api_url.rstrip('/')}/v1/categories".replace("://localhost:", "://127.0.0.1:")
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(url, timeout=30) as resp:  # noqa: S310 (local URL from settings)
                return int(json.loads(resp.read().decode("utf-8")).get("total_products") or 0)
        except urllib.error.HTTPError:
            return None
        except (OSError, ValueError):
            if attempt + 1 < attempts:
                time.sleep(2)
    return None


def load_into_chat_app(catalog_csv: Path, products: int, cart_repo: str | None, api_url: str, log,
                       run_seed=None, active_products=None) -> dict:
    """Seeds the catalog with the Cart repo's own script (scripts/seed_catalog.py: new index,
    alias swap), then checks through the chat API that the catalog is active.

    The script reads the Cart repo's .env for the tenant, OpenSearch and the embedder, so the
    catalog lands where the running Cart reads it. `run_seed` and `active_products` are for tests."""
    if not cart_repo:
        raise RuntimeError("KC_CART_REPO is not set: add the Knovia Cart repo's folder to runner/.env, "
                           "e.g. KC_CART_REPO=D:\\-BJIT-_Ecommerce_RaaS")
    repo = Path(cart_repo)
    if not (repo / "scripts" / "seed_catalog.py").is_file():
        raise RuntimeError(f"{repo} is not the Knovia Cart repo (no scripts/seed_catalog.py): check KC_CART_REPO")
    python = cart_python(repo)

    cmd = [str(python), "scripts/seed_catalog.py", "--file", str(Path(catalog_csv).resolve())]
    log(f"Seeding the catalog with {repo / 'scripts' / 'seed_catalog.py'}")
    code, lines = (run_seed or _run_seed)(cmd, repo, log)
    seeded = next((m for m in map(SEEDED_LINE.search, lines) if m), None)
    if code != 0 or seeded is None:
        last = next((line.strip() for line in reversed(lines) if line.strip()), f"exit code {code}")
        raise RuntimeError(f"seeding the catalog failed: {last}")
    skipped = sum(1 for line in lines if line.strip().startswith("skipped:"))

    active = (active_products or _active_products)(api_url)
    if not active:
        raise RuntimeError(f"the catalog was seeded, but the chat API at {api_url} does not list it "
                           "(is Cart running? start it with .\\scripts\\dev.ps1 run in the Cart repo)")
    if active != products:
        log(f"Warning: the chat app reports {active} active products; the catalog has {products}")
    message = seeded.string.strip()
    log(f"Load result: {active} products active")
    return {"ok": True, "products": active, "message": message, "screenshot": None,
            "tenant": seeded.group(1), "skipped_rows": skipped}

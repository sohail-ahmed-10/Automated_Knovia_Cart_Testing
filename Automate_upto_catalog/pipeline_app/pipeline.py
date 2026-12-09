"""
Runs the four steps for each store URL, one store at a time:
  scrape -> format -> conversation -> upload to Knovia Cart

State lives in a Job object that the web server reads for the progress view.
"""

import os
import re
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from .conversation import generate_conversation
from .formatter import format_catalog
from . import settings

ROOT = Path(__file__).resolve().parent.parent
SCRAPER = ROOT / "data scraping" / "scrape_shopify.py"
OUTPUT = ROOT / "output"
EXAMPLE_CONVERSATION = Path(__file__).resolve().parent / "examples" / "kurand_new_year_conversation.txt"

STEPS = ["scrape", "format", "conversation", "upload"]


def normalize_store(url: str) -> str:
    s = url.strip().lower()
    s = re.sub(r"^https?://", "", s)
    s = s.split("/")[0].split("?")[0]
    return s[4:] if s.startswith("www.") else s


def slug(store: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", store).strip("_")


class StoreRun:
    def __init__(self, url):
        self.url = url
        self.store = normalize_store(url)
        self.slug = slug(self.store)
        self.steps = {s: "pending" for s in STEPS}
        self.logs = []
        self.files = {}
        self.stats = {}
        self.error = None

    def to_dict(self):
        return {"url": self.url, "store": self.store, "slug": self.slug, "steps": self.steps,
                "logs": self.logs[-200:], "files": self.files, "stats": self.stats, "error": self.error}


class Job:
    def __init__(self, urls, options):
        self.id = uuid.uuid4().hex[:8]
        self.options = options
        self.stores = [StoreRun(u) for u in urls]
        self.status = "queued"
        self.started = time.time()
        self.finished = None

    def to_dict(self):
        return {"id": self.id, "status": self.status, "options": self.options,
                "started": self.started, "finished": self.finished,
                "stores": [s.to_dict() for s in self.stores]}


def run_step(run: StoreRun, name, fn):
    run.steps[name] = "running"
    try:
        out = fn()
        run.steps[name] = "done"
        return out
    except Exception as e:
        run.steps[name] = "failed"
        run.error = f"{name}: {e}"
        run.logs.append(f"[{name}] ERROR {e}")
        raise


def scrape(run: StoreRun, max_products: int, log):
    raw_dir = OUTPUT / run.slug / "raw"
    cmd = [sys.executable, "-u", str(SCRAPER), "--store", run.store,
           "--max", str(max_products), "--out", str(raw_dir)]
    log("$ scrape_shopify.py --store " + run.store + f" --max {max_products}")
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    proc = subprocess.Popen(cmd, cwd=SCRAPER.parent, stdout=subprocess.PIPE, env=env,
                            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
    last = ""
    for line in proc.stdout:
        if line.strip():
            last = line.strip()
            log(line.rstrip())
    if proc.wait() != 0:
        raise RuntimeError(last or "scraper exited with an error (see log)")
    found = list(raw_dir.glob("*/products.csv"))
    if not found:
        raise RuntimeError("scraper produced no products.csv")
    return found[0]


def process_store(run: StoreRun, opts):
    def log(msg):
        run.logs.append(f"{time.strftime('%H:%M:%S')} {msg}")

    out_dir = OUTPUT / run.slug
    out_dir.mkdir(parents=True, exist_ok=True)

    products_csv = run_step(run, "scrape", lambda: scrape(run, opts["max_products"], log))
    run.files["raw_products"] = str(products_csv.relative_to(OUTPUT)).replace("\\", "/")

    upload_csv = out_dir / f"{run.slug}_products_upload.csv"

    def do_format():
        rows, report = format_catalog(products_csv, upload_csv, run.store)
        filled = {k: v for k, v in report.items() if isinstance(v, int) and v and k != "total"}
        log(f"Formatted {len(rows)} products ({report['language']}); "
            f"synthetic values: {filled or 'none'}")
        run.stats.update(products=len(rows), in_stock=sum(1 for r in rows if r["stock"]),
                         synthetic=filled)
        return rows

    run_step(run, "format", do_format)
    run.files["upload_csv"] = f"{run.slug}/{upload_csv.name}"

    conv_txt = out_dir / f"{run.slug}_conversation.txt"

    def do_conversation():
        info = generate_conversation(upload_csv, conv_txt, run.store, EXAMPLE_CONVERSATION,
                                     use_llm=opts["use_llm"], api_key=settings.gemini_api_key(),
                                     model=settings.gemini_model(), log=log)
        log(f"Conversation: {info['turns']} turns via {info['generator']}"
            + (f"; check warnings: {info['issues']}" if info["issues"] else "; all codes and prices verified"))
        run.stats.update(turns=info["turns"], generator=info["generator"], conversation_issues=info["issues"])

    run_step(run, "conversation", do_conversation)
    run.files["conversation"] = f"{run.slug}/{conv_txt.name}"

    if not opts["upload"]:
        run.steps["upload"] = "skipped"
        return

    def do_upload():
        from .uploader import upload_catalog
        res = upload_catalog(upload_csv, base_url=opts["knovia_url"], headless=opts["headless"],
                             skip_invalid=opts["skip_invalid"], screenshot_dir=out_dir, log=log)
        if res.get("screenshot"):
            run.files["upload_screenshot"] = f"{run.slug}/{Path(res['screenshot']).name}"
        log(f"Upload result: {res['message']}")
        if not res["ok"]:
            raise RuntimeError(res["message"])
        run.stats["active_products"] = res["products"]

    run_step(run, "upload", do_upload)


_lock = threading.Lock()
current_job = None


def start_job(urls, options):
    """Starts a background job; returns it, or None if one is already running."""
    global current_job
    if not _lock.acquire(blocking=False):
        return None
    job = Job(urls, options)
    current_job = job

    def worker():
        try:
            job.status = "running"
            for run in job.stores:
                try:
                    process_store(run, options)
                except Exception:
                    pass            # recorded on the run; carry on with the next URL
                for s in STEPS:
                    if run.steps[s] == "pending":
                        run.steps[s] = "skipped"
            failed = sum(1 for r in job.stores if r.error)
            job.status = "done" if not failed else ("failed" if failed == len(job.stores) else "partial")
        finally:
            job.finished = time.time()
            _lock.release()

    threading.Thread(target=worker, daemon=True).start()
    return job

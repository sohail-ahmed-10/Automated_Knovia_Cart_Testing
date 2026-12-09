"""One job = a list of shop URLs, run one after another through the whole pipeline:

    scrape -> format -> qa -> load            dataset part (Automate_upto_catalog/pipeline_app)
    -> chat -> evaluate -> report             runner (runner/, started as `python -m runner run`)
    -> next URL

Shops run one at a time: the chat app has one active catalog, and loading the next shop
replaces it. A failed shop is recorded and the job goes on with the next URL.

The dashboard polls Job.to_dict(). While the runner works, its output is followed line by line
(turn progress, stage changes); run.json and summary.json are read once it has finished, since
reading run.json while the runner replaces it can make that replace fail on Windows.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from . import config

STAGES = ("scrape", "format", "qa", "load", "chat", "evaluate", "report")
RUNNER_STAGES = ("chat", "evaluate", "report")
#: Files of a run folder the dashboard offers for download.
RUN_FILES = ("evaluation_report.pdf", "evaluation.csv", "evaluation.json", "summary.md",
             "conversation.json", "run.log")


class Stopped(Exception):
    """The user pressed Stop."""


class StageError(Exception):
    pass


def _now() -> float:
    return time.time()


def _ts(iso: str | None) -> float | None:
    try:
        return datetime.fromisoformat(iso).timestamp() if iso else None
    except ValueError:
        return None


class ShopRun:
    def __init__(self, url: str, steps) -> None:
        self.url = url.strip()
        self.store = steps.normalize_store(url)
        self.dataset = steps.dataset_name(self.store)
        self.status = "queued"          # queued, running, done, failed, stopped, skipped
        self.error: str | None = None
        self.stages = {s: {"status": "pending", "started": None, "finished": None, "note": None,
                           "error": None} for s in STAGES}
        self.log: list[dict[str, Any]] = []
        self.files: dict[str, str] = {}     # label -> path relative to data/
        self.facts: dict[str, Any] = {}
        self.run_id: str | None = None
        self.turns: list[dict[str, Any]] = []
        self.result: dict[str, Any] | None = None
        self.proc: subprocess.Popen | None = None

    def add_log(self, stage: str, text: str, tone: str = "info") -> None:
        self.log.append({"t": _now(), "stage": stage, "text": text, "tone": tone})
        del self.log[:-1500]

    def to_dict(self) -> dict[str, Any]:
        return {
            "url": self.url, "store": self.store, "dataset": self.dataset, "status": self.status,
            "error": self.error, "stages": self.stages, "log": self.log, "files": self.files,
            "facts": self.facts, "run_id": self.run_id, "turns": self.turns, "result": self.result,
        }


class Job:
    def __init__(self, urls: list[str], options: dict[str, Any], steps) -> None:
        self.id = uuid.uuid4().hex[:8]
        self.options = options
        self.shops = [ShopRun(u, steps) for u in urls]
        self.status = "running"         # running, done, partial, failed, stopped
        self.started = _now()
        self.finished: float | None = None
        self.stop_requested = False

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "status": self.status, "options": self.options,
                "started": self.started, "finished": self.finished,
                "stop_requested": self.stop_requested, "shops": [s.to_dict() for s in self.shops]}


def _rel(path: Path) -> str:
    return path.resolve().relative_to(config.DATA.resolve()).as_posix()


class Pipeline:
    """Runs jobs. `steps` is the dataset part (pipeline_app.pipeline); tests pass a fake."""

    def __init__(self, steps=None, runner_cmd=None) -> None:
        if steps is None:
            from pipeline_app import pipeline as steps
        self.steps = steps
        self.runner_cmd = runner_cmd or [sys.executable, "-u", "-m", "runner"]
        self.job: Job | None = None
        self._lock = threading.Lock()

    # --- control ---------------------------------------------------------------------

    def start(self, urls: list[str], options: dict[str, Any], wait: bool = False) -> Job | None:
        """Starts a job in the background; None when one is already running."""
        if not self._lock.acquire(blocking=False):
            return None
        job = Job(urls, options, self.steps)
        self.job = job
        thread = threading.Thread(target=self._work, args=(job,), daemon=True)
        thread.start()
        if wait:
            thread.join()
        return job

    def stop(self) -> bool:
        job = self.job
        if not job or job.status != "running":
            return False
        job.stop_requested = True
        for shop in job.shops:
            if shop.proc and shop.proc.poll() is None:
                _kill_tree(shop.proc)
        return True

    # --- one job ---------------------------------------------------------------------

    def _work(self, job: Job) -> None:
        try:
            for shop in job.shops:
                if job.stop_requested:
                    shop.status = "skipped"
                    continue
                self._run_shop(job, shop)
            done = sum(1 for s in job.shops if s.status == "done")
            job.status = ("stopped" if job.stop_requested else "done" if done == len(job.shops)
                          else "failed" if done == 0 else "partial")
        except Exception as exc:        # a bug in the server itself: never leave the job "running"
            job.status = "failed"
            for shop in job.shops:
                if shop.status == "running":
                    shop.status, shop.error = "failed", f"{type(exc).__name__}: {exc}"
        finally:
            job.finished = _now()
            self._lock.release()

    def _run_shop(self, job: Job, shop: ShopRun) -> None:
        shop.status = "running"
        opts = job.options
        steps = self.steps
        try:
            raw = self._stage(job, shop, "scrape", lambda log: steps.scrape(
                shop.store, shop.dataset, opts["max_products"], log,
                on_process=lambda p: setattr(shop, "proc", p)))
            shop.proc = None
            shop.files["Raw scrape"] = _rel(raw)

            fmt = self._stage(job, shop, "format",
                              lambda log: steps.format_dataset(raw, shop.store, shop.dataset, log))
            shop.files["Catalog CSV"] = _rel(fmt["catalog_csv"])
            shop.facts.update(products=fmt["products"], in_stock=fmt["in_stock"])
            shop.stages["format"]["note"] = f"{fmt['products']} products"

            qa = self._stage(job, shop, "qa", lambda log: steps.write_qa(
                fmt["catalog_csv"], shop.store, shop.dataset, log, new=opts.get("new_qa", False)))
            shop.files["Q&A file"] = _rel(qa["qa_txt"])
            shop.facts.update(qa_turns=qa["turns"], qa_source=qa["generator"])
            shop.stages["qa"]["note"] = (f"{qa['turns']} turns, kept" if qa.get("kept")
                                         else f"{qa['turns']} turns, {qa['generator']}")
            self._load_turns(shop, qa["qa_txt"], opts.get("turns"))

            res = self._stage(job, shop, "load", lambda log: steps.load_into_chat_app(
                fmt["catalog_csv"], fmt["products"], config.chat_ui_url(), not opts.get("headed"), log))
            if res.get("screenshot"):
                shop.files["Upload screenshot"] = _rel(Path(res["screenshot"]))
            shop.stages["load"]["note"] = f"{res.get('products')} products active"

            self._run_runner(job, shop)
        except Stopped:
            shop.status, shop.error = "stopped", "stopped by the user"
        except StageError as exc:
            shop.status, shop.error = "failed", str(exc)
        finally:
            shop.proc = None
            for rec in shop.stages.values():
                if rec["status"] in ("pending", "running"):
                    rec["status"] = "stopped" if shop.status == "stopped" and rec["status"] == "running" else "skipped"

    def _stage(self, job: Job, shop: ShopRun, stage: str, fn):
        if job.stop_requested:
            raise Stopped()
        rec = shop.stages[stage]
        rec.update(status="running", started=_now())
        try:
            out = fn(lambda text: shop.add_log(stage, str(text)))
        except Exception as exc:
            rec["finished"] = _now()
            if job.stop_requested:
                rec["status"] = "stopped"
                raise Stopped() from exc
            rec.update(status="failed", error=str(exc))
            shop.add_log(stage, f"Failed: {exc}", "error")
            raise StageError(f"{stage}: {exc}") from exc
        rec.update(status="done", finished=_now())
        if job.stop_requested:
            raise Stopped()
        return out

    def _load_turns(self, shop: ShopRun, qa_txt: Path, limit: int | None) -> None:
        from runner.qa import read_qa

        turns = read_qa(qa_txt)
        if limit:
            turns = turns[:limit]
        shop.turns = [{"number": t.number, "customer": t.customer, "status": "pending",
                       "seconds": None, "verdict": None, "score": None, "reason": None} for t in turns]

    # --- the runner: chat -> evaluate -> report --------------------------------------

    def _run_runner(self, job: Job, shop: ShopRun) -> None:
        if job.stop_requested:
            raise Stopped()
        opts = job.options
        cmd = [*self.runner_cmd, "run", shop.dataset, "--from", "chat"]
        if opts.get("turns") and opts["turns"] < shop.facts.get("qa_turns", 10**6):
            cmd += ["--turns", f"1-{opts['turns']}"]
        if opts.get("headed"):
            cmd.append("--headed")
        env = {**os.environ, "PYTHONIOENCODING": "utf-8",
               "PYTHONPATH": os.pathsep.join(filter(None, [str(config.RUNNER_SRC), os.environ.get("PYTHONPATH")]))}
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
        shop.stages["chat"].update(status="running", started=_now())
        shop.add_log("chat", "python -m runner " + " ".join(cmd[len(self.runner_cmd):]))
        proc = subprocess.Popen(cmd, cwd=config.REPO / "runner", env=env, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                                creationflags=flags)
        shop.proc = proc
        follower = _RunnerOutput(shop)
        for line in proc.stdout:
            follower.line(line.rstrip())
        code = proc.wait()
        shop.proc = None

        self._read_run_files(shop)
        if job.stop_requested:
            self._mark_run_stopped(shop)
            raise Stopped()
        if code != 0 or any(shop.stages[s]["status"] != "done" for s in RUNNER_STAGES):
            failed = next((s for s in RUNNER_STAGES if shop.stages[s]["status"] == "failed"), None)
            reason = (shop.stages[failed]["error"] if failed else None) or follower.last or f"runner exit code {code}"
            if failed is None:
                running = next((s for s in RUNNER_STAGES if shop.stages[s]["status"] == "running"), "chat")
                shop.stages[running].update(status="failed", error=reason, finished=_now())
                failed = running
            raise StageError(f"{failed}: {reason}")
        shop.status = "done"

    def _run_dir(self, shop: ShopRun) -> Path | None:
        return config.DATA / "runs" / shop.dataset / shop.run_id if shop.run_id else None

    def _read_run_files(self, shop: ShopRun) -> None:
        """After the runner: stage states and turns from run.json, verdicts from summary.json."""
        run_dir = self._run_dir(shop)
        if not run_dir or not (run_dir / "run.json").is_file():
            return
        record = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
        for sid in RUNNER_STAGES:
            src = record.get("stages", {}).get(sid) or {}
            if src.get("status") in ("done", "failed", "running", "skipped"):
                shop.stages[sid].update(status=src["status"], error=src.get("error"),
                                        started=_ts(src.get("started_at")) or shop.stages[sid]["started"],
                                        finished=_ts(src.get("finished_at")))
        by_number = {t["number"]: t for t in shop.turns}
        for t in record.get("turns", []):
            row = by_number.get(t["number"])
            if row:
                row.update(status=t.get("status"), seconds=t.get("seconds"))
        summary_path = run_dir / "summary.json"
        if summary_path.is_file():
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
            for t in summary.get("turns", []):
                row = by_number.get(t.get("number"))
                if row:
                    row.update(verdict=t.get("verdict"), score=t.get("score"), reason=t.get("reason"))
            shop.result = {"evaluation": summary.get("evaluation"), "chat": summary.get("chat"),
                           "comparison": summary.get("comparison")}
        for name in RUN_FILES:
            if (run_dir / name).is_file():
                shop.files[name] = _rel(run_dir / name)

    def _mark_run_stopped(self, shop: ShopRun) -> None:
        """The runner was killed: say so in its run.json, as the runner does after Ctrl+C."""
        run_dir = self._run_dir(shop)
        path = run_dir / "run.json" if run_dir else None
        if not path or not path.is_file():
            return
        record = json.loads(path.read_text(encoding="utf-8"))
        if record.get("status") == "running":
            record.update(status="stopped", error="stopped from the dashboard",
                          finished_at=datetime.now().astimezone().isoformat(timespec="seconds"))
            for stage in record.get("stages", {}).values():
                if stage.get("status") == "running":
                    stage.update(status="failed", error="stopped by the user")
            path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        for sid in RUNNER_STAGES:
            if shop.stages[sid]["status"] == "running":
                shop.stages[sid].update(status="stopped", finished=_now())


class _RunnerOutput:
    """Follows the runner's log lines: run id, stage changes and turn progress."""

    RUN = re.compile(r"^run [^/\s]+/(\S+): ")
    STAGE = re.compile(r"^stage (chat|evaluate|report): (started|done|failed: (.*)|skipped.*)$")
    TURN = re.compile(r"^turn \d+/\d+ \(qa turn (\d+)\):")
    ANSWERED = re.compile(r"^\s+answered in ([\d.]+) s")
    ERROR = re.compile(r"^(stage \w+: failed|FAILED|error:|Traceback)")

    def __init__(self, shop: ShopRun) -> None:
        self.shop = shop
        self.stage = "chat"
        self.turn: dict[str, Any] | None = None
        self.last = ""

    def line(self, text: str) -> None:
        if not text.strip():
            return
        shop = self.shop
        self.last = text.strip()
        tone = "error" if self.ERROR.match(text) else "info"
        if m := self.RUN.match(text):
            shop.run_id = m.group(1)
        elif m := self.STAGE.match(text):
            sid, what = m.group(1), m.group(2)
            self.stage = sid
            rec = shop.stages[sid]
            if what == "started":
                rec.update(status="running", started=rec["started"] if sid == "chat" else _now())
            elif what == "done":
                rec.update(status="done", finished=_now())
            elif what.startswith("failed"):
                rec.update(status="failed", error=m.group(3), finished=_now())
        elif m := self.TURN.match(text):
            number = int(m.group(1))
            self.turn = next((t for t in shop.turns if t["number"] == number), None)
            if self.turn:
                self.turn["status"] = "running"
        elif (m := self.ANSWERED.match(text)) and self.turn:
            self.turn.update(status="answered", seconds=float(m.group(1)))
        shop.add_log(self.stage, text, tone)


def _kill_tree(proc: subprocess.Popen) -> None:
    """Stops a process and its children (the runner's browser too)."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, timeout=20)
        else:
            proc.kill()
    except (OSError, subprocess.SubprocessError):
        proc.kill()


# --- history -----------------------------------------------------------------------------

def list_runs(limit: int = 100) -> list[dict[str, Any]]:
    """Every runner run under data/runs/, newest first, with its result when evaluated."""
    rows = []
    base = config.DATA / "runs"
    if not base.is_dir():
        return rows
    for run_json in base.glob("*/*/run.json"):
        try:
            record = json.loads(run_json.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        run_dir = run_json.parent
        evaluation = None
        if (run_dir / "summary.json").is_file():
            try:
                evaluation = json.loads((run_dir / "summary.json").read_text(encoding="utf-8")).get("evaluation")
            except (OSError, ValueError):
                pass
        rows.append({
            "dataset": run_dir.parent.name, "run_id": run_dir.name, "status": record.get("status"),
            "started_at": record.get("started_at"), "error": record.get("error"),
            "turns": len(record.get("turns", [])), "evaluation": evaluation,
            "files": {n: _rel(run_dir / n) for n in RUN_FILES if (run_dir / n).is_file()},
        })
    rows.sort(key=lambda r: r["started_at"] or "", reverse=True)
    return rows[:limit]

"""One job = a list of shop URLs, run one after another through the whole pipeline:

    scrape -> format -> qa -> load            dataset part (Automate_upto_catalog/pipeline_app)
    -> chat -> evaluate -> report             runner (runner/, started as `python -m runner run`)
    -> next URL

Shops run one at a time: the chat app has one active catalog, and loading the next shop
replaces it. A failed shop is recorded and the job goes on with the next URL.

The dashboard polls Job.to_dict(). While the runner works, its output is followed line by line
(turn progress and how each turn ended, rate-limit cool-downs, stage changes). At the start of
each turn the finished turns are also read from run.json, the runner's own record, so a turn
the log lines missed still gets its real state. That read happens just after the runner saved
run.json (it saves before logging the turn) and is a single quick read; the runner retries its
save if Windows reports the file busy. summary.json is read once the runner has finished.
"""

from __future__ import annotations

import json
import os
import re
import shutil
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
#: Files of a run folder the dashboard offers for download, by name without the prefix
#: (the dashboard's keys); on disk each is KNOVIA_CART_<name>.
RUN_FILES = ("evaluation_report.pdf", "evaluation.csv", "evaluation.json", "summary.md",
             "summary.json", "conversation.json", "answer_key.txt", "run.log")
#: The run's own copy of the dataset it was tested with: data/datasets/<shop>/ is overwritten by
#: the next scrape of the same shop, so each run keeps the files it used in <run>/dataset/.
RUN_DATASET_DIR = "dataset"


def _dataset_copies(dataset: str) -> dict[str, str]:
    """Dataset label -> where its copy sits in the run folder (the dataset's own names)."""
    p = config.FILE_PREFIX
    return {"Catalog CSV": f"{p}{dataset}.csv", "Q&A file": f"{p}{dataset}_qa.txt",
            "Raw scrape": f"raw/{p}products.csv", "Raw scrape (variants)": f"raw/{p}variants.csv",
            "Upload screenshot": f"{p}upload_result.png"}


def run_file(run_dir: Path, name: str) -> Path:
    """A file the runner saved in a run folder: run_file(d, "run.json") -> d/KNOVIA_CART_run.json."""
    return run_dir / f"{config.FILE_PREFIX}{name}"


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
        #: stages["evaluate"]["progress"] is filled while the evaluator works (_RunnerOutput).
        self.stages = {s: {"status": "pending", "started": None, "finished": None, "note": None,
                           "error": None, "progress": None} for s in STAGES}
        self.log: list[dict[str, Any]] = []
        self.files: dict[str, str] = {}     # label -> path relative to data/
        self.facts: dict[str, Any] = {}
        self.run_id: str | None = None
        self.turns: list[dict[str, Any]] = []
        self.result: dict[str, Any] | None = None
        #: The chat is paused after a rate limit: {"reason", "until", "seconds", "limit"}.
        self.pause: dict[str, Any] | None = None
        self.proc: subprocess.Popen | None = None

    def add_log(self, stage: str, text: str, tone: str = "info") -> None:
        self.log.append({"t": _now(), "stage": stage, "text": text, "tone": tone})
        del self.log[:-1500]

    def to_dict(self) -> dict[str, Any]:
        return {
            "url": self.url, "store": self.store, "dataset": self.dataset, "status": self.status,
            "error": self.error, "stages": self.stages, "log": self.log, "files": self.files,
            "facts": self.facts, "run_id": self.run_id, "turns": self.turns, "result": self.result,
            "pause": self.pause,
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
                fmt["catalog_csv"], fmt["products"], config.cart_repo(), config.chat_api_url(), log))
            if res.get("screenshot"):
                shop.files["Upload screenshot"] = _rel(Path(res["screenshot"]))
            note = f"{res.get('products')} products active"
            if res.get("skipped_rows"):
                note += f", {res['skipped_rows']} rows skipped"
            shop.stages["load"]["note"] = note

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
        run_dir = self._run_dir
        follower = _RunnerOutput(shop, run_json=lambda: run_file(d, "run.json") if (d := run_dir(shop)) else None)
        for line in proc.stdout:
            follower.line(line.rstrip())
        code = proc.wait()
        shop.proc = None
        shop.pause = None

        self._keep_dataset(shop)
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

    def _keep_dataset(self, shop: ShopRun) -> None:
        """Copies the dataset files this run used into <run>/dataset/ and points the shop's
        file links at the copies, so the run keeps them after the shop is scraped again."""
        run_dir = self._run_dir(shop)
        if not run_dir or not run_dir.is_dir():
            return
        sources = {"Catalog CSV": shop.files.get("Catalog CSV"), "Q&A file": shop.files.get("Q&A file"),
                   "Raw scrape": shop.files.get("Raw scrape"),
                   "Upload screenshot": shop.files.get("Upload screenshot")}
        if sources["Raw scrape"]:
            variants = f"{config.FILE_PREFIX}variants.csv"
            sources["Raw scrape (variants)"] = (Path(sources["Raw scrape"]).parent / variants).as_posix()
        target = run_dir / RUN_DATASET_DIR
        kept = []
        for label, copy_name in _dataset_copies(shop.dataset).items():
            src = config.DATA / sources[label] if sources.get(label) else None
            if not src or not src.is_file():
                continue
            dst = target / copy_name
            try:
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
            except OSError as exc:
                shop.add_log("report", f"could not keep a copy of {src.name} in the run folder: {exc}", "error")
                continue
            shop.files[label] = _rel(dst)
            kept.append(copy_name)
        if kept:
            shop.add_log("report", f"kept the dataset in {_rel(target)}: {', '.join(kept)}")

    def _read_run_files(self, shop: ShopRun) -> None:
        """After the runner: stage states and turns from run.json, verdicts from summary.json."""
        run_dir = self._run_dir(shop)
        if not run_dir or not run_file(run_dir, "run.json").is_file():
            return
        record = json.loads(run_file(run_dir, "run.json").read_text(encoding="utf-8"))
        for sid in RUNNER_STAGES:
            src = record.get("stages", {}).get(sid) or {}
            if src.get("status") in ("done", "failed", "running", "skipped"):
                shop.stages[sid].update(status=src["status"], error=src.get("error"),
                                        started=_ts(src.get("started_at")) or shop.stages[sid]["started"],
                                        finished=_ts(src.get("finished_at")))
        _apply_turns(shop.turns, record.get("turns", []))
        by_number = {t["number"]: t for t in shop.turns}
        summary_path = run_file(run_dir, "summary.json")
        if summary_path.is_file():
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
            for t in summary.get("turns", []):
                row = by_number.get(t.get("number"))
                if row:
                    row.update(verdict=t.get("verdict"), score=t.get("score"), reason=t.get("reason"))
            shop.result = {"evaluation": summary.get("evaluation"), "chat": summary.get("chat"),
                           "comparison": summary.get("comparison")}
        for name in RUN_FILES:
            if run_file(run_dir, name).is_file():
                shop.files[name] = _rel(run_file(run_dir, name))

    def _mark_run_stopped(self, shop: ShopRun) -> None:
        """The runner was killed: say so in its run.json, as the runner does after Ctrl+C."""
        run_dir = self._run_dir(shop)
        path = run_file(run_dir, "run.json") if run_dir else None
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


#: The evaluator's work, in order, as the dashboard shows it (stages.evaluate.progress.phase).
EVAL_PHASES = ("upload", "model", "judge", "score", "export")


def _eval_phase(message: str, state: str) -> tuple[str | None, int | None, int | None]:
    """The phase an evaluator status message belongs to, with its "k/n turns" count.
    Unknown messages give None: the phase stays where it was."""
    if m := re.search(r"LLM judge graded (\d+)/(\d+)", message):
        return "judge", int(m.group(1)), int(m.group(2))
    if m := re.search(r"Scored (\d+)/(\d+)", message):
        return "score", int(m.group(1)), int(m.group(2))
    if state == "completed":
        return "export", None, None
    if re.search(r"\bload", message, re.IGNORECASE) or state == "queued":
        return "model", None, None
    return None, None, None


#: How a turn can end, as the runner records it in run.json (TurnRecord.status).
FINISHED_TURN = ("answered", "rate_limited", "timeout", "failed")


def _apply_turns(rows: list[dict[str, Any]], recorded: list[dict[str, Any]], finished_only: bool = False) -> None:
    """Copies turn states from run.json into the dashboard's turns. Seconds are kept for
    answered turns only: a refusal's or a timeout's time is not an answer time."""
    by_number = {t["number"]: t for t in rows}
    for t in recorded:
        row = by_number.get(t.get("number"))
        status = t.get("status")
        if not row or (finished_only and status not in FINISHED_TURN):
            continue
        row.update(status=status, seconds=t.get("seconds") if status == "answered" else None)


class _RunnerOutput:
    """Follows the runner's log lines: run id, stage changes, turn progress, how each turn
    ended and rate-limit cool-downs. The lines are the ones runner/stages/chat_run.py logs."""

    RUN = re.compile(r"^run [^/\s]+/(\S+): ")
    STAGE = re.compile(r"^stage (chat|evaluate|report): (started|done|failed: (.*)|skipped.*)$")
    TURN = re.compile(r"^turn \d+/\d+ \(qa turn (\d+)\):")
    ANSWERED = re.compile(r"^\s+answered in ([\d.]+) s")
    #: The turn ended without a tested answer (the runner's _turn_failed messages).
    TURN_ENDED = (
        (re.compile(r"^\s+refused by a rate limit"), "rate_limited"),
        (re.compile(r"^\s+no answer within "), "timeout"),
        (re.compile(r"^\s+the line was not sent"), "failed"),
    )
    #: The pace in lines per minute: "waited 4 s (at most 4 lines per minute)", "slowing down to at most 3 ...".
    SLOWER = re.compile(r"^\s+(?:slowing down to|waited [\d.]+ s \() ?at most (\d+) lines? per minute")
    COOLDOWN = re.compile(r"^\s+cooling down ([\d.]+) s before the next line")
    #: Stage 6 (runner/stages/evaluate.py): upload, evaluator run id, status every poll, files saved.
    EV_UPLOADED = re.compile(r"^uploaded \S+: upload (\S+), (\d+) turns")
    EV_STARTED = re.compile(r"^evaluation (\S+) started")
    EV_STATUS = re.compile(r"^\s+evaluator: (\w+) (\d+)% ?(.*)$")
    EV_SAVED = re.compile(r"^saved evaluation")
    ERROR =re.compile(r"^(stage \w+: failed|FAILED|error:|Traceback)")

    def __init__(self, shop: ShopRun, run_json=None) -> None:
        self.shop = shop
        self.run_json = run_json or (lambda: None)
        self.stage = "chat"
        self.turn: dict[str, Any] | None = None
        self.limit: int | None = None
        self.last = ""

    def _sync_finished_turns(self) -> None:
        """Finished turns from run.json: the runner's record wins over what the log said."""
        path = self.run_json()
        try:
            record = json.loads(path.read_bytes()) if path else None
        except (OSError, ValueError):
            return  # being replaced right now, or not written yet: the next turn tries again
        if record:
            _apply_turns(self.shop.turns, record.get("turns", []), finished_only=True)

    def _eval_progress(self, text: str) -> bool:
        """Follows stage 6 into stages.evaluate.progress; True when the line was one of its own."""
        rec = self.shop.stages["evaluate"]
        progress = rec.get("progress")
        if progress is None:
            return False
        if m := self.EV_UPLOADED.match(text):
            progress.update(upload_id=m.group(1), turns=int(m.group(2)))
        elif m := self.EV_STARTED.match(text):
            progress.update(run_id=m.group(1), phase="model", state="queued")
        elif m := self.EV_STATUS.match(text):
            state, percent, message = m.group(1), int(m.group(2)), m.group(3).strip()
            phase, done, total = _eval_phase(message, state)
            now = _now()
            if progress["first_at"] is None and percent > 0:
                progress.update(first_at=now, first_percent=percent)
            progress.update(state=state, percent=percent, message=message or None, updated=now)
            if phase:
                progress.update(phase=phase, done=done, total=total)
        elif self.EV_SAVED.match(text):
            progress.update(phase="export", state="completed", percent=100, saved=True, updated=_now())
        else:
            return False
        return True

    def _end_turn(self, status: str, seconds: float | None = None) -> None:
        if self.turn:
            self.turn.update(status=status, seconds=seconds)
        self.turn = None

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
            shop.pause = None
            rec = shop.stages[sid]
            if what == "started":
                rec.update(status="running", started=rec["started"] if sid == "chat" else _now())
                if sid == "evaluate":
                    rec["progress"] = {
                        "phase": "upload", "state": "uploading", "percent": 0, "message": None,
                        "done": None, "total": None, "turns": None, "upload_id": None, "run_id": None,
                        "first_at": None, "first_percent": None, "updated": _now(), "saved": False,
                    }
            elif what == "done":
                rec.update(status="done", finished=_now())
            elif what.startswith("failed"):
                rec.update(status="failed", error=m.group(3), finished=_now())
        elif self.stage == "evaluate" and self._eval_progress(text):
            pass
        elif m := self.TURN.match(text):
            shop.pause = None
            self._sync_finished_turns()
            number = int(m.group(1))
            self.turn = next((t for t in shop.turns if t["number"] == number), None)
            if self.turn:
                self.turn.update(status="running", seconds=None)
        elif m := self.ANSWERED.match(text):
            self._end_turn("answered", float(m.group(1)))
        elif m := self.SLOWER.match(text):
            self.limit = int(m.group(1))
        elif m := self.COOLDOWN.match(text):
            seconds = float(m.group(1))
            shop.pause = {"reason": "rate_limit", "seconds": seconds, "until": _now() + seconds,
                          "limit": self.limit}
        else:
            for pattern, status in self.TURN_ENDED:
                if pattern.match(text):
                    self._end_turn(status)
                    break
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

class RunNotFound(Exception):
    pass


class RunBusy(Exception):
    pass


_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def delete_run(dataset: str, run_id: str, job: Job | None) -> Path:
    """Deletes one run folder, data/runs/<dataset>/<run_id>/, for good (the evaluator keeps its
    own copy of the upload). Not the run a job is working on right now."""
    if not (_NAME.match(dataset) and _NAME.match(run_id)) or ".." in dataset or ".." in run_id:
        raise RunNotFound(f"no run {dataset}/{run_id}")
    base = (config.DATA / "runs").resolve()
    run_dir = (base / dataset / run_id).resolve()
    if run_dir.parent.parent != base or not run_file(run_dir, "run.json").is_file():
        raise RunNotFound(f"no run {dataset}/{run_id}")
    if job and job.status == "running" and any(
        s.dataset == dataset and s.run_id == run_id and s.status == "running" for s in job.shops
    ):
        raise RunBusy("This run is still going. Stop it or wait for it to finish, then delete it.")
    # Move it out of the history first: on Windows the move fails as a whole while a file of the
    # run is open elsewhere, so a refused delete leaves the run complete, never half deleted.
    doomed = base / f".deleting-{dataset}-{run_id}-{uuid.uuid4().hex[:6]}"
    try:
        run_dir.rename(doomed)
    except OSError as exc:
        raise RunBusy(
            f"Could not delete {run_id}: a file of the run may be open in another program "
            f"(a PDF viewer, Excel, an editor). Close it and try again. ({exc.strerror or exc})"
        ) from exc
    shutil.rmtree(doomed, ignore_errors=True)  # anything left is hidden from the history
    return run_dir


def run_files(run_dir: Path) -> dict[str, str]:
    """Label -> path under data/ of every downloadable file of one run folder: the runner's
    files by their names, the kept dataset copies by their dataset labels."""
    files = {n: _rel(run_file(run_dir, n)) for n in RUN_FILES if run_file(run_dir, n).is_file()}
    kept = run_dir / RUN_DATASET_DIR
    for label, copy_name in _dataset_copies(run_dir.parent.name).items():
        if (kept / copy_name).is_file():
            files[label] = _rel(kept / copy_name)
    return files


def list_runs(limit: int = 100) -> list[dict[str, Any]]:
    """Every runner run under data/runs/, newest first, with its result when evaluated."""
    rows = []
    base = config.DATA / "runs"
    if not base.is_dir():
        return rows
    for run_json in base.glob(f"*/*/{config.FILE_PREFIX}run.json"):
        try:
            record = json.loads(run_json.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        run_dir = run_json.parent
        evaluation = None
        if run_file(run_dir, "summary.json").is_file():
            try:
                evaluation = json.loads(run_file(run_dir, "summary.json").read_text(encoding="utf-8")).get("evaluation")
            except (OSError, ValueError):
                pass
        rows.append({
            "dataset": run_dir.parent.name, "run_id": run_dir.name, "status": record.get("status"),
            "started_at": record.get("started_at"), "error": record.get("error"),
            "turns": len(record.get("turns", [])), "evaluation": evaluation,
            "files": run_files(run_dir),
        })
    rows.sort(key=lambda r: r["started_at"] or "", reverse=True)
    return rows[:limit]

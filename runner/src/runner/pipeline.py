"""Run one shop through the runner's stages, recording everything in run.json.

The runner's stages are chat -> evaluate -> report. Scrape, Q&A file and load catalog
belong to the dataset part: the runner only records what they handed over (the files in
data/datasets/<shop>/ and the catalog that is active in the chat app).
"""

from __future__ import annotations

import logging
import platform
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from . import __version__
from .chat_api import ChatApiError, active_catalog
from .config import REPO_ROOT, Settings
from .errors import StageFailed, StageNotBuilt
from .paths import DatasetPaths, RunPaths, check_shop, create_run_dir, dataset_paths, new_run_id
from .qa import Turn, parse_turn_spec, read_qa
from .run_record import RUNNER_STAGES, RunJournal, RunRecord, StageId, TurnRecord, load_run, now_iso
from .stages import STAGE_FUNCTIONS

log = logging.getLogger("runner")

#: Stages a run may start from. "evaluate" continues an existing run (--run).
START_STAGES: tuple[StageId, ...] = ("chat", "evaluate", "report")


@dataclass(frozen=True)
class RunOptions:
    shop: str
    start_from: StageId = "chat"
    turns: str | None = None
    headed: bool = False
    dry_run: bool = False
    #: An existing run to continue (needed with start_from="evaluate").
    run_id: str | None = None


@dataclass
class RunContext:
    """Everything a stage needs: settings, input files, the run folder and the journal."""

    settings: Settings
    options: RunOptions
    dataset: DatasetPaths
    run: RunPaths
    journal: RunJournal
    #: The turns this run types (all of the Q&A file, or the --turns selection).
    turns: list[Turn] = field(default_factory=list)
    #: Every turn in the Q&A file; the evaluator needs them all for context.
    all_turns: list[Turn] = field(default_factory=list)


@dataclass(frozen=True)
class RunResult:
    ok: bool
    run_dir: Path | None
    message: str


def run_pipeline(options: RunOptions, settings: Settings) -> RunResult:
    if options.start_from not in START_STAGES:
        raise ValueError(f"--from must be one of {', '.join(START_STAGES)}")

    dataset = dataset_paths(settings.data_dir, options.shop)
    # Fail before creating or touching a run folder when the input is not there.
    all_turns = read_qa(dataset.qa_txt)

    if options.start_from != "chat":
        run, record = _reopen_run(settings, options)
        selected = {t.number for t in record.turns}
        turns = [t for t in all_turns if t.number in selected]
    else:
        if options.run_id:
            raise ValueError("--run only goes with --from evaluate or --from report (a chat run always gets a new folder)")
        selected_numbers = parse_turn_spec(options.turns, len(all_turns))
        turns = [t for t in all_turns if t.number in selected_numbers]
        run = create_run_dir(settings.data_dir, options.shop, new_run_id())
        record = RunRecord(
            shop=options.shop,
            run_id=run.root.name,
            options={
                "start_from": options.start_from,
                "turns": options.turns or "all",
                "headed": options.headed,
                "dry_run": options.dry_run,
            },
            context=_context(settings),
            turns=[TurnRecord(t.number, t.customer) for t in turns],
        )

    file_handler = _attach_run_log(run.run_log)
    try:
        journal = RunJournal(record, run.run_json)
        ctx = RunContext(settings, options, dataset, run, journal, turns, all_turns)
        log.info(
            "run %s/%s: %d of %d turns, from stage '%s'",
            options.shop, record.run_id, len(turns), len(all_turns), options.start_from,
        )
        return _run(ctx)
    finally:
        logging.getLogger("runner").removeHandler(file_handler)
        file_handler.close()


def _reopen_run(settings: Settings, options: RunOptions) -> tuple[RunPaths, RunRecord]:
    """Continue an existing run folder, e.g. to evaluate its conversation again."""
    if not options.run_id:
        raise ValueError(f"--from {options.start_from} needs --run <run_id> (a folder under data/runs/<shop>/)")
    root = settings.data_dir / "runs" / check_shop(options.shop) / options.run_id
    run = RunPaths(root)
    if not run.run_json.is_file():
        raise FileNotFoundError(f"run not found: {root}")
    if not run.conversation_json.is_file():
        raise FileNotFoundError(f"{run.conversation_json} not found: the chat stage of this run has no conversation")
    record = load_run(run.run_json)
    record.status, record.error, record.finished_at = "running", None, None
    record.options.setdefault("reruns", []).append({"from": options.start_from, "at": now_iso()})
    record.context["evaluator_url"] = settings.evaluator_url
    return run, record


def _run(ctx: RunContext) -> RunResult:
    j, opts = ctx.journal, ctx.options
    start = RUNNER_STAGES.index(opts.start_from)

    if opts.start_from == "chat":
        # The dataset part's stages: record what they handed over.
        csv = ctx.dataset.products_csv
        j.set_stage("scrape", "ready" if csv.is_file() else "missing", note=csv.name)
        j.set_stage("qa", "ready", note=f"{len(ctx.all_turns)} turns in {ctx.dataset.qa_txt.name}")
        problem = _check_active_catalog(ctx)
        if problem and not opts.dry_run:
            j.finish("failed", problem)
            return RunResult(False, ctx.run.root, problem)

    if opts.dry_run:
        for stage_id in RUNNER_STAGES[start:]:
            j.set_stage(stage_id, "pending", note="dry run: not started")
        for t in ctx.turns:
            log.info("  turn %2d: %s", t.number, t.customer)
        j.finish("dry_run")
        return RunResult(True, ctx.run.root, f"dry run: {len(ctx.turns)} turns, nothing sent")

    not_built: list[str] = []
    for stage_id in RUNNER_STAGES[start:]:
        j.start_stage(stage_id)
        log.info("stage %s: started", stage_id)
        try:
            details = STAGE_FUNCTIONS[stage_id](ctx) or {}
        except StageNotBuilt as exc:
            # Not a failure of the run: the stage simply doesn't exist yet.
            log.info("stage %s: skipped (%s)", stage_id, exc)
            j.end_stage(stage_id, "skipped")
            j.set_stage(stage_id, "skipped", note=str(exc))
            not_built.append(stage_id)
            continue
        except StageFailed as exc:
            return _fail(ctx, stage_id, str(exc))
        except KeyboardInterrupt:
            j.end_stage(stage_id, "failed", error="stopped by the user")
            j.finish("stopped", f"stopped during stage '{stage_id}'")
            return RunResult(False, ctx.run.root, "stopped by the user")
        except Exception as exc:  # unexpected: keep the run record honest, then show the trace
            log.exception("stage %s: unexpected error", stage_id)
            return _fail(ctx, stage_id, f"{type(exc).__name__}: {exc}")
        j.end_stage(stage_id, "done", details=details)
        log.info("stage %s: done", stage_id)

    j.finish("completed")
    message = "completed" + (f" (not built yet, skipped: {', '.join(not_built)})" if not_built else "")
    return RunResult(True, ctx.run.root, message)


def _fail(ctx: RunContext, stage_id: StageId, error: str) -> RunResult:
    log.error("stage %s: failed: %s", stage_id, error)
    ctx.journal.end_stage(stage_id, "failed", error=error)
    ctx.journal.finish("failed", f"stage '{stage_id}' failed: {error}")
    return RunResult(False, ctx.run.root, f"stage '{stage_id}' failed: {error}")


def _check_active_catalog(ctx: RunContext) -> str | None:
    """Record which catalog the dataset part left active in the chat app; return a problem, if any."""
    j = ctx.journal
    try:
        info = active_catalog(ctx.settings.api_url)
    except ChatApiError as exc:
        msg = f"chat API not reachable at {ctx.settings.api_url}: {exc}"
        log.warning(msg)
        return msg
    j.record.context["active_catalog"] = info
    if not info["catalog_active"]:
        j.set_stage("load", "missing", note="no catalog is active in the chat app")
        msg = "no catalog is active in the chat app: the dataset part must load the shop's catalog first"
        log.warning(msg)
        return msg
    j.set_stage("load", "ready", note=f"active catalog: {info['total_products']} products")
    names = ", ".join(c["category"] for c in info["categories"][:5])
    log.info("active catalog: %s products (%s%s)", info["total_products"], names, ", ..." if len(info["categories"]) > 5 else "")
    log.info("check that this catalog matches %s: the runner cannot tell", ctx.dataset.qa_txt.name)
    if not info["model_ready"]:
        log.warning("the chat app reports its model as not ready")
    return None


def _context(settings: Settings) -> dict[str, object]:
    return {
        "runner_version": __version__,
        "runner_commit": _git_commit(REPO_ROOT),
        "python": platform.python_version(),
        "chat_ui_url": settings.chat_ui_url,
        "api_url": settings.api_url,
        "evaluator_url": settings.evaluator_url,
        "turn_timeout_s": settings.turn_timeout_s,
        "turn_gap_s": settings.turn_gap_s,
        "max_turns_per_min": settings.max_turns_per_min,
        "rate_limit_cooldown_s": settings.rate_limit_cooldown_s,
    }


def _git_commit(repo: Path) -> str | None:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=repo, capture_output=True, text=True, timeout=5, check=True
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None


def _attach_run_log(path: Path) -> logging.Handler:
    handler = logging.FileHandler(path, encoding="utf-8")  # appends: a rerun adds to the same log
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%H:%M:%S"))
    handler.setLevel(logging.DEBUG)
    logger = logging.getLogger("runner")
    logger.setLevel(logging.DEBUG)
    logger.addHandler(handler)
    return handler

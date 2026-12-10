"""Stage 5: Evaluate.

Sends the run's conversation.json and its answer key to the Knovia Chatbot Evaluator
through its HTTP API (no browser), waits until the evaluation is finished, and saves the
results in the run folder: evaluation.json, evaluation.csv, evaluation_report.pdf.

The answer key is qa.txt. When only some turns were typed (--turns), the runner writes
an answer key with just those turns, numbered 1..n like the conversation, so every bot
answer is compared with its own correct answer.

The evaluator's address comes from KC_EVALUATOR_URL (for example in runner/.env).

Network drops: calls that are safe to repeat (health check, progress checks, downloads)
are retried with growing waits when they fail on the network or with a 5xx; see _retry.
Upload, answer key and start are sent once: repeating them could make a second upload
or a second evaluation on the evaluator.
"""

from __future__ import annotations

import json
import logging
import random
import shutil
import time
from collections import Counter
from typing import TYPE_CHECKING, Any, Callable, TypeVar

from ..errors import StageFailed
from ..evaluator_api import IN_PROGRESS, EvaluatorClient, EvaluatorError

if TYPE_CHECKING:
    from ..pipeline import RunContext

log = logging.getLogger("runner")

EXPORTS = (("json", "evaluation_json"), ("csv", "evaluation_csv"), ("pdf", "evaluation_pdf"))

#: Waits between tries of a failed call: 2, 4, 8, 16 s, then 30 s each time.
RETRY_FIRST_S = 2.0
RETRY_MAX_S = 30.0

T = TypeVar("T")

# Seams for tests.
_sleep = time.sleep
_monotonic = time.monotonic
_jitter = lambda: random.uniform(0.8, 1.2)  # noqa: E731


def _client(base_url: str, connect_timeout_s: float) -> EvaluatorClient:
    return EvaluatorClient(base_url, connect_timeout_s=connect_timeout_s)


def run(ctx: RunContext) -> dict[str, Any]:
    settings = ctx.settings
    if not settings.evaluator_url:
        raise StageFailed("no evaluator address: set KC_EVALUATOR_URL (for example in runner/.env)")
    conversation = ctx.run.conversation_json
    if not conversation.is_file():
        raise StageFailed(f"{conversation.name} not found: the chat stage has not produced a conversation")
    exported_turns = len(json.loads(conversation.read_text(encoding="utf-8")).get("turns", []))
    answer_key = _write_answer_key(ctx)

    try:
        with _client(settings.evaluator_url, settings.eval_connect_timeout_s) as api:
            return _evaluate(ctx, api, exported_turns, answer_key.name)
    except EvaluatorError as exc:
        raise StageFailed(f"evaluator ({settings.evaluator_url}): {exc}") from exc


def _evaluate(ctx: RunContext, api: EvaluatorClient, exported_turns: int, answer_key_name: str) -> dict[str, Any]:
    settings, run = ctx.settings, ctx.run
    window = settings.eval_retry_window_s
    health = _retry("health check", api.health, _monotonic() + window)
    if health.get("status") != "ok":
        raise StageFailed(f"evaluator at {settings.evaluator_url} is not healthy: {health}")

    # The evaluator lists uploads by file name: name them after the dataset and the run,
    # e.g. "KNOVIA_CART_kurand_2026-12-09_151413_conversation.json" (the files here keep their names).
    uploaded_as = run.upload_name(run.conversation_json.name)
    upload = api.upload_conversation(run.conversation_json, name=uploaded_as)
    upload_id = upload.get("upload_id")
    if not upload_id:
        raise StageFailed(f"the evaluator returned no upload_id: {upload}")
    stats = upload.get("stats") or {}
    log.info("uploaded %s: upload %s, %s turns (%s format)", uploaded_as, upload_id,
             stats.get("turns"), stats.get("format"))
    if stats.get("turns") is not None and stats["turns"] != exported_turns:
        log.warning("the evaluator read %s turns, conversation.json has %d", stats["turns"], exported_turns)

    api.set_answer_key(upload_id, run.root / answer_key_name, name=run.upload_name(answer_key_name))
    started = api.start_evaluation(upload_id)
    eval_id = started.get("id")
    if not eval_id:
        raise StageFailed(f"the evaluator started no run: {started}")
    ctx.journal.stage("evaluate").details.update(
        {"evaluator_url": settings.evaluator_url, "upload_id": upload_id, "uploaded_as": uploaded_as,
         "evaluator_run_id": eval_id}
    )
    ctx.journal.save()
    log.info("evaluation %s started", eval_id)

    status = _wait(ctx, api, eval_id, started)
    if status.get("status") != "completed":
        reason = status.get("error") or status.get("message") or "no reason given"
        raise StageFailed(f"evaluation {eval_id} ended as '{status.get('status')}': {reason}")

    outputs = []
    for fmt, attr in EXPORTS:
        path = getattr(run, attr)
        data = _retry(f"{fmt} download", lambda fmt=fmt: api.export(eval_id, fmt), _monotonic() + window)
        path.write_bytes(data)
        outputs.append(path.name)
    log.info("saved %s", ", ".join(outputs))
    ctx.journal.stage("evaluate").outputs = outputs

    details = {
        "evaluator_url": settings.evaluator_url,
        "upload_id": upload_id,
        "uploaded_as": uploaded_as,
        "evaluator_run_id": eval_id,
        "answer_key": answer_key_name,
        "evaluator_message": status.get("message"),
        # The status endpoint carries no scores: they come from the downloaded results.
        **summarize_evaluation(run.evaluation_json),
    }
    v = details["verdicts"]
    log.info(
        "evaluation: %s pass, %s partial, %s fail; pass rate %s, average score %s",
        v.get("pass", 0), v.get("partial", 0), v.get("fail", 0),
        _pct(details["pass_rate"]), details["avg_score"],
    )
    rate_limited = [t.number for t in ctx.journal.record.turns if t.status == "rate_limited"]
    if rate_limited:
        log.warning("qa turns %s were refused by a rate limit and count as fails here", rate_limited)
    return details


def _wait(ctx: RunContext, api: EvaluatorClient, eval_id: str, status: dict[str, Any]) -> dict[str, Any]:
    settings = ctx.settings
    deadline = _monotonic() + settings.eval_timeout_s
    last = None
    while status.get("status") in IN_PROGRESS:
        if _monotonic() > deadline:
            raise StageFailed(
                f"evaluation {eval_id} not finished after {settings.eval_timeout_s:.0f} s "
                f"(last: {status.get('status')}, {status.get('message')}); it may still finish on the evaluator"
            )
        _sleep(settings.eval_poll_s)
        # The evaluator works on while we cannot reach it: keep asking until the deadline
        # (at least one retry window, so a drop just before it still gets a few tries).
        give_up_at = max(deadline, _monotonic() + settings.eval_retry_window_s)
        status = _retry("progress check", lambda: api.run_status(eval_id), give_up_at)
        shown = (status.get("status"), round(float(status.get("progress") or 0) * 100), status.get("message"))
        if shown != last:
            log.info("  evaluator: %s %d%% %s", shown[0], shown[1], shown[2] or "")
            last = shown
    return status


def _retry(what: str, call: Callable[[], T], give_up_at: float) -> T:
    """`call()`, tried again after a network failure or 5xx until `give_up_at` (monotonic).

    Waits grow after each failure (2, 4, 8, 16, then 30 s, each +/-20% so retries do not
    line up); a short drop costs seconds and a long one does not flood the evaluator.
    Errors that will not change by asking again (4xx, bad answers) are raised at once.
    The last error is raised when time is up.
    """
    tries = 0
    wait = RETRY_FIRST_S
    while True:
        try:
            result = call()
        except EvaluatorError as exc:
            tries += 1
            left = give_up_at - _monotonic()
            if not exc.retryable:
                raise
            if left <= 0:
                raise EvaluatorError(f"{exc} (gave up after {tries} tries)") from exc
            pause = min(wait * _jitter(), left)
            # Not "  evaluator: ..." : the dashboard reads those lines as evaluator progress.
            log.warning("evaluator not reachable (%s, try %d): %s; trying again in %.0f s, %.0f s left",
                        what, tries, exc, pause, left)
            _sleep(pause)
            wait = min(wait * 2, RETRY_MAX_S)
            continue
        if tries:
            log.info("evaluator reachable again (%s worked on try %d)", what, tries + 1)
        return result


def _write_answer_key(ctx: RunContext) -> Any:
    """qa.txt for a full run; for a --turns run, only those turns, numbered like the conversation."""
    target = ctx.run.answer_key_txt
    if len(ctx.turns) == len(ctx.all_turns):
        shutil.copyfile(ctx.dataset.qa_txt, target)
        return target
    blocks = []
    for n, turn in enumerate(ctx.turns, start=1):
        answer = "\n".join(f"    {line}" if line else "" for line in turn.correct_answer.splitlines())
        blocks.append(f"[Turn {n}]\nCustomer: {turn.customer}\n\nCorrect answer (English):\n{answer}\n")
    target.write_text("\n".join(blocks), encoding="utf-8")
    log.info("answer key with qa turns %s written as %s", [t.number for t in ctx.turns], target.name)
    return target


def summarize_evaluation(path: Any) -> dict[str, Any]:
    """Headline numbers from the evaluator's JSON (its 'summary', else counted from 'turns')."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    summary = data.get("summary") or {}
    turns = data.get("turns") or []
    verdicts = summary.get("verdict_counts") or dict(
        Counter(t.get("verdict") for t in turns if t.get("verdict"))
    )
    conversations = summary.get("conversations") or []
    flow = (conversations[0].get("flow") or {}) if len(conversations) == 1 else {}
    return {
        "total_turns": summary.get("total_turns", len(turns)),
        "verdicts": verdicts,
        "pass_rate": summary.get("pass_rate"),
        "avg_score": summary.get("avg_score"),
        "median_score": summary.get("median_score"),
        "flow_score": flow.get("score") if isinstance(flow, dict) else None,
        "evaluation_s": summary.get("duration_s"),
    }


def _pct(value: Any) -> str:
    return "n/a" if value is None else f"{float(value) * 100:.1f}%"

"""Stage 5: Evaluate.

Sends the run's conversation.json and its answer key to the Knovia Chatbot Evaluator
through its HTTP API (no browser), waits until the evaluation is finished, and saves the
results in the run folder: evaluation.json, evaluation.csv, evaluation_report.pdf.

The answer key is qa.txt. When only some turns were typed (--turns), the runner writes
an answer key with just those turns, numbered 1..n like the conversation, so every bot
answer is compared with its own correct answer.

The evaluator's address comes from KC_EVALUATOR_URL (for example in runner/.env).
"""

from __future__ import annotations

import json
import logging
import shutil
import time
from collections import Counter
from typing import TYPE_CHECKING, Any

from ..errors import StageFailed
from ..evaluator_api import IN_PROGRESS, EvaluatorClient, EvaluatorError

if TYPE_CHECKING:
    from ..pipeline import RunContext

log = logging.getLogger("runner")

EXPORTS = (("json", "evaluation_json"), ("csv", "evaluation_csv"), ("pdf", "evaluation_pdf"))

# Seams for tests.
_sleep = time.sleep
_monotonic = time.monotonic


def _client(base_url: str) -> EvaluatorClient:
    return EvaluatorClient(base_url)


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
        with _client(settings.evaluator_url) as api:
            return _evaluate(ctx, api, exported_turns, answer_key.name)
    except EvaluatorError as exc:
        raise StageFailed(f"evaluator ({settings.evaluator_url}): {exc}") from exc


def _evaluate(ctx: RunContext, api: EvaluatorClient, exported_turns: int, answer_key_name: str) -> dict[str, Any]:
    settings, run = ctx.settings, ctx.run
    health = api.health()
    if health.get("status") != "ok":
        raise StageFailed(f"evaluator at {settings.evaluator_url} is not healthy: {health}")

    # The evaluator lists uploads by file name: name them after the dataset and the run,
    # e.g. "kurand_2026-12-09_151413_conversation.json" (the files here keep their names).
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
        path.write_bytes(api.export(eval_id, fmt))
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
        status = api.run_status(eval_id)
        shown = (status.get("status"), round(float(status.get("progress") or 0) * 100), status.get("message"))
        if shown != last:
            log.info("  evaluator: %s %d%% %s", shown[0], shown[1], shown[2] or "")
            last = shown
    return status


def _write_answer_key(ctx: RunContext) -> Any:
    """qa.txt for a full run; for a --turns run, only those turns, numbered like the conversation."""
    target = ctx.run.root / "answer_key.txt"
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

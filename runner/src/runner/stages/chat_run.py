"""Stage 4: Chat run.

Sends the customer lines straight to the Knovia Cart API, the way Knovia core does
(module contract v1, POST /v1/chat; see runner/chat_api.py). No browser: the old test chat
UI speaks the API from before contract v1 and no longer works with Cart.

1. Every line goes to POST /v1/chat; the first answer's conversation_id goes with every later
   line, so the whole Q&A file is one conversation. Each answer is timed.
2. The answers are saved as conversation.json in the format the chat UI used to export
   (turn, input, output: status, text, english, japanese, products, web_sources,
   request_id), which is what the evaluator accepts. Cart answers in one language, the
   store's, so one of english / japanese is null. Contract products become the UI's product
   cards, and each product's source snippet becomes its evidence.

Rate limits: Cart passes on the AI provider's 429s as an error answer ("The AI provider is
rate limiting requests ...", in the store's language). The runner sends at most
`max_turns_per_min` lines per rolling minute. A refused line is recorded as `rate_limited`
(its real answer was never tested), and the runner waits `rate_limit_cooldown_s` before the
next line. It doesn't resend, because an extra turn would no longer line up with qa.txt.

A turn without an answer within the timeout is recorded as a timeout, and an HTTP error as a
failed turn. Every sent line keeps its place in conversation.json, so later turns still line
up with qa.txt. After several failed turns in a row the stage gives up and keeps the partial
conversation.
"""

from __future__ import annotations

import json
import logging
import re
import statistics
import time
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

from ..chat_api import MAX_MESSAGE_CHARS, ChatApiError, ChatClient, ChatReply, ChatTimeout
from ..errors import StageFailed
from ..pacing import Pacer
from ..run_record import RunJournal, TurnRecord

if TYPE_CHECKING:
    from ..pipeline import RunContext

log = logging.getLogger("runner")

#: Give up after this many failed or timed-out turns in a row.
MAX_FAILURES_IN_A_ROW = 3
#: Cart's refusals because of a rate limit, in both languages (app/agent/service.py and
#: app/agent/generate.py in the Cart repo). Cart shows the store's language.
RATE_LIMIT_PHRASES = (
    "Please wait a moment before sending another message.",
    "The AI provider is rate limiting requests.",
    "次のメッセージを送信する前に、少しお待ちください。",
    "AIプロバイダーのリクエスト数が制限されています。",
)
#: Japanese characters (kana, kanji, full-width forms), to tell which language a reply is in.
JAPANESE = re.compile(r"[぀-ヿ㐀-鿿ｦ-ﾟ]")
LATIN = re.compile(r"[A-Za-z]")


def run(ctx: RunContext) -> dict[str, Any]:
    too_long = [t.number for t in ctx.turns if len(t.customer) > MAX_MESSAGE_CHARS]
    if too_long:
        raise StageFailed(f"turns {too_long} are longer than the chat API's {MAX_MESSAGE_CHARS} characters")

    settings = ctx.settings
    client = ChatClient(
        settings.api_url,
        settings.turn_timeout_s,
        tenant_id=settings.tenant_id,
        end_user=f"kc-runner-{ctx.options.shop}-{ctx.run.root.name}",
    )
    conversation = {
        "conversation_id": None,
        "title": ctx.options.shop,
        "exported_at": None,
        "turn_count": 0,
        "turns": [],
    }
    usage: list[dict[str, Any]] = []  # each answer's `usage` (tokens), in turn order
    try:
        _turns(ctx, client, conversation, usage)
    except StageFailed as exc:
        _save_partial(ctx, conversation, usage)
        tried = [t for t in ctx.journal.record.turns if t.status not in ("pending", "running")]
        if any(t.status == "rate_limited" for t in tried[-MAX_FAILURES_IN_A_ROW:]):
            raise StageFailed(
                f"{exc}. The AI provider's limit may be used up (free API keys also have a daily cap); try "
                "later, or lower KC_MAX_TURNS_PER_MIN"
            ) from exc
        raise

    saved = _save(ctx, conversation, usage)
    return _details(ctx, saved)


def _turns(ctx: RunContext, client: ChatClient, conversation: dict[str, Any], usage: list[dict[str, Any]]) -> None:
    settings, journal = ctx.settings, ctx.journal
    pacer = Pacer(settings.max_turns_per_min)
    failures_in_a_row = 0
    for i, (turn, rec) in enumerate(zip(ctx.turns, journal.record.turns, strict=True)):
        rec.status = "running"
        journal.save()
        log.info("turn %d/%d (qa turn %d): %s", i + 1, len(ctx.turns), turn.number, _short(turn.customer))

        waited = pacer.wait()
        if waited:
            log.info("  waited %.0f s (at most %d lines per minute)", waited, pacer.limit)
        started = time.perf_counter()
        pacer.record_send()
        try:
            reply = client.send(turn.customer, conversation_id=conversation["conversation_id"])
        except ChatTimeout as exc:
            rec.seconds = round(time.perf_counter() - started, 2)
            _add_turn(conversation, turn.customer, _error_output(f"{exc}; the runner stopped waiting"))
            _turn_failed(journal, rec, f"{exc}; stopped waiting", status="timeout")
            failures_in_a_row = _count_failure(failures_in_a_row)
        except ChatApiError as exc:
            rec.seconds = round(time.perf_counter() - started, 2)
            if not conversation["turns"] and "not reachable" in str(exc):
                raise StageFailed(str(exc)) from exc
            _add_turn(conversation, turn.customer, _error_output(str(exc)))
            _turn_failed(journal, rec, str(exc)[:200])
            failures_in_a_row = _count_failure(failures_in_a_row)
        else:
            rec.seconds = round(time.perf_counter() - started, 2)
            conversation["conversation_id"] = reply.conversation_id or conversation["conversation_id"]
            _add_turn(conversation, turn.customer, export_output(reply))
            usage.append(reply.usage)
            if _is_rate_limit(reply):
                _turn_failed(journal, rec, "refused by a rate limit; the answer was not tested", status="rate_limited")
                failures_in_a_row = _count_failure(failures_in_a_row)
                slower = pacer.slow_down()
                if slower:
                    log.info("  slowing down to at most %d lines per minute for the rest of the run", slower)
                if settings.rate_limit_cooldown_s > 0 and i < len(ctx.turns) - 1:
                    log.info("  cooling down %.0f s before the next line", settings.rate_limit_cooldown_s)
                    time.sleep(settings.rate_limit_cooldown_s)
                continue
            if reply.status == "error":
                _turn_failed(journal, rec, (reply.text or "the chat API returned an error")[:200])
                failures_in_a_row = _count_failure(failures_in_a_row)
            else:
                rec.status = "answered"
                failures_in_a_row = 0
                log.info("  answered in %.1f s", rec.seconds)
                journal.save()

        if i < len(ctx.turns) - 1 and settings.turn_gap_s > 0:
            time.sleep(settings.turn_gap_s)


def export_output(reply: ChatReply) -> dict[str, Any]:
    """One answer in the chat UI's export format, which the evaluator reads."""
    text = reply.text
    japanese = _is_japanese(text)
    product_sources = reply.sources[: len(reply.products)]
    products = []
    for index, product in enumerate(reply.products):
        source = product_sources[index] if index < len(product_sources) else None
        products.append({
            "product_id": product.get("id"),
            "title": product.get("name"),
            "price": product.get("price"),
            "stock": product.get("stock"),
            "currency": product.get("currency"),
            "url": product.get("url"),
            "evidence": [{"chunk_id": source.get("id"), "text": source.get("snippet") or ""}] if source else [],
        })
    web_sources = [
        {"web_id": s.get("id"), "title": s.get("title"), "url": s.get("url"), "snippet": s.get("snippet") or ""}
        for s in reply.sources[len(reply.products):]
    ]
    return {
        "status": reply.status,
        "text": text,
        "english": None if japanese else text,
        "japanese": text if japanese else None,
        "products": products,
        "web_sources": web_sources,
        "request_id": reply.request_id,
    }


def _error_output(message: str) -> dict[str, Any]:
    return {
        "status": "error", "text": message, "english": None, "japanese": None,
        "products": [], "web_sources": [], "request_id": "",
    }


def _add_turn(conversation: dict[str, Any], message: str, output: dict[str, Any]) -> None:
    conversation["turns"].append({"turn": len(conversation["turns"]) + 1, "input": message, "output": output})


def _is_japanese(text: str) -> bool:
    """Mostly Japanese script: a Japanese reply may still name a product in Latin letters."""
    return len(JAPANESE.findall(text)) * 2 >= len(LATIN.findall(text)) and bool(JAPANESE.search(text))


def _save(ctx: RunContext, conversation: dict[str, Any], usage: list[dict[str, Any]]) -> dict[str, Any]:
    conversation["turn_count"] = len(conversation["turns"])
    conversation["exported_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    ctx.run.conversation_json.write_text(json.dumps(conversation, ensure_ascii=False, indent=2), encoding="utf-8")
    log.info("saved %s (%d turns)", ctx.run.conversation_json.name, conversation["turn_count"])
    models = {u.get("model") for u in usage if u.get("model")}
    return {
        "conversation_id": conversation["conversation_id"],
        "exported_turns": conversation["turn_count"],
        "tokens": {
            "input": sum(int(u.get("input_tokens") or 0) for u in usage),
            "output": sum(int(u.get("output_tokens") or 0) for u in usage),
            "model": ", ".join(sorted(models)) or None,
        },
    }


def _save_partial(ctx: RunContext, conversation: dict[str, Any], usage: list[dict[str, Any]]) -> None:
    """Keep the turns sent so far when the chat stage gives up.

    The file is for reading what happened; it is not evaluated, because it has fewer
    turns than the Q&A file.
    """
    if not conversation["turns"]:
        log.info("no partial conversation saved: no line was sent")
        return
    _save(ctx, conversation, usage)
    ctx.journal.stage("chat").outputs = [ctx.run.conversation_json.name]
    ctx.journal.save()
    log.info("  (partial: the turns sent before the chat run stopped)")


def _details(ctx: RunContext, saved: dict[str, Any]) -> dict[str, Any]:
    turns: list[TurnRecord] = ctx.journal.record.turns
    seconds = [t.seconds for t in turns if t.status == "answered" and t.seconds is not None]
    counts = {s: sum(1 for t in turns if t.status == s) for s in ("answered", "rate_limited", "timeout", "failed")}
    details: dict[str, Any] = {"qa_turns": [t.number for t in ctx.turns], **counts, **saved}
    if seconds:
        details["seconds"] = {
            "mean": round(statistics.fmean(seconds), 2),
            "median": round(statistics.median(seconds), 2),
            "max": max(seconds),
            "total": round(sum(seconds), 2),
        }
    ctx.journal.stage("chat").outputs = [ctx.run.conversation_json.name]
    log.info(
        "chat run: %d answered, %d rate-limited, %d timed out, %d failed; %s input / %s output tokens",
        counts["answered"], counts["rate_limited"], counts["timeout"], counts["failed"],
        f"{saved['tokens']['input']:,}", f"{saved['tokens']['output']:,}",
    )
    if counts["rate_limited"]:
        log.warning("%d turns were refused by a rate limit: those answers were not tested", counts["rate_limited"])
    return details


def _is_rate_limit(reply: ChatReply) -> bool:
    if reply.status not in ("error", "blocked"):
        return False
    texts = (reply.text, (reply.error or {}).get("message") or "")
    return any(phrase in text for phrase in RATE_LIMIT_PHRASES for text in texts)


def _turn_failed(journal: RunJournal, rec: TurnRecord, error: str, status: str = "failed") -> None:
    rec.status, rec.error = status, error  # type: ignore[assignment]
    journal.save()
    log.warning("  %s", error)


def _count_failure(in_a_row: int) -> int:
    in_a_row += 1
    if in_a_row >= MAX_FAILURES_IN_A_ROW:
        raise StageFailed(f"{in_a_row} turns in a row failed, timed out or were rate-limited; stopping the chat run")
    return in_a_row


def _short(text: str, limit: int = 70) -> str:
    one_line = " ".join(text.split())
    return one_line if len(one_line) <= limit else one_line[: limit - 1] + "…"

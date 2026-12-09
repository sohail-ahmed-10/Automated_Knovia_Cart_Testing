"""Stage 4: Chat run.

Playwright on the chat UI, as a customer would use it:

1. Open a fresh browser context: chats live in the page's localStorage, so a new
   context means no old conversation can leak into the run.
2. Open the chat UI, wait until the message box is enabled (the API is online), click New chat.
3. For every turn: type the customer line in "Message", press Enter, wait for
   "Stop answering" to appear and go away again, and time it. Then pause before the next one.
4. Click "Download this conversation as JSON" and save it as conversation.json: the UI's
   own export, which is what the evaluator accepts.

Rate limits: the chat app refuses a 7th message within 60 s ("Please wait a moment ...")
and passes on the AI provider's 429s ("The AI provider is rate limiting requests ...").
The runner sends at most `max_turns_per_min` lines per rolling minute. A refused line is
recorded as `rate_limited` (its real answer was never tested), and the runner waits
`rate_limit_cooldown_s` before the next line. It doesn't resend, because an extra turn
would no longer line up with qa.txt.

A turn that takes longer than the timeout is stopped with the UI's Stop button and
recorded as a timeout. The run goes on, so later turns still line up with qa.txt. After
several failed turns in a row the stage gives up.

Labels used, from the chat UI (milestone/M1-soft-launch): textarea aria-label "Message",
buttons "Stop answering", "New chat", "Download this conversation as JSON".
"""

from __future__ import annotations

import json
import logging
import statistics
import time
from typing import TYPE_CHECKING, Any

from ..errors import StageFailed
from ..pacing import Pacer
from ..run_record import RunJournal, TurnRecord

if TYPE_CHECKING:
    from playwright.sync_api import Page

    from ..pipeline import RunContext

log = logging.getLogger("runner")

#: The chat UI refuses longer messages (MAX_MESSAGE_CHARS in its useChat.ts).
MAX_MESSAGE_CHARS = 1600
#: Wait for the page and an enabled message box (the API must be online).
PAGE_READY_TIMEOUT_MS = 30_000
#: An answer starts within this time, or the line was not sent.
ANSWER_START_TIMEOUT_MS = 15_000
#: Give up after this many failed or timed-out turns in a row.
MAX_FAILURES_IN_A_ROW = 3
#: Headless page size: wide enough that the sidebar (with New chat) is shown, not folded
#: into a menu. Headed runs use the real, maximized window instead (display scaling would
#: otherwise push the message box below the screen).
VIEWPORT = {"width": 1440, "height": 900}
#: The chat app's answers when it refuses a line because of a rate limit, in both
#: languages: the UI shows the part in the language of the question
#: (app/agent/service.py and app/agent/generate.py on milestone/M1-soft-launch).
RATE_LIMIT_PHRASES = (
    "Please wait a moment before sending another message.",
    "The AI provider is rate limiting requests.",
    "次のメッセージを送信する前に、少しお待ちください。",
    "AIプロバイダーのリクエスト数が制限されています。",
)
#: The UI types the answer out after "Stop answering" goes away: wait until the page
#: text stops changing before reading it.
SETTLE_POLL_MS = 300
SETTLE_STABLE_POLLS = 3
SETTLE_MAX_MS = 30_000

_MESSAGE_BOX_ENABLED = (
    "() => { const t = document.querySelector('textarea[aria-label=\"Message\"]'); return !!t && !t.disabled; }"
)


def run(ctx: RunContext) -> dict[str, Any]:
    too_long = [t.number for t in ctx.turns if len(t.customer) > MAX_MESSAGE_CHARS]
    if too_long:
        raise StageFailed(f"turns {too_long} are longer than the chat UI's {MAX_MESSAGE_CHARS} characters")

    # Imported here so the rest of the runner (and --dry-run) works without Playwright.
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        try:
            headed = ctx.options.headed
            browser = pw.chromium.launch(headless=not headed, args=["--start-maximized"] if headed else [])
        except PlaywrightError as exc:
            raise StageFailed(
                f"could not start Chromium: {_first_line(exc)} (run: python -m playwright install chromium)"
            ) from exc
        try:
            if headed:
                context = browser.new_context(accept_downloads=True, no_viewport=True)
            else:
                context = browser.new_context(accept_downloads=True, viewport=VIEWPORT)
            page = context.new_page()
            try:
                return _chat(ctx, page)
            except (StageFailed, PlaywrightError):
                _screenshot(ctx, page)
                raise
        finally:
            browser.close()


def _chat(ctx: RunContext, page: Page) -> dict[str, Any]:
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import TimeoutError as PlaywrightTimeout

    settings, journal = ctx.settings, ctx.journal
    try:
        page.goto(settings.chat_ui_url, wait_until="domcontentloaded", timeout=PAGE_READY_TIMEOUT_MS)
    except PlaywrightError as exc:
        raise StageFailed(f"chat UI not reachable at {settings.chat_ui_url}: {_first_line(exc)}") from exc

    message = page.get_by_label("Message", exact=True)
    stop = page.get_by_role("button", name="Stop answering", exact=True)
    try:
        message.wait_for(state="visible", timeout=PAGE_READY_TIMEOUT_MS)
        page.wait_for_function(_MESSAGE_BOX_ENABLED, timeout=PAGE_READY_TIMEOUT_MS)
    except PlaywrightTimeout as exc:
        raise StageFailed("the chat UI's message box stayed disabled: is the chat API running?") from exc

    new_chat = page.get_by_role("button", name="New chat", exact=True)
    if new_chat.is_visible():
        new_chat.click()

    timeout_ms = settings.turn_timeout_s * 1000
    pacer = Pacer(settings.max_turns_per_min, sleep=lambda s: page.wait_for_timeout(s * 1000))
    try:
        _turns(ctx, page, message, stop, pacer, timeout_ms)
    except StageFailed as exc:
        _save_partial(ctx, page)
        tried = [t for t in journal.record.turns if t.status not in ("pending", "running")]
        if any(t.status == "rate_limited" for t in tried[-MAX_FAILURES_IN_A_ROW:]):
            raise StageFailed(
                f"{exc}. The AI provider's limit may be used up (free API keys also have a daily "
                "cap); try later, or lower KC_MAX_TURNS_PER_MIN"
            ) from exc
        raise

    saved = _download(ctx, page)
    return _details(ctx, saved)


def _turns(ctx: RunContext, page: Page, message: Any, stop: Any, pacer: Pacer, timeout_ms: float) -> None:
    from playwright.sync_api import TimeoutError as PlaywrightTimeout

    settings, journal = ctx.settings, ctx.journal
    failures_in_a_row = 0
    for i, (turn, rec) in enumerate(zip(ctx.turns, journal.record.turns, strict=True)):
        rec.status = "running"
        journal.save()
        log.info("turn %d/%d (qa turn %d): %s", i + 1, len(ctx.turns), turn.number, _short(turn.customer))

        page.wait_for_function(_MESSAGE_BOX_ENABLED, timeout=PAGE_READY_TIMEOUT_MS)
        waited = pacer.wait()
        if waited:
            log.info("  waited %.0f s (at most %d lines per minute)", waited, pacer.limit)
        limited_before = _rate_limit_count(page)
        message.fill(turn.customer)
        started = time.perf_counter()
        message.press("Enter")
        pacer.record_send()
        try:
            stop.wait_for(state="visible", timeout=ANSWER_START_TIMEOUT_MS)
        except PlaywrightTimeout:
            # Either it was not sent, or the answer came back before we looked.
            if message.input_value().strip():
                _turn_failed(journal, rec, "the line was not sent (the message box still holds it)")
                failures_in_a_row = _count_failure(failures_in_a_row)
                message.fill("")
                continue
        try:
            stop.wait_for(state="hidden", timeout=timeout_ms)
            rec.seconds = round(time.perf_counter() - started, 2)
            _wait_until_settled(page)
            if _rate_limit_count(page) > limited_before:
                _turn_failed(journal, rec, "refused by a rate limit; the answer was not tested", status="rate_limited")
                failures_in_a_row = _count_failure(failures_in_a_row)
                slower = pacer.slow_down()
                if slower:
                    log.info("  slowing down to at most %d lines per minute for the rest of the run", slower)
                if settings.rate_limit_cooldown_s > 0 and i < len(ctx.turns) - 1:
                    log.info("  cooling down %.0f s before the next line", settings.rate_limit_cooldown_s)
                    page.wait_for_timeout(settings.rate_limit_cooldown_s * 1000)
                continue
            rec.status = "answered"
            failures_in_a_row = 0
            log.info("  answered in %.1f s", rec.seconds)
            journal.save()
        except PlaywrightTimeout:
            rec.seconds = round(time.perf_counter() - started, 2)
            try:
                stop.click(timeout=5_000)
                stop.wait_for(state="hidden", timeout=10_000)
            except PlaywrightTimeout:
                pass  # it may have finished at the last moment
            _turn_failed(journal, rec, f"no answer within {settings.turn_timeout_s:.0f} s; stopped", status="timeout")
            failures_in_a_row = _count_failure(failures_in_a_row)

        if i < len(ctx.turns) - 1 and settings.turn_gap_s > 0:
            page.wait_for_timeout(settings.turn_gap_s * 1000)


def _download(ctx: RunContext, page: Page) -> dict[str, Any]:
    button = page.get_by_role("button", name="Download this conversation as JSON", exact=True)
    if button.is_disabled():
        raise StageFailed("nothing to download: no turn was answered")
    with page.expect_download(timeout=15_000) as info:
        button.click()
    download = info.value
    download.save_as(ctx.run.conversation_json)
    log.info("saved %s (the UI named it %s)", ctx.run.conversation_json.name, download.suggested_filename)

    data = json.loads(ctx.run.conversation_json.read_text(encoding="utf-8"))
    exported = data.get("turns", [])
    sent = [r for r in ctx.journal.record.turns if r.status in ("answered", "rate_limited", "timeout")]
    if len(exported) != len(sent):
        log.warning("conversation.json has %d turns, but %d were sent", len(exported), len(sent))

    # The export is the final word on each answer: a rate-limit refusal or an error answer
    # was not a real answer, whatever the live check saw.
    for rec, turn in zip(sent, exported, strict=False):
        output = turn.get("output") or {}
        text = output.get("text") or ""
        if output.get("status") == "blocked" and _is_rate_limit(text):
            rec.status, rec.error = "rate_limited", "refused by a rate limit; the answer was not tested"
        elif output.get("status") == "error" and rec.status == "answered":
            rec.status, rec.error = "failed", (text or "the app returned an error")[:200]
    ctx.journal.save()
    return {
        "suggested_filename": download.suggested_filename,
        "conversation_id": data.get("conversation_id"),
        "exported_turns": len(exported),
    }


def _save_partial(ctx: RunContext, page: Page) -> None:
    """Keep the turns typed so far when the chat stage gives up (best effort).

    The file is for reading what happened; it is not evaluated, because it has fewer
    turns than the Q&A file.
    """
    try:
        _download(ctx, page)
    except Exception as exc:  # noqa: BLE001 - the stage error itself is what matters
        log.info("no partial conversation saved: %s", _first_line(exc))
        return
    ctx.journal.stage("chat").outputs = [ctx.run.conversation_json.name]
    ctx.journal.save()
    log.info("  (partial: the turns typed before the chat run stopped)")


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
        "chat run: %d answered, %d rate-limited, %d timed out, %d failed",
        counts["answered"], counts["rate_limited"], counts["timeout"], counts["failed"],
    )
    if counts["rate_limited"]:
        log.warning("%d turns were refused by a rate limit: those answers were not tested", counts["rate_limited"])
    return details


def _is_rate_limit(text: str) -> bool:
    return any(phrase in text for phrase in RATE_LIMIT_PHRASES)


def _wait_until_settled(page: Page) -> None:
    """Wait until the page text stops changing (the answer is fully typed out)."""
    last, stable, waited = None, 0, 0
    while waited < SETTLE_MAX_MS:
        text = page.locator("body").inner_text()
        stable = stable + 1 if text == last else 0
        if stable >= SETTLE_STABLE_POLLS:
            return
        last = text
        page.wait_for_timeout(SETTLE_POLL_MS)
        waited += SETTLE_POLL_MS
    log.warning("  the page was still changing after %d s", SETTLE_MAX_MS // 1000)


def _rate_limit_count(page: Page) -> int:
    """How many rate-limit refusals the page shows now (compared before and after a turn)."""
    body = page.locator("body").inner_text()
    return sum(body.count(phrase) for phrase in RATE_LIMIT_PHRASES)


def _turn_failed(journal: RunJournal, rec: TurnRecord, error: str, status: str = "failed") -> None:
    rec.status, rec.error = status, error  # type: ignore[assignment]
    journal.save()
    log.warning("  %s", error)


def _count_failure(in_a_row: int) -> int:
    in_a_row += 1
    if in_a_row >= MAX_FAILURES_IN_A_ROW:
        raise StageFailed(f"{in_a_row} turns in a row failed, timed out or were rate-limited; stopping the chat run")
    return in_a_row


def _screenshot(ctx: RunContext, page: Page) -> None:
    path = ctx.run.root / "chat_failure.png"
    try:
        page.screenshot(path=str(path), full_page=True)
        log.info("screenshot of the failure: %s", path.name)
    except Exception:  # noqa: BLE001 - the page may already be gone; the error itself is what matters
        pass


def _first_line(exc: Exception) -> str:
    return (getattr(exc, "message", None) or str(exc)).splitlines()[0]


def _short(text: str, limit: int = 70) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"

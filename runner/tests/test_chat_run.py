"""Stage 4 against a fake chat page with the real UI's labels (needs Playwright's Chromium)."""

import json
from dataclasses import replace
from pathlib import Path

import pytest

from runner import pipeline
from runner.config import Settings
from runner.pipeline import RunOptions, run_pipeline
from runner.run_record import load_run

FAKE_CHAT = (Path(__file__).parent / "fixtures" / "fake_chat.html").resolve().as_uri()
CATALOG = {"model": "test-model", "model_ready": True, "catalog_active": True, "total_products": 3, "categories": []}


def _chromium_installed() -> bool:
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            return Path(pw.chromium.executable_path).exists()
    except Exception:  # noqa: BLE001
        return False


pytestmark = pytest.mark.skipif(not _chromium_installed(), reason="Playwright Chromium not installed")


def _qa(lines: list[str]) -> str:
    return "\n".join(
        f"[Turn {i}]\nCustomer: {line}\n\nCorrect answer (English):\n    Answer {i}.\n" for i, line in enumerate(lines, 1)
    )


@pytest.fixture
def make_settings(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "active_catalog", lambda url: CATALOG)

    def make(lines: list[str], url: str = FAKE_CHAT, **overrides) -> Settings:
        shop = tmp_path / "datasets" / "fake-shop"
        shop.mkdir(parents=True, exist_ok=True)
        (shop / "KNOVIA_CART_fake-shop_qa.txt").write_text(_qa(lines), encoding="utf-8")
        defaults = {"turn_gap_s": 0, "max_turns_per_min": 0, "rate_limit_cooldown_s": 0}
        return replace(Settings(), data_dir=tmp_path, chat_ui_url=url, **{**defaults, **overrides})

    return make


def test_chat_run_types_every_line_and_saves_the_conversation(make_settings):
    settings = make_settings(["Hello", "送料はいくらですか？", "Thanks"])
    result = run_pipeline(RunOptions("fake-shop", start_from="chat"), settings)

    rec = load_run(result.run_dir / "KNOVIA_CART_run.json")
    assert rec.stages["chat"].status == "done", rec.stages["chat"].error
    assert [t.status for t in rec.turns] == ["answered"] * 3
    assert all(t.seconds and t.seconds > 0 for t in rec.turns)
    conversation = json.loads((result.run_dir / "KNOVIA_CART_conversation.json").read_text(encoding="utf-8"))
    assert [t["input"] for t in conversation["turns"]] == ["Hello", "送料はいくらですか？", "Thanks"]
    details = rec.stages["chat"].details
    assert details["answered"] == 3 and details["exported_turns"] == 3
    assert details["conversation_id"] == "thread-123"
    assert rec.stages["chat"].outputs == ["KNOVIA_CART_conversation.json"]
    # Stage 5 is not built yet, so the run stops there.
    assert rec.stages["evaluate"].status == "failed"


def test_turn_selection_types_only_those_turns(make_settings):
    settings = make_settings(["one", "two", "three", "four"])
    result = run_pipeline(RunOptions("fake-shop", start_from="chat", turns="2-3"), settings)

    rec = load_run(result.run_dir / "KNOVIA_CART_run.json")
    assert rec.stages["chat"].details["qa_turns"] == [2, 3]
    conversation = json.loads((result.run_dir / "KNOVIA_CART_conversation.json").read_text(encoding="utf-8"))
    assert [t["input"] for t in conversation["turns"]] == ["two", "three"]


def test_slow_and_error_answers_are_recorded_and_the_run_goes_on(make_settings):
    settings = make_settings(["hi", "SLOW please", "FAIL now", "bye"], turn_timeout_s=1.0)
    result = run_pipeline(RunOptions("fake-shop", start_from="chat"), settings)

    rec = load_run(result.run_dir / "KNOVIA_CART_run.json")
    assert rec.stages["chat"].status == "done"
    assert [t.status for t in rec.turns] == ["answered", "timeout", "failed", "answered"]
    assert "no answer within 1 s" in rec.turns[1].error
    assert rec.stages["chat"].details["timeout"] == 1


def test_too_many_failures_in_a_row_stop_the_stage(make_settings):
    settings = make_settings(["SLOW 1", "SLOW 2", "SLOW 3", "never typed"], turn_timeout_s=0.5)
    result = run_pipeline(RunOptions("fake-shop", start_from="chat"), settings)

    rec = load_run(result.run_dir / "KNOVIA_CART_run.json")
    assert rec.stages["chat"].status == "failed"
    assert "3 turns in a row" in rec.stages["chat"].error
    assert rec.turns[3].status == "pending"
    assert (result.run_dir / "KNOVIA_CART_chat_failure.png").exists()


def test_disabled_message_box_means_the_api_is_down(make_settings, monkeypatch):
    from runner.stages import chat_run

    monkeypatch.setattr(chat_run, "PAGE_READY_TIMEOUT_MS", 1_500)
    settings = make_settings(["hi"], url=FAKE_CHAT + "?offline")
    result = run_pipeline(RunOptions("fake-shop", start_from="chat"), settings)

    rec = load_run(result.run_dir / "KNOVIA_CART_run.json")
    assert rec.stages["chat"].status == "failed"
    assert "is the chat API running" in rec.stages["chat"].error


def test_rate_limit_refusals_are_not_counted_as_answers(make_settings):
    settings = make_settings(["hi", "LIMIT me", "BUSY now", "bye"], rate_limit_cooldown_s=0.2)
    result = run_pipeline(RunOptions("fake-shop", start_from="chat"), settings)

    rec = load_run(result.run_dir / "KNOVIA_CART_run.json")
    assert rec.stages["chat"].status == "done"
    assert [t.status for t in rec.turns] == ["answered", "rate_limited", "rate_limited", "answered"]
    assert "not tested" in rec.turns[1].error
    details = rec.stages["chat"].details
    assert (details["answered"], details["rate_limited"]) == (2, 2)
    # Only real answers count towards the answer times.
    assert details["seconds"]["max"] == max(rec.turns[0].seconds, rec.turns[3].seconds)


def test_three_rate_limited_turns_in_a_row_stop_the_stage(make_settings):
    settings = make_settings(["LIMIT 1", "LIMIT 2", "BUSY 3", "never typed"])
    result = run_pipeline(RunOptions("fake-shop", start_from="chat"), settings)

    rec = load_run(result.run_dir / "KNOVIA_CART_run.json")
    assert rec.stages["chat"].status == "failed"
    assert [t.status for t in rec.turns] == ["rate_limited"] * 3 + ["pending"]


def test_a_failed_chat_run_keeps_the_partial_conversation(make_settings):
    settings = make_settings(["hi", "LIMIT 1", "LIMIT 2", "BUSY 3", "never typed"])
    result = run_pipeline(RunOptions("fake-shop", start_from="chat"), settings)

    rec = load_run(result.run_dir / "KNOVIA_CART_run.json")
    assert rec.stages["chat"].status == "failed"
    assert rec.stages["chat"].outputs == ["KNOVIA_CART_conversation.json"]
    exported = json.loads((result.run_dir / "KNOVIA_CART_conversation.json").read_text(encoding="utf-8"))["turns"]
    assert [t["input"] for t in exported] == ["hi", "LIMIT 1", "LIMIT 2", "BUSY 3"]
    # The evaluate stage never ran on it.
    assert rec.stages["evaluate"].status == "pending"
    assert not (result.run_dir / "KNOVIA_CART_evaluation.json").exists()


def test_refusals_shown_late_or_in_japanese_are_caught_live(make_settings):
    settings = make_settings(["hi", "LATE one", "JALIMIT two", "bye"])
    result = run_pipeline(RunOptions("fake-shop", start_from="chat"), settings)

    rec = load_run(result.run_dir / "KNOVIA_CART_run.json")
    assert [t.status for t in rec.turns] == ["answered", "rate_limited", "rate_limited", "answered"]

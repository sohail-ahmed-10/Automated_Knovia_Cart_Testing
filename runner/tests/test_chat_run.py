"""Stage 4 against a fake Knovia Cart API (module contract v1, tests/fake_cart_api.py)."""

import json
from dataclasses import replace

import pytest
from fake_cart_api import FakeCartApi

from runner.config import Settings
from runner.pipeline import RunOptions, run_pipeline
from runner.run_record import load_run


def _qa(lines: list[str]) -> str:
    return "\n".join(
        f"[Turn {i}]\nCustomer: {line}\n\nCorrect answer (English):\n    Answer {i}.\n" for i, line in enumerate(lines, 1)
    )


@pytest.fixture
def api():
    with FakeCartApi() as fake:
        yield fake


@pytest.fixture
def make_settings(tmp_path, api):
    def make(lines: list[str], **overrides) -> Settings:
        shop = tmp_path / "datasets" / "fake-shop"
        shop.mkdir(parents=True, exist_ok=True)
        (shop / "KNOVIA_CART_fake-shop_qa.txt").write_text(_qa(lines), encoding="utf-8")
        defaults = {"turn_gap_s": 0, "max_turns_per_min": 0, "rate_limit_cooldown_s": 0, "api_url": api.url}
        return replace(Settings(), data_dir=tmp_path, **{**defaults, **overrides})

    return make


def _conversation(result) -> dict:
    return json.loads((result.run_dir / "KNOVIA_CART_conversation.json").read_text(encoding="utf-8"))


def test_every_line_is_sent_in_one_conversation_and_saved(make_settings, api):
    settings = make_settings(["Hello", "日本語でお願いします", "Thanks"])
    result = run_pipeline(RunOptions("fake-shop", start_from="chat"), settings)

    rec = load_run(result.run_dir / "KNOVIA_CART_run.json")
    assert rec.stages["chat"].status == "done", rec.stages["chat"].error
    assert [t.status for t in rec.turns] == ["answered"] * 3
    assert all(t.seconds is not None and t.seconds >= 0 for t in rec.turns)
    # One conversation: the first answer's id goes with every later line.
    assert [r["body"].get("conversation_id") for r in api.requests] == [None, "conv-1", "conv-1"]
    conversation = _conversation(result)
    assert conversation["conversation_id"] == "conv-1"
    assert conversation["turn_count"] == 3
    assert [t["input"] for t in conversation["turns"]] == ["Hello", "日本語でお願いします", "Thanks"]
    details = rec.stages["chat"].details
    assert details["answered"] == 3 and details["exported_turns"] == 3
    assert details["conversation_id"] == "conv-1"
    assert details["tokens"] == {"input": 3000, "output": 150, "model": "fake-model"}
    assert rec.stages["chat"].outputs == ["KNOVIA_CART_conversation.json"]


def test_each_reply_is_saved_in_the_format_the_evaluator_reads(make_settings):
    settings = make_settings(["Hello", "日本語で", "CARD please"])
    result = run_pipeline(RunOptions("fake-shop", start_from="chat"), settings)

    english, japanese, card = (t["output"] for t in _conversation(result)["turns"])
    # Cart answers in one language (the store's): the other part stays empty.
    assert english["status"] == "ok"
    assert (english["text"], english["english"], english["japanese"]) == (
        "You said: Hello", "You said: Hello", None)
    assert (japanese["english"], japanese["japanese"]) == (None, "こちらのトートバッグは軽くて大きめです。")
    assert len(english["request_id"]) == 12
    # Contract products become the UI's cards; each product's source becomes its evidence.
    assert card["products"] == [{
        "product_id": "P1", "title": "The Classic Tote", "price": 1285, "stock": 10, "currency": "JPY",
        "url": None, "evidence": [{"chunk_id": "prod:P1:default", "text": "Roomy canvas tote."}],
    }]
    assert card["web_sources"] == []


def test_turn_selection_sends_only_those_turns(make_settings):
    settings = make_settings(["one", "two", "three", "four"])
    result = run_pipeline(RunOptions("fake-shop", start_from="chat", turns="2-3"), settings)

    rec = load_run(result.run_dir / "KNOVIA_CART_run.json")
    assert rec.stages["chat"].details["qa_turns"] == [2, 3]
    assert [t["input"] for t in _conversation(result)["turns"]] == ["two", "three"]


def test_slow_error_and_broken_answers_are_recorded_and_the_run_goes_on(make_settings):
    settings = make_settings(["hi", "SLOW please", "FAIL now", "bye", "BROKEN", "end"], turn_timeout_s=1.0)
    result = run_pipeline(RunOptions("fake-shop", start_from="chat"), settings)

    rec = load_run(result.run_dir / "KNOVIA_CART_run.json")
    assert rec.stages["chat"].status == "done"
    assert [t.status for t in rec.turns] == ["answered", "timeout", "failed", "answered", "failed", "answered"]
    assert "no answer within 1 s" in rec.turns[1].error
    assert "HTTP 500" in rec.turns[4].error
    assert rec.stages["chat"].details["timeout"] == 1
    # Every sent line keeps its place in the conversation, so it still lines up with qa.txt.
    outputs = [t["output"] for t in _conversation(result)["turns"]]
    assert len(outputs) == 6
    assert outputs[1]["status"] == "error" and "no answer within 1 s" in outputs[1]["text"]
    assert outputs[2]["status"] == "error"


def test_too_many_failures_in_a_row_stop_the_stage_and_keep_the_partial_conversation(make_settings):
    settings = make_settings(["hi", "SLOW 1", "SLOW 2", "SLOW 3", "never sent"], turn_timeout_s=0.5)
    result = run_pipeline(RunOptions("fake-shop", start_from="chat"), settings)

    rec = load_run(result.run_dir / "KNOVIA_CART_run.json")
    assert rec.stages["chat"].status == "failed"
    assert "3 turns in a row" in rec.stages["chat"].error
    assert rec.turns[4].status == "pending"
    assert rec.stages["chat"].outputs == ["KNOVIA_CART_conversation.json"]
    assert [t["input"] for t in _conversation(result)["turns"]] == ["hi", "SLOW 1", "SLOW 2", "SLOW 3"]
    # The evaluate stage never ran on it.
    assert rec.stages["evaluate"].status == "pending"


def test_an_unreachable_api_fails_the_run_before_the_chat(tmp_path):
    shop = tmp_path / "datasets" / "fake-shop"
    shop.mkdir(parents=True)
    (shop / "KNOVIA_CART_fake-shop_qa.txt").write_text(_qa(["hi"]), encoding="utf-8")
    settings = replace(Settings(), data_dir=tmp_path, api_url="http://127.0.0.1:9")
    result = run_pipeline(RunOptions("fake-shop", start_from="chat"), settings)

    assert not result.ok
    assert "chat API not reachable" in result.message


def test_rate_limit_refusals_are_not_counted_as_answers(make_settings):
    settings = make_settings(["hi", "LIMIT me", "JALIMIT now", "bye"], rate_limit_cooldown_s=0.2)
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
    settings = make_settings(["LIMIT 1", "LIMIT 2", "JALIMIT 3", "never sent"])
    result = run_pipeline(RunOptions("fake-shop", start_from="chat"), settings)

    rec = load_run(result.run_dir / "KNOVIA_CART_run.json")
    assert rec.stages["chat"].status == "failed"
    assert [t.status for t in rec.turns] == ["rate_limited"] * 3 + ["pending"]


def test_a_line_longer_than_the_contract_allows_is_refused_before_sending(make_settings, api):
    settings = make_settings(["x" * 4001])
    result = run_pipeline(RunOptions("fake-shop", start_from="chat"), settings)

    assert not result.ok
    assert "4000 characters" in result.message
    assert api.requests == []

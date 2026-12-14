"""Stage 5 against a fake evaluator (httpx.MockTransport) that answers like the real API."""

import json
import shutil
from collections import Counter
from dataclasses import replace
from pathlib import Path

import httpx
import pytest

from runner import pipeline
from runner.config import Settings
from runner.evaluator_api import EvaluatorClient
from runner.pipeline import RunOptions, run_pipeline
from runner.run_record import load_run
from runner.stages import evaluate as evaluate_stage

FIXTURE = Path(__file__).parent / "fixtures" / "qa_sample.txt"
CATALOG = {"model": "m", "model_ready": True, "catalog_active": True, "total_products": 3, "categories": []}
BASE = "http://evaluator.test"


class FakeEvaluator:
    """Upload -> answer key -> evaluate -> a few polls -> export, like the real evaluator."""

    def __init__(self, final_status="completed", polls_until_done=2, health="ok", fail_upload=None, drops=None):
        self.final_status = final_status
        self.polls_until_done = polls_until_done
        self.health_status = health
        self.fail_upload = fail_upload
        #: path -> list of failures to give before answering normally: an httpx exception
        #: class (network drop) or an HTTP status code.
        self.drops = {k: list(v) for k, v in (drops or {}).items()}
        self.calls = Counter()
        self.polls = 0
        self.received = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path, method = request.url.path, request.method
        self.calls[path] += 1
        pending = self.drops.get(path)
        if pending:
            failure = pending.pop(0)
            if isinstance(failure, int):
                return httpx.Response(failure, json={"detail": "evaluator restarting"})
            raise failure("network drop", request=request)
        if path == "/api/health":
            return httpx.Response(200, json={"status": self.health_status})
        if path == "/api/upload" and method == "POST":
            if self.fail_upload:
                return httpx.Response(422, json={"detail": self.fail_upload})
            self.received["conversation"] = _file_part(request)
            self.received["conversation_name"] = _file_name(request)
            return httpx.Response(201, json={"upload_id": "up1", "stats": {"format": "export", "turns": 3}})
        if path == "/api/uploads/up1/answer-key" and method == "POST":
            self.received["answer_key"] = _file_part(request)
            self.received["answer_key_name"] = _file_name(request)
            return httpx.Response(200, json={"upload_id": "up1"})
        if path == "/api/evaluate/up1" and method == "POST":
            return httpx.Response(200, json={"id": "ev1", "status": "queued", "progress": 0})
        if path == "/api/runs/ev1":
            self.polls += 1
            if self.polls < self.polls_until_done:
                return httpx.Response(200, json={"id": "ev1", "status": "running", "progress": 0.5, "message": "Scoring"})
            # Like the real endpoint: status and progress only, no scores.
            body = {"id": "ev1", "status": self.final_status, "progress": 1.0, "message": "Evaluated 3 turns",
                    "error": None if self.final_status == "completed" else "judge model offline"}
            return httpx.Response(200, json=body)
        if path == "/api/results/ev1/export":
            fmt = request.url.params["format"]
            if fmt == "json":
                turns = [{"verdict": v} for v in ("pass", "pass", "fail")]
                summary = {"total_turns": 3, "pass_rate": 0.6667, "avg_score": 0.71, "median_score": 0.75,
                           "verdict_counts": {"pass": 2, "fail": 1}, "duration_s": 12.5,
                           "conversations": [{"flow": {"score": 0.8}}]}
                return httpx.Response(200, json={"run": {}, "summary": summary, "turns": turns})
            return httpx.Response(200, content=f"{fmt} bytes".encode())
        return httpx.Response(404, json={"detail": f"no route {method} {path}"})


def _file_part(request: httpx.Request) -> str:
    """The uploaded file's text, from the multipart body (enough for these checks)."""
    body = request.read().decode("utf-8", "replace")
    return body.split("\r\n\r\n", 1)[1].rsplit("\r\n--", 1)[0]


def _file_name(request: httpx.Request) -> str:
    """The uploaded file's name, from the multipart body's Content-Disposition."""
    body = request.read().decode("utf-8", "replace")
    return body.split('filename="', 1)[1].split('"', 1)[0]


def _fake_chat(ctx):
    turns = [{"turn": i, "input": t.customer, "output": {"status": "ok", "text": "x"}} for i, t in enumerate(ctx.turns, 1)]
    ctx.run.conversation_json.write_text(json.dumps({"turns": turns}), encoding="utf-8")
    for rec in ctx.journal.record.turns:
        rec.status = "answered"
    return {}


#: Every wait the evaluate stage made in the current test (the fake clock's sleeps).
sleeps: list[float] = []


@pytest.fixture
def setup(tmp_path, monkeypatch):
    shop = tmp_path / "datasets" / "demo-shop"
    shop.mkdir(parents=True)
    shutil.copy(FIXTURE, shop / "KNOVIA_CART_demo-shop_qa.txt")
    monkeypatch.setattr(pipeline, "active_catalog", lambda url: CATALOG)
    monkeypatch.setitem(pipeline.STAGE_FUNCTIONS, "chat", _fake_chat)
    # A fake clock: sleeping moves it on at once, and every reading moves it a hair, so
    # deadlines are reached without waiting for real.
    clock = {"now": 0.0}
    sleeps.clear()

    def monotonic():
        clock["now"] += 0.001
        return clock["now"]

    def sleep(seconds):
        sleeps.append(seconds)
        clock["now"] += seconds

    monkeypatch.setattr(evaluate_stage, "_monotonic", monotonic)
    monkeypatch.setattr(evaluate_stage, "_sleep", sleep)
    monkeypatch.setattr(evaluate_stage, "_jitter", lambda: 1.0)

    def use(fake, **overrides):
        monkeypatch.setattr(
            evaluate_stage, "_client",
            lambda url, connect_timeout_s: EvaluatorClient(url, transport=httpx.MockTransport(fake)),
        )
        values = {"data_dir": tmp_path, "chat_ui_url": "http://127.0.0.1:9", "api_url": "http://127.0.0.1:9",
                  "evaluator_url": BASE, "eval_poll_s": 0}
        return replace(Settings(), **{**values, **overrides})

    return use


def test_evaluation_results_are_saved_in_the_run_folder(setup):
    fake = FakeEvaluator()
    result = run_pipeline(RunOptions("demo-shop"), setup(fake))

    assert result.ok, result.message
    rec = load_run(result.run_dir / "KNOVIA_CART_run.json")
    assert rec.status == "completed"
    ev = rec.stages["evaluate"]
    assert ev.status == "done"
    assert ev.outputs == ["KNOVIA_CART_evaluation.json", "KNOVIA_CART_evaluation.csv", "KNOVIA_CART_evaluation_report.pdf"]
    assert (result.run_dir / "KNOVIA_CART_evaluation.csv").read_bytes() == b"csv bytes"
    assert (result.run_dir / "KNOVIA_CART_evaluation_report.pdf").read_bytes() == b"pdf bytes"
    assert ev.details["evaluator_run_id"] == "ev1" and ev.details["upload_id"] == "up1"
    assert ev.details["pass_rate"] == 0.6667 and ev.details["avg_score"] == 0.71
    assert ev.details["median_score"] == 0.75 and ev.details["flow_score"] == 0.8
    assert ev.details["verdicts"] == {"pass": 2, "fail": 1}
    assert fake.polls == 2
    # The evaluator lists uploads by file name: dataset and run id say which run it is.
    uploaded_as = f"KNOVIA_CART_demo-shop_{result.run_dir.name}_conversation.json"
    assert fake.received["conversation_name"] == uploaded_as
    assert fake.received["answer_key_name"] == f"KNOVIA_CART_demo-shop_{result.run_dir.name}_answer_key.txt"
    assert ev.details["uploaded_as"] == uploaded_as
    assert (result.run_dir / "KNOVIA_CART_conversation.json").is_file()  # the run folder keeps the short name
    # A full run sends qa.txt as it is.
    # Byte for byte, line endings included (Git may check the fixture out with CRLF on Windows).
    assert fake.received["answer_key"].strip() == FIXTURE.read_bytes().decode("utf-8").strip()
    # Stage 6 runs right after, on the files stage 5 saved.
    assert rec.stages["report"].status == "done"
    assert rec.stages["report"].outputs == ["KNOVIA_CART_summary.json", "KNOVIA_CART_summary.md"]
    summary = json.loads((result.run_dir / "KNOVIA_CART_summary.json").read_text(encoding="utf-8"))
    assert (summary["evaluation"]["pass"], summary["evaluation"]["fail"]) == (2, 1)
    assert [t["verdict"] for t in summary["turns"]] == ["pass", "pass", "fail"]


def test_a_turns_subset_gets_a_matching_answer_key(setup):
    fake = FakeEvaluator()
    result = run_pipeline(RunOptions("demo-shop", turns="2-3"), setup(fake))

    assert result.ok, result.message
    key = (result.run_dir / "KNOVIA_CART_answer_key.txt").read_text(encoding="utf-8")
    assert key.startswith("[Turn 1]\nCustomer: Show me desk chairs under 50,000 yen.")
    assert "[Turn 2]\nCustomer: 送料はいくらですか？" in key
    assert "[Turn 3]" not in key
    assert "    - Mesh chair (24,000 JPY)" in key  # answer stays indented, line breaks kept


def test_a_failed_evaluation_fails_the_stage_with_its_reason(setup):
    result = run_pipeline(RunOptions("demo-shop"), setup(FakeEvaluator(final_status="failed")))

    rec = load_run(result.run_dir / "KNOVIA_CART_run.json")
    assert not result.ok and rec.stages["evaluate"].status == "failed"
    assert "judge model offline" in rec.stages["evaluate"].error
    assert rec.stages["evaluate"].details["evaluator_run_id"] == "ev1"  # kept for looking it up


def test_an_evaluation_that_never_finishes_times_out(setup):
    settings = setup(FakeEvaluator(polls_until_done=10**6), eval_timeout_s=0)
    result = run_pipeline(RunOptions("demo-shop"), settings)

    assert not result.ok
    assert "not finished after 0 s" in load_run(result.run_dir / "KNOVIA_CART_run.json").stages["evaluate"].error


def test_the_evaluators_own_error_message_is_shown(setup):
    result = run_pipeline(RunOptions("demo-shop"), setup(FakeEvaluator(fail_upload="not a Knovia export")))
    assert "422: not a Knovia export" in load_run(result.run_dir / "KNOVIA_CART_run.json").stages["evaluate"].error


def test_no_evaluator_address_is_a_clear_failure(setup):
    result = run_pipeline(RunOptions("demo-shop"), setup(FakeEvaluator(), evaluator_url=None))
    assert "set KC_EVALUATOR_URL" in result.message


def test_an_unreachable_evaluator_is_a_clear_failure(setup):
    def down(request):
        raise httpx.ConnectError("connection refused")

    result = run_pipeline(RunOptions("demo-shop"), setup(down))
    error = load_run(result.run_dir / "KNOVIA_CART_run.json").stages["evaluate"].error
    assert "evaluator (http://evaluator.test)" in error and "connection refused" in error
    assert "gave up after" in error


# --- network drops -------------------------------------------------------------------------

def test_a_health_check_that_fails_for_a_while_is_retried_with_growing_waits(setup):
    fake = FakeEvaluator(drops={"/api/health": [httpx.ConnectTimeout, httpx.ConnectError, httpx.ConnectTimeout]})
    result = run_pipeline(RunOptions("demo-shop"), setup(fake))

    assert result.ok, result.message
    assert fake.calls["/api/health"] == 4
    assert sleeps[:3] == [2.0, 4.0, 8.0]  # then the evaluator answered
    assert fake.calls["/api/upload"] == 1


def test_an_evaluator_down_for_the_whole_window_fails_after_it_and_uploads_nothing(setup):
    fake = FakeEvaluator(drops={"/api/health": [httpx.ConnectTimeout] * 100})
    result = run_pipeline(RunOptions("demo-shop"), setup(fake, eval_retry_window_s=120))

    assert not result.ok
    error = load_run(result.run_dir / "KNOVIA_CART_run.json").stages["evaluate"].error
    assert "ConnectTimeout" in error or "network drop" in error
    # Waits 2, 4, 8, 16, 30, 30, then the rest of the 120 s: about 2 minutes, no more.
    assert sleeps[:6] == [2.0, 4.0, 8.0, 16.0, 30.0, 30.0]
    assert 119 < sum(sleeps) <= 120
    assert fake.calls["/api/upload"] == 0


def test_progress_checks_ride_out_a_drop_while_the_evaluator_works(setup):
    drops = [httpx.ReadTimeout, httpx.ConnectError, httpx.ConnectTimeout, 502, httpx.RemoteProtocolError]
    fake = FakeEvaluator(polls_until_done=3, drops={"/api/runs/ev1": drops})
    result = run_pipeline(RunOptions("demo-shop"), setup(fake))

    assert result.ok, result.message
    assert load_run(result.run_dir / "KNOVIA_CART_run.json").stages["evaluate"].details["pass_rate"] == 0.6667
    assert fake.calls["/api/upload"] == 1 and fake.calls["/api/evaluate/up1"] == 1  # sent once


def test_progress_checks_keep_trying_past_the_retry_window_until_the_evaluation_deadline(setup):
    # 10 failed checks span ~4 minutes: longer than the 120 s window, inside the 20 min deadline.
    fake = FakeEvaluator(drops={"/api/runs/ev1": [httpx.ConnectTimeout] * 10})
    result = run_pipeline(RunOptions("demo-shop"), setup(fake, eval_retry_window_s=120, eval_timeout_s=1200))

    assert result.ok, result.message
    assert sum(sleeps) > 120


def test_a_failed_download_is_retried(setup):
    fake = FakeEvaluator(drops={"/api/results/ev1/export": [503, httpx.ReadTimeout]})
    result = run_pipeline(RunOptions("demo-shop"), setup(fake))

    assert result.ok, result.message
    assert (result.run_dir / "KNOVIA_CART_evaluation.csv").read_bytes() == b"csv bytes"


def test_an_upload_is_never_sent_twice(setup):
    # The upload may have arrived even if the answer was lost: trying again could add a second one.
    fake = FakeEvaluator(drops={"/api/upload": [httpx.ReadTimeout]})
    result = run_pipeline(RunOptions("demo-shop"), setup(fake))

    assert not result.ok
    assert fake.calls["/api/upload"] == 1
    assert "gave up" not in load_run(result.run_dir / "KNOVIA_CART_run.json").stages["evaluate"].error


def test_an_error_that_will_not_change_is_not_retried(setup):
    fake = FakeEvaluator(drops={"/api/runs/ev1": [404]})
    result = run_pipeline(RunOptions("demo-shop"), setup(fake))

    assert not result.ok
    assert fake.calls["/api/runs/ev1"] == 1 and sleeps == [0]  # only the poll pause


def test_the_client_gives_up_on_a_connection_quickly():
    client = EvaluatorClient(BASE, connect_timeout_s=5)
    try:
        timeout = client._http.timeout
        assert (timeout.connect, timeout.read, timeout.write) == (5, 60, 60)
    finally:
        client.close()


def test_summary_falls_back_to_counting_turns(tmp_path):
    path = tmp_path / "evaluation.json"
    path.write_text(json.dumps({"turns": [{"verdict": "pass"}, {"verdict": "fail"}, {"verdict": "pass"}]}), encoding="utf-8")
    numbers = evaluate_stage.summarize_evaluation(path)
    assert numbers["verdicts"] == {"pass": 2, "fail": 1} and numbers["total_turns"] == 3
    assert numbers["pass_rate"] is None


def _reply(english, japanese, products):
    return {"status": "ok", "text": f"English:\n{english}\n\n日本語:\n{japanese}",
            "english": english, "japanese": japanese, "products": products}


TOTE = {"title": "The Classic Tote", "price": 1285, "stock": 10,
        "note": {"en": "Roomy and light.", "ja": "軽くて大きめです。"}}


def test_the_evaluator_gets_each_reply_with_its_card_prices(tmp_path):
    source, target = tmp_path / "conversation.json", tmp_path / "sent.json"
    cart_line = "- The Classic Tote: Roomy and light.\n  Price: 1,285 JPY / Stock: 10"
    turns = [
        {"turn": 1, "input": "How much is the tote?",
         "output": _reply("The Classic Tote is in stock.", "在庫がございます。", [TOTE])},
        # A cart reply already lists its item: it is not added twice.
        {"turn": 2, "input": "Add it.",
         "output": _reply(f"Prepared.\n\n{cart_line}", "ご用意しました。", [TOTE])},
        {"turn": 3, "input": "Thanks!", "output": _reply("You're welcome!", "どういたしまして。", [])},
        {"turn": 4, "input": "And the pouch?",
         "output": _reply("It is out of stock.", "在庫切れです。",
                          [{"title": "The Pouch", "price": None, "stock": 0, "note": {}}])},
    ]
    original = json.dumps({"conversation_id": "c1", "turns": turns}, ensure_ascii=False)
    source.write_text(original, encoding="utf-8")

    assert evaluate_stage.write_evaluator_conversation(source, target) == target
    sent = json.loads(target.read_text(encoding="utf-8"))
    first = sent["turns"][0]["output"]
    assert first["english"] == ("The Classic Tote is in stock.\n\n"
                                "- The Classic Tote: Roomy and light.\n  Price: 1,285 JPY / Stock: 10")
    assert first["japanese"] == "在庫がございます。\n\n- The Classic Tote: 軽くて大きめです。\n  価格: 1,285円 / 在庫: 10"
    assert first["text"] == f"English:\n{first['english']}\n\n日本語:\n{first['japanese']}"
    assert sent["turns"][1]["output"]["english"] == turns[1]["output"]["english"]
    assert sent["turns"][2]["output"] == turns[2]["output"]
    # The judge reads the evidence: it says the price is in yen, so "JPY" is not a guess.
    assert first["products"][0]["evidence"] == [{
        "chunk_id": "catalog:The Classic Tote:price",
        "text": "The Classic Tote\nCatalog price: 1,285 JPY (this store's catalog prices are in Japanese yen). Stock: 10.",
    }]
    assert sent["turns"][1]["output"]["products"][0]["evidence"] == first["products"][0]["evidence"]
    assert sent["turns"][3]["output"]["products"][0]["evidence"][0]["text"].startswith(
        "The Pouch\nCatalog price: not listed (")
    assert sent["turns"][3]["output"]["english"].endswith(
        "- The Pouch\n  Price: not listed / Stock: 0")
    assert sent["conversation_id"] == "c1"
    assert source.read_text(encoding="utf-8") == original  # the run keeps what the chat app exported


def test_price_evidence_is_added_after_the_catalog_evidence(tmp_path):
    source, target = tmp_path / "conversation.json", tmp_path / "sent.json"
    jacket = {"product_id": "7759504113741", "title": "The Alta Jacket", "price": 218, "stock": 10,
              "evidence": [{"chunk_id": "prod:7759504113741:default", "text": "Sherpa fleece."}]}
    source.write_text(json.dumps({"turns": [
        {"turn": 1, "output": _reply("Here is a warm jacket.", "暖かいジャケットです。", [jacket])}]}),
        encoding="utf-8")

    evaluate_stage.write_evaluator_conversation(source, target)
    evidence = json.loads(target.read_text(encoding="utf-8"))["turns"][0]["output"]["products"][0]["evidence"]
    assert [item["chunk_id"] for item in evidence] == [
        "prod:7759504113741:default", "catalog:7759504113741:price"]
    assert "Catalog price: 218 JPY" in evidence[1]["text"]


def test_a_reply_in_one_language_gets_card_lines_in_that_language(tmp_path):
    # Cart answers in the store's language only (contract v1): one part, the other is None.
    source, target = tmp_path / "conversation.json", tmp_path / "sent.json"
    tote = {"product_id": "P1", "title": "The Classic Tote", "price": 1285, "stock": 10}
    source.write_text(json.dumps({"turns": [
        {"turn": 1, "output": {"status": "ok", "text": "在庫がございます。", "english": None,
                               "japanese": "在庫がございます。", "products": [tote]}},
        {"turn": 2, "output": {"status": "ok", "text": "It is in stock.", "english": "It is in stock.",
                               "japanese": None, "products": [dict(tote)]}},
    ]}, ensure_ascii=False), encoding="utf-8")

    evaluate_stage.write_evaluator_conversation(source, target)
    ja, en = (t["output"] for t in json.loads(target.read_text(encoding="utf-8"))["turns"])
    assert ja["japanese"] == ja["text"] == "在庫がございます。\n\n- The Classic Tote\n  価格: 1,285円 / 在庫: 10"
    assert ja["english"] is None
    assert en["english"] == en["text"] == "It is in stock.\n\n- The Classic Tote\n  Price: 1,285 JPY / Stock: 10"
    assert en["japanese"] is None


def test_replies_without_cards_are_sent_as_exported(tmp_path):
    source, target = tmp_path / "conversation.json", tmp_path / "sent.json"
    target.write_text("left over from an earlier try", encoding="utf-8")
    source.write_text(json.dumps({"turns": [{"turn": 1, "output": {"status": "ok", "text": "x"}}]}),
                      encoding="utf-8")

    assert evaluate_stage.write_evaluator_conversation(source, target) == source
    assert not target.exists()


def test_the_stage_uploads_the_replies_with_card_prices(setup, monkeypatch):
    def chat_with_cards(ctx):
        turns = [{"turn": i, "input": t.customer,
                  "output": _reply("Here it is.", "こちらです。", [TOTE])}
                 for i, t in enumerate(ctx.turns, 1)]
        ctx.run.conversation_json.write_text(json.dumps({"turns": turns}, ensure_ascii=False), encoding="utf-8")
        for rec in ctx.journal.record.turns:
            rec.status = "answered"
        return {}

    monkeypatch.setitem(pipeline.STAGE_FUNCTIONS, "chat", chat_with_cards)
    fake = FakeEvaluator()
    result = run_pipeline(RunOptions("demo-shop"), setup(fake))

    assert result.ok, result.message
    assert "Price: 1,285 JPY / Stock: 10" in fake.received["conversation"]
    assert fake.received["conversation_name"] == f"KNOVIA_CART_demo-shop_{result.run_dir.name}_conversation.json"
    assert (result.run_dir / "KNOVIA_CART_evaluator_conversation.json").is_file()
    assert "Price:" not in (result.run_dir / "KNOVIA_CART_conversation.json").read_text(encoding="utf-8")

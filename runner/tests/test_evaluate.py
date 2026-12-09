"""Stage 5 against a fake evaluator (httpx.MockTransport) that answers like the real API."""

import json
import shutil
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

    def __init__(self, final_status="completed", polls_until_done=2, health="ok", fail_upload=None):
        self.final_status = final_status
        self.polls_until_done = polls_until_done
        self.health_status = health
        self.fail_upload = fail_upload
        self.polls = 0
        self.received = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path, method = request.url.path, request.method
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


@pytest.fixture
def setup(tmp_path, monkeypatch):
    shop = tmp_path / "datasets" / "demo-shop"
    shop.mkdir(parents=True)
    shutil.copy(FIXTURE, shop / "demo-shop_qa.txt")
    monkeypatch.setattr(pipeline, "active_catalog", lambda url: CATALOG)
    monkeypatch.setitem(pipeline.STAGE_FUNCTIONS, "chat", _fake_chat)
    monkeypatch.setattr(evaluate_stage, "_sleep", lambda s: None)

    def use(fake, **overrides):
        monkeypatch.setattr(
            evaluate_stage, "_client", lambda url: EvaluatorClient(url, transport=httpx.MockTransport(fake))
        )
        values = {"data_dir": tmp_path, "chat_ui_url": "http://127.0.0.1:9", "api_url": "http://127.0.0.1:9",
                  "evaluator_url": BASE, "eval_poll_s": 0}
        return replace(Settings(), **{**values, **overrides})

    return use


def test_evaluation_results_are_saved_in_the_run_folder(setup):
    fake = FakeEvaluator()
    result = run_pipeline(RunOptions("demo-shop"), setup(fake))

    assert result.ok, result.message
    rec = load_run(result.run_dir / "run.json")
    assert rec.status == "completed"
    ev = rec.stages["evaluate"]
    assert ev.status == "done"
    assert ev.outputs == ["evaluation.json", "evaluation.csv", "evaluation_report.pdf"]
    assert (result.run_dir / "evaluation.csv").read_bytes() == b"csv bytes"
    assert (result.run_dir / "evaluation_report.pdf").read_bytes() == b"pdf bytes"
    assert ev.details["evaluator_run_id"] == "ev1" and ev.details["upload_id"] == "up1"
    assert ev.details["pass_rate"] == 0.6667 and ev.details["avg_score"] == 0.71
    assert ev.details["median_score"] == 0.75 and ev.details["flow_score"] == 0.8
    assert ev.details["verdicts"] == {"pass": 2, "fail": 1}
    assert fake.polls == 2
    # The evaluator lists uploads by file name: dataset and run id say which run it is.
    uploaded_as = f"demo-shop_{result.run_dir.name}_conversation.json"
    assert fake.received["conversation_name"] == uploaded_as
    assert fake.received["answer_key_name"] == f"demo-shop_{result.run_dir.name}_answer_key.txt"
    assert ev.details["uploaded_as"] == uploaded_as
    assert (result.run_dir / "conversation.json").is_file()  # the run folder keeps its own names
    # A full run sends qa.txt as it is.
    # Byte for byte, line endings included (Git may check the fixture out with CRLF on Windows).
    assert fake.received["answer_key"].strip() == FIXTURE.read_bytes().decode("utf-8").strip()
    # Stage 6 runs right after, on the files stage 5 saved.
    assert rec.stages["report"].status == "done"
    assert rec.stages["report"].outputs == ["summary.json", "summary.md"]
    summary = json.loads((result.run_dir / "summary.json").read_text(encoding="utf-8"))
    assert (summary["evaluation"]["pass"], summary["evaluation"]["fail"]) == (2, 1)
    assert [t["verdict"] for t in summary["turns"]] == ["pass", "pass", "fail"]


def test_a_turns_subset_gets_a_matching_answer_key(setup):
    fake = FakeEvaluator()
    result = run_pipeline(RunOptions("demo-shop", turns="2-3"), setup(fake))

    assert result.ok, result.message
    key = (result.run_dir / "answer_key.txt").read_text(encoding="utf-8")
    assert key.startswith("[Turn 1]\nCustomer: Show me desk chairs under 50,000 yen.")
    assert "[Turn 2]\nCustomer: 送料はいくらですか？" in key
    assert "[Turn 3]" not in key
    assert "    - Mesh chair (24,000 JPY)" in key  # answer stays indented, line breaks kept


def test_a_failed_evaluation_fails_the_stage_with_its_reason(setup):
    result = run_pipeline(RunOptions("demo-shop"), setup(FakeEvaluator(final_status="failed")))

    rec = load_run(result.run_dir / "run.json")
    assert not result.ok and rec.stages["evaluate"].status == "failed"
    assert "judge model offline" in rec.stages["evaluate"].error
    assert rec.stages["evaluate"].details["evaluator_run_id"] == "ev1"  # kept for looking it up


def test_an_evaluation_that_never_finishes_times_out(setup):
    settings = setup(FakeEvaluator(polls_until_done=10**6), eval_timeout_s=0)
    result = run_pipeline(RunOptions("demo-shop"), settings)

    assert not result.ok
    assert "not finished after 0 s" in load_run(result.run_dir / "run.json").stages["evaluate"].error


def test_the_evaluators_own_error_message_is_shown(setup):
    result = run_pipeline(RunOptions("demo-shop"), setup(FakeEvaluator(fail_upload="not a Knovia export")))
    assert "422: not a Knovia export" in load_run(result.run_dir / "run.json").stages["evaluate"].error


def test_no_evaluator_address_is_a_clear_failure(setup):
    result = run_pipeline(RunOptions("demo-shop"), setup(FakeEvaluator(), evaluator_url=None))
    assert "set KC_EVALUATOR_URL" in result.message


def test_an_unreachable_evaluator_is_a_clear_failure(setup):
    def down(request):
        raise httpx.ConnectError("connection refused")

    result = run_pipeline(RunOptions("demo-shop"), setup(down))
    error = load_run(result.run_dir / "run.json").stages["evaluate"].error
    assert "evaluator (http://evaluator.test)" in error and "connection refused" in error


def test_summary_falls_back_to_counting_turns(tmp_path):
    path = tmp_path / "evaluation.json"
    path.write_text(json.dumps({"turns": [{"verdict": "pass"}, {"verdict": "fail"}, {"verdict": "pass"}]}), encoding="utf-8")
    numbers = evaluate_stage.summarize_evaluation(path)
    assert numbers["verdicts"] == {"pass": 2, "fail": 1} and numbers["total_turns"] == 3
    assert numbers["pass_rate"] is None

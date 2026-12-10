"""Stage 6: summary.json / summary.md from run folders made by hand (no browser, no evaluator)."""

import json
import shutil
from dataclasses import replace
from pathlib import Path

import pytest

from runner.config import Settings
from runner.pipeline import RunOptions, run_pipeline
from runner.run_record import RunRecord, TurnRecord, load_run

FIXTURE = Path(__file__).parent / "fixtures" / "qa_sample.txt"
QUESTIONS = ["Hi! What do you sell?", "Show me desk chairs under 50,000 yen.", "送料はいくらですか？"]
SCORES = {"pass": 0.75, "partial": 0.55, "fail": 0.3}


@pytest.fixture
def settings(tmp_path):
    shop = tmp_path / "datasets" / "demo-shop"
    shop.mkdir(parents=True)
    shutil.copy(FIXTURE, shop / "KNOVIA_CART_demo-shop_qa.txt")
    return replace(Settings(), data_dir=tmp_path, chat_ui_url="http://127.0.0.1:9", api_url="http://127.0.0.1:9")


def make_run(settings, run_id, verdicts, *, statuses=None, answer_key="key A", numbers=None, evaluation=True):
    """A finished run folder: run.json, conversation.json, answer_key.txt, evaluation.json."""
    numbers = numbers or list(range(1, len(verdicts) + 1))
    statuses = statuses or ["answered"] * len(verdicts)
    root = settings.data_dir / "runs" / "demo-shop" / run_id
    root.mkdir(parents=True)
    record = RunRecord(
        shop="demo-shop",
        run_id=run_id,
        options={"start_from": "chat"},
        context={},
        status="completed",
        turns=[
            TurnRecord(n, QUESTIONS[n - 1], status=s, seconds=2.0 + n)  # type: ignore[arg-type]
            for n, s in zip(numbers, statuses, strict=True)
        ],
    )
    for sid in ("chat", "evaluate"):
        record.stages[sid].status = "done"
        record.stages[sid].duration_s = 65.0
    record.stages["evaluate"].details = {"evaluator_run_id": f"ev-{run_id}"}
    (root / "KNOVIA_CART_run.json").write_text(json.dumps(record.to_dict()), encoding="utf-8")
    (root / "KNOVIA_CART_conversation.json").write_text('{"turns": []}', encoding="utf-8")
    (root / "KNOVIA_CART_answer_key.txt").write_text(answer_key, encoding="utf-8")
    if evaluation:
        turns = [
            {
                "turn_id": str(i + 1),
                "turn_index": i,
                "verdict": v,
                "final_score": SCORES[v],
                "gates": [] if v == "pass" else ["judge:incorrect"],
                "details": {"llm_judge": {"reason": f"reason for turn {i + 1}"}},
            }
            for i, v in enumerate(verdicts)
        ]
        counts = {v: verdicts.count(v) for v in ("pass", "partial", "fail")}
        summary = {
            "total_turns": len(verdicts),
            "pass_rate": round(counts["pass"] / len(verdicts), 4),
            "avg_score": 0.6,
            "median_score": 0.55,
            "verdict_counts": counts,
            "conversations": [{"flow": {"score": 0.8}}],
        }
        (root / "KNOVIA_CART_evaluation.json").write_text(json.dumps({"run": {}, "summary": summary, "turns": turns}), encoding="utf-8")
    return root


def report(settings, run_id):
    return run_pipeline(RunOptions("demo-shop", start_from="report", run_id=run_id), settings)


def read_summary(root):
    return json.loads((root / "KNOVIA_CART_summary.json").read_text(encoding="utf-8"))


def test_summary_has_the_result_and_every_turn(settings):
    root = make_run(settings, "2026-12-10_100000", ["pass", "partial", "fail"], statuses=["answered", "answered", "rate_limited"])

    result = report(settings, root.name)

    assert result.ok, result.message
    s = read_summary(root)
    assert s["schema_version"] == 1 and s["dataset"] == "demo-shop" and s["run_id"] == root.name
    assert s["evaluation"] == {
        "evaluator_run_id": "ev-2026-12-10_100000", "turns": 3, "pass": 1, "partial": 1, "fail": 1,
        "pass_rate": 0.3333, "avg_score": 0.6, "median_score": 0.55, "flow_score": 0.8,
    }
    assert s["chat"]["answered"] == 2 and s["chat"]["rate_limited"] == 1
    assert s["chat"]["seconds"]["max"] == 4.0  # only real answers count
    assert [t["customer"] for t in s["turns"]] == QUESTIONS
    assert s["turns"][2]["reason"] == "reason for turn 3"
    assert [t["number"] for t in s["look_at"]] == [2, 3]
    assert s["comparison"] is None

    md = (root / "KNOVIA_CART_summary.md").read_text(encoding="utf-8")
    assert "| pass / partial / fail | 1 / 1 / 1 |" in md
    assert "fail (not tested: rate-limited)" in md
    assert "No earlier run with the same answer key." in md

    rec = load_run(root / "KNOVIA_CART_run.json")
    assert rec.stages["report"].status == "done"
    assert rec.stages["report"].outputs == ["KNOVIA_CART_summary.json", "KNOVIA_CART_summary.md"]
    assert rec.stages["report"].details["look_at"] == [2, 3]


def test_turns_of_a_subset_run_keep_their_qa_numbers(settings):
    root = make_run(settings, "2026-12-10_100000", ["fail", "pass"], numbers=[2, 3])

    report(settings, root.name)

    s = read_summary(root)
    assert [(t["number"], t["verdict"]) for t in s["turns"]] == [(2, "fail"), (3, "pass")]


def test_compared_with_the_previous_run_with_the_same_answer_key(settings):
    make_run(settings, "2026-12-10_090000", ["fail", "fail", "fail"])  # same key, older
    make_run(settings, "2026-12-10_095000", ["pass", "pass", "pass"], answer_key="key B")  # other key: skipped
    root = make_run(settings, "2026-12-10_100000", ["pass", "pass", "fail"])
    make_run(settings, "2026-12-10_110000", ["pass", "pass", "pass"])  # newer: never "previous"

    report(settings, root.name)

    c = read_summary(root)["comparison"]
    assert c["run_id"] == "2026-12-10_090000"
    assert c["better"] == [{"number": 1, "before": "fail", "now": "pass"}, {"number": 2, "before": "fail", "now": "pass"}]
    assert c["worse"] == [] and c["still_failing"] == [3]
    assert c["net_steps"] == 4 and c["trend"] == "better"
    assert c["pass_rate_before"] == 0.0 and c["pass_rate_change"] == 0.6667


def test_small_changes_are_within_the_judges_noise(settings):
    make_run(settings, "2026-12-10_090000", ["pass", "partial", "fail"])
    root = make_run(settings, "2026-12-10_100000", ["partial", "pass", "partial"])  # -1 +1 +1

    report(settings, root.name)

    c = read_summary(root)["comparison"]
    assert c["net_steps"] == 1 and c["trend"] == "within noise"
    assert "**within noise**" in (root / "KNOVIA_CART_summary.md").read_text(encoding="utf-8")


def test_identical_verdicts_are_the_same(settings):
    make_run(settings, "2026-12-10_090000", ["pass", "fail", "pass"])
    root = make_run(settings, "2026-12-10_100000", ["pass", "fail", "pass"])

    report(settings, root.name)

    assert read_summary(root)["comparison"]["trend"] == "same"


def test_a_run_without_an_evaluation_fails_the_report(settings):
    root = make_run(settings, "2026-12-10_100000", ["pass", "pass", "pass"], evaluation=False)

    result = report(settings, root.name)

    assert not result.ok
    rec = load_run(root / "KNOVIA_CART_run.json")
    assert rec.stages["report"].status == "failed"
    assert "stage 5 (evaluate) has not run" in rec.stages["report"].error
    assert not (root / "KNOVIA_CART_summary.json").exists()


def test_report_needs_an_existing_run(settings):
    with pytest.raises(ValueError, match="--from report needs --run"):
        run_pipeline(RunOptions("demo-shop", start_from="report"), settings)

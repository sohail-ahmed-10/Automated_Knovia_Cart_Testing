import json
import shutil
from dataclasses import replace
from pathlib import Path

import pytest

from runner import pipeline
from runner.chat_api import ChatApiError
from runner.config import Settings
from runner.pipeline import RunOptions, run_pipeline
from runner.run_record import load_run

FIXTURE = Path(__file__).parent / "fixtures" / "qa_sample.txt"
CATALOG = {"model": "test-model", "model_ready": True, "catalog_active": True, "total_products": 3, "categories": []}


@pytest.fixture
def settings(tmp_path):
    shop = tmp_path / "datasets" / "demo-shop"
    shop.mkdir(parents=True)
    shutil.copy(FIXTURE, shop / "KNOVIA_CART_demo-shop_qa.txt")
    # Unreachable URLs: a test must never reach a real chat app (or spend LLM calls).
    return replace(Settings(), data_dir=tmp_path, chat_ui_url="http://127.0.0.1:9", api_url="http://127.0.0.1:9")


@pytest.fixture
def catalog_ok(monkeypatch):
    monkeypatch.setattr(pipeline, "active_catalog", lambda url: CATALOG)


def test_dry_run_from_chat_records_the_plan(settings, catalog_ok):
    result = run_pipeline(RunOptions("demo-shop", start_from="chat", turns="2-3", dry_run=True), settings)

    assert result.ok
    rec = load_run(result.run_dir / "KNOVIA_CART_run.json")
    assert rec.status == "dry_run"
    assert {k: v.status for k, v in rec.stages.items()} == {
        "scrape": "missing",  # no demo-shop.csv in the fixture shop
        "qa": "ready",
        "load": "ready",  # the dataset part left a catalog active
        "chat": "pending",
        "evaluate": "pending",
        "report": "pending",
    }
    assert [t.number for t in rec.turns] == [2, 3]
    assert rec.context["active_catalog"]["total_products"] == 3
    assert (result.run_dir / "KNOVIA_CART_run.log").read_text(encoding="utf-8").count("turn ") >= 2


def test_dataset_files_are_named_after_the_dataset(settings, catalog_ok):
    shop = settings.data_dir / "datasets" / "demo-shop"
    (shop / "KNOVIA_CART_demo-shop.csv").write_text("handle,title\n", encoding="utf-8")

    result = run_pipeline(RunOptions("demo-shop", dry_run=True), settings)

    rec = load_run(result.run_dir / "KNOVIA_CART_run.json")
    assert rec.stages["scrape"].status == "ready"
    assert rec.stages["scrape"].note == "KNOVIA_CART_demo-shop.csv"
    assert "KNOVIA_CART_demo-shop_qa.txt" in rec.stages["qa"].note


def test_the_old_qa_txt_name_is_not_read(settings):
    shop = settings.data_dir / "datasets" / "demo-shop"
    (shop / "KNOVIA_CART_demo-shop_qa.txt").rename(shop / "qa.txt")

    with pytest.raises(FileNotFoundError, match="demo-shop_qa.txt"):
        run_pipeline(RunOptions("demo-shop", dry_run=True), settings)


def _done(ctx):
    return {"ok": True}


def test_an_unbuilt_stage_is_skipped_and_the_run_completes(settings, catalog_ok, monkeypatch):
    from runner.errors import StageNotBuilt

    def not_built(ctx):
        raise StageNotBuilt("stage 6 (Report) is not built yet")

    monkeypatch.setitem(pipeline.STAGE_FUNCTIONS, "chat", _done)
    monkeypatch.setitem(pipeline.STAGE_FUNCTIONS, "evaluate", _done)
    monkeypatch.setitem(pipeline.STAGE_FUNCTIONS, "report", not_built)
    result = run_pipeline(RunOptions("demo-shop", start_from="chat"), settings)

    assert result.ok and "skipped: report" in result.message
    rec = load_run(result.run_dir / "KNOVIA_CART_run.json")
    assert rec.status == "completed"
    assert rec.stages["report"].status == "skipped"
    assert "not built yet" in rec.stages["report"].note
    assert rec.stages["report"].error is None


def test_a_failed_stage_stops_the_run(settings, catalog_ok, monkeypatch):
    from runner.errors import StageFailed

    def broken(ctx):
        raise StageFailed("something went wrong")

    monkeypatch.setitem(pipeline.STAGE_FUNCTIONS, "chat", broken)
    result = run_pipeline(RunOptions("demo-shop", start_from="chat"), settings)

    rec = load_run(result.run_dir / "KNOVIA_CART_run.json")
    assert not result.ok and rec.status == "failed"
    assert rec.stages["chat"].error == "something went wrong"
    assert rec.stages["evaluate"].status == "pending"


def test_evaluate_continues_an_existing_run(settings, catalog_ok, monkeypatch):
    monkeypatch.setitem(pipeline.STAGE_FUNCTIONS, "chat", _done)
    monkeypatch.setitem(pipeline.STAGE_FUNCTIONS, "evaluate", _done)
    monkeypatch.setitem(pipeline.STAGE_FUNCTIONS, "report", _done)
    first = run_pipeline(RunOptions("demo-shop", start_from="chat", turns="1-2"), settings)
    (first.run_dir / "KNOVIA_CART_conversation.json").write_text('{"turns": []}', encoding="utf-8")

    seen = {}

    def evaluate(ctx):
        seen["turns"] = [t.number for t in ctx.turns]
        return {"evaluated": True}

    monkeypatch.setitem(pipeline.STAGE_FUNCTIONS, "evaluate", evaluate)
    again = run_pipeline(RunOptions("demo-shop", start_from="evaluate", run_id=first.run_dir.name), settings)

    assert again.ok and again.run_dir == first.run_dir
    assert seen["turns"] == [1, 2]  # the turns of the original run, not all of qa.txt
    rec = load_run(again.run_dir / "KNOVIA_CART_run.json")
    assert rec.stages["evaluate"].details["evaluated"] is True
    assert rec.stages["chat"].status == "done"  # untouched
    assert rec.options["reruns"][0]["from"] == "evaluate"
    assert len(list((settings.data_dir / "runs" / "demo-shop").iterdir())) == 1


def test_evaluate_needs_an_existing_run_with_a_conversation(settings, catalog_ok, monkeypatch):
    with pytest.raises(ValueError, match="needs --run"):
        run_pipeline(RunOptions("demo-shop", start_from="evaluate"), settings)
    with pytest.raises(FileNotFoundError, match="run not found"):
        run_pipeline(RunOptions("demo-shop", start_from="evaluate", run_id="2026-01-01_000000"), settings)
    dry = run_pipeline(RunOptions("demo-shop", start_from="chat", dry_run=True), settings)
    with pytest.raises(FileNotFoundError, match="conversation"):
        run_pipeline(RunOptions("demo-shop", start_from="evaluate", run_id=dry.run_dir.name), settings)
    with pytest.raises(ValueError, match="--run only goes with --from evaluate or --from report"):
        run_pipeline(RunOptions("demo-shop", start_from="chat", run_id=dry.run_dir.name), settings)


def test_no_active_catalog_stops_before_chatting(settings, monkeypatch):
    monkeypatch.setattr(pipeline, "active_catalog", lambda url: {**CATALOG, "catalog_active": False})
    result = run_pipeline(RunOptions("demo-shop", start_from="chat"), settings)

    assert not result.ok and "no catalog is active" in result.message
    rec = load_run(result.run_dir / "KNOVIA_CART_run.json")
    assert rec.stages["chat"].status == "pending"
    assert rec.stages["load"].status == "missing"


def test_unreachable_api_is_only_a_warning_in_a_dry_run(settings, monkeypatch):
    def down(url):
        raise ChatApiError("connection refused")

    monkeypatch.setattr(pipeline, "active_catalog", down)
    assert run_pipeline(RunOptions("demo-shop", start_from="chat", dry_run=True), settings).ok
    assert not run_pipeline(RunOptions("demo-shop", start_from="chat"), settings).ok


def test_load_is_not_a_runner_stage(settings):
    with pytest.raises(ValueError, match="--from must be one of"):
        run_pipeline(RunOptions("demo-shop", start_from="load", dry_run=True), settings)
    assert not (settings.data_dir / "runs").exists()


def test_run_json_is_plain_json_with_a_schema_version(settings, catalog_ok):
    result = run_pipeline(RunOptions("demo-shop", start_from="chat", dry_run=True), settings)
    data = json.loads((result.run_dir / "KNOVIA_CART_run.json").read_text(encoding="utf-8"))
    assert data["schema_version"] == 1
    assert data["shop"] == "demo-shop"
    assert not list(result.run_dir.glob("*.tmp"))


def test_two_runs_in_the_same_second_get_their_own_folders(settings, catalog_ok, monkeypatch):
    monkeypatch.setattr(pipeline, "new_run_id", lambda: "2026-12-09_101500")
    first = run_pipeline(RunOptions("demo-shop", start_from="chat", dry_run=True), settings)
    second = run_pipeline(RunOptions("demo-shop", start_from="chat", dry_run=True), settings)
    assert (first.run_dir.name, second.run_dir.name) == ("2026-12-09_101500", "2026-12-09_101500-2")
    assert load_run(second.run_dir / "KNOVIA_CART_run.json").run_id == "2026-12-09_101500-2"


def test_bad_shop_id_is_rejected(settings):
    with pytest.raises(ValueError, match="shop id"):
        run_pipeline(RunOptions("../escape", start_from="chat", dry_run=True), settings)


def test_files_saved_before_the_prefix_are_renamed(tmp_path):
    from runner.paths import rename_unprefixed_files

    run = tmp_path / "runs" / "demo-shop" / "2026-12-09_101500"
    raw = tmp_path / "datasets" / "demo-shop" / "raw" / "demo-shop_com"
    run.mkdir(parents=True)
    raw.mkdir(parents=True)
    for path in (run / "run.json", run / "answer_key.txt", run / "KNOVIA_CART_summary.json",
                 raw / "products.csv", raw.parent.parent / "demo-shop.csv", raw.parent.parent / "demo-shop_qa.txt"):
        path.write_text("x", encoding="utf-8")
    (run / "evaluation.json").write_text("old", encoding="utf-8")
    (run / "KNOVIA_CART_evaluation.json").write_text("new", encoding="utf-8")
    # The run's own copy of its dataset (server: <run>/dataset/), saved before the prefix.
    kept = run / "dataset"
    (kept / "raw").mkdir(parents=True)
    for path in (kept / "demo-shop.csv", kept / "demo-shop_qa.txt", kept / "upload_result.png",
                 kept / "raw" / "products.csv", kept / "raw" / "variants.csv"):
        path.write_text("x", encoding="utf-8")

    renamed = {new.relative_to(tmp_path).as_posix() for _, new in rename_unprefixed_files(tmp_path)}

    r, d = "runs/demo-shop/2026-12-09_101500", "datasets/demo-shop"
    assert renamed == {
        f"{r}/KNOVIA_CART_run.json", f"{r}/KNOVIA_CART_answer_key.txt",
        f"{d}/raw/demo-shop_com/KNOVIA_CART_products.csv", f"{d}/KNOVIA_CART_demo-shop.csv",
        f"{d}/KNOVIA_CART_demo-shop_qa.txt",
        f"{r}/dataset/KNOVIA_CART_demo-shop.csv", f"{r}/dataset/KNOVIA_CART_demo-shop_qa.txt",
        f"{r}/dataset/KNOVIA_CART_upload_result.png", f"{r}/dataset/raw/KNOVIA_CART_products.csv",
        f"{r}/dataset/raw/KNOVIA_CART_variants.csv",
    }
    assert (run / "evaluation.json").read_text(encoding="utf-8") == "old"  # its new name is taken: left alone
    assert rename_unprefixed_files(tmp_path) == []

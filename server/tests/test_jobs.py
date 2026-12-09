"""The server's job loop: every URL goes through all seven stages, one shop at a time.

The dataset part is replaced by FakeSteps and the runner by fake_runner.py: no scraping,
no browser, no LLM, no evaluator."""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

import pytest

from server import config, jobs
from pipeline_app.pipeline import dataset_name, normalize_store

FAKE_RUNNER = Path(__file__).with_name("fake_runner.py")
QA = "".join(f"[Turn {n}]\nCustomer: q{n}\n\nCorrect answer (English):\n   a{n}\n\n" for n in (1, 2, 3))
OPTIONS = {"max_products": 10, "turns": None, "headed": False, "new_qa": False}


class FakeSteps:
    normalize_store = staticmethod(normalize_store)
    dataset_name = staticmethod(dataset_name)

    def __init__(self, data: Path, fail_store: str | None = None, gate: threading.Event | None = None):
        self.data, self.fail_store, self.gate = data, fail_store, gate
        self.calls: list[tuple[str, str]] = []

    def _dir(self, dataset):
        d = self.data / "datasets" / dataset
        d.mkdir(parents=True, exist_ok=True)
        return d

    def scrape(self, store, dataset, max_products, log, on_process=None):
        self.calls.append(("scrape", store))
        if store == self.fail_store:
            raise RuntimeError("HTTP 404: not a Shopify store")
        log(f"scraped {store}")
        raw = self._dir(dataset) / "raw" / "products.csv"
        raw.parent.mkdir(exist_ok=True)
        raw.write_text("id\n1\n", encoding="utf-8")
        return raw

    def format_dataset(self, raw, store, dataset, log):
        self.calls.append(("format", store))
        csv = self._dir(dataset) / f"{dataset}.csv"
        csv.write_text("id\n1\n", encoding="utf-8")
        return {"catalog_csv": csv, "products": 3, "in_stock": 3, "synthetic": {}}

    def write_qa(self, catalog_csv, store, dataset, log, new=False):
        self.calls.append(("qa", store))
        qa = self._dir(dataset) / f"{dataset}_qa.txt"
        qa.write_text(QA, encoding="utf-8")
        return {"qa_txt": qa, "turns": 3, "generator": "offline", "issues": [], "kept": False}

    def load_into_chat_app(self, catalog_csv, products, chat_ui_url, headless, log):
        self.calls.append(("load", catalog_csv.stem))
        if self.gate:
            self.gate.wait(5)
        return {"ok": True, "products": products, "message": "active", "screenshot": None}


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA", tmp_path)
    monkeypatch.setenv("KC_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("FAKE_RUNNER_MODE", raising=False)
    return tmp_path


def make(steps):
    return jobs.Pipeline(steps=steps, runner_cmd=[sys.executable, "-u", str(FAKE_RUNNER)])


def wait_until(check, seconds=10):
    deadline = time.time() + seconds
    while not check():
        assert time.time() < deadline, "timed out"
        time.sleep(0.02)


def test_each_url_runs_all_stages_in_order(data):
    steps = FakeSteps(data)
    job = make(steps).start(["https://kurand.jp", "https://www.example-shop.com/x"], OPTIONS, wait=True)

    assert job.status == "done"
    assert [c[0] for c in steps.calls] == ["scrape", "format", "qa", "load"] * 2
    assert [c[1] for c in steps.calls[::4]] == ["kurand.jp", "example-shop.com"]
    shop = job.shops[0]
    assert shop.dataset == "kurand" and shop.status == "done" and shop.run_id == "2026-12-09_120000"
    assert all(s["status"] == "done" for s in shop.stages.values())
    assert [t["status"] for t in shop.turns] == ["answered"] * 3
    assert [t["verdict"] for t in shop.turns] == ["partial", "pass", "pass"]
    assert shop.result["evaluation"]["pass"] == 2
    assert shop.files["Catalog CSV"] == "datasets/kurand/kurand.csv"
    assert shop.files["evaluation_report.pdf"] == "runs/kurand/2026-12-09_120000/evaluation_report.pdf"
    assert any(line["stage"] == "evaluate" for line in shop.log)


def test_a_failed_shop_does_not_stop_the_next_one(data):
    job = make(FakeSteps(data, fail_store="bad.example")).start(["bad.example", "kurand.jp"], OPTIONS, wait=True)

    bad, good = job.shops
    assert job.status == "partial"
    assert bad.status == "failed" and bad.error == "scrape: HTTP 404: not a Shopify store"
    assert bad.stages["scrape"]["status"] == "failed"
    assert {bad.stages[s]["status"] for s in jobs.STAGES[1:]} == {"skipped"}
    assert good.status == "done"


def test_a_runner_failure_names_the_stage(data, monkeypatch):
    monkeypatch.setenv("FAKE_RUNNER_MODE", "fail_evaluate")
    job = make(FakeSteps(data)).start(["kurand.jp"], OPTIONS, wait=True)

    shop = job.shops[0]
    assert job.status == "failed"
    assert shop.stages["chat"]["status"] == "done"
    assert shop.stages["evaluate"]["status"] == "failed"
    assert shop.stages["report"]["status"] == "skipped"
    assert shop.error == "evaluate: no evaluator address: set KC_EVALUATOR_URL"


def test_turn_limit_is_passed_to_the_runner(data):
    job = make(FakeSteps(data)).start(["kurand.jp"], {**OPTIONS, "turns": 2}, wait=True)

    shop = job.shops[0]
    assert [t["number"] for t in shop.turns] == [1, 2]
    assert shop.result["evaluation"]["turns"] == 2


def test_stop_skips_the_rest(data):
    gate = threading.Event()
    pipeline = make(FakeSteps(data, gate=gate))
    job = pipeline.start(["kurand.jp", "example-shop.com"], OPTIONS)
    wait_until(lambda: job.shops[0].stages["load"]["status"] == "running")
    assert pipeline.stop()
    gate.set()
    wait_until(lambda: job.status != "running")

    assert job.status == "stopped"
    assert job.shops[0].status == "stopped"
    assert job.shops[0].stages["chat"]["status"] == "skipped"
    assert job.shops[1].status == "skipped"


def test_only_one_job_at_a_time(data):
    gate = threading.Event()
    pipeline = make(FakeSteps(data, gate=gate))
    first = pipeline.start(["kurand.jp"], OPTIONS)
    assert pipeline.start(["example-shop.com"], OPTIONS) is None
    gate.set()
    wait_until(lambda: first.status != "running")
    assert pipeline.start(["example-shop.com"], OPTIONS, wait=True).status == "done"


def test_history_lists_runs_newest_first(data):
    make(FakeSteps(data)).start(["kurand.jp"], OPTIONS, wait=True)
    rows = jobs.list_runs()
    assert rows[0]["dataset"] == "kurand" and rows[0]["status"] == "completed"
    assert rows[0]["evaluation"]["pass"] == 2
    assert "evaluation_report.pdf" in rows[0]["files"]

"""The server's job loop: every URL goes through all seven stages, one shop at a time.

The dataset part is replaced by FakeSteps and the runner by fake_runner.py: no scraping,
no browser, no LLM, no evaluator."""

from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path

import pytest

from server import config, jobs
from pipeline_app.pipeline import dataset_name, normalize_store

FAKE_RUNNER = Path(__file__).with_name("fake_runner.py")
QA = "".join(f"[Turn {n}]\nCustomer: q{n}\n\nCorrect answer (English):\n   a{n}\n\n" for n in (1, 2, 3))
OPTIONS = {"max_products": 10, "turns": None, "new_qa": False}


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
        raw = self._dir(dataset) / "raw" / "KNOVIA_CART_products.csv"
        raw.parent.mkdir(exist_ok=True)
        raw.write_text("id\n1\n", encoding="utf-8")
        return raw

    def format_dataset(self, raw, store, dataset, log):
        self.calls.append(("format", store))
        csv = self._dir(dataset) / f"KNOVIA_CART_{dataset}.csv"
        csv.write_text("id\n1\n", encoding="utf-8")
        return {"catalog_csv": csv, "products": 3, "in_stock": 3, "synthetic": {}}

    def write_qa(self, catalog_csv, store, dataset, log, new=False):
        self.calls.append(("qa", store))
        qa = self._dir(dataset) / f"KNOVIA_CART_{dataset}_qa.txt"
        qa.write_text(QA, encoding="utf-8")
        return {"qa_txt": qa, "turns": 3, "generator": "offline", "issues": [], "kept": False}

    def load_into_chat_app(self, catalog_csv, products, cart_repo, api_url, log):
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
    # The run's own copy of the dataset, under the dataset's prefixed name.
    assert shop.files["Catalog CSV"] == "runs/kurand/2026-12-09_120000/dataset/KNOVIA_CART_kurand.csv"
    assert shop.files["evaluation_report.pdf"] == "runs/kurand/2026-12-09_120000/KNOVIA_CART_evaluation_report.pdf"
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


# --- each run keeps the dataset it was tested with ----------------------------------------

def test_a_run_keeps_a_copy_of_its_dataset(data):
    steps = FakeSteps(data)
    (data / "datasets" / "kurand" / "raw").mkdir(parents=True)
    (data / "datasets" / "kurand" / "raw" / "KNOVIA_CART_variants.csv").write_text("sku\nA\n", encoding="utf-8")
    shop = make(steps).start(["kurand.jp"], OPTIONS, wait=True).shops[0]

    kept = data / "runs" / "kurand" / "2026-12-09_120000" / "dataset"
    assert (kept / "KNOVIA_CART_kurand.csv").read_text(encoding="utf-8") == "id\n1\n"
    assert (kept / "KNOVIA_CART_kurand_qa.txt").read_text(encoding="utf-8") == QA
    assert (kept / "raw" / "KNOVIA_CART_products.csv").is_file() and (kept / "raw" / "KNOVIA_CART_variants.csv").is_file()
    assert not (kept / "KNOVIA_CART_upload_result.png").exists()  # the fake load step takes no screenshot
    assert shop.files["Q&A file"] == "runs/kurand/2026-12-09_120000/dataset/KNOVIA_CART_kurand_qa.txt"
    assert shop.files["Raw scrape"] == "runs/kurand/2026-12-09_120000/dataset/raw/KNOVIA_CART_products.csv"
    assert any("kept the dataset" in line["text"] for line in shop.log)

    # The next scrape of the shop overwrites data/datasets/kurand/; the run's copy stays.
    (data / "datasets" / "kurand" / "KNOVIA_CART_kurand.csv").write_text("id\n2\n", encoding="utf-8")
    assert (kept / "KNOVIA_CART_kurand.csv").read_text(encoding="utf-8") == "id\n1\n"


def test_history_offers_every_file_of_a_run(data):
    make(FakeSteps(data)).start(["kurand.jp"], OPTIONS, wait=True)
    files = jobs.list_runs()[0]["files"]
    run = "runs/kurand/2026-12-09_120000"
    assert files["Catalog CSV"] == f"{run}/dataset/KNOVIA_CART_kurand.csv"
    assert files["Q&A file"] == f"{run}/dataset/KNOVIA_CART_kurand_qa.txt"
    assert files["Raw scrape"] == f"{run}/dataset/raw/KNOVIA_CART_products.csv"
    assert "Upload screenshot" not in files


def test_history_of_an_older_run_has_no_dataset_links(data):
    """Runs from before the copy have no dataset/ folder: no link to today's (newer) files."""
    run_dir = make_run_dir(data)
    (run_dir / "KNOVIA_CART_answer_key.txt").write_text(QA, encoding="utf-8")
    (data / "datasets" / "kurand").mkdir(parents=True)
    (data / "datasets" / "kurand" / "KNOVIA_CART_kurand.csv").write_text("id\n9\n", encoding="utf-8")

    files = jobs.list_runs()[0]["files"]
    assert set(files) == {"evaluation.json", "answer_key.txt"}


# --- live turn states while the runner works --------------------------------------------

def test_a_rate_limited_turn_ends_as_not_tested(data, monkeypatch):
    monkeypatch.setenv("FAKE_RUNNER_MODE", "rate_limit")
    job = make(FakeSteps(data)).start(["kurand.jp"], OPTIONS, wait=True)

    shop = job.shops[0]
    assert job.status == "done"
    assert [t["status"] for t in shop.turns] == ["answered", "rate_limited", "answered"]
    assert shop.turns[1]["seconds"] is None  # a refusal's time is not an answer time
    assert shop.pause is None


def follower(tmp_path, numbers=(1, 2, 3)):
    shop = jobs.ShopRun("kurand.jp", FakeSteps(tmp_path))
    shop.turns = [{"number": n, "customer": f"q{n}", "status": "pending", "seconds": None,
                   "verdict": None, "score": None, "reason": None} for n in numbers]
    run_json = tmp_path / "run.json"
    return shop, run_json, jobs._RunnerOutput(shop, run_json=lambda: run_json)


def statuses(shop):
    return [t["status"] for t in shop.turns]


@pytest.mark.parametrize("line, status", [
    ("  refused by a rate limit; the answer was not tested", "rate_limited"),
    ("  no answer within 120 s; stopped", "timeout"),
    ("  the line was not sent (the message box still holds it)", "failed"),
])
def test_a_turn_without_an_answer_stops_showing_as_answering(tmp_path, line, status):
    shop, _, out = follower(tmp_path)
    out.line("turn 1/3 (qa turn 1): q1")
    assert statuses(shop)[0] == "running"
    out.line(line)
    assert statuses(shop) == [status, "pending", "pending"]
    out.line("turn 2/3 (qa turn 2): q2")
    assert statuses(shop) == [status, "running", "pending"]


def test_cool_down_is_shown_until_the_next_turn(tmp_path):
    shop, _, out = follower(tmp_path)
    out.line("turn 1/3 (qa turn 1): q1")
    out.line("  waited 4 s (at most 4 lines per minute)")
    out.line("  refused by a rate limit; the answer was not tested")
    assert shop.pause is None
    out.line("  slowing down to at most 3 lines per minute for the rest of the run")
    before = time.time()
    out.line("  cooling down 60 s before the next line")
    assert shop.pause["reason"] == "rate_limit" and shop.pause["limit"] == 3
    assert shop.pause["seconds"] == 60 and before + 59 <= shop.pause["until"] <= time.time() + 60
    assert shop.to_dict()["pause"] == shop.pause
    out.line("turn 2/3 (qa turn 2): q2")
    assert shop.pause is None


def test_cool_down_without_a_slow_down_names_the_current_pace(tmp_path):
    shop, _, out = follower(tmp_path)
    out.line("turn 1/3 (qa turn 1): q1")
    out.line("  waited 12 s (at most 1 lines per minute)")
    out.line("  refused by a rate limit; the answer was not tested")
    out.line("  cooling down 60 s before the next line")
    assert shop.pause["limit"] == 1
    out.line("stage chat: failed: 3 turns in a row failed")
    assert shop.pause is None


def test_finished_turns_are_taken_from_run_json_at_each_new_turn(tmp_path):
    shop, run_json, out = follower(tmp_path)
    out.line("turn 1/3 (qa turn 1): q1")
    out.line("  an unexpected line instead of the refusal message")
    assert statuses(shop)[0] == "running"
    run_json.write_text(json.dumps({"turns": [
        {"number": 1, "status": "rate_limited", "seconds": 0.9},
        {"number": 2, "status": "running", "seconds": None},
        {"number": 3, "status": "pending", "seconds": None},
    ]}), encoding="utf-8")
    out.line("turn 2/3 (qa turn 2): q2")
    assert statuses(shop) == ["rate_limited", "running", "pending"]
    assert shop.turns[0]["seconds"] is None


def test_an_unreadable_run_json_is_skipped(tmp_path):
    shop, run_json, out = follower(tmp_path)
    run_json.write_text('{"turns": [', encoding="utf-8")  # half-written
    out.line("turn 1/3 (qa turn 1): q1")
    out.line("  answered in 2.0 s")
    out.line("turn 2/3 (qa turn 2): q2")
    assert statuses(shop) == ["answered", "running", "pending"]
    assert shop.turns[0]["seconds"] == 2.0


# --- step 6: the evaluator's progress ---------------------------------------------------

def test_a_full_run_ends_with_the_evaluator_progress_complete(data):
    job = make(FakeSteps(data)).start(["kurand.jp"], OPTIONS, wait=True)

    progress = job.shops[0].stages["evaluate"]["progress"]
    assert progress["run_id"] == "a104f7c5c31d" and progress["upload_id"] == "6ad1999b4ff6"
    assert progress["phase"] == "export" and progress["percent"] == 100 and progress["saved"] is True
    assert job.shops[0].stages["chat"]["progress"] is None


def evaluating(tmp_path):
    shop, _, out = follower(tmp_path)
    out.line("stage chat: done")
    out.line("stage evaluate: started")
    return shop, out, lambda: shop.stages["evaluate"]["progress"]


def test_evaluator_lines_become_progress(tmp_path):
    shop, out, progress = evaluating(tmp_path)
    assert progress()["phase"] == "upload" and progress()["percent"] == 0

    out.line("uploaded conversation.json: upload 6ad1999b4ff6, 20 turns (export format)")
    out.line("evaluation a104f7c5c31d started")
    assert progress()["turns"] == 20 and progress()["run_id"] == "a104f7c5c31d"
    assert progress()["phase"] == "model" and progress()["state"] == "queued"

    out.line("  evaluator: running 15% Loading NLI model")
    assert progress()["phase"] == "model" and progress()["percent"] == 15
    assert progress()["first_percent"] == 15 and progress()["first_at"] is not None

    out.line("  evaluator: running 46% LLM judge graded 12/20 turns")
    assert (progress()["phase"], progress()["done"], progress()["total"]) == ("judge", 12, 20)
    assert progress()["message"] == "LLM judge graded 12/20 turns"
    assert progress()["first_percent"] == 15  # the pace is measured from the first percentage

    out.line("  evaluator: running 62% Scored 1/20 turns")
    assert (progress()["phase"], progress()["done"]) == ("score", 1)

    out.line("  evaluator: running 70% Writing flow scores")  # unknown: phase stays, message shown
    assert progress()["phase"] == "score" and progress()["percent"] == 70
    assert progress()["message"] == "Writing flow scores"

    out.line("  evaluator: completed 100% ")
    assert progress()["phase"] == "export" and progress()["message"] is None
    out.line("saved evaluation.json, evaluation.csv, evaluation_report.pdf")
    assert progress()["saved"] is True
    assert all(line["stage"] == "evaluate" for line in shop.log[-9:])


def test_saved_conversation_in_the_chat_stage_is_not_evaluator_progress(tmp_path):
    shop, _, out = follower(tmp_path)
    out.line("stage chat: started")
    out.line("saved conversation.json (the UI named it conversation_x.json)")
    out.line("  evaluator: running 15% Loading NLI model")
    assert shop.stages["evaluate"]["progress"] is None


# --- deleting a run from the history ----------------------------------------------------

def make_run_dir(data, dataset="kurand", run_id="2026-12-09_151413", status="completed"):
    run_dir = data / "runs" / dataset / run_id
    run_dir.mkdir(parents=True)
    (run_dir / "KNOVIA_CART_run.json").write_text(json.dumps({"status": status, "turns": []}), encoding="utf-8")
    (run_dir / "KNOVIA_CART_evaluation.json").write_text("{}", encoding="utf-8")
    return run_dir


def test_delete_run_removes_the_folder_and_its_history_row(data):
    keep = make_run_dir(data, run_id="2026-12-09_120000")
    gone = make_run_dir(data)
    assert len(jobs.list_runs()) == 2

    jobs.delete_run("kurand", "2026-12-09_151413", None)

    assert not gone.exists() and keep.exists()
    assert [r["run_id"] for r in jobs.list_runs()] == ["2026-12-09_120000"]
    assert not any(p.name.startswith(".deleting") for p in (data / "runs").iterdir())


@pytest.mark.parametrize("dataset, run_id", [
    ("kurand", "2026-12-09_999999"),   # no such run
    ("..", "runs"),                    # outside data/runs
    ("kurand", ".."),
    ("kurand", "a b"),
])
def test_delete_run_refuses_what_is_not_a_run(data, dataset, run_id):
    make_run_dir(data)
    with pytest.raises(jobs.RunNotFound):
        jobs.delete_run(dataset, run_id, None)
    assert len(jobs.list_runs()) == 1


def test_delete_run_refuses_the_run_going_now(data):
    run_dir = make_run_dir(data, status="running")
    job = jobs.Job(["kurand.jp"], OPTIONS, FakeSteps(data))
    job.shops[0].status, job.shops[0].run_id = "running", run_dir.name

    with pytest.raises(jobs.RunBusy):
        jobs.delete_run("kurand", run_dir.name, job)
    assert run_dir.exists()
    job.status = "done"
    jobs.delete_run("kurand", run_dir.name, job)  # once the job is over it can go
    assert not run_dir.exists()


def test_a_refused_move_leaves_the_run_whole(data, monkeypatch):
    run_dir = make_run_dir(data)

    def busy(self, target):
        raise PermissionError(32, "The process cannot access the file because it is being used by another process")

    monkeypatch.setattr(jobs.Path, "rename", busy)
    with pytest.raises(jobs.RunBusy, match="open in another program"):
        jobs.delete_run("kurand", run_dir.name, None)
    assert (run_dir / "KNOVIA_CART_run.json").is_file() and (run_dir / "KNOVIA_CART_evaluation.json").is_file()


def test_delete_route(data, monkeypatch):
    from server import app as server_app

    monkeypatch.setattr(server_app.pipeline, "job", None)
    make_run_dir(data)
    client = server_app.app.test_client()

    response = client.delete("/api/runs/kurand/2026-12-09_151413")
    assert response.status_code == 200 and response.get_json() == {"deleted": "kurand/2026-12-09_151413"}
    assert client.delete("/api/runs/kurand/2026-12-09_151413").status_code == 404
    assert client.get("/api/runs").get_json() == []


def test_a_job_has_no_headed_option_any_more(monkeypatch):
    """The chat step calls the API and step 4 runs the seed script: no browser to show."""
    from server import app as server_app

    started = {}
    monkeypatch.setattr(server_app.pipeline, "start", lambda urls, options: started.update(options) or None)
    server_app.app.test_client().post("/api/jobs", json={"urls": ["https://kurand.jp"], "headed": True})
    assert started and "headed" not in started

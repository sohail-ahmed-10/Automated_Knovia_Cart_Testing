"""Step 4 (load catalog) through the Cart repo's seed script, and the chat chip in /api/status.

The seed script and the chat API are fakes: no Cart repo, OpenSearch or chat app is needed."""

from __future__ import annotations

from pathlib import Path

import pytest

from server import app as server_app
from server import config  # puts Automate_upto_catalog/ on sys.path
from pipeline_app import pipeline  # noqa: E402

SEEDED = "Seeded tenant 'dev': 3 products, 9 chunks → cart-dev-catalog-v4 (alias cart-dev-catalog), search: bm25."


@pytest.fixture
def cart_repo(tmp_path) -> Path:
    """A folder that looks like the Cart repo: its seed script and its .venv's Python."""
    repo = tmp_path / "cart"
    (repo / "scripts").mkdir(parents=True)
    (repo / "scripts" / "seed_catalog.py").write_text("# fake", encoding="utf-8")
    python = repo / ".venv" / "Scripts" / "python.exe"
    python.parent.mkdir(parents=True)
    python.write_bytes(b"")
    return repo


@pytest.fixture
def csv(tmp_path) -> Path:
    path = tmp_path / "KNOVIA_CART_shop.csv"
    path.write_text("id,product_name\n1,Tote\n", encoding="utf-8")
    return path


class FakeSeed:
    def __init__(self, lines: list[str], code: int = 0):
        self.lines, self.code = lines, code
        self.calls: list[tuple[list[str], Path]] = []

    def __call__(self, cmd, cwd, log):
        self.calls.append((cmd, cwd))
        for line in self.lines:
            log(line)
        return self.code, self.lines


def test_the_catalog_is_seeded_with_the_cart_repos_script_and_checked_through_the_api(cart_repo, csv):
    seed, logged = FakeSeed([SEEDED]), []
    res = pipeline.load_into_chat_app(csv, 3, str(cart_repo), "http://cart.test", logged.append,
                                      run_seed=seed, active_products=lambda url: 3)

    cmd, cwd = seed.calls[0]
    assert cwd == cart_repo
    assert cmd == [str(cart_repo / ".venv" / "Scripts" / "python.exe"), "scripts/seed_catalog.py",
                   "--file", str(csv.resolve())]
    assert res == {"ok": True, "products": 3, "message": SEEDED, "screenshot": None,
                   "tenant": "dev", "skipped_rows": 0}
    assert SEEDED in logged


def test_no_cart_repo_setting_is_a_clear_error(csv):
    with pytest.raises(RuntimeError, match="KC_CART_REPO"):
        pipeline.load_into_chat_app(csv, 3, None, "http://cart.test", print, run_seed=FakeSeed([SEEDED]))


def test_a_folder_that_is_not_the_cart_repo_is_refused(tmp_path, csv):
    with pytest.raises(RuntimeError, match="not the Knovia Cart repo"):
        pipeline.load_into_chat_app(csv, 3, str(tmp_path), "http://cart.test", print, run_seed=FakeSeed([SEEDED]))


def test_a_cart_repo_without_its_python_environment_says_how_to_set_it_up(cart_repo, csv):
    (cart_repo / ".venv" / "Scripts" / "python.exe").unlink()
    with pytest.raises(RuntimeError, match="dev.ps1 setup"):
        pipeline.load_into_chat_app(csv, 3, str(cart_repo), "http://cart.test", print, run_seed=FakeSeed([SEEDED]))


def test_a_failed_seed_shows_its_last_line(cart_repo, csv):
    seed = FakeSeed(["OpenSearch at http://localhost:9200 is not reachable (refused).",
                     "Start it with ./scripts/stack.sh up (Windows: .\\scripts\\stack.ps1 up)."], code=1)
    with pytest.raises(RuntimeError, match=r"seeding the catalog failed: Start it with"):
        pipeline.load_into_chat_app(csv, 3, str(cart_repo), "http://cart.test", print, run_seed=seed)


def test_a_catalog_the_chat_api_does_not_list_fails_the_step(cart_repo, csv):
    with pytest.raises(RuntimeError, match="does not list it"):
        pipeline.load_into_chat_app(csv, 3, str(cart_repo), "http://cart.test", print,
                                    run_seed=FakeSeed([SEEDED]), active_products=lambda url: None)


def test_skipped_rows_and_a_different_product_count_are_reported(cart_repo, csv):
    seed, logged = FakeSeed([SEEDED, "  skipped: Record 2: missing required fields: id"]), []
    res = pipeline.load_into_chat_app(csv, 4, str(cart_repo), "http://cart.test", logged.append,
                                      run_seed=seed, active_products=lambda url: 3)

    assert res["skipped_rows"] == 1 and res["products"] == 3
    assert any("reports 3 active products; the catalog has 4" in line for line in logged)


@pytest.fixture
def status(monkeypatch):
    """GET /api/status with the chat API's answers given by `answers` (URL suffix -> JSON or None)."""
    answers: dict[str, object] = {}

    def fake_get_json(url, timeout=3.0):
        return next((v for k, v in answers.items() if url.endswith(k)), None)

    monkeypatch.setattr(server_app, "_get_json", fake_get_json)
    monkeypatch.setattr(config, "evaluator_url", lambda: None)
    client = server_app.app.test_client()
    return answers, lambda: client.get("/api/status").get_json()["chat"]


def test_the_chat_chip_reads_the_catalog_from_categories_on_opensearch(status):
    answers, chip = status
    answers["/health"] = {"model": {"id": "gemini", "ready": True}, "catalog": {"opensearch": True}}
    answers["/v1/categories"] = {"total_products": 200, "categories": []}

    assert chip()["catalog_active"] is True
    assert chip()["products"] == 200


def test_the_chat_chip_shows_no_catalog_when_categories_has_none(status):
    answers, chip = status
    answers["/health"] = {"model": {"id": "gemini", "ready": True}, "catalog": {"opensearch": True}}
    answers["/v1/categories"] = None  # Cart answers 503: no active catalog

    assert chip()["catalog_active"] is False


def test_the_chat_chip_still_reads_a_local_index_from_health(status):
    answers, chip = status
    answers["/health"] = {"model": {"id": "m", "ready": True}, "catalog": {"active": True, "total_products": 5}}

    assert chip() | {} == chip()
    assert (chip()["catalog_active"], chip()["products"]) == (True, 5)

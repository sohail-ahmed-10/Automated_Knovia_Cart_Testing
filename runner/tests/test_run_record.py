"""run.json saving: a reader holding the file for a moment (Windows) must not fail the run."""

from __future__ import annotations

import json
import os

import pytest

from runner import run_record
from runner.run_record import RunJournal, RunRecord


def record() -> RunRecord:
    return RunRecord(shop="demo-shop", run_id="2026-12-09_150000", options={}, context={})


@pytest.fixture
def no_wait(monkeypatch):
    monkeypatch.setattr(run_record, "REPLACE_RETRY_S", 0)


def flaky_replace(monkeypatch, failures: int) -> list[int]:
    """os.replace that is refused `failures` times, as when another process has the file open."""
    calls = [0]
    real = os.replace

    def replace(src, dst):
        calls[0] += 1
        if calls[0] <= failures:
            raise PermissionError(13, "The process cannot access the file because it is being used by another process")
        real(src, dst)

    monkeypatch.setattr(run_record.os, "replace", replace)
    return calls


def test_save_tries_again_while_the_file_is_busy(tmp_path, monkeypatch, no_wait):
    path = tmp_path / "run.json"
    calls = flaky_replace(monkeypatch, failures=3)

    journal = RunJournal(record(), path)

    assert calls[0] == 4
    assert json.loads(path.read_text(encoding="utf-8"))["run_id"] == "2026-12-09_150000"
    journal.record.status = "completed"
    journal.save()
    assert json.loads(path.read_text(encoding="utf-8"))["status"] == "completed"


def test_save_gives_up_when_the_file_stays_busy(tmp_path, monkeypatch, no_wait):
    calls = flaky_replace(monkeypatch, failures=10**6)

    with pytest.raises(PermissionError):
        RunJournal(record(), tmp_path / "run.json")
    assert calls[0] == run_record.REPLACE_ATTEMPTS

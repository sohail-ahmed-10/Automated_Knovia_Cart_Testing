"""run.json: the record of one run, rewritten after every change.

The dashboard reads this file, so its field names and status values match the
dashboard's types (StageId, StageStatus in dashboard/src/eval/types.ts).
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

SCHEMA_VERSION = 1

StageId = Literal["scrape", "qa", "load", "chat", "evaluate", "report"]
StageStatus = Literal["ready", "missing", "pending", "running", "done", "failed", "skipped"]
RunStatus = Literal["running", "completed", "failed", "stopped", "dry_run"]

STAGE_IDS: tuple[StageId, ...] = ("scrape", "qa", "load", "chat", "evaluate", "report")
#: The stages this runner carries out. Scrape, Q&A file and load catalog belong to the
#: dataset part; the runner records them as ready / missing.
RUNNER_STAGES: tuple[StageId, ...] = ("chat", "evaluate", "report")

#: Saving run.json: tries of the final replace, and the wait between them (2 s in all).
REPLACE_ATTEMPTS = 40
REPLACE_RETRY_S = 0.05


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


@dataclass
class StageRecord:
    status: StageStatus = "pending"
    started_at: str | None = None
    finished_at: str | None = None
    duration_s: float | None = None
    outputs: list[str] = field(default_factory=list)
    note: str | None = None
    error: str | None = None
    details: dict[str, Any] = field(default_factory=dict)


@dataclass
class TurnRecord:
    number: int
    customer: str
    #: rate_limited = the chat app refused the line because of a rate limit, so the
    #: bot's real answer was never tested.
    status: Literal["pending", "running", "answered", "rate_limited", "timeout", "failed"] = "pending"
    #: Seconds from sending the line until the answer finished.
    seconds: float | None = None
    error: str | None = None


@dataclass
class RunRecord:
    shop: str
    run_id: str
    options: dict[str, Any]
    context: dict[str, Any]
    status: RunStatus = "running"
    started_at: str = field(default_factory=now_iso)
    finished_at: str | None = None
    error: str | None = None
    stages: dict[str, StageRecord] = field(default_factory=lambda: {s: StageRecord() for s in STAGE_IDS})
    turns: list[TurnRecord] = field(default_factory=list)
    schema_version: int = SCHEMA_VERSION

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RunRecord:
        data = dict(data)
        data["stages"] = {k: StageRecord(**v) for k, v in data.get("stages", {}).items()}
        data["turns"] = [TurnRecord(**t) for t in data.get("turns", [])]
        return cls(**data)


class RunJournal:
    """Owns run.json for one run: every change is saved straight away."""

    def __init__(self, record: RunRecord, path: Path) -> None:
        self.record = record
        self.path = path
        self._t0: dict[str, datetime] = {}
        self.save()

    def save(self) -> None:
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self.record.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        # Readers never see a half-written file. On Windows the replace fails while another
        # process (the dashboard server, an editor, a virus scanner) has run.json open for a
        # moment, so try again briefly instead of failing the run.
        for attempt in range(REPLACE_ATTEMPTS):
            try:
                os.replace(tmp, self.path)
                return
            except PermissionError:
                if attempt == REPLACE_ATTEMPTS - 1:
                    raise
                time.sleep(REPLACE_RETRY_S)

    def stage(self, stage_id: StageId) -> StageRecord:
        return self.record.stages[stage_id]

    def set_stage(self, stage_id: StageId, status: StageStatus, *, note: str | None = None) -> None:
        rec = self.stage(stage_id)
        rec.status = status
        if note is not None:
            rec.note = note
        self.save()

    def start_stage(self, stage_id: StageId) -> None:
        rec = self.stage(stage_id)
        rec.status, rec.started_at, rec.error = "running", now_iso(), None
        self._t0[stage_id] = datetime.now()
        self.save()

    def end_stage(
        self,
        stage_id: StageId,
        status: StageStatus,
        *,
        error: str | None = None,
        outputs: list[str] | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        rec = self.stage(stage_id)
        rec.status, rec.finished_at, rec.error = status, now_iso(), error
        t0 = self._t0.pop(stage_id, None)
        if t0 is not None:
            rec.duration_s = round((datetime.now() - t0).total_seconds(), 2)
        if outputs:
            rec.outputs = outputs
        if details:
            rec.details.update(details)
        self.save()

    def finish(self, status: RunStatus, error: str | None = None) -> None:
        self.record.status, self.record.finished_at, self.record.error = status, now_iso(), error
        self.save()


def load_run(path: Path) -> RunRecord:
    return RunRecord.from_dict(json.loads(path.read_text(encoding="utf-8")))

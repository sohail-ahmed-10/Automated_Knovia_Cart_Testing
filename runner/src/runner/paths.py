"""Folder layout under data/: one dataset folder per shop, one folder per run."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

_SHOP_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


def check_shop(shop: str) -> str:
    """A shop id is a folder name: lower-case letters, digits, '-' and '_'."""
    if not _SHOP_RE.fullmatch(shop):
        raise ValueError(f"shop id {shop!r}: use lower-case letters, digits, '-' or '_' (e.g. kanademono)")
    return shop


@dataclass(frozen=True)
class DatasetPaths:
    """data/datasets/<name>/: what the dataset part hands over.

    The files are named after the dataset folder: <name>.csv (the catalog) and
    <name>_qa.txt (the questions and correct answers).
    """

    root: Path

    @property
    def name(self) -> str:
        return self.root.name

    @property
    def products_csv(self) -> Path:
        return self.root / f"{self.name}.csv"

    @property
    def qa_txt(self) -> Path:
        return self.root / f"{self.name}_qa.txt"


@dataclass(frozen=True)
class RunPaths:
    """data/runs/<shop>/<run_id>/: everything one run writes."""

    root: Path

    @property
    def run_json(self) -> Path:
        return self.root / "run.json"

    @property
    def run_log(self) -> Path:
        return self.root / "run.log"

    @property
    def conversation_json(self) -> Path:
        return self.root / "conversation.json"

    def upload_name(self, filename: str) -> str:
        """The name a file of this run gets on the evaluator, which lists uploads by file name:
        "<dataset>_<run_id>_conversation.json" says which dataset and run it is."""
        return f"{self.root.parent.name}_{self.root.name}_{filename}"

    @property
    def evaluation_json(self) -> Path:
        return self.root / "evaluation.json"

    @property
    def evaluation_csv(self) -> Path:
        return self.root / "evaluation.csv"

    @property
    def evaluation_pdf(self) -> Path:
        return self.root / "evaluation_report.pdf"

    @property
    def summary_json(self) -> Path:
        return self.root / "summary.json"

    @property
    def summary_md(self) -> Path:
        return self.root / "summary.md"


def dataset_paths(data_dir: Path, shop: str) -> DatasetPaths:
    return DatasetPaths(data_dir / "datasets" / check_shop(shop))


def new_run_id(now: datetime | None = None) -> str:
    """Sortable, readable run id such as 2026-12-09_103015."""
    return (now or datetime.now()).strftime("%Y-%m-%d_%H%M%S")


def create_run_dir(data_dir: Path, shop: str, run_id: str) -> RunPaths:
    """Create the run folder; a second run in the same second gets run_id-2, -3, ..."""
    base = data_dir / "runs" / check_shop(shop)
    base.mkdir(parents=True, exist_ok=True)
    for n in range(1, 100):
        root = base / (run_id if n == 1 else f"{run_id}-{n}")
        try:
            root.mkdir()
        except FileExistsError:
            continue
        return RunPaths(root)
    raise FileExistsError(f"too many runs named {run_id} in {base}")


def list_datasets(data_dir: Path) -> list[str]:
    base = data_dir / "datasets"
    if not base.is_dir():
        return []
    return sorted(p.name for p in base.iterdir() if p.is_dir() and _SHOP_RE.fullmatch(p.name))

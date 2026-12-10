"""Folder layout under data/: one dataset folder per shop, one folder per run."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

_SHOP_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")

#: Every file the pipeline saves, sends or receives starts with this, e.g.
#: KNOVIA_CART_conversation.json in a run folder, sent to the evaluator as
#: "KNOVIA_CART_ippodo-tea_2026-12-10_075804_conversation.json".
FILE_PREFIX = "KNOVIA_CART_"


def prefixed(filename: str) -> str:
    """`filename` with FILE_PREFIX in front (once)."""
    return filename if filename.startswith(FILE_PREFIX) else f"{FILE_PREFIX}{filename}"


def unprefixed(filename: str) -> str:
    """`filename` without FILE_PREFIX."""
    return filename[len(FILE_PREFIX):] if filename.startswith(FILE_PREFIX) else filename


def check_shop(shop: str) -> str:
    """A shop id is a folder name: lower-case letters, digits, '-' and '_'."""
    if not _SHOP_RE.fullmatch(shop):
        raise ValueError(f"shop id {shop!r}: use lower-case letters, digits, '-' or '_' (e.g. kanademono)")
    return shop


@dataclass(frozen=True)
class DatasetPaths:
    """data/datasets/<name>/: what the dataset part hands over.

    The files are named after the dataset folder: KNOVIA_CART_<name>.csv (the catalog) and
    KNOVIA_CART_<name>_qa.txt (the questions and correct answers).
    """

    root: Path

    @property
    def name(self) -> str:
        return self.root.name

    @property
    def products_csv(self) -> Path:
        return self.root / prefixed(f"{self.name}.csv")

    @property
    def qa_txt(self) -> Path:
        return self.root / prefixed(f"{self.name}_qa.txt")


@dataclass(frozen=True)
class RunPaths:
    """data/runs/<shop>/<run_id>/: everything one run writes."""

    root: Path

    @property
    def run_json(self) -> Path:
        return self.root / prefixed("run.json")

    @property
    def run_log(self) -> Path:
        return self.root / prefixed("run.log")

    @property
    def conversation_json(self) -> Path:
        return self.root / prefixed("conversation.json")

    @property
    def evaluator_conversation_json(self) -> Path:
        """conversation.json as sent to the evaluator: each reply with its product cards' lines."""
        return self.root / prefixed("evaluator_conversation.json")

    def upload_name(self, filename: str) -> str:
        """The name a file of this run gets on the evaluator, which lists uploads by file name:
        "KNOVIA_CART_<dataset>_<run_id>_conversation.json" says which dataset and run it is."""
        return prefixed(f"{self.root.parent.name}_{self.root.name}_{unprefixed(filename)}")

    @property
    def answer_key_txt(self) -> Path:
        return self.root / prefixed("answer_key.txt")

    @property
    def chat_failure_png(self) -> Path:
        return self.root / prefixed("chat_failure.png")

    @property
    def evaluation_json(self) -> Path:
        return self.root / prefixed("evaluation.json")

    @property
    def evaluation_csv(self) -> Path:
        return self.root / prefixed("evaluation.csv")

    @property
    def evaluation_pdf(self) -> Path:
        return self.root / prefixed("evaluation_report.pdf")

    @property
    def summary_json(self) -> Path:
        return self.root / prefixed("summary.json")

    @property
    def summary_md(self) -> Path:
        return self.root / prefixed("summary.md")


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


#: Files named before FILE_PREFIX; rename_unprefixed_files() renames them.
_UNPREFIXED_RUN_FILES = ("run.json", "run.log", "conversation.json", "answer_key.txt", "evaluation.json",
                         "evaluation.csv", "evaluation_report.pdf", "summary.json", "summary.md",
                         "chat_failure.png")
_UNPREFIXED_DATASET_FILES = ("upload_result.png", "upload_error.png")
_UNPREFIXED_RAW_FILES = ("products.csv", "variants.csv")


def rename_unprefixed_files(data_dir: Path) -> list[tuple[Path, Path]]:
    """Gives the files saved before FILE_PREFIX existed their KNOVIA_CART_ name, so older runs
    stay in the history and stay comparable. A file whose new name is taken is left alone.
    Returns (old, new) for every file renamed."""
    renames: list[Path] = []
    for run_dir in sorted((data_dir / "runs").glob("*/*")):
        renames += [run_dir / n for n in _UNPREFIXED_RUN_FILES]
        # The run's own copy of its dataset (made by the dashboard's server), same names.
        kept = run_dir / "dataset"
        shop = run_dir.parent.name
        renames += [kept / f"{shop}.csv", kept / f"{shop}_qa.txt"]
        renames += [kept / n for n in _UNPREFIXED_DATASET_FILES]
        renames += [kept / "raw" / n for n in _UNPREFIXED_RAW_FILES]
    for ds in sorted((data_dir / "datasets").glob("*")):
        if not ds.is_dir():
            continue
        renames += [ds / n for n in _UNPREFIXED_DATASET_FILES]
        renames += [ds / f"{ds.name}.csv", ds / f"{ds.name}_qa.txt"]
        renames += sorted(ds.glob(f"{ds.name}_qa.*.bak.txt"))
        for raw in sorted((ds / "raw").glob("*")):
            renames += [raw / n for n in _UNPREFIXED_RAW_FILES]
    done = []
    for old in renames:
        new = old.with_name(prefixed(old.name))
        if old.is_file() and not new.exists():
            old.rename(new)
            done.append((old, new))
    return done


def list_datasets(data_dir: Path) -> list[str]:
    base = data_dir / "datasets"
    if not base.is_dir():
        return []
    return sorted(p.name for p in base.iterdir() if p.is_dir() and _SHOP_RE.fullmatch(p.name))

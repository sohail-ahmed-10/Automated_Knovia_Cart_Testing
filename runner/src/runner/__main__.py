"""Command line: python -m runner run <shop> [--from chat|evaluate] [--run ID] [--turns 1-5] [--headed] [--dry-run]."""

from __future__ import annotations

import argparse
import logging
import sys

from .config import REPO_ROOT, Settings, load_dotenv
from .paths import list_datasets, rename_unprefixed_files
from .pipeline import START_STAGES, RunOptions, run_pipeline
from .qa import QaFormatError


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m runner", description="Knovia Cart conversation runner (stages 3-6).")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="run one shop through the stages")
    run.add_argument("shop", help="dataset folder under data/datasets/, e.g. kanademono")
    run.add_argument(
        "--from",
        dest="start_from",
        choices=START_STAGES,
        default="chat",
        help="first stage (default: chat). 'evaluate' evaluates an existing run again, "
        "'report' writes its summary again (both need --run)",
    )
    run.add_argument("--run", dest="run_id", help="existing run folder to continue, e.g. 2026-12-09_105208")
    run.add_argument("--turns", help="only these turns, e.g. 1-5 or 1,3,7-9 (default: all)")
    run.add_argument("--headed", action="store_true", help="no effect (the chat stage calls the API, no browser); kept so old commands still run")
    run.add_argument("--dry-run", action="store_true", help="read inputs and create the run folder; no LLM calls")

    sub.add_parser("list", help="list the datasets under data/datasets/")
    sub.add_parser("rename-files", help="give files saved before the KNOVIA_CART_ prefix their prefixed name")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    # Windows consoles default to cp1252, which can't print Japanese turns.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    # httpx logs every request at INFO ("HTTP Request: GET ..."), which floods the output
    # while the evaluator is polled; the runner logs the progress itself.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    load_dotenv(REPO_ROOT / "runner" / ".env")
    settings = Settings.from_env()

    if args.command == "list":
        shops = list_datasets(settings.data_dir)
        print("\n".join(shops) if shops else f"no datasets in {settings.data_dir / 'datasets'}")
        return 0

    if args.command == "rename-files":
        renamed = rename_unprefixed_files(settings.data_dir)
        for old, new in renamed:
            print(f"{old.relative_to(settings.data_dir)} -> {new.name}")
        print(f"{len(renamed)} files renamed")
        return 0

    options = RunOptions(
        shop=args.shop,
        start_from=args.start_from,
        turns=args.turns,
        headed=args.headed,
        dry_run=args.dry_run,
        run_id=args.run_id,
    )
    try:
        result = run_pipeline(options, settings)
    except (FileNotFoundError, QaFormatError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"{'OK' if result.ok else 'FAILED'}: {result.message}")
    if result.run_dir:
        print(f"run folder: {result.run_dir}")
    return 0 if result.ok else 1


if __name__ == "__main__":
    sys.exit(main())

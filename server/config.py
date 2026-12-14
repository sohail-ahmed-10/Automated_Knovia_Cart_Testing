"""Paths and settings shared by the server: where both parts of the pipeline live.

Settings stay in the two existing .env files (both git-ignored), read again on every run so
an edit needs no restart:
  Automate_upto_catalog/.env  GEMINI_API_KEY, GEMINI_MODEL       (dataset part)
  runner/.env                 KC_EVALUATOR_URL, KC_API_URL, KC_CART_REPO, ... (runner)
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DATASET_PART = REPO / "Automate_upto_catalog"
RUNNER_SRC = REPO / "runner" / "src"
RUNNER_ENV = REPO / "runner" / ".env"
DATA = REPO / "data"
#: Every file the pipeline saves, sends or receives starts with this (KNOVIA_CART_run.json, ...).
FILE_PREFIX = "KNOVIA_CART_"
DASHBOARD_DIST = REPO / "dashboard" / "dist"

# Both parts are imported from their folders, unchanged.
for path in (DATASET_PART, RUNNER_SRC):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))


def read_env_file(path: Path) -> dict[str, str]:
    """KEY=VALUE lines of a .env file (no shell expansion)."""
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def runner_env() -> dict[str, str]:
    """The runner's settings: variables set in the shell win over runner/.env (as in the runner)."""
    return {**read_env_file(RUNNER_ENV), **{k: v for k, v in os.environ.items() if k.startswith("KC_")}}


def chat_ui_url() -> str:
    return runner_env().get("KC_CHAT_UI_URL", "http://localhost:5173").rstrip("/")


def chat_api_url() -> str:
    return runner_env().get("KC_API_URL", "http://localhost:8000").rstrip("/")


def cart_repo() -> str | None:
    """The Knovia Cart repo's folder: step 4 runs its scripts/seed_catalog.py."""
    return (runner_env().get("KC_CART_REPO") or "").strip() or None


def evaluator_url() -> str | None:
    return (runner_env().get("KC_EVALUATOR_URL") or "").rstrip("/") or None

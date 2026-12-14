"""Runner settings, read once from environment variables with local defaults."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

# runner/src/runner/config.py -> parents[3] is the repo root.
REPO_ROOT = Path(__file__).resolve().parents[3]


def _float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a number, got {raw!r}") from exc


@dataclass(frozen=True)
class Settings:
    """Where the chat UI, its API and the data folder are, and how long to wait."""

    chat_ui_url: str = "http://localhost:5173"
    api_url: str = "http://localhost:8000"
    #: Sent as X-Knovia-Tenant-Id. Empty: Cart's local run serves its dev tenant (make run).
    tenant_id: str | None = None
    evaluator_url: str | None = None
    data_dir: Path = REPO_ROOT / "data"
    #: Longest wait for one answer before the turn counts as timed out.
    turn_timeout_s: float = 120.0
    #: Shortest pause after an answer before the next line is typed.
    turn_gap_s: float = 4.0
    #: Most lines sent in any rolling 60 s. The chat app itself refuses a 7th message
    #: within 60 s (its SessionRateLimiter: 6 per 60 s), so stay one below. 0 = no limit.
    max_turns_per_min: float = 5.0
    #: Wait after a rate-limited answer before the next line, so the limit can recover.
    rate_limit_cooldown_s: float = 60.0
    #: Longest wait for the evaluator to finish (29 turns took ~6 min).
    eval_timeout_s: float = 1200.0
    #: How often to ask the evaluator for progress.
    eval_poll_s: float = 5.0
    #: Longest wait for a connection to the evaluator to open (a live one takes milliseconds).
    eval_connect_timeout_s: float = 5.0
    #: How long to keep retrying an evaluator call that fails on the network or with a 5xx,
    #: waiting a little longer between tries (2, 4, 8, 16, then every 30 s). Progress
    #: checks keep retrying until KC_EVAL_TIMEOUT_S instead, as the evaluator works on.
    eval_retry_window_s: float = 120.0

    @classmethod
    def from_env(cls) -> Settings:
        data_dir = os.environ.get("KC_DATA_DIR")
        return cls(
            chat_ui_url=os.environ.get("KC_CHAT_UI_URL", cls.chat_ui_url).rstrip("/"),
            api_url=os.environ.get("KC_API_URL", cls.api_url).rstrip("/"),
            tenant_id=(os.environ.get("KC_TENANT_ID") or "").strip() or None,
            evaluator_url=(os.environ.get("KC_EVALUATOR_URL") or "").rstrip("/") or None,
            data_dir=Path(data_dir).resolve() if data_dir else cls.data_dir,
            turn_timeout_s=_float("KC_TURN_TIMEOUT_S", cls.turn_timeout_s),
            turn_gap_s=_float("KC_TURN_GAP_S", cls.turn_gap_s),
            max_turns_per_min=_float("KC_MAX_TURNS_PER_MIN", cls.max_turns_per_min),
            rate_limit_cooldown_s=_float("KC_RATE_LIMIT_COOLDOWN_S", cls.rate_limit_cooldown_s),
            eval_timeout_s=_float("KC_EVAL_TIMEOUT_S", cls.eval_timeout_s),
            eval_poll_s=_float("KC_EVAL_POLL_S", cls.eval_poll_s),
            eval_connect_timeout_s=_float("KC_EVAL_CONNECT_TIMEOUT_S", cls.eval_connect_timeout_s),
            eval_retry_window_s=_float("KC_EVAL_RETRY_WINDOW_S", cls.eval_retry_window_s),
        )


def load_dotenv(path: Path) -> list[str]:
    """Read KEY=VALUE lines from a local .env file into os.environ (existing values win).

    Keeps machine-specific settings such as the evaluator's address out of the code and
    out of Git (.env is git-ignored). Returns the keys it set.
    """
    if not path.is_file():
        return []
    set_keys = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value
            set_keys.append(key)
    return set_keys

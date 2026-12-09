"""The runner's stages. Each one is a function taking the RunContext."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from ..errors import StageNotBuilt
from . import chat_run, evaluate, report

if TYPE_CHECKING:
    from ..pipeline import RunContext

StageFn = Callable[["RunContext"], dict[str, Any] | None]

STAGE_FUNCTIONS: dict[str, StageFn] = {
    "chat": chat_run.run,
    "evaluate": evaluate.run,
    "report": report.run,
}


__all__ = ["STAGE_FUNCTIONS", "StageFn", "StageNotBuilt"]

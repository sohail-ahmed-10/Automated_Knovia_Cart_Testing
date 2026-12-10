"""Read a qa.txt file (the KANADEMONO format) and pick which turns to run.

Format, one block per turn::

    [Turn 1]
    Customer: Hi! I just moved into a new apartment ...

    Correct answer (English):
        Welcome! KANADEMONO carries ...

The customer line is what the runner types; the correct answer goes to the evaluator.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

_TURN_RE = re.compile(r"^\[Turn (\d+)\]\s*$")
_CUSTOMER_PREFIX = "Customer:"
_ANSWER_RE = re.compile(r"^Correct answer(?: \([^)]*\))?:\s*$")


class QaFormatError(ValueError):
    """qa.txt does not follow the expected format; the message names the line."""


@dataclass(frozen=True)
class Turn:
    number: int
    customer: str
    correct_answer: str


def parse_qa(text: str, source: str = "qa.txt") -> list[Turn]:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").lstrip("﻿").split("\n")
    turns: list[Turn] = []
    number: int | None = None
    customer: str | None = None
    answer: list[str] | None = None
    header_line = 0

    def finish() -> None:
        if number is None:
            return
        if not customer:
            raise QaFormatError(f"{source}:{header_line}: [Turn {number}] has no 'Customer:' line")
        if answer is None:
            raise QaFormatError(f"{source}:{header_line}: [Turn {number}] has no 'Correct answer' block")
        body = "\n".join(_dedent(answer)).strip()
        if not body:
            raise QaFormatError(f"{source}:{header_line}: [Turn {number}] has an empty correct answer")
        turns.append(Turn(number, customer, body))

    for i, line in enumerate(lines, start=1):
        m = _TURN_RE.match(line)
        if m:
            finish()
            number, customer, answer, header_line = int(m.group(1)), None, None, i
            expected = len(turns) + 1
            if number != expected:
                raise QaFormatError(f"{source}:{i}: expected [Turn {expected}], found [Turn {number}]")
            continue
        if number is None:
            if line.strip():
                raise QaFormatError(f"{source}:{i}: text before the first [Turn 1]")
            continue
        if answer is not None:
            answer.append(line)
        elif line.startswith(_CUSTOMER_PREFIX):
            if customer is not None:
                raise QaFormatError(f"{source}:{i}: [Turn {number}] has a second 'Customer:' line")
            customer = line[len(_CUSTOMER_PREFIX):].strip()
        elif _ANSWER_RE.match(line):
            answer = []
        elif line.strip():
            raise QaFormatError(f"{source}:{i}: unexpected text in [Turn {number}]: {line.strip()[:60]!r}")
    finish()

    if not turns:
        raise QaFormatError(f"{source}: no turns found")
    return turns


def read_qa(path: Path) -> list[Turn]:
    if not path.is_file():
        raise FileNotFoundError(f"Q&A file not found: {path} (expected KNOVIA_CART_<dataset>_qa.txt)")
    return parse_qa(path.read_text(encoding="utf-8"), source=path.name)


def _dedent(lines: list[str]) -> list[str]:
    indents = [len(s) - len(s.lstrip(" ")) for s in lines if s.strip()]
    cut = min(indents, default=0)
    return [s[cut:] for s in lines]


def parse_turn_spec(spec: str | None, total: int) -> list[int]:
    """'1-5', '1,3,7-9' or None (all) -> sorted turn numbers, checked against total."""
    if spec is None or spec.strip() in ("", "all"):
        return list(range(1, total + 1))
    picked: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        lo_s, _, hi_s = part.partition("-")
        try:
            lo = int(lo_s)
            hi = int(hi_s) if hi_s else lo
        except ValueError as exc:
            raise ValueError(f"--turns {spec!r}: use numbers like 1-5 or 1,3,7-9") from exc
        if lo < 1 or hi > total or lo > hi:
            raise ValueError(f"--turns {spec!r}: turns go from 1 to {total}")
        picked.update(range(lo, hi + 1))
    if not picked:
        raise ValueError(f"--turns {spec!r} selects no turns")
    return sorted(picked)

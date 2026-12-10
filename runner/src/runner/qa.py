"""Read a qa.txt file (the KANADEMONO format) and pick which turns to run.

Format, one block per turn::

    [Turn 1]
    Customer: Hi! I just moved into a new apartment ...

    Correct answer (English):
        Welcome! KANADEMONO carries ...

    Expected products (any):
    - 8215487742138 | SH0006 | 【12月1日発売】新春特別抹茶 祥慶(しょうけい)20g箱

The customer line is what the runner types; the correct answer goes to the evaluator.

The "Expected products" block is optional, starts at the beginning of a line and comes after
the answer. Each line is ``- <id> | <product_code or -> | <name>``: <id> is the catalog's
``id`` column (the conversation export's ``metadata.products[].product_id``); the code and name
are for people. ``all``: every listed product should be returned; ``any``: at least one.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

_TURN_RE = re.compile(r"^\[Turn (\d+)\]\s*$")
_CUSTOMER_PREFIX = "Customer:"
_ANSWER_RE = re.compile(r"^Correct answer(?: \([^)]*\))?:\s*$")
_EXPECTED_RE = re.compile(r"^Expected products \((all|any)\):\s*$")
_EXPECTED_ITEM_RE = re.compile(r"^-\s*([^|\s]+)\s*\|\s*([^|]*?)\s*\|\s*(.+?)\s*$")


class QaFormatError(ValueError):
    """qa.txt does not follow the expected format; the message names the line."""


@dataclass(frozen=True)
class ExpectedProduct:
    id: str
    code: str      # "-" when the catalog has no product_code
    name: str


@dataclass(frozen=True)
class Turn:
    number: int
    customer: str
    correct_answer: str
    expected_mode: str | None = None                      # "all", "any" or None (no block)
    expected_products: tuple[ExpectedProduct, ...] = ()

    def render(self, number: int | None = None) -> str:
        """This turn in the qa.txt format, numbered `number` (default: its own number)."""
        answer = "\n".join(f"    {line}" if line else "" for line in self.correct_answer.splitlines())
        out = f"[Turn {number or self.number}]\nCustomer: {self.customer}\n\nCorrect answer (English):\n{answer}\n"
        if self.expected_mode:
            out += f"\nExpected products ({self.expected_mode}):\n" + "".join(
                f"- {p.id} | {p.code} | {p.name}\n" for p in self.expected_products)
        return out


def parse_qa(text: str, source: str = "qa.txt") -> list[Turn]:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").lstrip("﻿").split("\n")
    turns: list[Turn] = []
    number: int | None = None
    customer: str | None = None
    answer: list[str] | None = None
    mode: str | None = None
    listed: list[ExpectedProduct] = []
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
        if mode and not listed:
            raise QaFormatError(f"{source}:{header_line}: [Turn {number}] has an empty 'Expected products' block")
        turns.append(Turn(number, customer, body, mode, tuple(listed)))

    for i, line in enumerate(lines, start=1):
        m = _TURN_RE.match(line)
        if m:
            finish()
            number, customer, answer, header_line = int(m.group(1)), None, None, i
            mode, listed = None, []
            expected = len(turns) + 1
            if number != expected:
                raise QaFormatError(f"{source}:{i}: expected [Turn {expected}], found [Turn {number}]")
            continue
        if number is None:
            if line.strip():
                raise QaFormatError(f"{source}:{i}: text before the first [Turn 1]")
            continue
        if mode is not None:
            if not line.strip():
                continue
            item = _EXPECTED_ITEM_RE.match(line)
            if not item:
                raise QaFormatError(
                    f"{source}:{i}: [Turn {number}] expected product line must be "
                    f"'- <id> | <code or -> | <name>': {line.strip()[:60]!r}")
            listed.append(ExpectedProduct(item.group(1), item.group(2) or "-", item.group(3)))
        elif answer is not None and (em := _EXPECTED_RE.match(line)):
            mode = em.group(1)
        elif answer is not None:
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

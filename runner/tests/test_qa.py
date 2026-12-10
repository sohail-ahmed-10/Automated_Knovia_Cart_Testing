import re
from pathlib import Path

import pytest

from runner.qa import QaFormatError, parse_qa, parse_turn_spec, read_qa

FIXTURE = Path(__file__).parent / "fixtures" / "qa_sample.txt"


def test_reads_the_sample_file():
    turns = read_qa(FIXTURE)
    assert [t.number for t in turns] == [1, 2, 3]
    assert turns[0].customer == "Hi! What do you sell?"
    # The answer block is dedented and keeps its line breaks.
    assert turns[0].correct_answer == "We sell made-to-order desks and chairs.\nPrices start at 1,000 JPY."
    assert turns[1].correct_answer.splitlines()[1] == "- Mesh chair (24,000 JPY)"
    assert turns[2].customer == "送料はいくらですか？"


def test_windows_line_endings_and_bom_give_the_same_turns():
    text = FIXTURE.read_text(encoding="utf-8")
    assert parse_qa("﻿" + text.replace("\n", "\r\n")) == parse_qa(text)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("Hello\n[Turn 1]\nCustomer: a\n\nCorrect answer (English):\n    b\n", "before the first"),
        ("[Turn 2]\nCustomer: a\n\nCorrect answer (English):\n    b\n", "expected [Turn 1]"),
        ("[Turn 1]\n\nCorrect answer (English):\n    b\n", "no 'Customer:' line"),
        ("[Turn 1]\nCustomer: a\n", "no 'Correct answer' block"),
        ("[Turn 1]\nCustomer: a\n\nCorrect answer (English):\n\n", "empty correct answer"),
        ("[Turn 1]\nCustomer: a\nsomething else\n", "unexpected text"),
        ("", "no turns found"),
    ],
)
def test_format_errors_name_the_problem(text, message):
    with pytest.raises(QaFormatError, match=re.escape(message)):
        parse_qa(text)


WITH_BLOCK = """[Turn 1]
Customer: Do you have a small New Year matcha box?

Correct answer (English):
   Yes, the Shokei 20 g box is in stock.

   Would you like to add it to your cart?

Expected products (any):
- 8215487742138 | SH0006 | 【12月1日発売】新春特別抹茶 祥慶(しょうけい)20g箱
- 42 | - | Plain name

[Turn 2]
Customer: Thanks!

Correct answer (English):
   You're welcome!
"""


def test_expected_products_block_is_kept_apart_from_the_answer():
    t1, t2 = parse_qa(WITH_BLOCK)
    assert t1.correct_answer == "Yes, the Shokei 20 g box is in stock.\n\nWould you like to add it to your cart?"
    assert t1.expected_mode == "any"
    assert [(p.id, p.code, p.name) for p in t1.expected_products] == [
        ("8215487742138", "SH0006", "【12月1日発売】新春特別抹茶 祥慶(しょうけい)20g箱"),
        ("42", "-", "Plain name"),
    ]
    assert t2.expected_mode is None and t2.expected_products == ()


def test_render_round_trips_with_the_block():
    turns = parse_qa(WITH_BLOCK)
    assert parse_qa("\n".join(t.render() for t in turns)) == turns
    assert turns[0].render(5).startswith("[Turn 5]\n")


@pytest.mark.parametrize(
    ("block", "message"),
    [
        ("Expected products (any):\n- 42 Plain name\n", "must be '- <id> | <code or -> | <name>'"),
        ("Expected products (all):\n\n", "empty 'Expected products' block"),
    ],
)
def test_bad_expected_products_block(block, message):
    text = "[Turn 1]\nCustomer: a\n\nCorrect answer (English):\n    b\n\n" + block
    with pytest.raises(QaFormatError, match=re.escape(message)):
        parse_qa(text)


def test_missing_file():
    with pytest.raises(FileNotFoundError):
        read_qa(FIXTURE.with_name("nope.txt"))


@pytest.mark.parametrize(
    ("spec", "expected"),
    [(None, [1, 2, 3, 4, 5]), ("all", [1, 2, 3, 4, 5]), ("2-4", [2, 3, 4]), ("1,3, 5", [1, 3, 5]), ("4,1-2", [1, 2, 4])],
)
def test_turn_spec(spec, expected):
    assert parse_turn_spec(spec, 5) == expected


@pytest.mark.parametrize("spec", ["0-2", "4-9", "3-1", "a-b", ","])
def test_bad_turn_spec(spec):
    with pytest.raises(ValueError):
        parse_turn_spec(spec, 5)

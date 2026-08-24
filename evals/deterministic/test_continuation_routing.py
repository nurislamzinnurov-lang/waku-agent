from __future__ import annotations

"""User case 24.08.2026: «продолжай» / «начинай» were routed to the small
model, which parroted the previous reply ("Готово... С чего начнём?") three
times in a row instead of executing the next plan step. Two pins:
1. continuation imperatives must NEVER route to the small model;
2. TASK_DISCIPLINE must forbid re-asking "с чего начнём?" after a plan."""

import re
from pathlib import Path

from waku.runtime import session as session_mod

APP_SRC = Path("waku/app.py").read_text(encoding="utf-8")


def test_task_discipline_has_continuation_rule() -> None:
    assert "CONTINUATION COMMANDS" in session_mod.TASK_DISCIPLINE
    assert "С чего начнём?" in session_mod.TASK_DISCIPLINE


def test_routing_blocks_small_model_on_continuation_words() -> None:
    # the small-model gate must be gated by `not continuation`
    assert "not task_hint\n                                 and not continuation" in APP_SRC
    # and a continuation regex with the reported trigger words must exist
    m = re.search(r"continuation = re\.search\(\n(.*?)\)", APP_SRC, re.S)
    assert m, "continuation regex missing"
    pattern_src = m.group(1)
    for word in ("продолжай", "начинай", "давай", "делай"):
        assert word in pattern_src


def _compiled_pattern(var: str) -> re.Pattern:
    m = re.search(rf'{var} = re\.search\(\n(.*?),\n\s*user_message', APP_SRC, re.S)
    assert m, f"{var} regex not found"
    parts = re.findall(r'r"([^"]*)"', m.group(1))
    assert parts, f"{var}: no raw-string fragments"
    return re.compile("".join(parts))


def test_continuation_regex_matches_reported_phrases() -> None:
    rx = _compiled_pattern("continuation")
    for phrase in ("продолжай", "да начинай", "начинаай", "ну давай", "continue"):
        assert rx.search(phrase.lower()), f"{phrase!r} must route to main model"


def test_task_words_still_route_to_main_model() -> None:
    rx = _compiled_pattern("task_hint")
    for phrase in ("сделай лендинг", "почини тесты"):
        assert rx.search(phrase), f"{phrase!r} is a task, not chit-chat"

from __future__ import annotations

"""User case 24.08.2026: «продолжай» / «начинай» were routed to the small
model, which parroted the previous reply ("Готово... С чего начнём?") three
times in a row instead of executing the next plan step. Two pins:
1. continuation imperatives must NEVER route to the small model;
2. TASK_DISCIPLINE must forbid re-asking "с чего начнём?" after a plan.

User case 25.08.2026: GORD treated QUESTIONS as continuation orders —
"все запустил, сижу ленту листаю, че дальше делать?" matched the old greedy
regex ("дальше", "дела") and, combined with a pending interrupted-draft turn,
made it silently REPLAY the first task's checks instead of answering. Pins:
3. questions are NOT continuation orders (bare imperatives still are);
4. questions must never route to the small model either;
5. an interrupted draft records which tools already ran, so resuming does
   not redo completed steps."""

import re
from pathlib import Path

from waku.runtime import session as session_mod

APP_SRC = Path("waku/app.py").read_text(encoding="utf-8")


def test_task_discipline_has_continuation_rule() -> None:
    assert "CONTINUATION COMMANDS" in session_mod.TASK_DISCIPLINE
    assert "С чего начнём?" in session_mod.TASK_DISCIPLINE


def test_task_discipline_says_questions_are_not_continuation() -> None:
    low = session_mod.TASK_DISCIPLINE.lower()
    assert "question" in low, "rule must distinguish questions from orders"
    assert "ход прерван" in low, "rule must mention interrupted drafts"


def test_routing_blocks_small_model_on_continuation_words() -> None:
    # the small-model gate must exclude BOTH continuations and questions
    assert "not is_question" in APP_SRC
    assert "not continuation" in APP_SRC
    # and a continuation regex with the reported trigger words must exist
    pattern = _compiled_pattern("continuation").pattern
    for word in ("продолж", "начина", "давай"):
        assert word in pattern


def _compiled_pattern(var: str) -> re.Pattern:
    m = re.search(rf'{var} = re\.search\(\n(.*?),\n\s*user_message', APP_SRC, re.S)
    assert m, f"{var} regex not found"
    parts = re.findall(r'r"([^"]*)"', m.group(1))
    assert parts, f"{var}: no raw-string fragments"
    return re.compile("".join(parts))


def test_continuation_regex_matches_bare_imperatives_only() -> None:
    rx = _compiled_pattern("continuation")
    for phrase in ("продолжай", "да начинай", "начинаай", "ну давай",
                   "continue", "дальше", "ну, погнали"):
        assert rx.search(phrase.lower()), f"{phrase!r} is a bare order → main model"


def test_questions_are_not_continuation_orders() -> None:
    rx = _compiled_pattern("continuation")
    for q in ("все запустил, сижу ленту листаю на всех троих "
              "че дальше делать?",
              "что делать дальше?",
              "как на прогрев ставить и как автоматизированно это сделать?",
              "че дальше?",
              "что дальше",
              "запустил всё, что теперь?"):
        assert not rx.search(q.lower()), f"{q!r} is a question, NOT an order to resume"


def test_question_detector_catches_questions_without_mark() -> None:
    rx = _compiled_pattern("is_question")
    for q in ("че дальше делать",            # no "?" but starts with question word
              "что с прогревом",
              "как его автоматизировать",
              "всё запустил, а дальше что?"):  # "?" anywhere counts
        assert rx.search(q.lower()), f"{q!r} must route to the main model"


def test_task_words_still_route_to_main_model() -> None:
    rx = _compiled_pattern("task_hint")
    for phrase in ("сделай лендинг", "почини тесты"):
        assert rx.search(phrase), f"{phrase!r} is a task, not chit-chat"


def test_draft_records_executed_tools() -> None:
    # the interrupted draft must list what already ran, so the next turn
    # resumes instead of redoing every check from scratch (25.08 replay case)
    assert re.search(r"draft_tools\.append", APP_SRC)
    assert "уже выполнено до прерывания" in APP_SRC

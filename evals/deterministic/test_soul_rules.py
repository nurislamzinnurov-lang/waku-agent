from __future__ import annotations

"""The SOUL persona rules that keep session quality up (2026-08-17):

1. Long deliverables ARE allowed when the user asks for content — the
   "3-5 sentences" rule is for status reports only (GORD used to dodge
   the user's requested roadmap with an offer instead of writing it).
2. Never close a turn with "Хочешь, я сделаю ...?" — do it instead.
3. Tool failures must be reported with an alternative, not silently
   pivoted into general advice (the Telegram connect failure case).
4. THIS MACHINE facts: TG connect recipe (Python 3.11 + telethon,
   NO proxy; socks 127.0.0.1:10808 hangs the handshake).
"""

import pytest

from waku.runtime import session as session_mod


def _rules() -> str:
    return session_mod.TASK_DISCIPLINE


def _soul() -> str:
    return session_mod.DEFAULT_SOUL


@pytest.fixture(scope="module", params=["task_discipline"])
def rules(request) -> str:
    if request.param == "task_discipline":
        return _rules()
    return _soul()


def test_soul_allows_long_deliverables_when_asked(rules: str) -> None:
    assert "LONG DELIVERABLES ARE ALLOWED" in rules
    assert "NEVER replace" in rules


def test_soul_forbids_closing_with_an_offer(rules: str) -> None:
    assert "NEVER END WITH AN OFFER" in rules
    assert "Хочешь, я сделаю" in rules


def test_soul_requires_reporting_tool_failures(rules: str) -> None:
    assert "TOOL FAILURES" in rules
    assert "silently pivot" in rules


def test_soul_carries_tg_machine_facts(rules: str) -> None:
    assert "THIS MACHINE" in rules
    assert "Python 3.11" in rules
    assert "127.0.0.1:10808" in rules
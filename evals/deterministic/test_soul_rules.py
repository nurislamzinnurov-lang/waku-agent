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


def test_soul_has_no_such_word_as_no(rules: str) -> None:
    """The user's iron demand: a legitimate request ALWAYS has a workaround —
    dead key, blocked route, failed tool — only illegal/directly harmful
    requests may be refused. GORD must never answer 'не могу'."""

    assert "NO SUCH WORD AS" in rules
    assert "workaround" in rules
    assert "NEVER answer" in rules
    assert "не могу" in rules


def test_soul_executive_mode(rules: str) -> None:
    """The boss's order is executed without hesitation: no 'уверен?', no
    stalling for approval of the obvious; ambiguity is resolved by the most
    reasonable interpretation, and the assumption is reported."""

    assert "EXECUTIVE MODE" in rules
    assert "without hesitation" in rules
    assert "уверен?" in rules


def test_soul_memory_on_disk(rules: str) -> None:
    """Progress and decisions go to FILES, not the chat: a crash or context
    loss must not lose the work (the .opencode/memory.md discipline)."""

    assert "MEMORY ON DISK" in rules
    assert "SOUL.md" in rules
    assert "checkpoint" in rules


def test_soul_fresh_eyes_memory_is_not_proof(rules: str) -> None:
    """GAUNTLET finding #2 (2026-08-24): after a past success GORD answered
    a fresh identical request with 'всё уже готово' and did nothing — the
    memory of the win poisoned the new session. Memories are background;
    done is only real when artifacts verify on disk NOW."""

    assert "FRESH EYES" in rules
    assert "not proof" in rules
    assert "уже готово" in rules


def test_soul_one_chat_one_job(rules: str) -> None:
    """GAUNTLET finding #1 (2026-08-24): parallel sessions leaked into each
    other — GORD answered one session's task with another session's content
    and adopted tasks from memory/task-list noise. Work stays scoped to THIS
    conversation; resume continues THIS chat's job."""

    assert "ONE CHAT, ONE JOB" in rules
    assert "OTHER sessions" in rules


def test_soul_servers_never_foreground(rules: str) -> None:
    """User case 24.08 evening: `python webui.py` ran FOREGROUND and burned a
    600s run_command timeout while the chat looked frozen ("лагает/завис").
    Servers/watchers go DETACHED + log file + short polling."""

    assert "SERVERS & LONG PROCESSES" in rules
    assert "DETACHED" in rules

def test_soul_current_question_first_no_stale_status() -> None:
    """User case 26.08: asked about TikTok partner networks, GORD opened the
    reply with a status report of the PAUSED InboxPulse warmup ("разберу по
    порядку"). The current question comes first; old topics stay silent
    unless asked or directly blocking."""
    d = _rules()
    assert "CURRENT QUESTION FIRST" in d
    assert "paused" in d.lower()

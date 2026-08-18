"""Personality layer (ported from opencode): PERSONALITY.md injection,
GORD_MEMORY.md chronicle, and the ask_user question round-trip."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from waku.ops import ask as ask_store
from waku.ops import persona
from waku.runtime.session import Session

from evals.helpers import ScriptedClient, make_waku, response, text_block


@pytest.fixture
def home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    return home


# ------------------------------------------------------- PERSONALITY.md


def test_personality_file_created(home: Path):
    p = home / "PERSONALITY.md"
    assert not p.exists()
    text = persona.load_personality(home)
    assert p.exists()
    assert "ДЕЛАЙ, НЕ РАССУЖДАЙ" in text


def test_personality_editable(home: Path):
    p = home / "PERSONALITY.md"
    persona.load_personality(home)
    p.write_text("Мой новый голос: отвечай стихами.\n", encoding="utf-8")
    assert persona.load_personality(home) == "Мой новый голос: отвечай стихами.\n"


def test_personality_injected_into_system_prompt(home: Path):
    settings_overrides = {"api_key": "offline"}
    settings = _settings(home)
    sess = Session(settings)
    system = sess.build_system("привет")
    assert "ДЕЛАЙ, НЕ РАССУЖДАЙ" in system


def _settings(home: Path):
    from waku.config import Settings
    return Settings(home=home, api_key="offline", apple_calendar=False, google_calendar=False)


# ------------------------------------------------------- GORD_MEMORY.md


def test_log_turn_appends(home: Path):
    persona.log_turn(home, "s1", "почини роутер", "Готово: роутер работает", tools=[])
    text = (home / "GORD_MEMORY.md").read_text(encoding="utf-8")
    assert "s1" in text
    assert "почини роутер" in text
    assert "Готово: роутер работает" in text


def test_log_turn_tools_listed(home: Path):
    persona.log_turn(home, "s1", "сделай", "ок",
                     tools=[{"tool": "run_command"}, {"tool": "search_web"}])
    text = (home / "GORD_MEMORY.md").read_text(encoding="utf-8")
    assert "run_command" in text and "search_web" in text


def test_memory_tail_capped(home: Path):
    big = "x" * 40_000
    persona.log_turn(home, "s1", big, "y", tools=[])
    tail = persona.memory_tail(home)
    assert len(tail) <= 10_000
    assert tail.endswith("y") or "y" in tail


def test_respond_logs_chronicle(home: Path):
    client = ScriptedClient([response([text_block("готово")])])
    waku = make_waku(home, client=client, history_turns=3)
    result = waku.respond("сделай мне кофе", source="test")
    assert result.reply == "готово"
    text = (home / "GORD_MEMORY.md").read_text(encoding="utf-8")
    assert "сделай мне кофе" in text
    assert "готово" in text


# ------------------------------------------------------- ask_user


def test_ask_save_and_pending(home: Path):
    msg = ask_store.save(home, "какой стек?", ["Python", "JS"])
    assert "сохранён" in msg
    data = ask_store.load(home)
    assert data["status"] == "pending"
    assert data["question"] == "какой стек?"
    assert data["options"] == ["Python", "JS"]


def test_ask_no_duplicate_pending(home: Path):
    ask_store.save(home, "вопрос 1")
    msg = ask_store.save(home, "вопрос 2")
    assert "дождись ответа" in msg
    assert ask_store.load(home)["question"] == "вопрос 1"


def test_ask_answer_and_consume(home: Path):
    ask_store.save(home, "какой стек?", ["Python"])
    data = ask_store.load(home)
    assert ask_store.answer(home, data["id"], "Python")
    assert ask_store.answer(home, data["id"], "снова") is False  # уже answered

    block = ask_store.prompt_block(home)
    assert "Python" in block
    assert ask_store.load(home)["consumed"] is True
    # второй инжект уже пуст — ответ пришёл ровно один раз
    assert ask_store.prompt_block(home) == ""


def test_ask_pending_block_in_struct(home: Path):
    ask_store.save(home, "какой стек?")
    block = ask_store.prompt_block(home)
    assert "ВОПРОС ЮЗЕРУ" in block
    assert "не отвечай за юзера" in block


def test_ask_answer_injected_into_system_prompt(home: Path):
    ask_store.save(home, "продолжать?")
    data = ask_store.load(home)
    ask_store.answer(home, data["id"], "да, продолжай")
    sess = Session(_settings(home))
    system = sess.build_system("продолжай")
    assert "да, продолжай" in system
    assert ask_store.load(home)["consumed"] is True


def test_ask_tool_registered(home: Path):
    from waku.tools import build_registry
    settings = _settings(home)
    registry = build_registry(None, settings)
    schema = next(t for t in registry.schemas() if t["name"] == "ask_user")
    assert "question" in schema["input_schema"]["required"]
    out = registry.execute("ask_user", {"question": "ты тут?"})
    assert "сохранён" in out
    assert ask_store.load(home)["status"] == "pending"

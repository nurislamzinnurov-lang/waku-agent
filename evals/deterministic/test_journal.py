"""DETERMINISTIC EVAL — the tool journal + session goal that fix GORD's
confabulation and lost-request bugs:

1. Every tool execution appends to .waku/journal/<session_id>.jsonl.
2. build_system() injects the journal tail and the session goal into the
   system prompt (which is never compacted), so a resumed model answers from
   facts on disk — not from a plausible-sounding story.
3. The goal ("сделай мне курс") survives even when the loop's context
   window rolls past it.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from evals.helpers import make_waku, response, text_block, tool_block
from waku.ops import journal


def _reg_search():
    from waku.tools.registry import Tool, ToolRegistry

    reg = ToolRegistry()
    reg.register(Tool("search", "поиск", {"type": "object",
                                          "properties": {"q": {"type": "string"}},
                                          "required": ["q"]},
                      lambda q="": f"результаты по {q}"))
    return reg


def test_journal_appends_and_reads_tail(tmp_path):
    journal.append(tmp_path, "s1", "file_read", {"path": "a.py"}, "содержимое файла")
    journal.append(tmp_path, "s1", "run_command", {"cmd": "ls"}, "список файлов\nдлинный вывод")
    journal.append(tmp_path, "other", "search", {"q": "x"}, "y")

    text = journal.tail(tmp_path, "s1")
    assert "- file_read(" in text and "содержимое файла" in text
    assert "run_command" in text
    assert "поиск" not in text  # другой сессии не видно

    text2 = journal.tail(tmp_path, "other")
    assert "search" in text2 and "file_read" not in text2


def test_journal_survives_restart(tmp_path):
    # журнал — это файл: переживает перезапуск процесса и сжатие контекста
    journal.append(tmp_path, "s1", "save_note", {"text": "важный факт"}, "saved")
    text = journal.tail(tmp_path, "s1")
    assert "важный факт" in text


def test_build_system_injects_goal_and_journal(tmp_path):
    home = tmp_path / "w"
    waku = make_waku(home, client=SimpleNamespace(
        messages=SimpleNamespace(create=lambda **kw: response([text_block("ok")]))))
    waku.session.start_new("s-goal")
    waku.session.add_exchange("сделай мне курс из всего собранного", "понял")
    journal.append(home, "s-goal", "file_read", {"path": "config.py"}, "строка 1")

    system = waku.session.build_system("продолжай")
    assert "ЦЕЛЬ ЭТОЙ СЕССИИ" in system
    assert "сделай мне курс" in system
    assert "ЖУРНАЛ ТВОИХ ДЕЙСТВИЙ" in system
    assert "file_read" in system


def test_goal_comes_from_chat_log_not_working_memory(tmp_path):
    """Цель достаётся из chat_log: даже когда рабочий window уехал далеко вперёд
    (история сессии > history_turns), исходный запрос остаётся в системном
    промпте каждого хода."""
    home = tmp_path / "w"
    waku = make_waku(home, client=SimpleNamespace(
        messages=SimpleNamespace(create=lambda **kw: response([text_block("ok")]))))
    waku.session.start_new("s-long")
    waku.session.add_exchange("курс из всего собранного", "а")
    for i in range(20):  # window прокатился далеко
        waku.session.add_exchange(f"продолжение {i}", "б")

    system = waku.session.build_system("продолжай")
    assert "курс из всего собранного" in system


def test_respond_writes_journal_for_each_tool(tmp_path):
    home = tmp_path / "w"

    script = [
        response([tool_block("search", {"q": "test"})]),
        response([text_block("готово")]),
    ]

    class _Client:
        def __init__(self):
            self.messages = SimpleNamespace(stream=self._stream, create=self._create)

        def _stream(self, **kwargs):
            raise RuntimeError("never")

        def _create(self, **kwargs):
            return script.pop(0)

    waku = make_waku(home, client=_Client())
    waku.tools = _reg_search()
    waku.session.start_new("s-tool")
    out = waku.respond("найди test", source="eval")

    assert out.reply == "готово"
    text = journal.tail(home, "s-tool")
    assert "search" in text and "test" in text


def test_first_user_message_returns_goal(tmp_path):
    home = tmp_path / "w"
    waku = make_waku(home, client=SimpleNamespace(
        messages=SimpleNamespace(create=lambda **kw: response([text_block("ok")]))))
    waku.session.start_new("s-f")
    assert waku.memory.first_user_message("s-f") == ""
    waku.memory.log_chat("первый запрос", "ответ", session_id="s-f")
    assert waku.memory.first_user_message("s-f") == "первый запрос"
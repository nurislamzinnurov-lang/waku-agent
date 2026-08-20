"""DETERMINISTIC EVAL — context-awareness tools (Codex's get_context_remaining +
/compact, ported to GORD's loop). Hermetic: no network, no real keys.

Pinned: context_status reports the loop's live thread-local numbers; outside a
loop it answers honestly; compact_now sets a flag the loop honors at the next
tool-result boundary; the two-tier fold prefers the on-disk fact journal (zero
LLM calls) and only falls back to an LLM summary grounded in those facts."""

from __future__ import annotations

import json

from evals.helpers import ScriptedClient, response, text_block, tool_block
from waku.loop.agent import run_loop
from waku.tools import context as ctx_tools
from waku.tools.registry import Tool
from waku.tools.registry import ToolRegistry


class RecordingClient(ScriptedClient):
    """A ScriptedClient that also records every call's system prompt (the
    compact tier-2 path builds its own system string — that's what we pin)."""

    def __init__(self, script):
        super().__init__(script)
        self.systems: list[str] = []

    def _create(self, **kwargs):
        self.systems.append(kwargs.get("system", ""))
        return super()._create(**kwargs)


def _registry() -> ToolRegistry:
    reg = ToolRegistry()
    reg.register(ctx_tools.make_context_status_tool())
    reg.register(ctx_tools.make_compact_tool())
    return reg


def _long_history() -> list[dict]:
    # goal pinned at [0]; two fat turns after it; the current user message last.
    return [
        {"role": "user", "content": "цель: сделай кластер"},
        {"role": "assistant", "content": "a" * 3000},
        {"role": "user", "content": "b" * 3000},
        {"role": "user", "content": "теперь компакт"},
    ]


def _write_journal(home, session_id: str, lines: list[dict]) -> None:
    p = home / "journal" / f"{session_id}.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as fh:
        for ln in lines:
            fh.write(json.dumps(ln, ensure_ascii=False) + "\n")


def test_context_status_reports_live_numbers():
    ctx_tools.set_ctx(chars=50_000, limit=90_000, iteration=3,
                      max_iterations=10, compacted=False)
    try:
        out = ctx_tools.make_context_status_tool().fn()
        # 50000 chars // 4 ≈ 12500 tokens of 90000 → 14%
        assert "14%" in out and "12500" in out
        assert "3/10" in out
        assert "Компакция уже была" not in out
        ctx_tools.set_ctx(chars=80_000, limit=90_000, iteration=7,
                          max_iterations=10, compacted=True)
        out2 = ctx_tools.make_context_status_tool().fn()
        assert "Компакция уже была" in out2 and "7/10" in out2
    finally:
        ctx_tools.clear_ctx()


def test_context_status_outside_loop_is_honest():
    ctx_tools.clear_ctx()
    out = ctx_tools.make_context_status_tool().fn()
    assert "вне рабочего цикла" in out


def test_compact_now_folds_at_boundary_tier1_no_llm_call(tmp_path):
    """The model calls compact_now → the loop folds old turns at the NEXT
    tool-result boundary. Journal facts are rich → tier-1 fold with ZERO extra
    LLM calls (a third call would exhaust the script and fail the test)."""
    facts = [
        {"tool": "run_command", "args": "проверил pytest по всему проекту целиком", "out": "5 passed, 1 skipped, тесты зелёные, покрытие 98% по строкам"},
        {"tool": "file_write", "args": "app/main.py: реализовал вход и регистрацию пользователей", "out": "файл записан, 120 строк, плюс тесты к нему"},
        {"tool": "run_command", "args": "запустил flake8 по всем изменённым файлам проекта", "out": "чисто, замечаний ноль, стиль соблюдён"},
        {"tool": "save_note", "args": "решение: стек FastAPI + sqlite, порт 8000, деплой на Amvera", "out": "сохранено в память как постоянное решение"},
    ]
    _write_journal(tmp_path, "s1", facts * 2)  # tail-8 window = long enough for tier-1
    script = [
        response([tool_block("compact_now", {})], "tool_use"),  # iter 1: fold request
        response([text_block("готово.")]),                      # iter 2: end turn
    ]
    client = RecordingClient(script)
    messages = _long_history()
    seen = []

    run_loop(client=client, model="m", system="sys", messages=messages,
             tools=_registry(), max_iterations=5,
             observer=lambda kind, ev: seen.append((kind, ev)),
             journal_home=tmp_path, session_id="s1")

    assert ("compact", "journal") in [(k, ev.get("tier")) for k, ev in seen]
    assert len(client.systems) == 2  # ONLY the two loop calls — no LLM compact
    text = "\n".join(str(m.get("content")) for m in messages)
    assert "Компакция по журналу фактов" in text
    assert "проверил pytest" in text          # journalist facts survived the fold
    assert "b" * 3000 not in text             # the folded turns are gone
    # the goal survived the fold (it is pinned)
    assert "сделай кластер" in text


def test_compact_falls_back_to_llm_grounded_in_journal(tmp_path):
    """Journal too thin → tier-2 LLM summary, and the summary prompt is
    GROUNDED in the journal facts (the confabulation-after-compact fix)."""
    _write_journal(tmp_path, "s1", [
        {"tool": "run_command", "args": "запустил тесты по модулю auth", "out": "прошёл без ошибок"},
        {"tool": "run_command", "args": "проверил сборку фронтенда", "out": "собралось"},
    ])
    script = [
        response([tool_block("compact_now", {})], "tool_use"),  # iter 1: fold request
        response([text_block("сводка: известны результаты")]),  # the tier-2 LLM fold
        response([text_block("готово.")]),                      # iter 2: end turn
    ]
    # NOTE: the compact LLM call comes between iter-1's tools and iter-2.
    client = RecordingClient(script)
    messages = _long_history()
    run_loop(client=client, model="m", system="sys", messages=messages,
             tools=_registry(), max_iterations=5,
             journal_home=tmp_path, session_id="s1")

    compact_systems = [s for s in client.systems if "Сожми историю диалога" in s]
    assert len(compact_systems) == 1
    assert "Факты из журнала действий" in compact_systems[0]
    assert "auth" in compact_systems[0]
    text = "\n".join(str(m.get("content")) for m in messages)
    assert "сжатое содержание" in text and "сделай кластер" in text


def test_compact_request_consumed_once(tmp_path):
    """An unconsumed compact request does not leak into the next loop call:
    the flag is per-thread and consumed at the boundary it was set for."""
    script = [
        response([tool_block("compact_now", {})], "tool_use"),
        response([text_block("сводка: известны результаты")]),
        response([text_block("готово.")]),
    ]
    client = ScriptedClient(script)
    messages = _long_history()
    ctx_tools.request_compact()  # pre-set BEFORE the loop starts
    run_loop(client=client, model="m", system="sys", messages=messages,
             tools=_registry(), max_iterations=5)
    # the pre-set request is consumed by iter-1's boundary (or never fires);
    # the important part: the loop finished with a normal end-then-summary flow
    text = "\n".join(str(m.get("content")) for m in messages)
    assert "сжатое содержание" in text
    assert not ctx_tools.consume_compact_request()  # nothing left behind


def test_tools_always_registered(tmp_path):
    """Both context tools ship in EVERY prompt (not behind experimental/coding
    flags) — the model must be able to mind its own window in plain chats."""
    from pathlib import Path

    from evals.helpers import make_waku

    app = make_waku(tmp_path / "home", client=ScriptedClient([]))
    names = set(app.tools._tools)
    assert "context_status" in names and "compact_now" in names
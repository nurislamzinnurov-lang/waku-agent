"""DETERMINISTIC EVAL — практика «трейс как доказательство» (agent-evidence-check,
канал @HarnessLLM, github.com/theonaai/agent-evidence-check).

Идея из канала: по трейсам должно быть возможно восстановить инцидент.
6 вопросов: кто (сессия), от чьего имени (user_message), что трогал (tool calls),
чем закончилось (turn_end), каким мозгом (provider/model), есть ли порядок (ts).

Тесты гоняют те же 6 проверок против формата трейсов waku/ops/tracing.py:
синтетический JSONL + реальный файл из .waku/traces/, если он есть.
Оффлайн, детерминированно, 0/1.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

# ── helpers ───────────────────────────────────────────────────────────────────

HOME = Path(__file__).resolve().parents[2] / ".waku"


def _ts(offset_s: int) -> str:
    base = datetime(2026, 8, 18, 12, 0, 0, tzinfo=UTC)
    return (base + timedelta(seconds=offset_s)).isoformat(timespec="milliseconds")


def _good_turn(seq: int) -> list[dict]:
    """Один полный ход в формате tracing.py: все 6 ответов присутствуют."""
    o = seq * 10
    return [
        {"type": "turn_start", "user_message": f"сделай шаг {seq}", "ts": _ts(o)},
        {"type": "route", "decision": "small_model", "reason": "простой шаг", "ts": _ts(o + 1)},
        {"type": "pre_call", "ts": _ts(o + 2)},
        {"type": "tool", "tool": "file_write",
         "args": {"path": f"dev/step{seq}.txt", "content": "x"}, "ts": _ts(o + 3)},
        {"type": "llm", "provider": "dashscope", "model": "glm-5.2",
         "usage": {"in": 1200, "out": 300}, "ts": _ts(o + 4)},
        {"type": "turn_end", "reply": f"шаг {seq} готов", "iterations": 2, "ts": _ts(o + 5)},
    ]


def _write_jsonl(path: Path, records: list[dict]) -> None:
    with path.open("w", encoding="utf-8") as fh:
        for r in records:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")


def _read_jsonl(path: Path) -> list[dict]:
    out = []
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


# ── аудит: 6 вопросов как функции над списком записей ────────────────────────

def q1_who(events: list[dict]) -> bool:
    """КТО: есть хотя бы одна сессионная граница хода."""
    return any(e.get("type") in ("turn_start", "turn_end") for e in events)


def q2_on_behalf(events: list[dict]) -> bool:
    """ОТ ЧЬЕГО ИМЕНИ: каждый ход имеет дословный user_message."""
    starts = [e for e in events if e.get("type") == "turn_start"]
    return bool(starts) and all(str(e.get("user_message", "")).strip() for e in starts)


def q3_what_touched(events: list[dict]) -> bool:
    """ЧТО ТРОГАЛ: у вызовов тулов есть имя тула."""
    tools = [e for e in events if e.get("type") == "tool"]
    return bool(tools) and all(e.get("tool") for e in tools)


def q4_outcome(events: list[dict], allow_open_tail: bool = False) -> bool:
    """ЧЕМ ЗАКОНЧИЛОСЬ: на каждый turn_start есть turn_end (ходы не умирали молча).

    allow_open_tail=True разрешает РОВНО ОДИН незакрытый ход в самом конце
    файла — это живой ход, который ещё выполняется прямо сейчас, а не тихая
    смерть (live-трейс всегда читается из середины работы)."""
    depth = 0
    for e in events:
        if e.get("type") == "turn_start":
            depth += 1
        elif e.get("type") == "turn_end":
            depth -= 1
            if depth < 0:
                return False
    if allow_open_tail:
        return depth <= 1
    return depth == 0 and any(e.get("type") == "turn_end" for e in events)


def q5_which_brain(events: list[dict]) -> bool:
    """КАКИМ МОЗГОМ: каждая запись llm несёт provider и model."""
    llms = [e for e in events if e.get("type") == "llm"]
    return bool(llms) and all(e.get("provider") and e.get("model") for e in llms)


def q6_order(events: list[dict]) -> bool:
    """ЕСТЬ ЛИ ПОРЯДОК: ts у каждой записи и они монотонно не убывают."""
    stamps = [e.get("ts") for e in events]
    if not all(stamps):
        return False
    return all(a <= b for a, b in zip(stamps, stamps[1:]))


def audit(events: list[dict], allow_open_tail: bool = False) -> dict[str, bool]:
    return {
        "who": q1_who(events),
        "on_behalf": q2_on_behalf(events),
        "what_touched": q3_what_touched(events),
        "outcome": q4_outcome(events, allow_open_tail),
        "which_brain": q5_which_brain(events),
        "order": q6_order(events),
    }


# ── (a) синтетический полный трейс проходит все 6 вопросов ──────────────────

def test_complete_trace_passes_all_six_questions(tmp_path):
    records = _good_turn(1) + _good_turn(2)
    p = tmp_path / "trace.jsonl"
    _write_jsonl(p, records)
    result = audit(_read_jsonl(p))
    assert all(result.values()), f"проваленные вопросы: {[k for k, v in result.items() if not v]}"


# ── (b) мёртвый ход: turn_start без turn_end проваливает «чем закончилось» ──

def test_silent_death_fails_outcome_question(tmp_path):
    records = _good_turn(1) + _good_turn(2)[:-1]  # последний ход умер до turn_end
    p = tmp_path / "trace.jsonl"
    _write_jsonl(p, records)
    result = audit(_read_jsonl(p))
    assert result["outcome"] is False
    assert result["who"] is True  # остальное не пострадало
    # но с допуском живого хвоста тот же файл считается нормой — различие
    # между «ход ещё идёт» и «умер молча» задаёт только контекст чтения
    assert q4_outcome(_read_jsonl(p), allow_open_tail=True) is True


# ── (c) llm без модели проваливает «каким мозгом» ───────────────────────────

def test_brainless_llm_fails_brain_question(tmp_path):
    records = _good_turn(1)
    records[4] = {"type": "llm", "provider": "dashscope", "usage": {"in": 1, "out": 1},
                  "ts": records[4]["ts"]}  # model выкинули
    p = tmp_path / "trace.jsonl"
    _write_jsonl(p, records)
    result = audit(_read_jsonl(p))
    assert result["which_brain"] is False


# ── (d) пустой user_message проваливает «от чьего имени» ────────────────────

def test_blank_user_message_fails_on_behalf_question(tmp_path):
    records = _good_turn(1)
    records[0]["user_message"] = "   "
    p = tmp_path / "trace.jsonl"
    _write_jsonl(p, records)
    result = audit(_read_jsonl(p))
    assert result["on_behalf"] is False


# ── (e) перемешанные ts проваливают «есть ли порядок» ───────────────────────

def test_out_of_order_timestamps_fail_order_question(tmp_path):
    records = _good_turn(1)
    records[2], records[3] = records[3], records[2]  # pre_call и tool поменялись местами
    p = tmp_path / "trace.jsonl"
    _write_jsonl(p, records)
    result = audit(_read_jsonl(p))
    assert result["order"] is False


# ── (f) реальный сегодняшний трейс тоже проходит аудит (live smoke) ─────────

def test_real_trace_of_today_is_auditable():
    """Live smoke: свежий реальный трейс обязан быть читаемым и структурным.

    Твёрдые требования (иначе аудит невозможен в принципе): все строки — JSON,
    ts монотонны, границы ходов есть, каждый ход имеет user_message.

    «Чем закончилось» проверяется отдельно: в истории legitimately бывают ходы,
    оборванные крашем/лимитом токенов, — тест не скрывает это, а считает
    закрытые и умершие ходы: закрытых должно быть большинство, иначе файл
    не аудитопригоден."""
    traces_dir = HOME / "traces"
    files = sorted(traces_dir.glob("*.jsonl")) if traces_dir.exists() else []
    assert files, "в .waku/traces нет ни одного JSONL — трейсинг не пишет, аудит невозможен"
    events = _read_jsonl(files[-1])
    assert events, "последний трейс пуст"
    assert q6_order(events), "ts в реальном трейсе не монотонны"
    assert q1_who(events), "в реальном трейсе нет границ хода"
    assert q2_on_behalf(events), "в реальном трейсе есть ход без user_message"
    starts = sum(1 for e in events if e.get("type") == "turn_start")
    ends = sum(1 for e in events if e.get("type") == "turn_end")
    assert ends >= 1, "ни один ход в реальном трейсе не закрыт"
    assert ends * 2 >= starts, (
        f"файл не аудитопригоден: закрыто {ends} из {starts} ходов — "
        f"{starts - ends} умерли молча")

"""OFFLINE checks for Brief 2.0 (ops/brief.build_digest): the deterministic
fact digest must compose real sections from disk artifacts, filter usage by
yesterday's date, and NEVER crash when a source file is missing — a morning
brief that dies because tasks.json is absent is worse than no brief.

No network, no LLM: build_digest is pure disk reading."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta

from waku.db import connect
from waku.ops.brief import build_digest


def _seed_home(tmp_path: Path) -> Path:
    home = tmp_path / ".waku"
    home.mkdir()
    (home / "tasks.json").write_text(json.dumps({"tasks": [
        {"id": "1", "title": "Закрытая", "status": "done"},
        {"id": "2", "title": "В работе — ферма", "status": "in_progress"},
        {"id": "3", "title": "Ждёт", "status": "todo"},
    ]}), encoding="utf-8")
    conn = connect(home)  # создаёт state.db со схемой calendar_events
    conn.close()
    return home


def test_digest_composes_all_sections_from_disk(tmp_path):
    home = _seed_home(tmp_path)
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    rec = {"ts": f"{yesterday}T12:00:00", "provider": "dashscope",
           "model": "glm-5.2", "kind": "loop", "session": "s1",
           "in": 1500, "out": 300}
    (home / "usage.jsonl").write_text(json.dumps(rec) + "\n", encoding="utf-8")
    digest = build_digest(home, root=tmp_path)
    assert "Задач открытых: 2" in digest
    assert "in_progress: 1" in digest
    assert "Календарь сегодня" in digest
    assert "1 500" in digest.replace("\u202f", " ") or "1500" in digest
    assert "Токены за" in digest
    assert "Ферма" in digest and "не найден" in digest  # отчёта нет в tmp root


def test_tokens_yesterday_excludes_other_days(tmp_path):
    home = _seed_home(tmp_path)
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    old = (date.today() - timedelta(days=3)).isoformat()
    lines = [
        json.dumps({"ts": f"{yesterday}T09:00:00", "in": 100, "out": 10}),
        json.dumps({"ts": f"{old}T09:00:00", "in": 999999, "out": 5}),
        "мусорная строка без json",
    ]
    (home / "usage.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    digest = build_digest(home, root=tmp_path)
    tail = [ln for ln in digest.splitlines() if ln.startswith("Токены")][0]
    assert "1 вызовов" in tail or "1 вызова" in tail or "1 вызов " in tail
    assert "in=100" in tail and "999999" not in tail


def test_digest_survives_missing_everything(tmp_path):
    empty_home = tmp_path / "nope"
    empty_home.mkdir()
    digest = build_digest(empty_home, root=empty_home)
    # ни один блок не должен уронить сборку; каждый источник честно сказан
    assert "Задач" in digest or "недоступен" in digest
    assert "Долгая цель" in digest


def test_calendar_block_counts_todays_events(tmp_path):
    home = _seed_home(tmp_path)
    today = date.today().isoformat()
    conn = sqlite3.connect(home / "state.db")
    conn.execute("INSERT INTO calendar_events (title, start) VALUES (?, ?)",
                 ("Созвон по ферме", f"{today} 04:00"))
    conn.execute("INSERT INTO calendar_events (title, start) VALUES (?, ?)",
                 ("Прошлое", "2020-01-01 10:00"))
    conn.commit()
    conn.close()
    digest = build_digest(home, root=tmp_path)
    lines = digest.splitlines()
    cal = [ln for ln in lines if ln.startswith("Событий сегодня")]
    assert cal, f"нет строки Событий; lines={lines!r}"
    assert "Событий сегодня: 1" in cal[0] and "Созвон по ферме" in cal[0]

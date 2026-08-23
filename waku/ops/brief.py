"""`python -m waku brief` — утренний брифинг владельца (Brief 2.0).

Двухслойный: СНАЧАЛА детерминированный дайджест фактов (build_digest —
без сети и без LLM: задачи, календарь, токены за вчера, ферма, аудит,
долгая цель), затем этот дайджест идёт в промпт хода — модель превращает
его в короткий фокус-план дня. Результат пишется в outbox.

Cron it for a daily greeting:
    30 7 * * *  cd ~/waku-agent && make brief
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

from rich.console import Console

from waku.app import Waku

ROOT = Path(__file__).resolve().parents[2]


def _clip(text: str, limit: int = 300) -> str:
    text = " ".join((text or "").split())
    return text[:limit] + ("…" if len(text) > limit else "")


def _tasks_block(home: Path) -> str:
    data = json.loads((home / "tasks.json").read_text(encoding="utf-8"))
    tasks = data.get("tasks", []) if isinstance(data, dict) else data
    open_tasks = [t for t in tasks if t.get("status") != "done"]
    in_prog = [t for t in open_tasks if t.get("status") == "in_progress"]
    lines = [f"Задач открытых: {len(open_tasks)} (in_progress: {len(in_prog)})"]
    for t in (in_prog + open_tasks)[:3]:
        lines.append(f"- #{t.get('id')} [{t.get('status')}] {_clip(t.get('title', ''), 90)}")
    return "\n".join(lines)


def _calendar_block(home: Path) -> str:
    today = date.today().isoformat()
    conn = sqlite3.connect(home / "state.db")
    try:
        rows = conn.execute(
            "SELECT title, start FROM calendar_events WHERE start LIKE ? ORDER BY start",
            (today + "%",)).fetchall()
    finally:
        conn.close()
    if not rows:
        return "Календарь сегодня: пусто."
    head = ", ".join(f"{(r[1] or '')[11:16]} {r[0]}".strip() for r in rows[:4])
    return f"Событий сегодня: {len(rows)}. {head}"


def _tokens_yesterday_block(home: Path) -> str:
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    fin = tout = calls = 0
    path = home / "usage.jsonl"
    if not path.exists():
        return "Токены вчера: данных нет."
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        try:
            rec = json.loads(line)
        except Exception:
            continue
        if str(rec.get("ts", "")).startswith(yesterday):
            calls += 1
            fin += int(rec.get("in", 0) or 0)
            tout += int(rec.get("out", 0) or 0)
    return f"Токены за {yesterday}: {calls} вызовов, in={fin:,} out={tout:,}".replace(",", " ")


def _farm_block(root: Path) -> str:
    report = root / "dev" / "fresh_analysis_report.txt"
    if not report.exists():
        return "Ферма: отчёт dev/fresh_analysis_report.txt не найден."
    head = [ln for ln in report.read_text(encoding="utf-8", errors="ignore").splitlines()
            if ln.strip()][:2]
    return "Ферма (последний анализ): " + (_clip(" ".join(head), 260) or "пусто")


def _audit_block(root: Path) -> str:
    guide = root / ".waku" / "AUDIT_SPRAVOCHNIK.md"
    if not guide.exists():
        return "Аудит проектов: справочник не найден."
    for ln in guide.read_text(encoding="utf-8", errors="ignore").splitlines():
        s = ln.strip()
        if s.startswith("#") and not s.startswith("##"):
            continue
        if s.startswith("##"):
            return f"Аудит проектов: раздел «{s.lstrip('# ')}» — см. AUDIT_SPRAVOCHNIK.md"
    return "Аудит проектов: см. AUDIT_SPRAVOCHNIK.md"


def _goal_block(home: Path) -> str:
    lr = home / "longrun.json"
    if not lr.exists():
        return "Долгая цель: не заведена (`waku goal`)."
    try:
        data = json.loads(lr.read_text(encoding="utf-8"))
        goal = _clip(str(data.get("goal", "")), 140)
        done = len(data.get("done", []) or [])
        plan = len(data.get("plan", []) or [])
        return f"Долгая цель: {goal} (готово {done}/{plan})"
    except Exception:
        return "Долгая цель: файл longrun.json повреждён."


def build_digest(home: Path | None = None, root: Path | None = None) -> str:
    """Детерминированный дайджест для брифа: только факты с диска, без LLM."""
    home = home or Path(".waku")
    root = root or ROOT
    blocks = []
    for fn in (_tasks_block, _calendar_block, _tokens_yesterday_block):
        try:
            blocks.append(fn(home))
        except Exception as exc:
            blocks.append(f"(блок {fn.__name__} недоступен: {type(exc).__name__})")
    for fn in (_farm_block, _audit_block, _goal_block):
        try:
            blocks.append(fn(root))
        except Exception as exc:
            blocks.append(f"(блок {fn.__name__} недоступен: {type(exc).__name__})")
    return "\n".join(blocks)


PROMPT = """Собери мой утренний бриф на сегодня. Ниже ДАЙДЖЕСТ ФАКТОВ из моих
файлов — используй ТОЛЬКО его и память проекта, ничего не выдумывай.
Формат: 1) фокус дня (одно дело, самое важное для цели), 2) сроки/событ�я
сегодня, 3) что я просил не забыть (правила из дайджеста), 4) одна строка
«запасной ход», если главное дело упрётся. Максимум 8 предложений, прозой.

ДАЙДЖЕСТ:
{digest}
"""


def main() -> None:
    console = Console()
    waku = Waku()
    digest = build_digest(waku.settings.home)
    result = waku.respond(PROMPT.format(digest=digest), source="brief")
    console.print(result.reply)
    out = waku.settings.home / "outbox" / f"brief-{date.today().isoformat()}.txt"
    out.write_text(result.reply + "\n\n--- дайджест ---\n" + digest + "\n",
                   encoding="utf-8")
    console.print(f"[dim]saved to {out}[/dim]")


if __name__ == "__main__":
    main()

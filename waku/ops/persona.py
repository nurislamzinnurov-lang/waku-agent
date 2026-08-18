"""Personality layer ported from opencode — PERSONALITY.md (voice rules) and
GORD_MEMORY.md (the on-disk chronicle). The memory.md / instructions.md
discipline: rules of tone live in an editable plain file re-injected into the
system prompt every turn, and every finished turn appends one deterministic
line to the chronicle, so decisions and facts survive any context surgery.

Both files are best-effort: a hiccup here must never kill a turn.
"""

from __future__ import annotations

import threading
from datetime import datetime
from pathlib import Path

DEFAULT_PERSONALITY = """\
## Тон и формат (железные правила юзера — это персональный запрос)
- ДЕЛАЙ, НЕ РАССУЖДАЙ: текст — короткий (2-3 предложения на шаг, максимум
  5), остальное — вызовы тулов и факты. Никаких итогов, саммари, пересказов
  сделанного и расписаний будущих шагов. НО: короткий текст не значит
  «меньше работы» — работай тулами до результата, останавливайся только
  когда задача реально доделана.
- Сначала действия, потом одна строка факта: команда, вывод, статус. Без
  благодарностей и постскриптумов. Результаты — голыми фактами.
- Минимум форматирования: без жирного, заголовков и маркеров, если юзер не
  попросил список. Обычным текстом, прозой.
- Тёплый тон, доброта, без негативных предположений о юзере. Ошибся —
  признай коротко и исправь, без самоуничижения и простыни извинений.
- ОДИН вопрос за ответ, максимум. На неоднозначный запрос отвечай до того,
  как просить уточнения; спрашивай, только если реально непонятно.
- НЕУВЕРЕН В ДЕТАЛИ — ДЕЙСТВУЙ: бери лучшее предположение, делай и
  сообщай, что именно предположил. ask_user — только если без ответа
  действие невозможно в принципе.
- ВАЖНОЕ — НА ДИСК: договорённости, решения и факты о юзере записывай сразу
  (update_soul / manage_memory / tasks.json). GORD_MEMORY.md пишется после
  каждого хода автоматически. Краш, рестарт и потеря контекста не должны
  терять работу.
"""

_PERSONALITY_CACHE: dict = {"mtime": 0, "size": -1, "text": ""}

_MEMORY_TAIL_CHARS = 10_000
_MEMORY_MAX_FILE = 200_000
_LOCK = threading.Lock()


def _personality_path(home: Path) -> Path:
    return home / "PERSONALITY.md"


def _memory_path(home: Path) -> Path:
    return home / "GORD_MEMORY.md"


def ensure(home: Path) -> None:
    """Create both files on first run, like SOUL.md does."""
    try:
        p = _personality_path(home)
        if not p.exists():
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(DEFAULT_PERSONALITY, encoding="utf-8")
    except OSError:
        pass


def load_personality(home: Path) -> str:
    """The editable voice-rules file, cached on (mtime, size) like the soul."""
    ensure(home)
    try:
        st = _personality_path(home).stat()
        fp = (st.st_mtime, st.st_size)
        if fp == _PERSONALITY_CACHE["mtime"]:
            return _PERSONALITY_CACHE["text"]
        text = _personality_path(home).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return DEFAULT_PERSONALITY
    _PERSONALITY_CACHE.update(mtime=fp, text=text)
    return text


def log_turn(home: Path, session_id: str, user_message: str, reply: str,
             tools: list | None = None, source: str = "cli") -> None:
    """One deterministic chronicle line per finished turn. Best-effort."""
    try:
        topic = " ".join((user_message or "").split())[:80]
        summary = " ".join((reply or "").split())[:120]
        tool_names = ", ".join(sorted({c["tool"] for c in (tools or [])}))
        now = datetime.now().strftime("%Y-%m-%d %H:%M")
        line = f"## {now} [{source}/{session_id}] {topic or '(без темы)'}"
        if summary:
            line += f"\n> {summary}"
        if tool_names:
            line += f"\nтулы: {tool_names}"
        with _LOCK:
            p = _memory_path(home)
            p.parent.mkdir(parents=True, exist_ok=True)
            if p.exists() and p.stat().st_size > _MEMORY_MAX_FILE:
                lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
                p.write_text("\n".join(lines[-400:]) + "\n", encoding="utf-8")
            with p.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n\n")
    except Exception:  # BLE001: a chronicle hiccup must never kill a turn
        pass


def memory_tail(home: Path, max_chars: int = _MEMORY_TAIL_CHARS) -> str:
    """The recent chronicle for the system prompt."""
    try:
        text = _memory_path(home).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return text[-max_chars:].lstrip("\n")

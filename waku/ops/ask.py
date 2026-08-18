"""ask_user support — one on-disk question to the user.

The model asks through the ask_user tool: .waku/ask.json gets a pending entry,
the turn ends politely, the GUI shows a modal (CLI prints the question) and the
answer lands back in the file. The next build_system() injects the answer into
the system prompt, so the resumed turn continues FROM the user's words, not
from a guess. Ported from opencode's question tool.

Thread-safe and best-effort: a corrupted file just yields "no question".
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from pathlib import Path

_LOCK = threading.Lock()
_MAX_QUESTION = 2000


def _path(home: Path) -> Path:
    return home / "ask.json"


def save(home: Path, question: str, options: list[str] | None = None) -> str:
    """Write a pending question. Refuses to overwrite an unanswered one."""
    try:
        with _LOCK:
            p = _path(home)
            data = _load_unlocked(p)
            if data and data.get("status") == "pending":
                return "уже задан вопрос — дождись ответа юзера"
            entry = {
                "id": str(uuid.uuid4())[:8],
                "ts": int(time.time()),
                "question": (question or "")[:_MAX_QUESTION],
                "options": [str(o)[:200] for o in (options or [])][:8],
                "status": "pending",
                "answer": None,
                "consumed": False,
            }
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(entry, ensure_ascii=False), encoding="utf-8")
            return "вопрос сохранён — ход завершён, жду ответа юзера"
    except Exception:  # BLE001
        return "не удалось сохранить вопрос"
    return "вопрос сохранён — ход завершён, жду ответа юзера"


def _load_unlocked(p: Path) -> dict | None:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def load(home: Path) -> dict | None:
    """The current ask.json entry (any status), or None."""
    try:
        with _LOCK:
            return _load_unlocked(_path(home))
    except Exception:  # BLE001
        return None


def answer(home: Path, ask_id: str, answer_text: str) -> bool:
    """Record the user's answer. Only for the matching pending question."""
    try:
        with _LOCK:
            p = _path(home)
            data = _load_unlocked(p)
            if not data or data.get("id") != ask_id:
                return False
            if data.get("status") != "pending":
                return False
            data["status"] = "answered"
            data["answer"] = (answer_text or "")[:_MAX_QUESTION]
            data["consumed"] = False
            p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            return True
    except Exception:  # BLE001
        return False


def prompt_block(home: Path) -> str:
    """The injected text for the system prompt. Consumes an answered question
    exactly once (returns the answer only on the first read after it arrives)."""
    try:
        with _LOCK:
            p = _path(home)
            data = _load_unlocked(p)
            if not data:
                return ""
            if data.get("status") == "pending":
                q = data.get("question", "")
                opts = data.get("options") or []
                extra = (" Варианты: " + " / ".join(opts)) if opts else ""
                return (f"\n## ВОПРОС ЮЗЕРУ (ты задал его тулом ask_user)\n{q}"
                        f"{extra}\nЗаверши ход короткой строкой «жду ответа» — "
                        f"не отвечай за юзера сам.")
            if data.get("status") == "answered" and not data.get("consumed"):
                data["consumed"] = True
                p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
                return (f"\n## ОТВЕТ ЮЗЕРА НА ТВОЙ ВОПРОС\nВопрос: {data.get('question', '')}"
                        f"\nОтвет: {data.get('answer', '')}\nПродолжай работу с учётом ответа.")
            return ""
    except Exception:  # BLE001
        return ""

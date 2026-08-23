"""Per-session tool journal — what GORD actually did, on disk.

The context window is bounded and old tool results get squeezed and compacted
away; a resumed model then has NO record of its own actions and confabulates
("я всё исправил") instead of reporting facts. The journal is the antidote
(the AGENTS.md / memory.md discipline, ported): every tool call appends one
line to .waku/journal/<session_id>.jsonl, and build_system() re-injects the
tail into the system prompt of every turn. The system prompt is never
compacted, so the facts survive any context surgery.
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path

_LOCK = threading.Lock()
_TAIL = 25
_MAX_ENTRY = 300
_MAX_FILE = 200_000


def _path(home: Path, session_id: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", session_id or "default")
    return home / "journal" / f"{safe}.jsonl"


def append(home: Path, session_id: str, tool: str, args: dict, output: str) -> None:
    """Append one tool execution. Best-effort: never raise."""
    try:
        line = json.dumps({
            "tool": tool,
            "args": json.dumps(args, ensure_ascii=False)[:_MAX_ENTRY],
            "out": (output or "")[:_MAX_ENTRY],
        }, ensure_ascii=False)
        with _LOCK:
            p = _path(home, session_id)
            p.parent.mkdir(parents=True, exist_ok=True)
            if p.exists() and p.stat().st_size > _MAX_FILE:
                lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
                p.write_text("\n".join(lines[-_TAIL:]) + "\n", encoding="utf-8")
            with p.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
    except Exception:  # BLE001: a journal hiccup must never kill a turn
        pass


def tail(home: Path, session_id: str, n: int = _TAIL) -> str:
    """The last n journal entries as readable text, for the system prompt."""
    p = _path(home, session_id)
    if not p.exists():
        return ""
    try:
        with _LOCK:
            lines = p.read_text(encoding="utf-8", errors="replace").splitlines()[-n:]
    except OSError:
        return ""
    out = []
    for ln in lines:
        try:
            e = json.loads(ln)
            out.append(f"- {e['tool']}({e['args']}) -> {e['out']}")
        except Exception:  # BLE001: a corrupt line must not break the prompt
            continue
    return "\n".join(out)

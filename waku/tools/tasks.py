"""Task planning tools — GORD breaks big requests into a checklist instead of
one enormous answer, and marks steps off as it works. State lives in
.waku/tasks.json (one file, no schema migration needed)."""

from __future__ import annotations

import json
import subprocess  # noqa: S404 — intentional: playing a local sound file
from datetime import datetime
from pathlib import Path

from waku.tools.registry import Tool

_TASKS_FILE = "tasks.json"

# Sound notification for task completion
_DONE_SOUND = r"C:\Users\1-PC\Downloads\done_notif.wav"


def _play_done_sound():
    """Play the done-notification WAV via a short PowerShell subprocess (non-blocking)."""
    import os
    if not os.path.exists(_DONE_SOUND):
        return
    try:
        subprocess.Popen(  # noqa: S603, S607 — trusted local path
            ["powershell", "-c",
             f"(New-Object Media.SoundPlayer '{_DONE_SOUND}').PlaySync()"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0)
    except Exception:
        pass  # silent — sound is optional


def _load(home: Path) -> list[dict]:
    p = home / _TASKS_FILE
    if not p.exists():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # BLE001: a broken file must not break the chat
        return []
    return data.get("tasks", []) if isinstance(data, dict) else []


def _save(home: Path, tasks: list[dict]) -> None:
    (home / _TASKS_FILE).write_text(
        json.dumps({"tasks": tasks}, ensure_ascii=False, indent=2), encoding="utf-8")


def _next_id(tasks: list[dict]) -> int:
    return max((int(t.get("id", 0)) for t in tasks), default=0) + 1


def _present(tasks: list[dict]) -> str:
    if not tasks:
        return "задач нет — создай create_task, если хочешь расписать план."
    lines = []
    for t in tasks:
        mark = {"todo": "в очереди", "in_progress": "выполняю", "done": "готово",
                "blocked": "застряло"}.get(t.get("status", "todo"), t.get("status", ""))
        lines.append(f"#{t.get('id')} [{mark}] {t.get('title')}")
        if t.get("detail"):
            lines.append(f"   {t['detail'][:160]}")
    return "\n".join(lines)


def _norm(title: str) -> str:
    return " ".join((title or "").lower().split())[:60]


def make_tools(home: Path) -> list[Tool]:
    def create_task(title: str, detail: str = "") -> str:
        tasks = _load(home)
        # anti-duplicate: the model sometimes re-creates the same plan from
        # memory — if a nearly identical title already exists, point at it
        for t in tasks:
            if _norm(t.get("title", "")) == _norm(title) and t.get("status") != "done":
                return (f"дубликат: задача #{t['id']} уже есть — {t['title'][:80]}. "
                        "Не создаю копию, работай по ней.")
        tid = _next_id(tasks)
        tasks.append({"id": tid, "title": title.strip() or "(без названия)",
                      "detail": detail.strip(), "status": "todo",
                      "created": datetime.now().strftime("%Y-%m-%d %H:%M")})
        _save(home, tasks)
        return f"задача #{tid} создана: {title.strip()[:120]}"

    def update_task(task_id: str, status: str = "") -> str:
        tasks = _load(home)
        try:
            tid = int(task_id)
        except ValueError:
            return "task_id должен быть числом — посмотри #id в списке задач"
        target = next((t for t in tasks if t.get("id") == tid), None)
        if target is None:
            return f"задачи #{task_id} нет — актуальный список:\n{_present(tasks)}"
        if status:
            target["status"] = status
        _save(home, tasks)
        # Play done sound when task completes
        if status == "done":
            _play_done_sound()
        return f"задача #{tid} — {target['title'][:80]} ({status or 'без изменений'})"

    def list_tasks() -> str:
        return _present(_load(home))

    return [
        Tool("create_task",
             "Create a task in the plan (used for any multi-step request). "
             "List tasks with list_tasks, mark progress with update_task.",
             {"type": "object", "properties": {
                 "title": {"type": "string", "description": "short task name"},
                 "detail": {"type": "string", "description": "what exactly to do"},
             }, "required": ["title"]}, create_task),
        Tool("update_task",
             "Mark a task's progress: todo / in_progress / done / blocked.",
             {"type": "object", "properties": {
                 "task_id": {"type": "string", "description": "task id from list_tasks"},
                 "status": {"type": "string", "description": "todo|in_progress|done|blocked"},
             }, "required": ["task_id", "status"]}, update_task),
        Tool("list_tasks", "Show the current task plan.", {"type": "object", "properties": {}},
             list_tasks),
    ]
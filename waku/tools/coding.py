"""Coding tools — the agent's hands on its own shell (opt-in via
WAKU_CODING=1, auto-on for `waku selfimprove`). File read/write, directory
listing, glob/grep search, command execution, and web fetching — the same
surface a coding agent needs to inspect, edit, run and verify its own code.

Command execution is the powerful one: the model can run anything you can run
locally. That is the point of this app ("it improves its own shell"), but it
also means the model is only as trusted as the code it reads — keep this
opt-in and never enable it for untrusted conversations."""

from __future__ import annotations

import glob as globlib
import os
import re
import subprocess
import time
from pathlib import Path

import httpx

from waku.tools.registry import Tool

_MAX_OUTPUT = 40_000


def _clip(text: str) -> str:
    if len(text) <= _MAX_OUTPUT:
        return text
    return text[:_MAX_OUTPUT] + f"\n[...вывод обрезан: {len(text) - _MAX_OUTPUT} символов не показано...]"


def _file_read(path: str, offset: int = 0, limit: int = 2000) -> str:
    p = Path(path)
    if not p.exists():
        return f"Error: file not found: {path}"
    if p.is_dir():
        return f"Error: is a directory: {path} (use list_dir)"
    lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    chunk = lines[offset: offset + limit]
    if not chunk:
        return "(empty range — file has %d lines)" % len(lines)
    return "\n".join(f"{offset + i + 1}: {ln}" for i, ln in enumerate(chunk))


def _file_write(path: str, content: str, append: bool = False) -> str:
    p = Path(path)
    if p.is_dir():
        return f"Error: is a directory: {path}"
    p.parent.mkdir(parents=True, exist_ok=True)
    mode = "a" if append else "w"
    with open(p, mode, encoding="utf-8") as fh:
        fh.write(content)
    return f"wrote {len(content)} chars to {path}"


def _list_dir(path: str, pattern: str = "*") -> str:
    p = Path(path)
    if not p.exists():
        return f"Error: not found: {path}"
    if not p.is_dir():
        return f"Error: not a directory: {path}"
    entries = sorted(p.glob(pattern))
    if len(entries) > 300:
        entries = entries[:300]
        suffix = f"\n[... ещё {len(list(p.glob(pattern))) - 300} записей...]"
    else:
        suffix = ""
    lines = []
    for e in entries:
        kind = "d" if e.is_dir() else "f"
        size = "" if e.is_dir() else f" {e.stat().st_size}B"
        lines.append(f"{kind} {e.name}{size}")
    return "\n".join(lines) + suffix


def _glob_search(pattern: str, path: str = ".") -> str:
    p = Path(path)
    if not p.exists():
        return f"Error: not found: {path}"
    hits = [str(h) for h in sorted(p.rglob(pattern))]
    if not hits:
        return f"no matches for {pattern} under {path}"
    return "\n".join(hits[:300]) + (f"\n[... ещё {len(hits) - 300} совпадений...]" if len(hits) > 300 else "")


def _grep_search(pattern: str, path: str = ".", include: str = "") -> str:
    p = Path(path)
    if not p.exists():
        return f"Error: not found: {path}"
    try:
        rx = re.compile(pattern)
    except re.error as exc:
        return f"Error: bad regex: {exc}"
    files = list(p.rglob("*")) if not include else list(p.rglob(include))
    files = [f for f in files if f.is_file()]
    hits: list[str] = []
    for f in files:
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for i, line in enumerate(text.splitlines(), 1):
            if rx.search(line):
                hits.append(f"{f}:{i}: {line[:200]}")
                if len(hits) >= 300:
                    return "\n".join(hits) + "\n[...лимит 300 совпадений...]"
    return "\n".join(hits) if hits else f"no matches for {pattern} under {path}"


def _kill_tree(proc: subprocess.Popen) -> None:
    """Kill the WHOLE process tree. proc.kill() alone kills only the cmd.exe
    wrapper (shell=True); the real child (python, npm, pytest...) survives as
    an orphan, and its inherited stdout/stderr pipes keep the tool (and the
    turn) hanging forever — seen live: a full-gate pytest ran 30+ min after
    the command had already "timed out"."""
    try:
        subprocess.run(["taskkill", "/pid", str(proc.pid), "/t", "/f"],
                       capture_output=True, timeout=10)
    except Exception:  # noqa: BLE001
        try:
            proc.kill()
        except OSError:
            pass


def _run_command(command: str, workdir: str = "", timeout: int = 120,
                 _cancel=None) -> str:
    """Run a command, watching `_cancel` (a threading.Event set by Stop):
    a busy install/download must abort within a second instead of forcing
    the user to wait out the whole command."""
    cwd = workdir or os.getcwd()
    if not Path(cwd).exists():
        return f"Error: workdir not found: {cwd}"
    try:
        proc = subprocess.Popen(
            command, shell=True, cwd=cwd, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    except OSError as exc:
        return f"Error: {exc}"
    t0 = time.monotonic()
    while proc.poll() is None:
        if _cancel is not None and _cancel.is_set():
            _kill_tree(proc)
            return "Error: команда остановлена (нажата кнопка Стоп)"
        if timeout and time.monotonic() - t0 > timeout:
            _kill_tree(proc)
            return f"Error: command timed out after {timeout}s"
        time.sleep(0.2)
    try:
        out, err = proc.communicate(timeout=15)
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        out, err = proc.communicate()
    status = f"exit code: {proc.returncode}"
    if out and err:
        return _clip(f"{status}\n--- stdout ---\n{out}\n--- stderr ---\n{err}")
    return _clip(f"{status}\n{out or err}")


def _web_fetch(url: str, max_chars: int = 8000) -> str:
    # Reuses webread's readable extraction: metadata + visible text instead
    # of a tag-stripped HTML dump (nav junk used to eat half the budget).
    try:
        from waku.tools.webread import extract
        return _clip(extract(url, max_chars=int(max_chars)))
    except Exception as exc:  # noqa: BLE001 — webread must never break coding tools
        try:
            r = httpx.get(url, timeout=30, follow_redirects=True,
                          headers={"User-Agent": "waku-selfimprove/1.0"})
            text = r.text
            text = re.sub(r"<script[\s\S]*?</script>|<style[\s\S]*?</style>", " ", text)
            text = re.sub(r"<[^>]+>", " ", text)
            text = re.sub(r"\s+", " ", text).strip()
            return _clip(text[:max_chars])
        except Exception as exc2:  # noqa: BLE001
            return f"Error fetching {url}: {exc} / {exc2}"


def _make_checkpoint(home: Path):
    from waku.ops.longrun import save

    def _checkpoint(goal: str = "", plan: str = "", done: str = "",
                    notes: str = "progress") -> str:
        plan_list = [s.strip() for s in plan.splitlines() if s.strip()]
        done_list = [s.strip() for s in done.splitlines() if s.strip()]
        save(home, goal=goal, plan=plan_list or None, done=done_list or None, notes=notes)
        return ("Checkpoint saved to .waku/longrun.json. "
                "Продолжай задачу; при прерывании её возобновит `waku resume`.")

    return Tool(
        "checkpoint",
        "Long-run memory: save/resume your progress on a multi-step task. "
        "Use multiple lines (one step per line) in plan and done. "
        "The current checkpoint resumes with `waku resume`.",
        {"type": "object", "properties": {
            "goal": {"type": "string"},
            "plan": {"type": "string"},
            "done": {"type": "string"},
            "notes": {"type": "string"},
        }},
        _checkpoint,
    )


def make_tools(home: Path | None = None) -> list[Tool]:
    helper = _make_checkpoint(home) if home is not None else None
    tools = [
        Tool("file_read", "Read a text file. Args: path, offset (line, 0-based), limit (lines). Returns lines prefixed with numbers.", {"type": "object", "properties": {"path": {"type": "string"}, "offset": {"type": "integer"}, "limit": {"type": "integer"}}, "required": ["path"]}, _file_read),
        Tool("file_write", "Create or overwrite (or append to) a text file. Args: path, content, append (bool). Creates parent dirs.", {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}, "append": {"type": "boolean"}}, "required": ["path", "content"]}, _file_write),
        Tool("list_dir", "List a directory. Args: path, pattern (glob, default *).", {"type": "object", "properties": {"path": {"type": "string"}, "pattern": {"type": "string"}}, "required": ["path"]}, _list_dir),
        Tool("glob_search", "Find files by glob pattern recursively under path (default .).", {"type": "object", "properties": {"pattern": {"type": "string"}, "path": {"type": "string"}}, "required": ["pattern"]}, _glob_search),
        Tool("grep_search", "Find lines matching a regex in files under path (optional include glob like *.py).", {"type": "object", "properties": {"pattern": {"type": "string"}, "path": {"type": "string"}, "include": {"type": "string"}}, "required": ["pattern"]}, _grep_search),
        Tool("run_command", "Run a shell command locally (Windows: cmd/powershell syntax works). Args: command, workdir, timeout (s). Returns exit code + stdout/stderr.", {"type": "object", "properties": {"command": {"type": "string"}, "workdir": {"type": "string"}, "timeout": {"type": "integer"}}, "required": ["command"]}, _run_command, wants_cancel=True),
        Tool("web_fetch", "Fetch a URL and return its text content (HTML stripped). Args: url, max_chars.", {"type": "object", "properties": {"url": {"type": "string"}, "max_chars": {"type": "integer"}}, "required": ["url"]}, _web_fetch),
    ]
    if helper is not None:
        tools.append(helper)
    return tools

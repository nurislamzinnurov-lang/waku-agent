"""aggregators — manage every AI agent system on this machine from one place.

The registry lives in .waku/aggregators.json (auto-seeded with waku-router,
HermesOps and hermes_test). Each entry is one of:
  http    — has a /health endpoint to probe (e.g. the router)
  process — has a command to run and a workdir to probe for

Usage:
  waku aggregator list            show all + live status
  waku aggregator test [NAME]     probe one (or all) aggregators
  waku aggregator start NAME      launch it (detached, pid saved)
  waku aggregator stop NAME       stop a started one
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import httpx

from waku.config import load_settings

_SEED = {
    "router": {
        "type": "http",
        "url": "http://127.0.0.1:8787/health",
        "name": "GORD-роутер (свой агрегатор, порт 8787)",
    },
    "hermesops": {
        "type": "process",
        "workdir": r"C:\Users\1-PC\Desktop\ИИ\HermesOps",
        "command": r'python "orchestrator\launch_parallel.py" "examples\tasks\hello_test.json"',
        "name": "HermesOps (оркестратор ролевых агентов)",
    },
    "hermes_test": {
        "type": "process",
        "workdir": r"C:\Users\1-PC\Desktop\ИИ\HermesOps",
        "command": r"python -c \"import hermes_test; print('ok')\"",
        "name": "hermes_test (проверочный)",
    },
}


def _load(settings) -> dict:
    path = settings.home / "aggregators.json"
    if not path.exists():
        path.write_text(json.dumps(_SEED, indent=2, ensure_ascii=False), encoding="utf-8")
    return json.loads(path.read_text(encoding="utf-8"))


def _save(settings, data: dict) -> None:
    (settings.home / "aggregators.json").write_text(
        json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def _probe(entry: dict) -> str:
    if entry["type"] == "http":
        try:
            r = httpx.get(entry["url"], timeout=5)
            return "UP" if r.status_code == 200 else f"DOWN({r.status_code})"
        except Exception as exc:  # noqa: BLE001
            return f"DOWN({str(exc)[:60]})"
    workdir = Path(entry.get("workdir", "."))
    if not workdir.exists():
        return "DOWN(нет папки)"
    if entry.get("command"):
        try:
            r = subprocess.run(entry["command"], shell=True, cwd=workdir,
                               capture_output=True, text=True, timeout=20)
            return "UP" if r.returncode == 0 else f"DOWN(exit {r.returncode})"
        except Exception as exc:  # noqa: BLE001
            return f"DOWN({str(exc)[:60]})"
    return "?" if entry.get("type") == "http" else "готов"


def _pid_file(settings, name: str) -> Path:
    return settings.home / f"aggregator_{name}.pid"


def _start(settings, name: str, entry: dict) -> None:
    pid_file = _pid_file(settings, name)
    if pid_file.exists():
        pid = int(pid_file.read_text().strip() or "0")
        if pid and _pid_alive(pid):
            print(f"{name}: уже запущен (pid {pid})")
            return
        pid_file.unlink(missing_ok=True)
    cmd = entry["command"]
    workdir = entry.get("workdir", os.getcwd())
    proc = subprocess.Popen(
        cmd, shell=True, cwd=workdir, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    pid_file.write_text(str(proc.pid))
    print(f"{name}: запущен, pid {proc.pid} (лог в работе агрегатора)")


def _stop(settings, name: str) -> None:
    pid_file = _pid_file(settings, name)
    if not pid_file.exists():
        print(f"{name}: не запущен через менеджер (pid-файла нет)")
        return
    pid = int(pid_file.read_text().strip() or "0")
    if pid and _pid_alive(pid):
        try:
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                           capture_output=True, timeout=15)
            print(f"{name}: остановлен (pid {pid})")
        except Exception as exc:  # noqa: BLE001
            print(f"{name}: ошибка остановки: {exc}")
    else:
        print(f"{name}: процесс не жил, просто чищу pid-файл")
    pid_file.unlink(missing_ok=True)


def _probe_lite(settings, name: str, entry: dict) -> str:
    """Fast status for live UIs (dashboard Agents tab, TUI): http agents are
    probed over the wire; process agents are judged from the manager pid file
    so a probe can NEVER side-effect (launch_parallel.py starts real agents).
    Returns like _probe: 'UP' / 'DOWN(...)' / 'not started'."""
    if entry["type"] == "http":
        return _probe(entry)
    pid_file = _pid_file(settings, name)
    if not pid_file.exists():
        return "not started"
    pid = int(pid_file.read_text().strip() or "0")
    return "UP" if pid and _pid_alive(pid) else "DOWN(dead pid)"


def _pid_alive(pid: int) -> bool:
    if os.name == "nt":
        # os.kill(pid, 0) on Windows maps to TerminateProcess(pid, 0) — a CHECK
        # must not kill, so ask the kernel politely instead.
        import ctypes
        from ctypes import wintypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False  # no such process (or no rights to it)
        try:
            code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def main() -> None:
    args = sys.argv[1:]
    settings = load_settings()
    cmd = args[0] if args else "list"
    name = args[1] if len(args) > 1 else ""
    data = _load(settings)

    if cmd == "list":
        print(f"агрегаторов: {len(data)}\n")
        for n, e in data.items():
            print(f"  {n:<14} {_probe(e):<28} {e['name']}")
    elif cmd == "test":
        targets = [name] if name else list(data)
        for n in targets:
            if n not in data:
                print(f"{n}: нет в реестре")
                continue
            print(f"{n:<14} {_probe(data[n])}")
    elif cmd == "start" and name:
        if name not in data:
            print(f"{name}: нет в реестре")
            sys.exit(1)
        _start(settings, name, data[name])
    elif cmd == "stop" and name:
        _stop(settings, name)
    else:
        print(__doc__)
        sys.exit(1)

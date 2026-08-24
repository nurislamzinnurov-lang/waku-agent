"""GORD desktop window — `waku gui` (needs the [gui] extra).

pywebview + the stdlib HTTP backend from server.py. The window is born with
the opencode palette and loads the local UI from the embedded HTTP server, so
the frontend is plain HTML/CSS/JS with fetch + SSE against 127.0.0.1.

Run:  uv sync --extra gui && uv run --extra gui waku gui

Hardening (so a stuck instance never blocks a restart):
- single-instance guard via .waku/gord.pid: a second launch exits with a
  message unless --force is given, in which case the old instance is killed
  (taskkill /F) and GORD restarts fresh;
- `waku gui --kill` kills any running GORD without starting a new one;
- a watchdog thread force-exits (os._exit) if the window fails to appear
  within 45s, and main() os._exit(0)s as soon as the window closes — no
  ghost processes, no "won't start" stalls;
- every startup step is logged to .waku/gui.log, so a silent failure always
  leaves a trace.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from waku.config import load_settings
from waku.gui import server
from waku.app import Waku
from waku.db import connect

try:
    import webview
except ImportError:
    # The single most common "window won't start" cause is a venv without
    # the [gui] extra. A bare ImportError here would kill the boot with a
    # traceback and an empty .waku/gui.log — exactly the silent failure the
    # window was hardened against. Say what to do, in the console AND the log.
    msg = ("webview не установлен — запусти:  uv sync --extra gui\n"
           "затем открой окно:  gord.bat")
    print("[GORD] " + msg)
    try:
        with _log_path().open("a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} boot: {msg}\n")
    except Exception:  # BLE001
        pass
    sys.exit(2)

GUI_BOOT_TIMEOUT_S = 45
STALE_AGE_S = 20  # a GORD head older than this at boot is a foreign instance


def _log_path() -> Path:
    return load_settings().ensure_home() / "gui.log"


_log_rotated = [False]  # rotate once per process: >1MB at first write -> gui.log.1


def _log(line: str) -> None:
    try:
        p = _log_path()
        if not _log_rotated[0]:
            _log_rotated[0] = True
            if p.exists() and p.stat().st_size > 1_000_000:
                bak = p.with_name(p.name + ".1")  # gui.log.1, keep one backup
                bak.unlink(missing_ok=True)
                p.rename(bak)
        with p.open("a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {line}\n")
    except Exception:  # BLE001 — logging must never crash the boot
        pass


def _pid_file() -> Path:
    return load_settings().ensure_home() / "gord.pid"


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _created_epoch(row: dict) -> float:
    """Win32_Process.CreationDate -> epoch seconds (0 if unknown)."""
    try:
        from datetime import datetime
        val = row.get("CreationDate") or ""
        return datetime.strptime(val[:19], "%Y-%m-%d %H:%M:%S").timestamp()
    except Exception:  # BLE001
        return 0.0


def _pid_cmdline(pid: int) -> str:
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             f"(Get-CimInstance Win32_Process -Filter \"ProcessId={pid}\").CommandLine"],
            capture_output=True, text=True, timeout=20, creationflags=0x08000000,
        )
        return (out.stdout or "").strip()
    except Exception:  # BLE001
        return ""


def _is_gord_process(pid: int, cmdline: str) -> bool:
    low = cmdline.lower()
    return bool(low and ("waku" in low) and (" gui" in low or "gui" in low.removesuffix('"')))


def _kill_pid(pid: int) -> None:
    if pid == os.getpid():
        return  # never kill ourselves
    try:
        # no /T: only the python process itself, so we can never nuke our own
        # process tree (cmd/uv wrappers exit on their own once the child dies)
        subprocess.run(["taskkill", "/PID", str(pid), "/F"],
                       capture_output=True, text=True, timeout=20)
    except Exception:  # BLE001
        pass


def _scan_gord_instances() -> tuple[list[list[int]], dict[int, float], int, int]:
    """Scan python processes; return (instance_trees, head_ages, my_pid, my_ppid).

    An *instance* is a process tree: head (parent is not GORD) plus every
    descendant python (uv.exe -> .venv python -> uv-cached python). We return
    whole trees so callers can kill an entire instance, never leaving a
    half-alive child holding state.db.
    """
    import json as _json
    import time as _time

    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_Process | Where-Object { $_.Name -match 'python' } | "
             "Select-Object ProcessId, ParentProcessId, CreationDate, CommandLine | "
             "ConvertTo-Json -Compress"],
            capture_output=True, text=True, timeout=25, creationflags=0x08000000,
        )
        rows = _json.loads(out.stdout or "[]")
    except Exception as exc:  # BLE001
        _log(f"scan_gord_instances: scan failed: {exc}")
        return [], {}, os.getpid(), os.getppid()
    if isinstance(rows, dict):
        rows = [rows]

    def _is_gord(row: dict) -> bool:
        return _is_gord_process(int(row.get("ProcessId") or 0),
                                row.get("CommandLine") or "")

    def _age(row: dict) -> float:
        try:
            from datetime import datetime
            # Win32_Process.CreationDate arrives as YYYYMMDDHHMMSS.mmmmmm-000
            val = (row.get("CreationDate") or "").strip()[:14]
            return _time.time() - datetime.strptime(val, "%Y%m%d%H%M%S").timestamp()
        except Exception:  # BLE001
            return float("inf")  # unparseable -> assume foreign (safer: block)

    matched = [r for r in rows if _is_gord(r)]
    by_pid = {int(r.get("ProcessId") or 0): r for r in matched}
    child_pids = {int(r.get("ParentProcessId") or 0) for r in matched}

    heads = [r for r in matched if int(r.get("ProcessId") or 0) not in child_pids]
    instances: list[list[int]] = []
    ages: dict[int, float] = {}
    for h in heads:
        hp = int(h.get("ProcessId") or 0)
        tree = [hp]
        frontier = [hp]
        while frontier:
            pid = frontier.pop()
            for rr in matched:
                if int(rr.get("ParentProcessId") or 0) == pid:
                    c = int(rr.get("ProcessId") or 0)
                    if c not in tree:
                        tree.append(c)
                        frontier.append(c)
        instances.append(tree)
        ages[hp] = _age(h)

    _log(f"scan: matched={len(matched)} heads={list(ages)} "
         f"ages={ {k: round(v, 1) for k, v in ages.items()} }")
    return instances, ages, os.getpid(), os.getppid()


def _remove_pid() -> None:
    try:
        _pid_file().unlink(missing_ok=True)
    except Exception:  # BLE001
        pass


def _kill_tree(tree: list[int]) -> None:
    """Kill a whole foreign GORD instance, head first (tree kill)."""
    for pid in tree:
        if pid == os.getpid():
            continue
        try:
            subprocess.run(["taskkill", "/PID", str(pid), "/F"],
                           capture_output=True, text=True, timeout=20)
        except Exception:  # BLE001
            pass


def _kill_all_waku() -> int:
    """Kill every waku-family python process (gui, router, dashboard, goal,
    seed, …) except ourselves and our launch chain. Returns kills count.

    This is the "close the app → everything GORD dies" guarantee: no zombie
    router/dashboard may outlive the window. Foreign (non-waku) python — e.g.
    the user's scheduler.py autopost — is left alone.
    """
    import json as _json

    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_Process | Where-Object { $_.Name -match 'python' } | "
             "Select-Object ProcessId, ParentProcessId, CommandLine | "
             "ConvertTo-Json -Compress"],
            capture_output=True, text=True, timeout=25, creationflags=0x08000000,
        )
        rows = _json.loads(out.stdout or "[]")
    except Exception as exc:  # BLE001
        _log(f"teardown: scan failed: {exc}")
        return 0
    if isinstance(rows, dict):
        rows = [rows]

    by_pid = {int(r.get("ProcessId") or 0): r for r in rows}
    # our launch chain: self + ancestors (cmd/uv/wrapper). Never kill those.
    keep = {os.getpid()}
    pid = os.getpid()
    for _ in range(12):
        parent = int(by_pid.get(pid, {}).get("ParentProcessId") or 0)
        if parent <= 0 or parent == pid or parent in keep:
            break
        keep.add(parent)
        pid = parent

    killed = 0
    for r in rows:
        pid = int(r.get("ProcessId") or 0)
        if pid <= 0 or pid == os.getpid() or pid in keep:
            continue
        cmd = (r.get("CommandLine") or "").lower()
        if "waku" in cmd:
            _kill_pid(pid)
            killed += 1
            _log(f"teardown: killed pid={pid}")
    _log(f"teardown: done, killed={killed}")
    return killed


HEADLESS_GRACE_S = 240  # short: an invisible backend that blocks relaunch feels
                        # like a dead app (user report 24.08). Finish quick tails
                        # only; long jobs are saved by checkpoints instead.


def _busy_turns() -> int:
    """How many turns are running right now (server._BUSY truth map)."""
    try:
        return sum(1 for v in server._BUSY.values() if v)
    except Exception:  # BLE001 — never make shutdown worse than it is
        return 0


def _shutdown_after_turns(grace_s: int = HEADLESS_GRACE_S) -> None:
    """Window is gone but work is not: keep serving headless until the busy
    turns finish (or the grace cap), THEN tear down as before. The turn's
    results land in state.db/journal, so nothing the user asked for dies
    just because the window froze or was closed mid-task."""
    deadline = time.monotonic() + grace_s
    while time.monotonic() < deadline:
        if _busy_turns() == 0:
            break
        time.sleep(2.0)
    left = _busy_turns()
    if left > 0:
        _log(f"exit: grace {grace_s}s истёк, ходов ещё {left} — закрываемся")
    else:
        _log("exit: ходы завершены, headless-дожимание окончено")
    _kill_all_waku()
    os._exit(0)


_own_chain: set[int] = set()  # pids belonging to OUR launch chain


def main() -> None:
    args = sys.argv[1:]
    if args and args[0] == "gui":
        args = args[1:]  # `waku gui` — keep flags only

    ensure_home = load_settings().ensure_home()
    _log(f"boot: argv={sys.argv} pid={os.getpid()}")

    # Silent native deaths (user report 24.08: "умирает на тяжёлой задаче",
    # zero python traceback in gui.log) leave no trace without this: a
    # faulthandler file dumps ALL thread stacks on access violations /
    # hard crashes, so the next death names the exact frame.
    try:
        import faulthandler

        fh_path = ensure_home / "gui_crash.log"
        fh_file = fh_path.open("a", encoding="utf-8")
        faulthandler.enable(file=fh_file, all_threads=True)
        _log(f"boot: faulthandler -> {fh_path.name}")
    except Exception as exc:  # BLE001 — diagnostics must never block boot
        _log(f"boot: faulthandler unavailable: {exc}")

    instances, ages, my_pid, my_ppid = _scan_gord_instances()
    # our own chain = any tree containing our pid (self or our parent)
    _own_chain.clear()
    for tree in instances:
        if my_pid in tree or my_ppid in tree:
            _own_chain.update(tree)
    foreign = [t for t in instances if t[0] not in _own_chain]

    if "--kill" in args:
        killed = _kill_all_waku()
        if killed:
            print(f"Убито процессов GORD (окно, роутер, дашборд): {killed}.")
        else:
            print("Запущенного GORD не найдено.")
        _remove_pid()
        _log("kill: done")
        return

    stale = [t for t in foreign if ages.get(t[0], float("inf")) > STALE_AGE_S]
    if stale:
        if "--force" not in args:
            heads = ", ".join(str(t[0]) for t in stale)
            print(f"GORD уже запущен (PID {heads}).")
            print("Если он завис — перезапусти так:  gord.bat force")
            print("Или убей все GORD-процессы:       gord.bat kill")
            _log(f"boot: blocking duplicate (stale heads={heads})")
            return
        for tree in stale:
            _log(f"boot: --force, killing stale tree={tree}")
            print(f"Убиваю зависший GORD (PID {tree[0]})…")
            _kill_tree(tree)
        for _ in range(10):
            if not any(_pid_alive(t[0]) for t in stale):
                break
            time.sleep(0.5)

    _remove_pid()
    try:
        _pid_file().write_text(str(os.getpid()), encoding="utf-8")
    except Exception as exc:  # BLE001
        _log(f"boot: cannot write pid file: {exc}")

    try:
        _boot_gui()
    finally:
        _remove_pid()
        _log("exit: window closed, GORD exited")


def _boot_gui() -> None:
    settings = load_settings()
    settings.ensure_home()

    try:
        conn = connect(settings.home, check_same_thread=False)
    except Exception as exc:  # BLE001: a dead DB must fail loudly, not silently
        _log(f"boot: state.db connect failed: {exc}")
        print(f"[GORD] не удалось открыть state.db: {exc}")
        print("[GORD] закрой все процессы GORD (gord.bat kill) и попробуй снова.")
        sys.exit(4)
    waku = Waku(settings=settings, conn=conn)
    waku.session.session_id = "default"

    url = server.start(settings, waku)
    _log(f"boot: http server on {url}")

    window = webview.create_window(
        "GORD",
        url,
        width=1150,
        height=760,
        min_size=(940, 620),
        background_color="#0f0f0e",
        text_select=True,
    )

    appeared = threading.Event()

    def on_loaded() -> None:
        appeared.set()

    def watch_boot() -> None:
        if not appeared.wait(GUI_BOOT_TIMEOUT_S):
            _log("boot: window did not appear in time, force exit")
            os._exit(3)

    threading.Thread(target=watch_boot, daemon=True).start()

    def on_closed() -> None:
        # Window gone — but a HEAVY turn must not die with it (GAUNTLET/
        # user report 24.08: closing the frozen window killed the whole
        # backend mid-task). If turns are running, go headless and exit
        # only when they finish. gord-restart.bat still force-kills us.
        _log("exit: window closed event")
        busy = _busy_turns()
        if busy > 0:
            _log(f"exit: {busy} ход(ов) ещё работают — headless дозакрытие")
            threading.Thread(target=_shutdown_after_turns, daemon=True).start()
            return
        _kill_all_waku()
        os._exit(0)

    try:
        window.events.loaded += on_loaded
        window.events.closed += on_closed
    except Exception:  # BLE001 — event binding is best-effort
        _log("boot: event binding unavailable, falling back to blocking start")

    webview.start(debug=False, private_mode=True)
    _log("exit: webview.start returned")
    if _busy_turns() > 0:
        _log(f"exit: {_busy_turns()} ход(ов) ещё работают — headless дозакрытие")
        _shutdown_after_turns()  # never returns
    _kill_all_waku()
    _log("exit: GORD family torn down")
    os._exit(0)


if __name__ == "__main__":
    main()
"""Local HTTP backend for the GORD desktop window.

ThreadingHTTPServer + Server-Sent Events, stdlib only. The window JS reads
/api/* via fetch and receives live events (text deltas, tool calls, gates,
agent status, ops output) on one SSE stream. The only new dependency for the
whole GUI is pywebview itself (the window shell); everything in here is
http.server — same constraint as waku/gateway/whatsapp.py.

API surface (all JSON except / and /static/*). EVERY /api/* call requires the
per-boot loopback token (?t=... or X-GORD-Token header; the window gets it in
its URL, scripts read .waku/gui.token) — no auth, and any open browser tab
could drive /api/term (23.08 audit):
  GET  /api/state                -> {busy, session, sessions, agents, model…}
  GET  /api/monitor              -> per-session cards: busy, live stream, last reply
  GET  /api/stream               -> SSE: turn_start/text/tool/gate/consolidation/
                                     stream_fallback/done/stopped/error/busy/
                                     sessions/agent/op_line/op_done/model_changed/
                                     term_line/term_done/model_check/model_check_done
  POST /api/chat   {text}        -> start a turn (200 means "accepted")
  POST /api/stop                 -> abort the running turn
  POST /api/session {action, sid?} -> new | switch | clear | delete
  GET  /api/agents               -> registry + statuses (probed in worker)
  POST /api/agent  {action, name} -> start | stop a registered agent
  POST /api/op     {op, goal?}   -> run dry/apply/deep/goal/resume/sessions
  GET  /api/model                -> provider/model/small + pinned + live catalog
  POST /api/model  {provider, model, small?} -> apply live + persist to .env
  POST /api/model/check {provider?} -> live-ping all models, save models_ok.json
  GET  /api/history?sid=         -> last turns of a chat_log session
  GET  /api/search?q=            -> chat_log matches + opencode archive matches
  GET  /api/memory               -> SOUL.md/PROJECTS.md/MEMORY.md/SELFIMPROVE/BACKLOG
  POST /api/memory {file, text}  -> append a dated note to that file
  GET  /api/skills, /api/skills/<name> -> skill list + SKILL.md body
  GET  /api/usage                -> token totals from usage.jsonl
  POST /api/term {cmd}           -> run a shell command, stream term_line
  POST /api/term/stop            -> terminate the running shell command
"""

from __future__ import annotations

import json
import os
import secrets
import subprocess
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs
import socket

from waku.gui.sse import push, connect as sse_connect

# ---------------------------------------------------------------- state

_waku = None
_settings = None
_httpd = None
_lock = threading.Lock()            # short critical sections (busy maps, views)
_db_lock = threading.Lock()         # serialize chat-log writes
_cons_lock = threading.Lock()       # ONE consolidation at a time (heavy, LLM)
_STOPS: dict[str, threading.Event] = {}   # per-session abort events
_STREAMS: dict[str, Any] = {}             # per-session live SDK stream (closed on Stop)
_BUSY: dict[str, bool] = {}         # per-session "a turn is running"
_TURN_IDS: dict[str, int] = {}      # per-session turn counter (hard-stop races)
_HARD: dict[str, bool] = {}         # per-session "hard-stopped: UI freed by watchdog"
_LIVE: dict[str, str] = {}          # per-session full streamed reply so far (mid-turn reopen)
_PENDING_TITLES: dict[str, str] = {}  # sid -> first message, shown in sidebar instantly
_VIEWS: dict[str, "Waku"] = {}      # per-session brain views (own Session, shared parts)
MAX_VIEWS = 60                      # memory cap: idle session views get dropped
_procs: list[subprocess.Popen] = []

_uptime_started = time.monotonic()  # set at import; /api/health reads it

# agent status cache (stale-while-revalidate, same as the TUI)
_agents_data: dict = {}
_agents_status: dict = {}
_agents_probing = False

# shell command runner (Terminal tab)
_term_proc: subprocess.Popen | None = None
_term_lock = threading.Lock()

# live model check (only working models stay in the picker)
_check_lock = threading.Lock()
_check_progress = {"running": False, "done": 0, "total": 0, "up": 0}

_HTML_DIR = Path(__file__).parent / "static"
_ENV_PATH = Path(".env").resolve()

# Loopback auth (23.08 audit): the API executes shell commands and holds the
# key vault, so ANY local process — or any open browser tab (drive-by CSRF,
# no CORS protection on localhost) — must not be able to call it. A random
# token is minted per boot, handed to the window via the URL (?t=...) and
# mirrored to .waku/gui.token so scripts/bat files can read it.
_AUTH_TOKEN = ""
_PORT = 0


def _gui_log(line: str) -> None:
    """Append a line to the same .waku/gui.log the window boot uses, so HTTP-
    level failures leave a trace even when nothing else does."""
    try:
        from waku.config import load_settings
        p = load_settings().ensure_home() / "gui.log"
        with p.open("a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {line}\n")
    except Exception:  # BLE001 — logging must never crash the request
        pass


def _session_rows() -> list[tuple[str, str, int]]:
    try:
        rows = _waku.conn.execute(
            "SELECT session_id, MAX(created_at) AS last, COUNT(*) AS n "
            "FROM chat_log GROUP BY session_id ORDER BY last DESC LIMIT 40"
        ).fetchall()
        return [(r["session_id"], r["last"] or "", r["n"]) for r in rows]
    except Exception:  # BLE001
        return []


def _fmt_when(ts: str, now: datetime | None = None) -> str:
    try:
        dt = datetime.strptime(ts[:19], "%Y-%m-%d %H:%M:%S")
    except Exception:
        return "недавно"
    now = now or datetime.now()
    if dt.date() == now.date():
        return dt.strftime("%H:%M")
    return dt.strftime("%d.%m %H:%M")


_TITLES_FILE = None  # set in start(); persists manual renames
_titles_cache: dict = {"mtime": 0, "payload": {}}  # read from disk at most once per change


def _titles() -> dict:
    """Manual session renames; cached on (mtime, size) — the sidebar payload
    is rebuilt after EVERY turn, and re-reading the file each time is disk
    I/O on the hot path for no reason."""
    if not _TITLES_FILE or not _TITLES_FILE.exists():
        return {}
    try:
        st = _TITLES_FILE.stat()
        fp = (st.st_mtime, st.st_size)
        if fp == _titles_cache["mtime"]:
            return _titles_cache["payload"]
        data = json.loads(_TITLES_FILE.read_text(encoding="utf-8"))
    except OSError:
        return {}
    except Exception:  # BLE001
        return {}
    _titles_cache.update(mtime=fp, payload=data)
    return data


def _save_titles(titles: dict) -> None:
    try:
        if _TITLES_FILE:
            _TITLES_FILE.parent.mkdir(parents=True, exist_ok=True)
            _TITLES_FILE.write_text(json.dumps(titles, ensure_ascii=False, indent=2),
                                    encoding="utf-8")
    except Exception:  # BLE001
        pass


def _short_title(text: str, limit: int = 48) -> str:
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    cut = text[:limit]
    i = cut.rfind(" ")
    return (cut[:i] if i > limit // 2 else cut) + "…"


def _sessions_payload() -> list[dict]:
    titles = _titles()
    now = datetime.now()  # one clock read for the whole sidebar, not per row
    out = []
    known: set[str] = set()
    for s in _waku.memory.list_sessions():  # already LIMIT 40 in SQL
        sid = s["id"]
        known.add(sid)
        title = titles.get(sid) or _short_title(s["title"] if s["title"] != "(empty)" else sid)
        out.append({"id": sid, "title": title, "when": _fmt_when(s["last_at"] or "", now),
                    "count": s["messages"], "current": sid == _waku.session.session_id,
                    "last_at": s["last_at"] or ""})
    # A chat the user just asked about exists in _BUSY before its first row
    # lands in chat_log (persist happens when the turn ends) — show it in the
    # sidebar IMMEDIATELY instead of after the whole answer completes.
    pending = [{"id": sid, "title": t, "when": "сейчас", "count": 0,
                "current": sid == _waku.session.session_id, "last_at": ""}
               for sid, t in _PENDING_TITLES.items() if sid not in known]
    for sid in list(_PENDING_TITLES):
        if sid in known:
            del _PENDING_TITLES[sid]  # the DB row now owns this chat
    return pending + out


def _monitor_payload() -> list[dict]:
    """Монитор сессий (вкладка «Сессии»): одна карточка на чат — статус,
    последний реплай/живой стрим, счётчик сообщений. Собирается из тех же
    источников, что и сайдбар, плюс _BUSY/_LIVE — без новых походов в LLM."""
    titles = _titles()
    now = datetime.now()
    with _lock:
        busy_map = dict(_BUSY)
        live_map = dict(_LIVE)
        current_sid = _waku.session.session_id
    out = []
    for s in _waku.memory.list_sessions():
        sid = s["id"]
        busy = bool(busy_map.get(sid))
        live = live_map.get(sid) if busy else None
        last_at = s["last_at"] or ""
        preview = ""
        who = ""
        if live:
            preview, who = live, "gord"
        else:
            try:
                row = _waku.conn.execute(
                    "SELECT role, content FROM chat_log WHERE session_id = ? "
                    "ORDER BY id DESC LIMIT 1", (sid,)).fetchone()
                if row is not None:
                    who = row["role"]
                    preview = str(row["content"] or "")
            except Exception:  # BLE001 — карточка без превью лучше упавшего API
                pass
        preview = " ".join(preview.split())
        if len(preview) > 160:
            preview = preview[:157] + "…"
        out.append({
            "id": sid,
            "title": titles.get(sid) or _short_title(sid),
            "when": _fmt_when(last_at, now), "last_at": last_at,
            "count": s["messages"], "busy": busy, "live": bool(live),
            "who": who, "preview": preview,
            "current": sid == current_sid,
        })
    for sid, t in _PENDING_TITLES.items():
        if all(c["id"] != sid for c in out):
            out.append({"id": sid, "title": t, "when": "сейчас", "last_at": "",
                        "count": 0, "busy": bool(busy_map.get(sid)),
                        "live": False, "who": "user",
                        "preview": t, "current": sid == current_sid})
    return out


def _render_tool(ev: dict) -> dict:
    args = ", ".join(f"{k}={str(v)[:60]}" for k, v in (ev.get("args") or {}).items())
    output = str(ev.get("output") or "")
    preview = output[:500].replace("\n", " ")[:500]
    return {"tool": str(ev.get("tool") or ""), "args": args[:200],
            "preview": preview, "full": output[:2000]}


def _health_payload() -> dict:
    """Self-diagnosis for the window: is the backend alive, is the DB
    reachable, is a key set, how long has this instance been up. The
    Настройки -> Проверить здоровье button shows this instead of the user
    having to guess why something feels off."""
    db_ok = False
    try:
        _waku.conn.execute("SELECT 1").fetchone()
        db_ok = True
    except Exception:  # BLE001: report, never crash the health check itself
        pass
    key_env = _key_env_var(_settings.provider)
    import platform as _platform
    import sys as _sys
    try:
        from waku import __version__ as _ver
    except Exception:  # BLE001
        _ver = "?"
    # informational extras: never let one of them kill the health check
    try:
        extra = {
            "python": _sys.version.split()[0],
            "platform": _platform.platform(),
            "home": str(_settings.home),
            "sessions_total": len(_session_rows()),
        }
    except Exception:  # BLE001
        extra = {"python": "", "platform": "", "home": "", "sessions_total": 0}
    return {
        "ok": True,
        "uptime_s": int(time.monotonic() - _uptime_started),
        "db": db_ok,
        "busy_sessions": len(_BUSY),
        "provider": _settings.provider,
        "model": _settings.model,
        "small_model": _settings.small_model,
        "key_env": key_env,
        "key_set": bool(os.getenv(key_env, "").strip()),
        # system info (Настройки -> «О системе»)
        "version": _ver,
        **extra,
    }


# ---------------------------------------------------------------- turns

def _stop_event(sid: str) -> threading.Event:
    with _lock:
        return _STOPS.setdefault(sid, threading.Event())


def _view_for(sid: str):
    """Per-session brain view: the shared client/conn/memory/tools plus a
    Session bound to ONE conversation. Created lazily, cached forever (a view
    only holds memory + sqlite handles, no sockets) -> parallel chats are free
    once the first turn of each session is running.

    Cached forever, but NOT unbounded: a session used a month ago must not
    hold its history in RAM for the process lifetime. Past MAX_VIEWS, the
    least-recently-created half is dropped (views rebuild lazily on next use).
    """
    with _lock:
        view = _VIEWS.get(sid)
        if view is None:
            if len(_VIEWS) >= MAX_VIEWS:
                for old in list(_VIEWS)[: MAX_VIEWS // 2]:
                    _VIEWS.pop(old, None)
            from waku.app import Waku
            from waku.runtime.session import Session
            base = _waku
            s = Session(_settings, memory=base.memory, session_id=sid)
            s.switch(sid)  # reload that conversation's tail into working memory
            view = Waku(settings=_settings, client=base.client, conn=base.conn,
                        memory=base.memory, tools=base.tools, session=s,
                        tracer=base.tracer)
            _VIEWS[sid] = view
        return view


def _drop_view(sid: str) -> None:
    """Session deleted: abort any live turn there and forget its view."""
    with _lock:
        ev = _STOPS.pop(sid, None)
        _BUSY.pop(sid, None)
        _VIEWS.pop(sid, None)
        _TURN_IDS.pop(sid, None)
        _HARD.pop(sid, None)
    if ev is not None:
        ev.set()


def _run_turn(sid: str, user: str) -> None:
    """Worker thread: one turn in ONE session. Every event is tagged with the
    session so the window routes it to the right chat; multiple sessions run
    their own threads and their own abort events -> N parallel chats."""
    reply_parts: list[str] = []
    full = ""  # accumulated reply: += per delta (amortized O(n)); building it
    # with "".join(reply_parts) on every token was O(n^2) on long replies
    ev_stop = _stop_event(sid)
    with _lock:
        turn_no = _TURN_IDS[sid] = _TURN_IDS.get(sid, 0) + 1
        _HARD.pop(sid, None)

    class StopTurn(BaseException):
        """BaseException on purpose: agent.py's `except Exception` stream
        fallback would otherwise swallow the abort and the model would keep
        answering through a plain (non-streaming) call — the exact bug where
        'Стоп' looks dead."""

    from waku.loop.agent import TurnStopped

    # Silence watchdog: if the model produces NO event for a long time (a
    # hung provider call, a stalled SDK, a dead thread), force-stop the turn
    # instead of letting the chat show "GORD печатает" forever. The window
    # gets a readable error, busy is reset by the finally below.
    last_activity = [time.monotonic()]
    finished = threading.Event()

    def watchdog() -> None:
        timeout = _silence_timeout()
        step = min(1.0, timeout)  # poll fast: Stop must be felt in ~seconds
        stop_at = None  # when Stop was pressed (monotonic), for the hard-stop grace
        while not finished.wait(step):
            if ev_stop.is_set():
                # Stop pressed. The flag + stream-close cover the normal path
                # (the worker raises at the next boundary and unwinds in
                # seconds). But a turn stuck BEFORE the stream opens (a
                # 20-60s TTFT wait) or inside the non-stream fallback call
                # CANNOT be interrupted that way — the SDK socket read just
                # blocks. After a short grace we hard-stop: free the UI so
                # Stop always works, even when the thread can't be killed.
                if stop_at is None:
                    stop_at = time.monotonic()
                if time.monotonic() - stop_at > _stop_grace():
                    _hard_stop(sid, turn_no)
                    return
                continue
            if time.monotonic() - last_activity[0] > timeout:
                push("error", sid=sid,
                     error=f"ответ молчал больше {int(timeout // 60)} мин — принудительно остановил. "
                           "Попробуй ещё раз или смени модель.")
                ev_stop.set()
                stop_at = time.monotonic()  # then a grace, then hard-stop
                continue

    def observer(kind: str, ev: dict) -> None:
        nonlocal full
        if ev_stop.is_set():
            raise StopTurn()
        last_activity[0] = time.monotonic()  # any event = the turn is alive
        if kind == "text":
            delta = ev.get("delta", "")
            reply_parts.append(delta)
            full += delta
            _LIVE[sid] = full  # atomic in CPython: /api/history can serve it mid-turn
            push("text", sid=sid, delta=delta, full=full)
        elif kind == "tool":
            push("tool", sid=sid, **_render_tool(ev))
        elif kind == "gate":
            pass  # gate decisions stay in traces; they are noise in the chat
        elif kind == "heartbeat":
            # a long tool is still working: keep the "печатает · тул · N сек"
            # status line fresh instead of the static last-tool label
            push("heartbeat", sid=sid, tool=ev.get("tool", ""), secs=ev.get("secs", 0),
                 cmd=ev.get("cmd", ""), limit=ev.get("limit", 0))
        elif kind == "consolidation":
            push("consolidation", sid=sid, new_facts=ev.get("new_facts", 0))
        elif kind == "stream_fallback":
            # the partial streamed text must not stay in the chat: the retry
            # returns the FULL answer, so clear what was shown so far and let
            # the new stream replace it (no doubled messages)
            reply_parts.clear()
            push("reset", sid=sid, error=ev.get("error", ""))
        elif kind == "stream_open":
            # the live SDK stream object, so /api/stop can close() it from
            # another thread and break the network wait IMMEDIATELY instead
            # of waiting for the provider to answer or time out
            with _lock:
                _STREAMS[sid] = ev.get("stream")
        elif kind == "pre_call":
            push("pre_call", sid=sid, iteration=ev.get("iteration", 1),
                 max_iterations=ev.get("max_iterations", 10))

    try:
        threading.Thread(target=watchdog, daemon=True).start()
        view = _view_for(sid)
        result = view.respond(user, observer=observer, source="gui",
                              stream=True, db_lock=_db_lock, cons_lock=_cons_lock,
                              stop_event=ev_stop)
    except (StopTurn, TurnStopped):
        push("stopped", sid=sid)
    except Exception as exc:  # BLE001: surface as text, keep the window alive
        push("error", sid=sid, error=str(exc))
    else:
        if ev_stop.is_set():
            # Stop arrived while the turn was outside the loop (post-turn
            # consolidation, a slow finalizer): the reply must NOT appear —
            # the user pressed Stop and expects it to stop, not to finish.
            push("stopped", sid=sid)
            return
        final = result.reply or "".join(reply_parts)
        if not final.strip():
            # the provider died mid-answer and no fallback recovered anything:
            # silence looks like the agent is broken, so say what happened.
            final = ("Ответ оборвался на стороне модели (провайдер закрыл соединение). "
                     "Отправь сообщение ещё раз — я повторю попытку.")
        if not reply_parts or final != "".join(reply_parts):
            push("text", sid=sid, delta=final, full=final)
        push("done", sid=sid)
    finally:
        finished.set()  # dead man's switch: watchdog must not outlive the turn
        ev_stop.clear()
        with _lock:
            # Only THIS turn may clear busy/streams: if a hard-stop already
            # freed the UI and a NEW turn started on the same session, the
            # dying worker must not clobber the newcomer's busy state.
            mine = _TURN_IDS.get(sid) == turn_no
            hard = bool(_HARD.get(sid))
            if mine:
                if not hard:
                    _BUSY[sid] = False
                _STREAMS.pop(sid, None)
                _TURN_IDS.pop(sid, None)
                # Same ownership rule as busy: a dying hard-stopped worker
                # must not erase the live buffer of a turn that already
                # replaced it on this session (23.08 audit race).
                _LIVE.pop(sid, None)  # turn over: history has the finished row pair
        if mine and not hard:
            push("busy", sid=sid, busy=False)
        try:
            push("sessions", sessions=_sessions_payload())
        except Exception:  # BLE001: a broken sidebar must not eat the turn's end
            pass


def _abort_turn(sid: str) -> bool:
    """Request an immediate stop of a running turn: flag it AND close its
    live stream so a thread stuck waiting on the network raises right away
    (the observer sees the flag and aborts) instead of waiting out the
    provider. Returns True if a turn was actually running for this sid."""
    with _lock:
        ev = _STOPS.get(sid)
        s = _STREAMS.get(sid)
    if ev is not None:
        # NO instant busy reset here: the worker's finally block owns
        # `busy=False`, so the Stop button stays active until the turn
        # thread is REALLY done (SDK unwind included). Clearing it
        # early lets a new turn race the dying one — the old "Stop
        # doesn't work" mess.
        ev.set()
    if s is not None:
        # break the network wait NOW: closing the live stream from
        # this thread makes the reading thread raise immediately, the
        # observer then sees the stop flag and aborts the turn. This
        # is what makes Stop feel instant even mid-long-token-wait.
        try:
            s.close()
        except Exception:  # BLE001 — the stream may already be dead
            pass
        with _lock:
            _STREAMS.pop(sid, None)
    return ev is not None


def _silence_timeout() -> float:
    """Seconds a turn may produce no events before the watchdog kills it.
    WAKU_GUI_SILENCE_TIMEOUT overrides; never below 30s (a slow provider may
    legitimately take a while on the first token)."""
    try:
        return max(30.0, float(os.getenv("WAKU_GUI_SILENCE_TIMEOUT", "240")))
    except ValueError:
        return 240.0


def _stop_grace() -> float:
    """Seconds between Stop and the watchdog's hard-stop. The worker usually
    unwinds in <1s; the grace covers slow SDK teardown. WAKU_GUI_STOP_GRACE
    overrides; never below 1s."""
    try:
        return max(1.0, float(os.getenv("WAKU_GUI_STOP_GRACE", "8")))
    except ValueError:
        return 8.0


def _hard_stop(sid: str, turn_no: int) -> None:
    """Last-resort Stop: a turn stuck in a way no flag or stream-close can
    interrupt (TTFT wait before the stream object exists, the non-stream
    fallback call, a dead SDK). Free the UI NOW — the stuck thread is a
    daemon and dies on its own; its finally sees _HARD and leaves the
    newcomer's busy state alone."""
    with _lock:
        if _TURN_IDS.get(sid) != turn_no:
            return  # the turn already ended or was replaced — nothing to stop
        s = _STREAMS.pop(sid, None)
        _BUSY[sid] = False
        _HARD[sid] = True
    if s is not None:
        try:
            s.close()
        except Exception:  # BLE001 — the stream may already be dead
            pass
    push("stopped", sid=sid)
    push("busy", sid=sid, busy=False)
    try:
        push("sessions", sessions=_sessions_payload())
    except Exception:  # BLE001
        pass


# ---------------------------------------------------------------- agents

def _load_agents() -> dict:
    try:
        from waku.ops import aggregators
        return aggregators._load(_settings)
    except Exception:  # BLE001
        return {}


def _probe_agents_worker() -> None:
    global _agents_status, _agents_probing
    statuses = {}
    try:
        from waku.ops import aggregators
        for name, entry in _agents_data.items():
            statuses[name] = aggregators._probe_lite(_settings, name, entry)
    except Exception:  # BLE001
        pass
    _agents_status = statuses
    _agents_probing = False
    push("agent", agents=_agents_payload())


def _agents_payload() -> list[dict]:
    out = []
    for name, entry in _agents_data.items():
        status = _agents_status.get(name, "probe…")
        pid = ""
        try:
            from waku.ops import aggregators
            pid_file = aggregators._pid_file(_settings, name)
            if pid_file.exists():
                pid = pid_file.read_text().strip()
        except Exception:  # BLE001
            pass
        out.append({"name": name, "status": status, "pid": pid,
                    "title": entry.get("name", ""),
                    "type": entry.get("type", ""),
                    "command": entry.get("command", "")})
    return out


def _agent_control(action: str, name: str, handler) -> None:
    from io import StringIO
    from contextlib import redirect_stdout

    from waku.ops import aggregators

    data = _load_agents()
    if name not in data:
        handler._json({"ok": False, "error": f"`{name}` — нет в реестре (смотри вкладку Агенты)"})
        return
    buf = StringIO()
    with redirect_stdout(buf):
        if action == "start":
            aggregators._start(_settings, name, data[name])
        else:
            aggregators._stop(_settings, name)
    handler._json({"ok": True, "text": buf.getvalue().strip()})
    threading.Thread(target=_probe_agents_worker, daemon=True).start()


# ---------------------------------------------------------------- ops

def _launch_op(op: str, goal: str = "") -> None:
    if op == "dry":
        args = ["selfimprove"]
    elif op == "apply":
        args = ["selfimprove", "--apply"]
    elif op == "deep":
        args = ["selfimprove", "--apply", "--deep"]
    elif op == "goal":
        if not goal.strip():
            push("op_line", line="цель не задана — напиши её в поле ввода")
            return
        args = ["goal", goal.strip()]
    elif op == "resume":
        args = ["resume"]
    else:
        args = ["sessions", "list", "--after", "2026-08-01"]
    push("op_line", line=f"$ waku {' '.join(args)}")
    home = str(_settings.home)
    try:
        proc = subprocess.Popen(
            ["uv", "run", "waku", *args],
            cwd=Path(home).parent, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, encoding="utf-8",
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        _procs.append(proc)
    except Exception as exc:  # BLE001
        push("op_line", line=f"ошибка запуска: {exc}")
        return
    threading.Thread(target=_stream_proc, args=(proc,), daemon=True).start()


def _stream_proc(proc: subprocess.Popen) -> None:
    try:
        for line in proc.stdout:
            push("op_line", line=line.rstrip("\n"))
    except Exception:  # BLE001
        pass
    finally:
        proc.wait()
        push("op_done", code=proc.returncode)


# ---------------------------------------------------------------- model

def _key_env_var(provider: str) -> str:
    """Which env var holds the API key for a provider (models.py PROVIDERS)."""
    try:
        from waku.loop.models import PROVIDERS
        return PROVIDERS[provider].key_env
    except Exception:  # BLE001: unknown provider -> fall back to the generic var
        return "WAKU_API_KEY"


def _key_payload() -> dict:
    env = _key_env_var(_settings.provider)
    return {"env": env, "set": bool(os.getenv(env, "").strip())}


def _apply_key(value: str) -> str:
    """Persist the API key for the current provider to .env and rebuild the
    LLM client live — no restart, no manual file editing."""
    from dotenv import set_key
    from waku.loop.models import get_client

    env = _key_env_var(_settings.provider)
    try:
        set_key(str(_ENV_PATH), env, value)
        os.environ[env] = value
    except Exception as exc:  # BLE001: persistence is best-effort
        return f"ключ не сохранился в .env: {exc}"
    s = _settings
    try:
        new_client = get_client(s)
    except Exception as exc:  # BLE001: a bad key must not kill the window
        return f"ключ записан, но клиент не собрался: {exc}"
    _waku.client = new_client
    if getattr(_waku, "memory", None) is not None:
        _waku.memory.client = new_client
    masked = value[:6] + "…" + value[-4:] if len(value) > 12 else "…"
    return f"ключ {env} сохранён ({masked})"

def _apply_model(provider: str, model: str, small: str = "") -> str:
    """Switch provider/model LIVE: rebuild the LLM client (the loop reads
    settings.model every turn) and persist the choice to .env so a restart
    keeps it. Returns a human-readable result."""
    from waku.loop.models import get_client

    s = _settings
    s.provider = provider
    if model:
        s.model = model
    if small:
        s.small_model = small
    try:
        new_client = get_client(s)
    except Exception as exc:  # BLE001: a bad key must not kill the window
        return f"не применилось: {exc}"
    _waku.client = new_client
    if getattr(_waku, "memory", None) is not None:
        _waku.memory.client = new_client
    try:
        from dotenv import set_key
        set_key(str(_ENV_PATH), "WAKU_PROVIDER", provider)
        set_key(str(_ENV_PATH), "WAKU_MODEL", s.model)
        if small:
            set_key(str(_ENV_PATH), "WAKU_SMALL_MODEL", small)
    except Exception:  # BLE001: persistence is best-effort, live switch already done
        pass
    push("model_changed", provider=provider, model=s.model,
         small_model=s.small_model)
    return f"применено: {provider} / {s.model}"


_catalog_cache: dict = {"mtime": 0, "size": -1, "data": {}}


def _catalog_models(provider: str) -> list[str]:
    """Model ids for a provider: the router's offline catalog first, then the
    user's pinned shortlist. Filtered to LIVE models once a check has run
    (.waku/models_ok.json). No network here — the picker stays instant. The
    catalog file is parsed once per change, not per request."""
    try:
        st = (_settings.home.parent / "waku" / "ops" / "router" / "models.json").stat()
        fp = (st.st_mtime, st.st_size)
    except OSError:
        return []
    cat = _catalog_cache["data"] if fp == _catalog_cache["mtime"] else None
    if cat is None:
        try:
            cat = json.loads((Path(__file__).parent.parent / "ops" / "router" / "models.json")
                             .read_text(encoding="utf-8"))
        except Exception:  # BLE001
            cat = {}
        _catalog_cache.update(mtime=fp, data=cat)
    ids = list(cat.get(provider, []))
    if not ids:
        from waku.ops import catalog
        ids = [spec.partition(":")[2] for spec in catalog.pinned_specs()
               if spec.startswith(provider + ":")]
    return _filter_live(provider, ids)


def _filter_live(provider: str, ids: list[str]) -> list[str]:
    """Keep only models that answered a live ping (models_ok.json). When no
    check has run yet, keep everything — the UI starts a check on boot."""
    ok_path = _settings.home / "models_ok.json"
    if not ok_path.exists():
        return ids
    try:
        data = json.loads(ok_path.read_text(encoding="utf-8"))
        if data.get("provider") != provider:
            return ids
        up = set(data.get("up", []))
    except Exception:  # BLE001
        return ids
    return [m for m in ids if m in up] or ids


def _model_payload() -> dict:
    from waku.ops import catalog
    specs = catalog.pinned_specs() or catalog.default_pinned_specs()
    providers = sorted({s.partition(":")[0] for s in specs})
    return {
        "provider": _settings.provider,
        "model": _settings.model,
        "small_model": _settings.small_model,
        "env_path": str(_ENV_PATH),
        "home": str(_settings.home.resolve()),
        "pinned": specs,
        "providers": providers,
        "catalog": {p: _catalog_models(p) for p in providers},
        "checked": (_settings.home / "models_ok.json").exists(),
        "check": dict(_check_progress),
    }


def start_model_check(provider: str | None = None) -> str:
    """Ping every candidate model with a 1-token request, rotating through the
    provider's key pool. Runs in background; progress streams as SSE
    model_check / model_check_done events. Result lands in .waku/models_ok.json
    and the picker immediately shows only live models."""
    from concurrent.futures import ThreadPoolExecutor
    import urllib.request

    from waku.loop.models import PROVIDERS

    name = provider or _settings.provider
    prov = PROVIDERS.get(name)
    if prov is None:
        return f"неизвестный провайдер: {name}"
    with _check_lock:
        if _check_progress["running"]:
            return "проверка уже идёт…"
        _check_progress.update(running=True, done=0, total=0, up=0)

    def target():
        try:
            _run_model_check(name, prov)
        finally:
            with _check_lock:
                _check_progress["running"] = False
            push("model_check_done", **dict(_check_progress))

    threading.Thread(target=target, daemon=True).start()
    return "проверка запущена — меню обновится по завершении"


def _probe_model(url: str, keys: list[str], mid: str) -> bool:
    """One 1-token ping for a model id, rotating through the key pool on
    quota/auth errors. True = the model answered (it WORKS)."""
    import urllib.request

    body = json.dumps({
        "model": mid, "max_tokens": 1,
        "messages": [{"role": "user", "content": "ping"}],
    }).encode()
    for key in keys:
        req = urllib.request.Request(url, data=body, method="POST", headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        })
        try:
            with urllib.request.urlopen(req, timeout=8) as resp:
                return resp.status == 200
        except Exception as exc:  # BLE001: HTTP errors arrive as HTTPError
            low = str(exc).lower()
            if not any(h in low for h in ("429", "401", "403", "rate", "quota")):
                break
    return False


def _run_model_check(name: str, prov) -> None:
    from concurrent.futures import ThreadPoolExecutor

    keys = []
    for env_name in ("DASHSCOPE_API_KEYS", "DASHSCOPE_API_KEY",
                     prov.key_env, "NVIDIA_API_KEY", "OPENAI_API_KEY"):
        raw = __import__("os").getenv(env_name, "") or _settings.api_key
        if env_name == prov.key_env or raw:
            keys += [k.strip() for k in raw.split(",") if k.strip() and len(k.strip()) > 8]
    keys = list(dict.fromkeys(keys))
    if not keys:
        push("model_check_done", running=False, done=0, total=0, up=0,
             error=f"нет ключей для {name}")
        return
    base = _settings.base_url or prov.base_url
    if not base:
        push("model_check_done", running=False, done=0, total=0, up=0,
             error=f"нет endpoint для {name}")
        return
    url = base.rstrip("/") + "/chat/completions"

    ids = _catalog_models(name)
    total = len(ids)
    with _check_lock:
        _check_progress["total"] = total
    up: list[str] = []
    with ThreadPoolExecutor(max_workers=8) as ex:
        for done, (mid, ok) in enumerate(
                ex.map(lambda m: (m, _probe_model(url, keys, m)), ids), 1):
            if ok:
                up.append(mid)
            with _check_lock:
                _check_progress["done"] = done
                _check_progress["up"] = len(up)
            if done % 5 == 0 or done == total:
                push("model_check", done=done, total=total, up=len(up))
    try:
        (_settings.home / "models_ok.json").write_text(
            json.dumps({"provider": name, "ts": datetime.now().isoformat(timespec="seconds"),
                        "up": up}, ensure_ascii=False), encoding="utf-8")
    except Exception:  # BLE001
        pass


# --------------------------------------------------------------- history

def _history_rows(sid: str, limit: int = 48) -> list[dict]:
    try:
        rows = _waku.conn.execute(
            "SELECT role, content, created_at FROM chat_log "
            "WHERE session_id = ? ORDER BY id DESC LIMIT ?",
            (sid, limit)).fetchall()
    except Exception:  # BLE001
        return []
    out = []
    for r in reversed(rows):
        out.append({"role": r["role"], "content": r["content"][:8000],
                    "when": r["created_at"] or ""})
    return out


# --------------------------------------------------------------- search

def _search_gord(q: str, limit: int = 15) -> list[dict]:
    """LIKE scan bounded to the recent window of chat_log: a bare
    `WHERE content LIKE ?` would walk the ENTIRE log — long sessions with
    100k+ rows would make every search eat the whole table. Recent rows are
    the ones a "what did we do" search actually wants."""
    try:
        rows = _waku.conn.execute(
            "SELECT session_id, content, created_at FROM chat_log "
            "WHERE id > (SELECT COALESCE(MAX(id), 0) - 20000 FROM chat_log) "
            "AND content LIKE ? ORDER BY created_at DESC LIMIT ?",
            (f"%{q}%", limit)).fetchall()
    except Exception:  # BLE001
        return []
    return [{"source": "gord", "sid": r["session_id"], "when": r["created_at"] or "",
             "snippet": str(r["content"] or "")[:400]} for r in rows]


_archive_fts_lock = threading.Lock()


def _ensure_archive_fts() -> None:
    """First search on an old import (no FTS index yet) kicks off a one-time
    background build — ~a minute for a big archive; subsequent searches are
    substring-instant instead of 100s-of-MB LIKE scans."""
    if _archive_fts_lock.locked():
        return
    with _archive_fts_lock:
        try:
            from waku.ops import sessions
            conn = sessions._open_archive(_settings)
            try:
                if sessions._has_fts(conn):
                    return
            finally:
                conn.close()
            conn = sessions._open_archive(_settings)
            try:
                sessions.build_fts(conn)
            finally:
                conn.close()
        except Exception:  # BLE001: search keeps working via the LIKE window
            pass


def _search_archive(q: str, limit: int = 10) -> list[dict]:
    """Millisecond substring search over the imported opencode archive via the
    FTS5 trigram index. Before the index exists it runs a bounded LIKE scan
    and starts the one-time background build."""
    try:
        from waku.ops import sessions
        conn = sessions._open_archive(_settings)
        try:
            rows = sessions._archive_search(conn, q, limit=limit)
            has_fts = sessions._has_fts(conn)
        finally:
            conn.close()
    except Exception:  # BLE001
        return []
    if len(q) >= 3 and not has_fts:
        threading.Thread(target=_ensure_archive_fts, daemon=True).start()
    return [{"source": "opencode", "sid": r["session_id"],
             "when": _fmt_when_ts(r["time_created"]) if r["time_created"] else "",
             "snippet": ""} for r in rows]


def _fmt_when_ts(ts_ms: int) -> str:
    try:
        dt = datetime.fromtimestamp(ts_ms / 1000)
        return dt.strftime("%d.%m %H:%M")
    except Exception:  # BLE001
        return ""


# --------------------------------------------------------------- memory

_MEMORY_FILES = ["SOUL.md", "PROJECTS.md", "MEMORY.md", "SELFIMPROVE.md", "BACKLOG.md"]


def _memory_payload() -> list[dict]:
    home = _settings.home
    out = []
    for name in _MEMORY_FILES:
        p = home / name
        if p.exists():
            content = p.read_text(encoding="utf-8", errors="replace")
            out.append({"name": name, "size": len(content),
                        "content": content[-20000:]})
        else:
            out.append({"name": name, "size": 0, "content": ""})
    return out


def _memory_append(name: str, text: str) -> str:
    if name not in _MEMORY_FILES:
        return f"неизвестный файл: {name}"
    text = text.strip()
    if not text:
        return "пустая запись — не сохранил"
    p = _settings.home / name
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    block = f"\n\n### {stamp} (из окна GORD)\n{text}"
    with open(p, "a", encoding="utf-8") as f:
        f.write(block)
    return f"дописал в {name} ({len(block)} симв.)"


# --------------------------------------------------------------- skills

_SKILLS_DIR = Path(__file__).parent.parent.parent / "skills"


def _skills_payload() -> list[dict]:
    out = []
    for d in sorted(_SKILLS_DIR.iterdir()):
        f = d / "SKILL.md"
        if not d.is_dir() or not f.exists():
            continue
        raw = f.read_text(encoding="utf-8", errors="replace")
        desc = ""
        body = raw
        if raw.lstrip().startswith("---"):
            end = raw.find("---", raw.find("---") + 3)
            if end != -1:
                meta = raw[raw.find("---") + 3:end]
                for line in meta.strip().splitlines():
                    if line.startswith("description:"):
                        desc = line[len("description:"):].strip().strip("\"'")
                body = raw[end + 3:]
        out.append({"name": d.name, "description": desc[:300],
                    "size": len(raw), "content": body[:4000]})
    return out


# --------------------------------------------------------------- usage

def _tasks_file() -> Path:
    return _settings.home / "tasks.json"


def _tasks_payload() -> dict:
    tasks = []
    try:
        data = json.loads(_tasks_file().read_text(encoding="utf-8"))
        tasks = data.get("tasks", []) if isinstance(data, dict) else []
    except Exception:  # BLE001: no file yet / broken file -> empty view
        pass
    return {"tasks": tasks}


def _tasks_action(body: dict) -> str:
    from waku.tools import tasks as tm
    home = _settings.home
    current = tm._load(home)
    action = body.get("action", "")
    if action == "add":
        title = (body.get("title") or "").strip()
        if not title:
            return "пустое название задачи"
        tid = tm._next_id(current)
        current.append({"id": tid, "title": title[:200],
                        "detail": (body.get("detail") or "").strip()[:2000],
                        "status": "todo",
                        "created": datetime.now().strftime("%Y-%m-%d %H:%M")})
        tm._save(home, current)
        return f"задача #{tid} создана"
    if action == "set":
        try:
            tid = int(body.get("id", 0))
        except (TypeError, ValueError):
            return "id должен быть числом"
        target = next((t for t in current if t.get("id") == tid), None)
        if target is None:
            return f"задачи #{tid} нет"
        target["status"] = (body.get("status") or "todo").strip() or "todo"
        tm._save(home, current)
        return f"задача #{tid}: {target['status']}"
    if action == "del":
        try:
            tid = int(body.get("id", 0))
        except (TypeError, ValueError):
            return "id должен быть числом"
        tm._save(home, [t for t in current if t.get("id") != tid])
        return f"задача #{tid} удалена"
    return "unknown action (add|set|del)"

_usage_cache: dict = {"mtime": 0, "size": -1, "day": "", "payload": None}


def _usage_payload() -> dict:
    """Token totals from usage.jsonl — CACHED per file change. The GUI calls
    this after every turn and on a timer; re-parsing the whole ledger on each
    call would make long sessions crawl. (mtime, size, day) fingerprint: a
    file that hasn't grown since the last parse is served from memory, and a
    day rollover (midnight, no new rows yet) can't serve stale 'today' sums."""
    p = _settings.home / "usage.jsonl"
    try:
        st = p.stat()
    except OSError:
        return {"rows": 0, "in": 0, "out": 0, "today_in": 0, "today_out": 0}
    today = datetime.now().strftime("%Y-%m-%d")
    if (_usage_cache["mtime"], _usage_cache["size"], _usage_cache["day"]) \
            == (st.st_mtime, st.st_size, today):
        return _usage_cache["payload"]
    total_in = total_out = rows = today_in = today_out = 0
    by_chat: dict[str, list[int]] = {}
    try:
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                d = json.loads(line)
            except Exception:  # BLE001
                continue
            if d.get("kind") != "loop":
                continue
            rows += 1
            i, o = int(d.get("in", 0)), int(d.get("out", 0))
            total_in += i
            total_out += o
            chat = str(d.get("session") or "(legacy)")
            c = by_chat.setdefault(chat, [0, 0, 0])
            c[0] += i
            c[1] += o
            c[2] += 1
            if str(d.get("ts", "")).startswith(today):
                today_in += i
                today_out += o
    except OSError:
        pass
    by_chat_out = [
        {"chat": name, "in": vals[0], "out": vals[1], "calls": vals[2]}
        for name, vals in sorted(by_chat.items(),
                                 key=lambda kv: -(kv[1][0] + kv[1][1]))
    ][:50]
    payload = {"rows": rows, "in": total_in, "out": total_out,
               "today_in": today_in, "today_out": today_out,
               "by_chat": by_chat_out}
    _usage_cache.update(mtime=st.st_mtime, size=st.st_size, day=today, payload=payload)
    return payload


# --------------------------------------------------------------- terminal

def _run_term(cmd: str) -> None:
    global _term_proc
    with _term_lock:
        if _term_proc is not None and _term_proc.poll() is None:
            push("term_line", line="[уже выполняется команда — сначала Стоп]")
            return
        if not cmd.strip():
            push("term_line", line="[пустая команда]")
            return
        push("term_line", line=f"$ {cmd}")
        try:
            proc = subprocess.Popen(
                cmd, shell=True, cwd=str(_settings.home.parent),
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            _term_proc = proc
        except Exception as exc:  # BLE001
            push("term_line", line=f"[ошибка запуска: {exc}]")
            return
    threading.Thread(target=_stream_term, args=(proc,), daemon=True).start()


def _stream_term(proc: subprocess.Popen) -> None:
    try:
        for line in proc.stdout:
            push("term_line", line=line.rstrip("\n"))
    except Exception:  # BLE001
        pass
    finally:
        proc.wait()
        global _term_proc
        if _term_proc is proc:
            _term_proc = None
        push("term_done", code=proc.returncode)


def _stop_term() -> None:
    global _term_proc
    with _term_lock:
        proc = _term_proc
    if proc is not None and proc.poll() is None:
        try:
            proc.terminate()
            push("term_line", line="[остановлено]")
        except Exception:  # BLE001
            pass


# ---------------------------------------------------------------- http

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    # -- helpers ---------------------------------------------------
    def _json(self, obj: dict, code: int = 200) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _text(self, text: str, code: int = 200, ctype: str = "text/plain; charset=utf-8") -> None:
        body = text.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _file(self, name: str) -> None:
        f = _HTML_DIR / name
        if not f.exists():
            self._text("not found", 404)
            return
        ctype = {"html": "text/html; charset=utf-8",
                 "css": "text/css; charset=utf-8",
                 "js": "text/javascript; charset=utf-8"}.get(
                     f.suffix.lstrip("."), "application/octet-stream")
        # the window serves static files live from disk, and responses are
        # no-store anyway (_text sets Cache-Control) — a hotfix like the
        # heartbeat/sid fix always reaches an open tab on the next refresh
        self._text(f.read_text(encoding="utf-8"), ctype=ctype)

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n))
        except Exception:  # BLE001
            return {}

    def log_message(self, *a) -> None:  # keep the console quiet
        pass

    def handle_exception(self, exc: Exception) -> bool:
        """Never let an unhandled error in a route silently kill the request
        thread (the window would look frozen while the server still runs):
        log it and answer with a readable JSON error instead."""
        import traceback
        _gui_log(f"http: {type(exc).__name__}: {exc}")
        try:
            _gui_log(traceback.format_exc()[-2000:])
        except Exception:  # BLE001
            pass
        try:
            self._json({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, code=500)
        except Exception:  # BLE001 — the connection may already be broken
            pass
        return True

    # -- auth -------------------------------------------------------
    def _authed(self) -> bool:
        """Token check for every /api/* call: ?t= (SSE/EventSource can't set
        headers) or the X-GORD-Token header. Static files stay open — they
        carry no data."""
        tok = ""
        try:
            tok = (parse_qs(urlparse(self.path).query).get("t") or [""])[0]
        except Exception:  # BLE001
            pass
        tok = tok or (self.headers.get("X-GORD-Token") or "")
        return bool(_AUTH_TOKEN) and tok == _AUTH_TOKEN

    def _origin_ok(self) -> bool:
        """CSRF belt-and-braces: a browser POST always carries Origin; only
        our own loopback origin is accepted. Non-browser clients (curl, bat
        health checks) send no Origin and pass."""
        o = (self.headers.get("Origin") or "").strip()
        if not o:
            return True
        return o in (f"http://127.0.0.1:{_PORT}", f"http://localhost:{_PORT}")

    # -- SSE --------------------------------------------------------
    def _sse(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        conn = sse_connect()
        try:
            while True:
                for ev in conn.tick(timeout=10):
                    self.wfile.write(
                        f"data: {json.dumps(ev, ensure_ascii=False)}\n\n".encode("utf-8"))
                    self.wfile.flush()
                self.wfile.write(b": ping\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            conn.close()

    # -- routes -----------------------------------------------------
    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path.startswith("/api/"):
            if not self._authed():
                _gui_log(f"auth: rejected GET {path} from {self.headers.get('Host')}")
                self._json({"ok": False, "error": "unauthorized"}, code=401)
                return
            if not self._origin_ok():
                self._json({"ok": False, "error": "bad origin"}, code=403)
                return
        if path == "/":
            self._file("index.html")
        elif path.startswith("/static/"):
            self._file(Path(path).name)
        elif path.startswith("/pages/"):
            self._file(Path("pages") / Path(path).name)
        elif path == "/api/stream":
            self._sse()
        elif path == "/api/state":
            with _lock:
                busy = _BUSY.get(_waku.session.session_id, False)
            self._json({
                "busy": busy,
                "busy_sessions": dict(_BUSY),
                "session": _waku.session.session_id,
                "sessions": _sessions_payload(), "agents": _agents_payload(),
                "model": _settings.model, "provider": _settings.provider,
                "small_model": _settings.small_model,
            })
        elif path == "/api/health":
            self._json(_health_payload())
        elif path == "/api/monitor":
            self._json({"sessions": _monitor_payload(),
                        "model": _settings.model, "provider": _settings.provider})
        elif path == "/api/model":
            self._json(_model_payload())
        elif path == "/api/key":
            self._json(_key_payload())
        elif path == "/api/history":
            sid = (parse_qs(urlparse(self.path).query).get("sid") or [""])[0]
            sid = sid or _waku.session.session_id
            self._json({"sid": sid, "rows": _history_rows(sid),
                        "live_full": _LIVE.get(sid),
                        "busy": bool(_BUSY.get(sid))})
        elif path == "/api/search":
            q = (parse_qs(urlparse(self.path).query).get("q") or [""])[0]
            if not q.strip():
                self._json({"results": []})
            else:
                self._json({"results": _search_gord(q) + _search_archive(q)})
        elif path == "/api/memory":
            self._json({"files": _memory_payload()})
        elif path == "/api/skills":
            self._json({"skills": _skills_payload()})
        elif path.startswith("/api/skills/"):
            name = Path(path).name
            payload = _skills_payload()
            found = next((s for s in payload if s["name"] == name), None)
            if found is None:
                self._text("not found", 404)
            else:
                self._json(found)
        elif path == "/api/usage":
            self._json(_usage_payload())
        elif path == "/api/tasks":
            self._json(_tasks_payload())
        elif path == "/api/ask":
            from waku.ops import ask as ask_store
            self._json(ask_store.load(_settings.home) or {"status": "none"})
        elif path == "/api/agents":
            global _agents_data, _agents_probing
            _agents_data = _load_agents()
            if _agents_data and not _agents_probing:
                _agents_probing = True
                threading.Thread(target=_probe_agents_worker, daemon=True).start()
            self._json({"agents": _agents_payload()})
        else:
            self._text("not found", 404)

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        if not self._authed() or not self._origin_ok():
            _gui_log(f"auth: rejected POST {path} origin={self.headers.get('Origin')}")
            self._json({"ok": False, "error": "unauthorized"}, code=401)
            return
        body = self._body()
        if path == "/api/chat":
            text = (body.get("text") or "").strip()
            if not text:
                self._json({"ok": False, "error": "пустое сообщение"})
                return
            handled = self._commands(text)
            if handled is not None:
                self._json({"ok": True, "command": handled})
                return
            sid = (body.get("sid") or _waku.session.session_id).strip() or "default"
            with _lock:
                if _BUSY.get(sid):
                    self._json({"ok": False,
                                "error": "в этом чате GORD ещё отвечает — дождись или нажми Стоп"})
                    return
                _BUSY[sid] = True
                _PENDING_TITLES[sid] = _short_title(text)
            push("busy", sid=sid, busy=True)
            push("sessions", sessions=_sessions_payload())  # the chat appears NOW
            threading.Thread(target=_run_turn, args=(sid, text), daemon=True).start()
            self._json({"ok": True})
        elif path == "/api/stop":
            if body.get("all"):
                # User report 24.08: the Stop button only hit the ACTIVE
                # session while turns ran elsewhere — "кнопка не работает".
                # Stop means STOP: abort every busy turn.
                with _lock:
                    busy_now = [s for s, b in _BUSY.items() if b]
                stopped = [_abort_turn(s) for s in busy_now]
                self._json({"ok": True, "stopped": busy_now,
                            "aborted": sum(1 for r in stopped if r)})
                return
            sid = (body.get("sid") or _waku.session.session_id).strip() or "default"
            self._json({"ok": _abort_turn(sid)})
        elif path == "/api/session":
            action = body.get("action")
            if action == "new":
                sid = datetime.now().strftime("tui-%Y%m%d-%H%M%S")
                with _lock:
                    _waku.session.start_new(sid)
                push("session_changed", sid=sid)
            elif action == "switch":
                sid = body.get("sid") or ""
                with _lock:
                    _waku.session.start_new(sid)
                push("session_changed", sid=sid)
            elif action == "clear":
                with _lock:
                    _waku.session.start_new(_waku.session.session_id)
                push("session_changed", sid=_waku.session.session_id)
            elif action == "delete":
                sid = body.get("sid") or ""
                try:
                    _waku.conn.execute("DELETE FROM chat_log WHERE session_id = ?", (sid,))
                    _waku.conn.commit()
                except Exception as exc:  # BLE001
                    self._json({"ok": False, "error": str(exc)})
                    return
                titles = _titles()
                if sid in titles:
                    titles.pop(sid, None)
                    _save_titles(titles)
                _drop_view(sid)
                if sid == _waku.session.session_id:
                    with _lock:
                        _waku.session.start_new("default")
                    push("session_changed", sid="default")
                push("sessions", sessions=_sessions_payload())
            elif action == "rename":
                sid = body.get("sid") or ""
                title = _short_title(body.get("title") or "", 48)
                if not sid or not title:
                    self._json({"ok": False, "error": "need sid + title"})
                    return
                titles = _titles()
                titles[sid] = title
                _save_titles(titles)
                push("sessions", sessions=_sessions_payload())
            else:
                self._json({"ok": False, "error": "unknown action"})
                return
            self._json({"ok": True, "session": _waku.session.session_id,
                        "sessions": _sessions_payload()})
        elif path == "/api/model":
            msg = _apply_model(body.get("provider", ""), body.get("model", ""),
                               body.get("small", ""))
            self._json({"ok": True, "text": msg, **_model_payload()})
        elif path == "/api/key":
            value = (body.get("value") or "").strip()
            if not value:
                self._json({"ok": False, "error": "пустой ключ"})
                return
            msg = _apply_key(value)
            self._json({"ok": True, "text": msg, **_key_payload()})
        elif path == "/api/model/check":
            msg = start_model_check(body.get("provider") or None)
            self._json({"ok": True, "text": msg, **dict(_check_progress)})
        elif path == "/api/memory":
            text = _memory_append(body.get("file", ""), body.get("text", ""))
            self._json({"ok": True, "text": text})
        elif path == "/api/tasks":
            text = _tasks_action(body)
            self._json({"ok": True, "text": text, **_tasks_payload()})
        elif path == "/api/ask":
            from waku.ops import ask as ask_store
            ok = ask_store.answer(_settings.home, body.get("id", ""),
                                  body.get("answer", ""))
            self._json({"ok": ok})
            if ok:
                push("ask_answered", sid=_waku.session.session_id)
        elif path == "/api/term":
            self._json({"ok": True})
            _run_term(body.get("cmd", ""))
        elif path == "/api/term/stop":
            _stop_term()
            self._json({"ok": True})
        elif path == "/api/agent":
            _agent_control(body.get("action", ""), body.get("name", ""), self)
        elif path == "/api/op":
            self._json({"ok": True})
            _launch_op(body.get("op", ""), body.get("goal", ""))
        else:
            self._text("not found", 404)

    # ---------------------------------------------------------------
    def _commands(self, text: str):
        """In-chat commands handled locally, like the TUI version."""
        cmd = text.lower()
        if cmd in ("/new", "/новая"):
            sid = datetime.now().strftime("tui-%Y%m%d-%H%M%S")
            with _lock:
                _waku.session.start_new(sid)
            push("session_changed", sid=sid)
            return "новая сессия"
        if cmd in ("/clear", "/очистить"):
            with _lock:
                _waku.session.start_new(_waku.session.session_id)
            push("session_changed", sid=_waku.session.session_id)
            return "чат очищен"
        if cmd in ("/help", "/помощь"):
            return ("команды: /new новая сессия · /clear очистить чат · "
                    "/help справка · /start <агент> · /stop <агент>")
        if text.startswith("/start") or text.startswith("/stop"):
            name = text.split(maxsplit=1)[1].strip() if len(text.split()) > 1 else ""
            if not name:
                return "укажи имя агента: /start <имя>"
            from io import StringIO
            from contextlib import redirect_stdout
            from waku.ops import aggregators
            data = _load_agents()
            if name not in data:
                return f"{name} — нет в реестре (смотри вкладку Агенты)"
            buf = StringIO()
            with redirect_stdout(buf):
                if text.startswith("/start"):
                    aggregators._start(_settings, name, data[name])
                else:
                    aggregators._stop(_settings, name)
            push("agent", agents=_agents_payload())
            return buf.getvalue().strip()
        return None


# ---------------------------------------------------------------- lifecycle

def _pick_port() -> int:
    """Stable default port 64700 (WAKU_GUI_PORT overrides); falls back to a
    free random port when the default is taken by another instance."""
    try:
        port = int(os.getenv("WAKU_GUI_PORT", "64700"))
    except ValueError:
        port = 64700
    if port <= 0:
        return 0
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", port))
        s.close()
        return port
    except OSError:
        s.close()
        return 0


class _QuietHTTPServer(ThreadingHTTPServer):
    """Browsers abort SSE/fetch connections constantly (reload, tab close);
    socketserver would dump a full ConnectionResetError traceback per abort.
    Log one short line instead — the resets are normal, not errors."""

    def handle_error(self, request, client_address) -> None:
        import sys

        exc = sys.exception()
        if isinstance(exc, (ConnectionResetError, ConnectionAbortedError,
                            BrokenPipeError, TimeoutError)):
            _gui_log(f"net: клиент {client_address[0]} оборвал соединение ({type(exc).__name__})")
            return
        super().handle_error(request, client_address)


def start(settings, waku) -> str:
    """Starts the HTTP server on a free port (daemon thread) and returns URL."""
    from waku.ops.aggregators import _load

    def _excepthook(args) -> None:
        # Any thread dying with an exception must leave a trace in gui.log:
        # the window may look alive while its worker threads are gone, and
        # "внезапно перестало работать" is almost always one of these.
        import traceback
        try:
            tb = "".join(traceback.format_exception(
                args.exc_type, args.exc_value, args.exc_traceback))[-2000:]
            _gui_log(f"thread {args.thread.name} died: "
                     f"{args.exc_type.__name__}: {args.exc_value}\n{tb}")
        except Exception:  # BLE001
            pass

    global _waku, _settings, _httpd, _TITLES_FILE, _AUTH_TOKEN, _PORT
    if threading.excepthook is threading.__excepthook__:
        threading.excepthook = _excepthook
    _waku = waku
    _settings = settings
    _TITLES_FILE = settings.home / "session_titles.json"
    _agents_data = _load(settings)
    # Loopback auth: random per boot unless pinned via WAKU_GUI_TOKEN (tests,
    # scripts). Mirrored to .waku/gui.token so gord-restart.bat / curl can
    # read the CURRENT token without scraping the log.
    _AUTH_TOKEN = os.getenv("WAKU_GUI_TOKEN") or secrets.token_urlsafe(24)
    try:
        tok_file = settings.ensure_home() / "gui.token"
        tok_file.write_text(_AUTH_TOKEN, encoding="utf-8")
        try:
            os.chmod(tok_file, 0o600)
        except OSError:
            pass
    except Exception as exc:  # BLE001 — window still works over loopback+origin
        _gui_log(f"auth: cannot write gui.token: {exc}")
    _httpd = _QuietHTTPServer(("127.0.0.1", _pick_port()), Handler)
    threading.Thread(target=_httpd.serve_forever, daemon=True).start()
    _PORT = _httpd.server_address[1]
    return f"http://127.0.0.1:{_PORT}/?t={_AUTH_TOKEN}"


def shutdown() -> None:
    for proc in _procs:
        if proc.poll() is None:
            try:
                proc.terminate()
            except Exception:  # BLE001
                pass
    if _httpd:
        _httpd.shutdown()
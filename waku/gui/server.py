"""Local HTTP backend for the GORD desktop window.

ThreadingHTTPServer + Server-Sent Events, stdlib only. The window JS reads
/api/* via fetch and receives live events (text deltas, tool calls, gates,
agent status, ops output) on one SSE stream. The only new dependency for the
whole GUI is pywebview itself (the window shell); everything in here is
http.server — same constraint as waku/gateway/whatsapp.py.

API surface (all JSON except / and /static/*):
  GET  /api/state                -> {busy, session, sessions, ops_run}
  GET  /api/stream               -> SSE: turn_start/text/tool/gate/consolidation/
                                     stream_fallback/done/stopped/error/busy/
                                     sessions/agent/op_line/op_done
  POST /api/chat   {text}        -> start a turn (200 means "accepted")
  POST /api/stop                 -> abort the running turn
  POST /api/session {action, sid?} -> new | switch | clear
  GET  /api/agents               -> registry + statuses (probed in worker)
  POST /api/agent  {action, name} -> start | stop a registered agent
  POST /api/op     {op, goal?}   -> run dry/apply/deep/goal/resume/sessions
"""

from __future__ import annotations

import json
import subprocess
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

# ---------------------------------------------------------------- state

_waku = None
_settings = None
_httpd = None
_lock = threading.Lock()
_STOP = threading.Event()      # set to abort the running turn
_busy = False
_procs: list[subprocess.Popen] = []

# SSE: one rolling buffer + one condition; every live connection keeps its
# own cursor. Events are tiny JSON dicts, so buffering 2000 is cheap.
_events: list[dict] = []
_event_cursor = 0
_event_consumers = set()
_cond = threading.Condition()

# agent status cache (stale-while-revalidate, same as the TUI)
_agents_data: dict = {}
_agents_status: dict = {}
_agents_probing = False

_HTML_DIR = Path(__file__).parent / "static"


def push(kind: str, **data) -> None:
    """Append one event and wake every SSE consumer."""
    global _event_cursor
    with _cond:
        _events.append({"kind": kind, **data})
        if len(_events) > 2000:
            _events.pop(0)
            _event_cursor -= 1
        _event_cursor += 1
        _cond.notify_all()


def _session_rows() -> list[tuple[str, str, int]]:
    try:
        rows = _waku.conn.execute(
            "SELECT session_id, MAX(created_at) AS last, COUNT(*) AS n "
            "FROM chat_log GROUP BY session_id ORDER BY last DESC LIMIT 40"
        ).fetchall()
        return [(r["session_id"], r["last"] or "", r["n"]) for r in rows]
    except Exception:  # BLE001
        return []


def _fmt_when(ts: str) -> str:
    try:
        dt = datetime.strptime(ts[:19], "%Y-%m-%d %H:%M:%S")
    except Exception:
        return "недавно"
    now = datetime.now()
    if dt.date() == now.date():
        return dt.strftime("%H:%M")
    return dt.strftime("%d.%m %H:%M")


def _sessions_payload() -> list[dict]:
    out = []
    for sid, last, n in _session_rows():
        out.append({"id": sid, "when": _fmt_when(last), "count": n,
                    "current": sid == _waku.session.session_id})
    return out


def _render_tool(ev: dict) -> str:
    args = ", ".join(f"{k}={str(v)[:40]}" for k, v in (ev.get("args") or {}).items())
    output = str(ev.get("output") or "")
    preview = output[:500].replace("\n", " ")[:500]
    return f"инструмент · {ev.get('tool')}\n({args})\n{preview}"


def _run_turn(user: str) -> None:
    """Worker thread: same lifecycle as the TUI turn, events -> SSE."""
    reply_parts: list[str] = []

    class StopTurn(Exception):
        pass

    def observer(kind: str, ev: dict) -> None:
        if _STOP.is_set():
            raise StopTurn()
        if kind == "text":
            reply_parts.append(ev.get("delta", ""))
            push("text", delta=ev.get("delta", ""), full="".join(reply_parts))
        elif kind == "tool":
            push("tool", text=_render_tool(ev))
        elif kind == "gate":
            push("gate", decision=ev.get("decision", ""),
                 reason=ev.get("reason", ""))
        elif kind == "consolidation":
            push("consolidation", new_facts=ev.get("new_facts", 0))
        elif kind == "stream_fallback":
            push("stream_fallback", error=ev.get("error", ""))

    try:
        with _lock:
            result = _waku.respond(user, observer=observer, source="gui",
                                   stream=True)
    except StopTurn:
        push("stopped")
    except Exception as exc:  # BLE001: surface as text, keep the window alive
        push("error", error=str(exc))
    else:
        if not reply_parts:
            push("text", delta=result.reply, full=result.reply)
        push("done")
    finally:
        global _busy
        _busy = False
        _STOP.clear()
        push("busy", busy=False)
        push("sessions", sessions=_sessions_payload())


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

    # -- SSE --------------------------------------------------------
    def _sse(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        cursor = -1
        with _cond:
            _event_consumers.add(self)
        try:
            while True:
                with _cond:
                    _cond.wait(timeout=10)
                    if cursor < 0:               # catch up with the buffer
                        cursor = _event_cursor - len(_events)
                    items = _events[max(0, cursor - _event_cursor + len(_events)):]
                    cursor += len(items)
                for ev in items:
                    self.wfile.write(
                        f"data: {json.dumps(ev, ensure_ascii=False)}\n\n".encode("utf-8"))
                    self.wfile.flush()
                self.wfile.write(b": ping\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            with _cond:
                _event_consumers.discard(self)

    # -- routes -----------------------------------------------------
    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path == "/":
            self._file("index.html")
        elif path.startswith("/static/"):
            self._file(Path(path).name)
        elif path == "/api/stream":
            self._sse()
        elif path == "/api/state":
            self._json({
                "busy": _busy, "session": _waku.session.session_id,
                "sessions": _sessions_payload(), "agents": _agents_payload(),
            })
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
            global _busy
            if _busy:
                self._json({"ok": False, "error": "GORD ещё отвечает — дождись или нажми Стоп"})
                return
            _busy = True
            _STOP.clear()
            push("busy", busy=True)
            threading.Thread(target=_run_turn, args=(text,), daemon=True).start()
            self._json({"ok": True})
        elif path == "/api/stop":
            if _busy:
                _STOP.set()
            self._json({"ok": True})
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
            else:
                self._json({"ok": False, "error": "unknown action"})
                return
            self._json({"ok": True, "session": _waku.session.session_id,
                        "sessions": _sessions_payload()})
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

def start(settings, waku) -> str:
    """Starts the HTTP server on a free port (daemon thread) and returns URL."""
    from waku.ops.aggregators import _load

    global _waku, _settings, _httpd
    _waku = waku
    _settings = settings
    _agents_data = _load(settings)
    _httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=_httpd.serve_forever, daemon=True).start()
    port = _httpd.server_address[1]
    return f"http://127.0.0.1:{port}/"


def shutdown() -> None:
    for proc in _procs:
        if proc.poll() is None:
            try:
                proc.terminate()
            except Exception:  # BLE001
                pass
    if _httpd:
        _httpd.shutdown()
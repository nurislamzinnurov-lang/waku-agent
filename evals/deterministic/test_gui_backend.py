"""OFFLINE checks for the GORD window backend (waku/gui): the SSE ring that
carries every chat event, the health self-diagnosis, and the silence
watchdog that force-stops a turn which stopped producing events.

No network, no window, no real turn: the ring and the health payload are
pure functions; the watchdog is exercised through a tiny fake responder.
Born from the "window hangs / chats die silently" bug family — each of these
once looked like an un-debuggable black box and now has a 0/1 check.
"""

from __future__ import annotations

import time

import pytest

from waku.gui import server
from waku.gui import sse


# --------------------------------------------------------------- SSE ring

@pytest.fixture(autouse=True)
def clean_ring():
    """Every test starts with an empty ring so cursors are predictable."""
    with sse._cond:
        sse._events.clear()
        sse._cursor = 0
        sse._consumers.clear()
    yield
    with sse._cond:
        sse._events.clear()
        sse._cursor = 0
        sse._consumers.clear()


def test_push_appends_tagged_event():
    sse.push("text", sid="s1", delta="hi", full="hi")
    with sse._cond:
        assert len(sse._events) == 1
        assert sse._events[-1] == {"kind": "text", "sid": "s1", "delta": "hi", "full": "hi"}


def test_connection_receives_events_in_order():
    sse.push("busy", sid="s1", busy=True)
    conn = sse.connect()
    got = conn.tick(timeout=0.05)
    assert [e["kind"] for e in got] == ["busy"]
    assert got[0]["sid"] == "s1"
    sse.push("text", sid="s1", delta="a", full="a")
    sse.push("text", sid="s1", delta="b", full="ab")
    assert [e["delta"] for e in conn.tick(timeout=0.05)] == ["a", "b"]
    assert conn.tick(timeout=0.05) == ()
    conn.close()


def test_new_connection_catches_up_from_the_oldest_buffered_event():
    """A reconnect must never lose what already happened while it was down:
    the first tick returns the whole tail, not just events after open()."""
    sse.push("tool", sid="s1", tool="bash")
    sse.push("text", sid="s1", delta="x", full="x")
    conn = sse.connect()
    got = conn.tick(timeout=0.05)
    assert [e["kind"] for e in got] == ["tool", "text"]
    conn.close()


def test_closed_connection_stops_receiving():
    conn = sse.connect()
    conn.tick(timeout=0.05)
    conn.close()
    sse.push("done", sid="s1")
    assert conn.tick(timeout=0.05) == ()  # no exception, just nothing


def test_ring_drops_oldest_past_capacity():
    for i in range(sse.MAX_EVENTS + 10):
        sse.push("text", sid="s1", delta=str(i), full=str(i))
    with sse._cond:
        assert len(sse._events) == sse.MAX_EVENTS
    conn = sse.connect()
    got = conn.tick(timeout=0.05)
    # the first 10 events were evicted; the tail is fully delivered
    assert got[0]["delta"] == "10"
    assert got[-1]["delta"] == str(sse.MAX_EVENTS + 9)
    conn.close()


# ------------------------------------------------------------ health

class _FakeConn:
    """A conn whose execute() is healthy, or raises when told to."""

    def __init__(self, broken=False):
        self.broken = broken

    def execute(self, sql):
        if self.broken:
            raise RuntimeError("database is locked")
        class _Row:
            def fetchone(self):
                return (1,)
        return _Row()


class _FakeSettings:
    provider = "dashscope"
    model = "qwen3.8-max"
    small_model = "qwen-flash"


def test_health_payload_reports_db_and_key(monkeypatch):
    server._waku = type("W", (), {"conn": _FakeConn()})()
    server._settings = _FakeSettings()
    monkeypatch.setenv("DASHSCOPE_API_KEYS", "sk-test-123")
    h = server._health_payload()
    assert h["ok"] is True
    assert h["db"] is True
    assert h["key_set"] is True
    assert h["key_env"] == "DASHSCOPE_API_KEYS"
    assert h["model"] == "qwen3.8-max"
    assert h["uptime_s"] >= 0


def test_health_payload_survives_a_broken_db(monkeypatch):
    server._waku = type("W", (), {"conn": _FakeConn(broken=True)})()
    server._settings = _FakeSettings()
    monkeypatch.delenv("DASHSCOPE_API_KEYS", raising=False)
    h = server._health_payload()
    assert h["db"] is False
    assert h["key_set"] is False
    assert h["ok"] is True  # health check itself never crashes


# -------------------------------------------------------- silence watchdog

def test_watchdog_kills_a_silent_turn(monkeypatch):
    """A turn that emits nothing must be force-stopped after the silence
    timeout, with a readable error pushed to the window."""
    server._BUSY = {}
    server._STOPS = {}
    monkeypatch.setenv("WAKU_GUI_SILENCE_TIMEOUT", "30")

    events = []
    sid = "s-watchdog"

    def fake_respond(user, **kw):
        # a silently hung responder: waits forever, never calls observer
        observer = kw["observer"]
        time.sleep(10)
        return type("R", (), {"reply": "too late"})()

    monkeypatch.setattr(server, "_silence_timeout", lambda: 1.0)  # test wants fast

    view = type("V", (), {"respond": staticmethod(fake_respond)})()
    monkeypatch.setattr(server, "_view_for", lambda s: view)
    monkeypatch.setattr(server, "_session_rows", lambda: [])
    monkeypatch.setattr(server, "_sessions_payload", lambda: [])

    import threading
    t = threading.Thread(target=server._run_turn, args=(sid, "ping"))
    t.start()
    deadline = time.monotonic() + 15  # fake_respond sleeps 10s before it returns
    while time.monotonic() < deadline:
        with sse._cond:
            events = list(sse._events)
        if any(e.get("kind") == "error" for e in events) and \
           any(e.get("kind") == "busy" for e in events):
            break
        time.sleep(0.05)
    t.join(timeout=1)

    kinds = [e.get("kind") for e in events]
    assert "error" in kinds
    err = next(e for e in events if e.get("kind") == "error")
    assert "молчал" in err["error"]
    assert "busy" in [e.get("kind") for e in events]  # busy was reset
    assert server._BUSY.get(sid, False) is False


def test_watchdog_stays_quiet_while_events_flow(monkeypatch):
    """The watchdog must NOT fire on a busy-but-alive turn (events keep
    coming); it only kills total silence."""
    server._BUSY = {}
    server._STOPS = {}
    monkeypatch.setenv("WAKU_GUI_SILENCE_TIMEOUT", "30")

    sid = "s-alive"

    def fake_respond(user, **kw):
        observer = kw["observer"]
        for i in range(6):  # an event every 0.5s for 3s < 30s timeout
            observer("text", {"delta": "x", "full": "x" * (i + 1)})
            time.sleep(0.5)
        return type("R", (), {"reply": "ok"})()

    view = type("V", (), {"respond": staticmethod(fake_respond)})()
    monkeypatch.setattr(server, "_view_for", lambda s: view)
    monkeypatch.setattr(server, "_session_rows", lambda: [])
    monkeypatch.setattr(server, "_sessions_payload", lambda: [])

    import threading
    t = threading.Thread(target=server._run_turn, args=(sid, "ping"))
    t.start()
    t.join(timeout=12)
    assert not t.is_alive()
    with sse._cond:
        kinds = [e.get("kind") for e in sse._events]
    assert "error" not in kinds
    assert "done" in kinds


def test_silence_timeout_is_clamped_and_overridable(monkeypatch):
    monkeypatch.setenv("WAKU_GUI_SILENCE_TIMEOUT", "3")
    assert server._silence_timeout() == 30.0  # never below the floor
    monkeypatch.setenv("WAKU_GUI_SILENCE_TIMEOUT", "abc")
    assert server._silence_timeout() == 240.0  # garbage -> default
    monkeypatch.setenv("WAKU_GUI_SILENCE_TIMEOUT", "500")
    assert server._silence_timeout() == 500.0


def test_stop_hard_stops_a_turn_stuck_before_any_event(monkeypatch):
    """Regression: 'Стоп не работает'. The turn thread was stuck in a way no
    flag or stream-close could interrupt (TTFT wait before the stream object
    exists / non-stream fallback call) — Stop used to appear dead until the
    provider answered or the 240s silence timer fired. Now the watchdog
    hard-stops within the grace: the chat says 'stopped' and busy frees, even
    though the thread itself can't be killed."""
    import threading

    server._BUSY = {}
    server._STOPS = {}
    server._TURN_IDS = {}
    server._HARD = {}
    monkeypatch.setenv("WAKU_GUI_SILENCE_TIMEOUT", "30")
    monkeypatch.setenv("WAKU_GUI_STOP_GRACE", "1")

    sid = "s-hardstop"

    def fake_respond(user, **kw):
        # a turn wedged in a provider call: emits NOTHING, never returns
        time.sleep(30)

    view = type("V", (), {"respond": staticmethod(fake_respond)})()
    monkeypatch.setattr(server, "_view_for", lambda s: view)
    monkeypatch.setattr(server, "_session_rows", lambda: [])
    monkeypatch.setattr(server, "_sessions_payload", lambda: [])
    monkeypatch.setattr(server, "_stop_grace", lambda: 1.0)

    t = threading.Thread(target=server._run_turn, args=(sid, "ping"))
    t.start()
    time.sleep(0.5)                      # let the turn arm its watchdog
    assert server._abort_turn(sid) is True   # user presses Stop

    deadline = time.monotonic() + 8      # grace 1s + slack — not 30s, not 240s
    while time.monotonic() < deadline:
        with sse._cond:
            events = list(sse._events)
        if any(e.get("kind") == "stopped" for e in events) and \
           server._BUSY.get(sid, True) is False:
            break
        time.sleep(0.05)
    with sse._cond:
        kinds = {e.get("kind") for e in events}
    assert "stopped" in kinds, f"Stop must free the UI fast, got kinds={kinds}"
    assert server._BUSY.get(sid, True) is False    # UI free to send again
    t.join(timeout=0.2)                            # worker still wedged -> daemon


def test_new_turn_after_hard_stop_stays_own_busy_state(monkeypatch):
    """The wedged worker's finally must not clobber a NEW turn started after
    the hard-stop freed the UI (the old 'Stop doesn't work' mess was also a
    busy-flag race)."""
    import threading

    server._BUSY = {}
    server._STOPS = {}
    server._TURN_IDS = {}
    server._HARD = {}
    monkeypatch.setenv("WAKU_GUI_SILENCE_TIMEOUT", "30")
    monkeypatch.setenv("WAKU_GUI_STOP_GRACE", "1")

    sid = "s-race"

    def wedged(user, **kw):
        time.sleep(2.0)                      # stuck turn, returns after 2s

    def quick(user, **kw):
        kw["observer"]("text", {"delta": "ok", "full": "ok"})
        return type("R", (), {"reply": "ok"})()
    views = {"wedged": type("V", (), {"respond": staticmethod(wedged)})(),
             "quick": type("V", (), {"respond": staticmethod(quick)})()}
    current = ["wedged"]
    monkeypatch.setattr(server, "_view_for",
                        lambda s: views[current[0]])
    monkeypatch.setattr(server, "_session_rows", lambda: [])
    monkeypatch.setattr(server, "_sessions_payload", lambda: [])
    monkeypatch.setattr(server, "_stop_grace", lambda: 1.0)

    t1 = threading.Thread(target=server._run_turn, args=(sid, "x"))
    t1.start()
    time.sleep(0.3)
    server._abort_turn(sid)
    # hard-stop fires ~1s later; wait for the UI to free
    deadline = time.monotonic() + 6
    while time.monotonic() < deadline and server._BUSY.get(sid, True):
        time.sleep(0.05)
    assert server._BUSY.get(sid, False) is False

    current[0] = "quick"                     # a NEW turn now runs on the session
    t2 = threading.Thread(target=server._run_turn, args=(sid, "y"))
    t2.start()
    t2.join(timeout=8)
    assert not t2.is_alive()
    t1.join(timeout=4)                       # wedged worker comes back later
    with sse._cond:
        kinds = [e.get("kind") for e in sse._events]
    assert kinds.count("done") == 1          # only the newcomer finished
    assert server._BUSY.get(sid, False) is False  # busy ended clean


def test_sessions_payload_carries_last_at(monkeypatch):
    """The sidebar groups sessions by date (Сегодня/Вчера/…); the grouping is
    done on the client from `last_at`, so the payload must keep the raw
    timestamp alongside the human-readable `when`."""
    class FakeSession:
        def __init__(self, sid, last_at):
            self.session_id = sid
            self.last_at = last_at

    server._waku = type("W", (), {"memory": type("M", (), {
        "list_sessions": staticmethod(lambda: [
            {"id": "a", "title": "first", "messages": 3,
             "started_at": "2026-08-13 10:00:00", "last_at": "2026-08-14 12:00:00"},
            {"id": "b", "title": "(empty)", "messages": 1,
             "started_at": "2026-08-11 09:00:00", "last_at": "2026-08-12 08:30:00"},
        ]),
    })(),
        "session": type("S", (), {"session_id": "a"})()})()
    monkeypatch.setattr(server, "_titles", lambda: {})
    monkeypatch.setattr(server, "_short_title", lambda s: s)

    out = server._sessions_payload()
    assert out[0]["last_at"] == "2026-08-14 12:00:00"
    assert out[0]["when"]   # human-readable label still present
    assert out[1]["last_at"] == "2026-08-12 08:30:00"
    assert out[0]["current"] is True
    assert out[1]["current"] is False


def test_live_full_carries_a_mid_turn_reply_across_reopen(monkeypatch):
    """Regression: 'история сессии не сохраняется при переключении'. A chat
    reopened mid-turn used to rebuild from /api/history, which only holds
    FINISHED turns — so the in-flight reply vanished and the front-end wipe
    showed an empty chat that refilled only when new deltas arrived. The
    observer now mirrors the accumulated text into _LIVE, /api/history serves
    it, and the turn's end clears it (the finished row pair takes over)."""
    import threading

    server._BUSY = {}
    server._STOPS = {}
    server._TURN_IDS = {}
    server._HARD = {}
    server._LIVE = {}
    monkeypatch.setenv("WAKU_GUI_SILENCE_TIMEOUT", "30")

    sid = "s-live"
    got_live = {}

    def fake_respond(user, **kw):
        observer = kw["observer"]
        observer("text", {"delta": "Приве", "full": "Приве"})
        observer("text", {"delta": "т!", "full": "Привет!"})
        got_live["mid"] = server._LIVE.get(sid)  # the mirror writes synchronously
        time.sleep(0.3)  # keep the turn open so the assert lands mid-turn
        return type("R", (), {"reply": "Привет!"})()

    view = type("V", (), {"respond": staticmethod(fake_respond)})()
    monkeypatch.setattr(server, "_view_for", lambda s: view)
    monkeypatch.setattr(server, "_session_rows", lambda: [])
    monkeypatch.setattr(server, "_sessions_payload", lambda: [])

    t = threading.Thread(target=server._run_turn, args=(sid, "hi"))
    t.start()
    time.sleep(0.2)
    assert server._LIVE.get(sid) == "Привет!"  # a reopen here would seed the bubble
    t.join(timeout=12)
    assert not t.is_alive()
    assert server._LIVE.get(sid) is None  # turn over: history has the row pair


# --------------------------------------------------------- ask_user routes

def test_ask_route_lives_in_get_and_post():
    """The window polls GET /api/ask after every done/stopped and POSTs the
    answer; both routes must survive refactors (same net as dashboard_routes)."""
    import inspect
    src = inspect.getsource(server)
    assert 'path == "/api/ask"' in src
    assert 'ask_store.answer(_settings.home' in src


def test_ask_payload_round_trip(tmp_path, monkeypatch):
    """GET returns what the modal reads; POST consumes it once."""
    from waku.ops import ask as ask_store
    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    ask_store.save(home, "какой стек?", ["Python", "Go"])

    monkeypatch.setattr(server, "_settings", type("S", (), {"home": home})())
    from waku.ops import ask as again
    data = again.load(home)
    assert data["status"] == "pending"
    assert data["id"]
    assert data["question"] == "какой стек?"
    assert data["options"] == ["Python", "Go"]

    ok = again.answer(home, data["id"], "Python")
    assert ok is True
    assert again.load(home)["status"] == "answered"
    assert "Python" in again.prompt_block(home)
    assert again.prompt_block(home) == ""  # injected exactly once

# -------------------------------------------------- loopback auth (23.08)

def _fake_handler(path="", headers=None):
    """A Handler shell with just the attributes _authed/_origin_ok read."""
    h = object.__new__(server.Handler)
    h.path = path
    h.headers = headers or {}
    return h


def test_auth_rejects_missing_or_wrong_token(monkeypatch):
    monkeypatch.setattr(server, "_AUTH_TOKEN", "sekrit")
    monkeypatch.setattr(server, "_PORT", 64700)
    assert server.Handler._authed(_fake_handler("/api/health")) is False
    assert server.Handler._authed(_fake_handler("/api/health?t=wrong")) is False
    assert server.Handler._authed(
        _fake_handler("/api/health?t=sekrit")) is True
    assert server.Handler._authed(
        _fake_handler("/api/health", {"X-GORD-Token": "sekrit"})) is True


def test_auth_disabled_without_token_means_open_loopback(monkeypatch):
    # boot path always mints a token; empty token = tests/legacy, fail-open
    # only for local static files — /api still requires a non-empty match.
    monkeypatch.setattr(server, "_AUTH_TOKEN", "")
    assert server.Handler._authed(_fake_handler("/api/health?t=x")) is False


def test_origin_check_blocks_cross_origin_posts(monkeypatch):
    monkeypatch.setattr(server, "_PORT", 64700)
    ok = _fake_handler("/api/chat", {"Origin": "http://127.0.0.1:64700"})
    evil = _fake_handler("/api/chat", {"Origin": "http://evil.example"})
    curl = _fake_handler("/api/chat")  # no Origin (curl/bat health checks)
    assert server.Handler._origin_ok(ok) is True
    assert server.Handler._origin_ok(evil) is False
    assert server.Handler._origin_ok(curl) is True


# ------------------------------------------------------ monitor payload

class _MonRow:
    def __init__(self, d):
        self._d = d

    def __getitem__(self, k):
        return self._d[k]


class _MonConn:
    """execute(sql) -> count rows; execute(sql, params) -> last message."""

    def __init__(self, previews):
        self.previews = previews  # sid -> (role, content)

    def execute(self, sql, params=()):
        if params:
            role, content = self.previews.get(params[0], ("", ""))
            return type("R", (), {"fetchone": lambda s: _MonRow(
                {"role": role, "content": content})})()
        raise AssertionError("unexpected query")


class _MonMemory:
    def __init__(self, sessions):
        self._s = sessions

    def list_sessions(self):
        return self._s


def test_monitor_payload_reports_busy_live_and_preview(monkeypatch):
    app = type("W", (), {})()
    app.conn = _MonConn({
        "sid-a": ("assistant", "первый ответ  " * 40),  # long -> trimmed
        "sid-b": ("user", "вопрос юзера"),
    })
    app.memory = _MonMemory([
        {"id": "sid-a", "title": "(empty)", "last_at": "2026-08-23 10:00:00",
         "messages": 4},
        {"id": "sid-b", "title": "(empty)", "last_at": "2026-08-23 11:00:00",
         "messages": 2},
    ])
    app.session = type("S", (), {"session_id": "sid-a"})()
    old = (server._waku, server._titles_cache)
    server._waku = app
    monkeypatch.setattr(server, "_TITLES_FILE", None)
    with server._lock:
        server._BUSY.clear()
        server._BUSY["sid-b"] = True
        server._LIVE.clear()
        server._LIVE["sid-b"] = "стрим идёт прямо сейчас"
    try:
        rows = server._monitor_payload()
        by_id = {r["id"]: r for r in rows}
        a, b = by_id["sid-a"], by_id["sid-b"]
        assert a["busy"] is False and a["count"] == 4
        assert a["preview"].startswith("первый ответ") and len(a["preview"]) <= 160
        assert a["who"] == "assistant"
        assert b["busy"] is True and b["live"] is True
        assert b["preview"] == "стрим идёт прямо сейчас"  # live stream wins
    finally:
        server._waku = old[0]
        server._titles_cache.clear()
        with server._lock:
            server._BUSY.clear()
            server._LIVE.clear()


def test_pending_session_appears_in_monitor_before_first_row():
    app = type("W", (), {})()
    app.conn = _MonConn({})
    app.memory = _MonMemory([])
    app.session = type("S", (), {"session_id": "default"})()
    old_waku = server._waku
    server._waku = app
    server._PENDING_TITLES["brand-new"] = "только что задан"
    try:
        rows = server._monitor_payload()
        row = next(r for r in rows if r["id"] == "brand-new")
        assert row["title"] == "только что задан" and row["who"] == "user"
    finally:
        server._waku = old_waku
        server._PENDING_TITLES.pop("brand-new", None)

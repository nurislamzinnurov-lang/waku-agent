"""OFFLINE regression: parallel chats in the GORD window backend.

The "chat 1 stopped while I was in chat 2" bug family: each turn runs in its
own thread with its own per-session view, events are tagged with a sid, and
switching the active session must not touch a turn that is already running.
This test drives THREE real _run_turn threads against a fake streaming model
that answers differently per question — if replies get crossed, saved under
the wrong sid, or a busy flag leaks, the checks below catch it.

No network, no window: the fake client is scripted, the DB is a temp home.
"""

from __future__ import annotations

import threading
import time

import pytest

from evals.helpers import make_waku, text_block, response
from waku.db import connect
from waku.gui import server
from waku.gui import sse


class _EchoStream:
    """Context manager mirroring the anthropic stream shape: yields the reply
    character by character (slowly), then assembles the final message."""

    def __init__(self, client, messages):
        self._client = client
        self._messages = messages
        self._answer = client._answer_for(messages)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    @property
    def text_stream(self):
        for ch in self._answer:
            time.sleep(0.01)
            yield ch

    def get_final_message(self):
        return self._client._msg(self._messages)


class _EchoClient:
    """Streaming fake model: every user question gets a DIFFERENT answer
    (echo), so a crossed reply is immediately visible in the assertions."""

    def __init__(self):
        self.messages = type("M", (), {"create": self._create, "stream": self._stream})()

    @staticmethod
    def _answer_for(messages):
        last = ""
        for m in messages:
            if m.get("role") != "user":
                continue
            c = m.get("content", "")
            if isinstance(c, list):
                c = "".join(getattr(b, "text", "") for b in c
                            if getattr(b, "type", "") == "text")
            last = str(c)
        return "ЭХО:" + last

    def _msg(self, messages):
        return response([text_block(self._answer_for(messages))])

    def _create(self, **kwargs):
        time.sleep(0.01)
        return self._msg(kwargs["messages"])

    def _stream(self, **kwargs):
        return _EchoStream(self, kwargs["messages"])


@pytest.fixture(autouse=True)
def clean_ring():
    with sse._cond:
        sse._events.clear()
        sse._cursor = 0
        sse._consumers.clear()
    yield
    with sse._cond:
        sse._events.clear()
        sse._cursor = 0
        sse._consumers.clear()


@pytest.fixture
def parallel_env(tmp_path, monkeypatch):
    """A real Waku (temp home, fake client) wired into the server globals,
    exactly as gui/app.py does at boot — including the cross-thread conn."""
    app = make_waku(tmp_path, client=_EchoClient(),
                    consolidate_every=10_000)
    app.conn = connect(tmp_path, check_same_thread=False)
    app.memory.conn = app.conn
    old_waku, old_settings = server._waku, server._settings
    old_views, old_busy, old_stops = server._VIEWS, server._BUSY, server._STOPS
    server._waku = app
    server._settings = app.settings
    server._VIEWS, server._BUSY, server._STOPS = {}, {}, {}
    monkeypatch.setattr(server, "_session_rows", lambda: [])
    monkeypatch.setattr(server, "_titles", lambda: {})
    yield app
    server._VIEWS, server._BUSY, server._STOPS = old_views, old_busy, old_stops
    server._waku, server._settings = old_waku, old_settings


def test_three_parallel_chats_keep_their_own_answers(parallel_env):
    """Chat 1 starts; the user switches to chat 2 mid-turn (session switch on
    the shared brain, as /api/session does), chat 3 joins too. Each answer
    must land in ITS OWN chat, busy must reset, and every SSE event must
    carry the right sid."""
    app = parallel_env
    questions = {"sid-a": "вопрос-один", "sid-b": "вопрос-два", "sid-c": "вопрос-три"}

    threads = []
    for i, (sid, q) in enumerate(questions.items()):
        if i:
            time.sleep(0.15)
            with server._lock:
                app.session.start_new(sid)  # switch the shared session mid-run
        t = threading.Thread(target=server._run_turn, args=(sid, q), daemon=True)
        t.start()
        threads.append(t)
    for t in threads:
        t.join(timeout=30)
    time.sleep(0.2)

    rows = app.conn.execute(
        "SELECT session_id, role, content FROM chat_log ORDER BY session_id, id"
    ).fetchall()
    for sid, q in questions.items():
        pair = [r for r in rows if r["session_id"] == sid]
        assert any(r["role"] == "user" for r in pair), f"{sid}: user message lost"
        replies = [r["content"] for r in pair if r["role"] == "assistant"]
        assert replies, f"{sid}: no reply at all"
        assert replies[0] == f"ЭХО:{q}", f"{sid}: crossed reply {replies[0]!r}"

    with server._lock:
        assert not any(server._BUSY.values()), f"busy not reset: {server._BUSY}"

    with sse._cond:
        events = list(sse._events)
    done = [e for e in events if e["kind"] == "done"]
    assert len(done) == 3, f"expected 3 done events, got {len(done)}"
    assert {e["sid"] for e in done} == set(questions)


def test_six_sessions_stress_isolation(parallel_env):
    """СТРЕСС: 6 сессий одновременно (реальный сценарий «5+ чатов на спокухе»).
    Каждая получает свой эхо-ответ, busy везде сбрасывается, done ровно 6,
    и ни один sid не перепутался."""
    app = parallel_env
    sids = [f"stress-{i}" for i in range(6)]
    questions = {sid: f"вопрос-{sid[-1]}" for sid in sids}
    threads = [threading.Thread(target=server._run_turn,
                                args=(sid, questions[sid]), daemon=True)
               for sid in sids]
    for t in threads:
        t.start()
        time.sleep(0.05)  # лёгкий стаггер как при живых кликах в UI
    for t in threads:
        t.join(timeout=60)
    time.sleep(0.2)

    rows = app.conn.execute(
        "SELECT session_id, role, content FROM chat_log ORDER BY session_id, id"
    ).fetchall()
    for sid in sids:
        pair = [r for r in rows if r["session_id"] == sid]
        replies = [r["content"] for r in pair if r["role"] == "assistant"]
        assert replies == [f"ЭХО:{questions[sid]}"], f"{sid}: {replies[:1]!r}"

    with server._lock:
        assert not any(server._BUSY.values()), f"busy leak: {server._BUSY}"
    with sse._cond:
        events = list(sse._events)
    done = [e for e in events if e["kind"] == "done"]
    assert len(done) == 6 and {e["sid"] for e in done} == set(sids)


def test_parallel_chats_reload_correct_history(parallel_env):
    """After two parallel turns, each chat's own history endpoint shows only
    ITS messages — the shared state.db must not interleave conversations."""
    app = parallel_env
    sid1, sid2 = "hist-a", "hist-b"
    t1 = threading.Thread(target=server._run_turn, args=(sid1, "история-а"), daemon=True)
    t2 = threading.Thread(target=server._run_turn, args=(sid2, "история-б"), daemon=True)
    t1.start()
    t2.start()
    t1.join(timeout=30)
    t2.join(timeout=30)

    h1 = [r["role"] for r in server._history_rows(sid1)]
    h2 = [r["role"] for r in server._history_rows(sid2)]
    assert h1 == ["user", "assistant"], h1
    assert h2 == ["user", "assistant"], h2
    c1 = server._history_rows(sid1)
    c2 = server._history_rows(sid2)
    assert c1[0]["content"] == "история-а"
    assert c2[0]["content"] == "история-б"


# ------------------------------------------------------------ stop

class _StuckStream:
    """A stream that hangs "in the network" until close() breaks it — the
    exact case where Stop used to feel dead: the flag was set, but nobody
    was there to read it."""

    def __init__(self, on_open):
        self._on_open = on_open
        self._closed = threading.Event()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def close(self):
        self._closed.set()

    @property
    def text_stream(self):
        self._on_open(self)  # register ourselves as the live stream
        while not self._closed.wait(0.02):
            pass  # stuck until Stop closes the connection
        raise RuntimeError("connection closed by stop")

    def get_final_message(self):
        raise RuntimeError("never finished")


class _StuckClient:
    def __init__(self):
        self.messages = type("M", (), {"create": self._create, "stream": self._stream})()

    def _stream(self, **kwargs):
        return _StuckStream(kwargs.get("on_open"))

    def _create(self, **kwargs):
        raise RuntimeError("stop must abort before the fallback call")


@pytest.fixture
def stuck_env(tmp_path, monkeypatch):
    app = make_waku(tmp_path, client=_StuckClient(), consolidate_every=10_000)
    from waku.db import connect
    app.conn = connect(tmp_path, check_same_thread=False)
    app.memory.conn = app.conn
    old_waku, old_settings = server._waku, server._settings
    old_views, old_busy, old_stops, old_streams = (
        server._VIEWS, server._BUSY, server._STOPS, server._STREAMS)
    server._waku = app
    server._settings = app.settings
    server._VIEWS, server._BUSY, server._STOPS, server._STREAMS = {}, {}, {}, {}
    monkeypatch.setattr(server, "_session_rows", lambda: [])
    monkeypatch.setattr(server, "_titles", lambda: {})
    yield app
    server._VIEWS, server._BUSY, server._STOPS, server._STREAMS = (
        old_views, old_busy, old_stops, old_streams)
    server._waku, server._settings = old_waku, old_settings


def test_stop_closes_a_stuck_stream_immediately(stuck_env):
    """Stop must not wait for the provider: closing the live stream breaks
    the network wait, the turn ends with 'stopped' in well under a second."""
    sid = "stop-1"
    t = threading.Thread(target=server._run_turn, args=(sid, "долгий вопрос"), daemon=True)
    t.start()
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and sid not in server._STREAMS:
        time.sleep(0.02)
    assert sid in server._STREAMS, "the stream was never registered"

    started = time.monotonic()
    assert server._abort_turn(sid) is True
    t.join(timeout=5)
    elapsed = time.monotonic() - started

    assert not t.is_alive(), "turn thread did not die after Stop"
    assert elapsed < 3, f"Stop took {elapsed:.2f}s — must be instant"
    with sse._cond:
        events = list(sse._events)
    kinds = [e["kind"] for e in events if e.get("sid") == sid]
    assert "stopped" in kinds, f"no stopped event: {kinds}"
    assert "busy" in kinds
    assert server._BUSY.get(sid, False) is False
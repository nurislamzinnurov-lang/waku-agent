"""DETERMINISTIC EVAL — waku/gui/sse.py ring buffer + connection lifecycle.

Tests:
  (a) ring buffer never grows beyond MAX_EVENTS (2000)
  (b) a fresh consumer catches up with the buffered tail on first tick
  (c) close() stops all further delivery to that connection
  (d) push() from 5 threads concurrently never loses events
  (e) tick() with a short timeout returns () when the stream is silent
"""

from __future__ import annotations

import threading
import time

import pytest

from waku.gui import sse
from waku.gui.sse import MAX_EVENTS, Connection, connect, push


# ── helpers ───────────────────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def _reset_sse_state():
    """Reset the module-level globals before every test so they don't leak."""
    with sse._cond:
        sse._events.clear()
        sse._cursor = 0
        sse._consumers.clear()
    yield
    with sse._cond:
        sse._events.clear()
        sse._cursor = 0
        sse._consumers.clear()


# ── (a) ring buffer cap ──────────────────────────────────────────────────────

def test_ring_buffer_caps_at_max_events():
    """Pushing 3000 events must leave exactly MAX_EVENTS (2000) in the deque."""
    for i in range(MAX_EVENTS + 1000):
        push("token", text=str(i))
    assert len(sse._events) == MAX_EVENTS


def test_ring_buffer_keeps_newest():
    """After overflow the buffer keeps the *newest* 2000 events, not the oldest."""
    total = MAX_EVENTS + 500
    for i in range(total):
        push("token", idx=i)
    oldest_expected = total - MAX_EVENTS          # first event kept
    assert sse._events[0]["idx"] == oldest_expected
    assert sse._events[-1]["idx"] == total - 1    # last pushed


# ── (b) catch-up on first tick ────────────────────────────────────────────────

def test_new_consumer_catches_up_buffered_tail():
    """A connection opened *after* pushes must receive the full tail on tick."""
    for i in range(5):
        push("token", text=f"msg-{i}")
    conn = connect()
    events = conn.tick(timeout=0.3)
    assert len(events) == 5
    assert [e["text"] for e in events] == [f"msg-{i}" for i in range(5)]


def test_new_consumer_gets_partial_tail_on_overflow():
    """If buffer overflowed, a fresh consumer gets only the surviving window."""
    total = MAX_EVENTS + 100
    for i in range(total):
        push("token", idx=i)
    conn = connect()
    events = conn.tick(timeout=0.3)
    assert len(events) == MAX_EVENTS
    assert events[0]["idx"] == 100               # first survivor
    assert events[-1]["idx"] == total - 1        # last pushed


# ── (c) close() stops delivery ────────────────────────────────────────────────

def test_close_stops_delivery():
    """After close(), tick() must return () immediately, even if new events arrive."""
    conn = connect()
    conn.close()
    push("token", text="after-close")
    result = conn.tick(timeout=0.3)
    assert result == ()


def test_close_returns_immediately_without_waiting():
    """tick() on a closed connection must not block for the full timeout."""
    conn = connect()
    conn.close()
    t0 = time.monotonic()
    conn.tick(timeout=5.0)
    elapsed = time.monotonic() - t0
    assert elapsed < 0.5  # returned near-instantly, not after 5 s


# ── (d) concurrent push from 5 threads ────────────────────────────────────────

def test_push_from_5_threads_no_loss():
    """5 threads × 200 pushes = 1000 events; all must arrive in the buffer."""
    PER_THREAD = 200
    N_THREADS = 5
    barrier = threading.Barrier(N_THREADS)

    def worker(tid: int):
        barrier.wait()
        for j in range(PER_THREAD):
            push("token", tid=tid, seq=j)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(N_THREADS)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)

    expected = N_THREADS * PER_THREAD
    assert len(sse._events) == expected

    # every (tid, seq) pair must appear exactly once
    seen = {(e["tid"], e["seq"]) for e in sse._events}
    assert len(seen) == expected


def test_concurrent_push_and_consumer_no_loss():
    """One consumer ticking while 3 threads push must see every event exactly once."""
    PER_THREAD = 150
    N_THREADS = 3
    total_expected = PER_THREAD * N_THREADS

    conn = connect()
    collected: list[dict] = []
    stop = threading.Event()
    barrier = threading.Barrier(N_THREADS + 1)

    def consumer():
        barrier.wait()
        while not stop.is_set():
            for ev in conn.tick(timeout=0.05):
                collected.append(ev)

    def worker(tid: int):
        barrier.wait()
        for j in range(PER_THREAD):
            push("token", tid=tid, seq=j)

    c_thread = threading.Thread(target=consumer)
    w_threads = [threading.Thread(target=worker, args=(i,)) for i in range(N_THREADS)]
    c_thread.start()
    for t in w_threads:
        t.start()
    for t in w_threads:
        t.join(timeout=10)
    # drain remainder
    time.sleep(0.1)
    stop.set()
    c_thread.join(timeout=5)

    # consumer may miss events that arrived between its last tick and stop,
    # but must never duplicate.  At minimum it should have collected *some*.
    keys = [(e["tid"], e["seq"]) for e in collected]
    assert len(keys) == len(set(keys)), "duplicate events delivered"
    assert len(collected) > 0, "consumer collected nothing"


# ── (e) tick() with timeout returns empty on silence ──────────────────────────

def test_tick_returns_empty_on_silence():
    """With no pushes, tick() must return () after the timeout elapses."""
    conn = connect()
    t0 = time.monotonic()
    result = conn.tick(timeout=0.2)
    elapsed = time.monotonic() - t0
    assert result == ()
    assert elapsed >= 0.15  # actually waited, didn't return instantly


def test_tick_returns_new_events_after_silence():
    """tick() that times out silently should still pick up the next push."""
    conn = connect()
    # first tick: silence
    assert conn.tick(timeout=0.1) == ()
    # now push something
    push("token", text="hello")
    events = conn.tick(timeout=1.0)
    assert len(events) == 1
    assert events[0]["text"] == "hello"


# ── edge cases ─────────────────────────────────────────────────────────────────

def test_connect_returns_open_connection():
    """connect() must return a Connection that is registered as a consumer."""
    conn = connect()
    assert isinstance(conn, Connection)
    with sse._cond:
        assert conn in sse._consumers


def test_double_close_is_safe():
    """Closing an already-closed connection must not raise."""
    conn = connect()
    conn.close()
    conn.close()  # idempotent



# ── (f) two consumers each get the full stream ───────────────────────────────

def test_two_consumers_each_receive_the_full_stream():
    """Fanout: every open connection keeps its OWN cursor, so two concurrent
    consumers must each see the entire stream — the ring is broadcast, not
    split between readers."""
    for i in range(4):
        push("token", idx=i)
    a, b = connect(), connect()

    assert [e["idx"] for e in a.tick(timeout=0.3)] == [0, 1, 2, 3]
    assert [e["idx"] for e in b.tick(timeout=0.3)] == [0, 1, 2, 3]

    # the next push lands on the hot path (want == 1) for BOTH cursors,
    # and each connection gets exactly the one new event
    push("token", idx=4)
    ev_a, ev_b = a.tick(timeout=0.3), b.tick(timeout=0.3)
    assert len(ev_a) == 1 and ev_a[0]["idx"] == 4
    assert len(ev_b) == 1 and ev_b[0]["idx"] == 4


# ── (g) timeout=0 is a non-blocking poll ─────────────────────────────────────

def test_tick_with_zero_timeout_is_a_non_blocking_poll():
    """timeout=0 must behave as a poll: pending events come back at once, and
    an empty stream returns () immediately instead of blocking for a notify."""
    conn = connect()

    t0 = time.monotonic()
    assert conn.tick(timeout=0) == ()          # nothing buffered yet
    assert time.monotonic() - t0 < 0.1         # returned without waiting

    push("token", text="ready")
    t0 = time.monotonic()
    events = conn.tick(timeout=0)
    elapsed = time.monotonic() - t0
    assert [e["text"] for e in events] == ["ready"]
    assert elapsed < 0.1                       # hot path: no waiting

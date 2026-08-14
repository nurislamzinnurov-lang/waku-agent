"""SSE ring buffer for the GORD window backend — the only cross-thread
channel between worker threads (turn, ops, terminal, model check) and the
window's single /api/stream connection.

One rolling buffer + one condition; every live connection keeps its own
cursor (a Connection object). Events are tiny JSON dicts, so buffering 2000
is cheap.

deque = O(1) evictions; a plain list's pop(0) is O(n) per push once the
buffer is full — under a busy stream that adds up on every single token.
Keep this module free of any server.py import: it is deliberately a leaf,
so it stays trivially unit-testable.
"""

from __future__ import annotations

import threading
from collections import deque

MAX_EVENTS = 2000

_events: deque[dict] = deque(maxlen=MAX_EVENTS)
_cursor = 0
_consumers: set["Connection"] = set()
_cond = threading.Condition()


def push(kind: str, **data) -> None:
    """Append one event and wake every SSE consumer."""
    global _cursor
    with _cond:
        _events.append({"kind": kind, **data})
        if len(_events) == _events.maxlen:  # first drop of the window
            _cursor -= 1
        _cursor += 1
        _cond.notify_all()


class Connection:
    """One /api/stream consumer: remembers how much of the ring it has sent.

    A fresh connection starts with pos=-1 ("not synced yet") and catches up
    from the OLDEST buffered event on its first tick, so a reconnect never
    loses the tail of what already happened.
    """

    __slots__ = ("pos",)

    def __init__(self) -> None:
        self.pos = -1

    def open(self) -> None:
        with _cond:
            _consumers.add(self)

    def tick(self, timeout: float = 10.0) -> tuple[dict, ...]:
        """Wait up to `timeout` for a new event; return the events to send.

        `want == 1` (the hot path: one token event) avoids copying the whole
        ring — we hand back the single newest dict.
        """
        with _cond:
            if self not in _consumers:  # closed: never wait, never deliver
                return ()
            _cond.wait(timeout=timeout)
            if self.pos < 0:            # first wake: catch up with the buffer
                self.pos = _cursor - len(_events)
            want = _cursor - self.pos
            if want <= 0:
                return ()
            items = (_events[-1],) if want == 1 else tuple(_events)[-want:]
            self.pos = _cursor
            return items

    def close(self) -> None:
        with _cond:
            _consumers.discard(self)


def connect() -> Connection:
    """Factory kept separate from Connection so callers never touch _cond."""
    c = Connection()
    c.open()
    return c
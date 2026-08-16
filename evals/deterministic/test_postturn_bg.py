"""Post-turn memory work must never hold the turn hostage: consolidation is
an LLM call (up to 120s), and the user sees the FULL reply already — the
busy badge / "печатает" / Stop button must clear the moment the answer is
done, with memory catching up in the background.
"""

from __future__ import annotations

import threading
import time

from evals.helpers import make_waku, response, text_block


class _SlowMemory:
    """A memory whose consolidation sleeps — the post-turn dead zone that
    used to keep the turn busy for seconds after the visible reply."""

    def __init__(self, sleep_s: float):
        self._sleep = sleep_s
        self.started = threading.Event()
        self.finished = threading.Event()

    def maybe_consolidate(self, notify=None):
        self.started.set()
        time.sleep(self._sleep)
        self.finished.set()

    def export_markdown(self):
        pass

    def gated_retrieve(self, user_message, notify=None):
        return ""

    def matching_skills(self, user_message):
        return ""

    def log_chat(self, *a, **kw):
        pass

    def session_history(self, *a, **kw):
        return []


class _ChattyClient:
    def __init__(self):
        from types import SimpleNamespace
        self.messages = SimpleNamespace(stream=self._stream, create=self._create)

    def _stream(self, **kwargs):
        raise RuntimeError("never")

    def _create(self, **kwargs):
        return response([text_block("ответ готов")])


def test_respond_returns_while_consolidation_runs_in_background(tmp_path):
    from waku.runtime.session import Session

    memory = _SlowMemory(1.0)
    client = _ChattyClient()
    waku = make_waku(tmp_path, client=client)
    # swap the real memory for the slow one — respond() must not wait on it
    waku.memory = memory
    waku.session = Session(waku.settings, memory=memory)

    t0 = time.monotonic()
    result = waku.respond("привет", source="test")
    elapsed = time.monotonic() - t0

    assert result.reply == "ответ готов"
    assert memory.started.is_set(), "консолидация должна была начаться"
    assert elapsed < 0.5, f"respond блокировался {elapsed:.2f}с на консолидации — ход висел бы минуты"
    assert not memory.finished.is_set() or elapsed >= 1.0
    memory.finished.wait(3)  # and it finishes in the background
    assert memory.finished.is_set()

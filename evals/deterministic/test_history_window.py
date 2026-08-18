"""DETERMINISTIC EVAL — working memory is a bounded sliding window.

Sean's insight while testing Telegram: its one always-on session accumulated
history forever, and every turn resent the whole thing (unbounded context ->
cost/latency climb -> eventual context-limit break). Working memory must be a
fixed window; older turns live in state.db + consolidation, not the prompt."""

from __future__ import annotations

from evals.helpers import ScriptedClient, make_waku, response, text_block


def _gate_skip():
    return response([text_block('{"retrieve": false, "query": "", "reason": "t"}')])


def test_prompt_history_is_windowed(tmp_path, monkeypatch):
    monkeypatch.setenv("WAKU_HISTORY_TURNS", "3")   # keep only last 3 turns
    sent = []

    class Recorder(ScriptedClient):
        def _create(self, **kwargs):
            # snapshot the message count NOW — run_loop mutates the same list
            # (appends the assistant reply) after this call returns
            sent.append(list(kwargs.get("messages", [])))
            return self._script.pop(0)

    # 5 turns; each turn = gate call (skip) + one loop call
    script = []
    for _ in range(5):
        script += [_gate_skip(), response([text_block("ok")])]
    app = make_waku(tmp_path / "home", client=Recorder(script))
    for i in range(5):
        app.respond(f"message number {i}")

    # the LAST loop call's messages: at most 3 turns * 2 rows + the new user
    # message = 7, and it must NOT contain the oldest turns
    last = sent[-1]
    assert len(last) <= 3 * 2 + 1, f"window not applied: {len(last)} messages"
    text_blob = " ".join(str(m.get("content", "")) for m in last)
    assert "message number 0" not in text_blob
    assert "message number 4" in text_blob   # the newest turn is present


def test_default_window_is_generous_but_finite(tmp_path, monkeypatch):
    monkeypatch.delenv("WAKU_HISTORY_TURNS", raising=False)
    app = make_waku(tmp_path / "home", client=ScriptedClient([]))
    assert app.settings.history_turns == 12


class _RecordingMemory:
    """Stub memory that tracks what session_history was asked for — so we
    can prove session.switch() loads only the bounded tail, not the full
    conversation."""

    def __init__(self, exchanges: list[tuple[str, str]]):
        self._exchanges = list(exchanges)
        self.asked_limit = None

    def session_history(self, session_id, limit=200):
        self.asked_limit = limit
        return list(self._exchanges[-limit:])

    def gated_retrieve(self, *a, **kw):
        return ""

    def matching_skills(self, *a, **kw):
        return ""

    def log_chat(self, *a, **kw):
        pass

    def maybe_consolidate(self, *a, **kw):
        pass

    def export_markdown(self, *a, **kw):
        pass

    def first_user_message(self, *a, **kw):
        return ""


def test_switch_loads_only_window_tail(tmp_path, monkeypatch):
    """session.switch() must load only history_turns+1 exchanges from a past
    session — not the full thread. Older conversations would bloat the prompt
    and defeat the window."""
    monkeypatch.setenv("WAKU_HISTORY_TURNS", "3")
    from waku.runtime.session import Session
    from waku.config import Settings

    # 10 exchanges in the old session
    exchanges = [(f"old msg {i}", f"reply {i}") for i in range(10)]
    mem = _RecordingMemory(exchanges)

    settings = Settings(home=tmp_path / "home", apple_calendar=False,
                        google_calendar=False)
    session = Session(settings, memory=mem)
    session.switch("past-session")

    # asked for history_turns + 1 = 4 exchanges, then kept only 3
    assert mem.asked_limit is not None, "session_history не вызывалась"
    assert mem.asked_limit == 4, (
        f"запрошено {mem.asked_limit} обменов, ожидалось 4 "
        "(history_turns+1) — switch грузит хвост, а не весь диалог"
    )
    assert len(session.history) == 6, (
        f"в истории {len(session.history)} строк, ожидалось 6 "
        "(3 обмена × 2 строки) — switch загрузил лишнее"
    )
    # the newest exchange is present, the oldest is not
    contents = [m["content"] for m in session.history if m["role"] == "user"]
    assert "old msg 9" in contents
    assert "old msg 0" not in contents

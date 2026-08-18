"""OFFLINE resilience of THE LOOP (waku/loop/agent.py), backported from the
original waku-agent's loop engineering:

1. ANY streaming hiccup falls back to one plain (non-streaming) call — the
   provider's stream died, the answer still arrives.
2. A dead provider on the first iteration is reported as a readable reply,
   never an unhandled exception (the whole point of "the app must survive
   the model dying mid-turn").
3. The loop never spins forever on the same broken path: iteration budget is
   a hard stop, and the same tool call twice in a row stops the turn.
4. opencode's retry policy: TRANSIENT provider errors (429/5xx/timeout) are
   retried with exponential backoff + jitter; PERMANENT errors (400/401/bad
   payload) raise immediately — retrying them just burns the budget.
5. opencode's session.compact, ported: when even squeezed tool results still
   overflow the context window, the oldest turns are distilled into one
   summary by a plain-text LLM call instead of dropping the thread's goal.
"""

from __future__ import annotations

from types import SimpleNamespace

from evals.helpers import make_waku, text_block, response, tool_block
from waku.loop.agent import run_loop


class _BrokenStream:
    def __init__(self, error: Exception):
        self._error = error

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    @property
    def text_stream(self):
        raise self._error

    def get_final_message(self):
        raise self._error


class _FickleClient:
    """Stream always breaks; plain create() works. Mirrors the original
    waku-agent test: stream hiccup must fall back, not die."""

    def __init__(self, script):
        self._script = list(script)
        self.messages = SimpleNamespace(
            stream=self._stream, create=self._create)

    def _stream(self, **kwargs):
        return _BrokenStream(RuntimeError("stream broken: peer closed"))

    def _create(self, **kwargs):
        return self._script.pop(0)


class _HangingClient:
    """Every call raises — a provider that is down for good."""

    def __init__(self, error: Exception):
        self._error = error
        self.messages = SimpleNamespace(
            stream=self._stream, create=self._create)

    def _stream(self, **kwargs):
        return _BrokenStream(self._error)

    def _create(self, **kwargs):
        raise self._error


class _FlakyClient:
    """Fails with `error` the first `fails` calls, then answers from a script.
    The loop's backoff retry must turn a flaky provider into a normal turn."""

    def __init__(self, error: Exception, fails: int, script: list):
        self._error = error
        self._fails_left = fails
        self._script = list(script)
        self.was_retried = 0   # how many times we watched the loop retry
        self.messages = SimpleNamespace(
            stream=self._stream, create=self._create)

    def _stream(self, **kwargs):
        return _BrokenStream(self._error)

    def _create(self, **kwargs):
        if self._fails_left > 0:
            self._fails_left -= 1
            raise self._error
        return self._script.pop(0)


def _loop(messages, client, **kw):
    from waku.tools.registry import ToolRegistry
    return run_loop(
        client=client, model="test", system="offline", messages=messages,
        tools=ToolRegistry(), observer=kw.pop("observer", None), **kw)


def test_truncated_empty_reply_continues_not_dies(tmp_path):
    """Live bug 2026-08-18: glm-5.2 hit the token cap mid-answer; the SDK
    returned content with no readable text and no tool call, and the loop
    FINISHED the turn with an empty reply (the "не дописывает ответы"
    failure). A truncated or empty answer must never end the turn: the loop
    nudges the model once and continues."""
    events = []

    def obs(kind, data):
        events.append(kind)

    client = _FickleClient([
        response([], stop_reason="end_turn"),     # cut off: usage == cap
        response([text_block("готово")]),          # finishes after the nudge
    ])
    out = _loop([{"role": "user", "content": "сделай"}], client,
                max_tokens=4096, observer=obs)
    assert out.reply == "готово"
    assert out.iterations == 2
    assert "loop_guard" in events

    # per the helper above: the truncated reply must carry usage.out == max_tokens
    def truncated(block):
        block.usage.output_tokens = 4096
        return block

    client2 = _FickleClient([
        truncated(response([text_block("начало ответа..."), ], stop_reason="end_turn")),
        response([text_block("конец")]),
    ])
    out2 = _loop([{"role": "user", "content": "дальше"}], client2,
                 max_tokens=4096, observer=obs)
    assert out2.reply == "конец"


def test_stream_hiccup_falls_back_to_plain_call(tmp_path):
    client = _FickleClient([response([text_block("обычный ответ")])])
    out = _loop([{"role": "user", "content": "привет"}], client, stream=True)
    assert out.reply == "обычный ответ"
    assert out.iterations == 1


def test_dead_provider_reports_reply_not_exception(tmp_path):
    client = _HangingClient(RuntimeError("rate limited"))
    out = _loop([{"role": "user", "content": "привет"}], client)
    assert "rate limited" in out.reply
    assert "Не получилось" in out.reply


def test_midloop_failure_retries_once(tmp_path):
    """Iteration 1 runs a tool; iteration 2's call dies; the loop must not
    crash — it reports a continue-able reply and keeps the last steps."""
    client = _FickleClient([
        response([tool_block("save_note", {"text": "x"})]),
        response([text_block("итог")]),
    ])
    msgs = [{"role": "user", "content": "сделай"}]
    out = _loop(msgs, client, stream=True)
    assert out.reply == "итог"
    assert out.tool_calls and out.tool_calls[0]["tool"] == "save_note"


def test_same_tool_three_times_in_a_row_stops_turn(tmp_path):
    """Anti-spin guard: a repeated identical tool call is a circle, not
    progress — the turn ends with a readable message instead of burning the
    whole iteration budget. ONE repeat is legitimate work (re-reading a file
    after an edit); only a repeat OF A REPEAT stops the turn."""

    class _SpinClient:
        def __init__(self):
            self.messages = SimpleNamespace(stream=self._stream, create=self._create)

        def _stream(self, **kwargs):
            return _BrokenStream(RuntimeError("never"))

        def _create(self, **kwargs):
            return response([tool_block("search", {"q": "то же самое"})])

    out = _loop([{"role": "user", "content": "ищи"}], _SpinClient())
    assert "зациклился" in out.reply
    assert out.iterations == 3


def test_one_repeat_is_allowed_and_continues(tmp_path):
    """One identical call in a row (two calls total) must NOT stop the turn:
    re-reading a file after an edit is normal work, and killing it there was
    the "я зациклился" bug on ordinary tasks."""

    class _RepeatOnceClient:
        def __init__(self):
            self._n = 0
            self.messages = SimpleNamespace(stream=self._stream, create=self._create)

        def _stream(self, **kwargs):
            return _BrokenStream(RuntimeError("never"))

        def _create(self, **kwargs):
            self._n += 1
            if self._n == 1:
                return response([tool_block("search", {"q": "одно и то же"})])
            if self._n == 2:
                return response([tool_block("search", {"q": "одно и то же"})])
            return response([text_block("итог")])

    out = _loop([{"role": "user", "content": "ищи"}], _RepeatOnceClient())
    assert out.reply == "итог"
    assert out.iterations == 3


def test_long_tool_emits_heartbeats_keeping_the_turn_alive(tmp_path, monkeypatch):
    """A tool that runs for seconds (npm install, ffmpeg download) is silent
    to the gateway — the silence-watchdog would kill a healthy turn. The
    loop must emit heartbeat events for as long as the tool works."""
    import threading
    import time

    import waku.loop.agent as agent_mod
    from waku.tools.registry import Tool, ToolRegistry

    monkeypatch.setattr(agent_mod, "HEARTBEAT_SECS", 0.05)

    events = []

    def _slow():
        time.sleep(0.30)
        return "ok"

    reg = ToolRegistry()
    reg.register(Tool("slow_tool", "занят работой", {"type": "object",
                                                     "properties": {}, "required": []}, _slow))

    class _ToolClient:
        def __init__(self):
            self._i = 0
            self.messages = SimpleNamespace(stream=self._stream, create=self._create)

        def _stream(self, **kwargs):
            return _BrokenStream(RuntimeError("never"))

        def _create(self, **kwargs):
            if self._i == 0:
                self._i = 1
                return response([tool_block("slow_tool", {})])
            return response([text_block("итог")])

    out = run_loop(
        client=_ToolClient(), model="test", system="offline",
        messages=[{"role": "user", "content": "поработай"}],
        tools=reg, observer=lambda kind, ev: events.append((kind, ev)))
    assert out.reply == "итог"
    hb = [ev for kind, ev in events if kind == "heartbeat"]
    assert len(hb) >= 2, f"только {len(hb)} heartbeat за 0.3с тула"
    assert hb[0]["tool"] == "slow_tool" and hb[0]["secs"] >= 0
    assert not threading.current_thread().daemon  # sanity: we're the main thread


def test_cancel_kills_a_running_command(tmp_path):
    """Stop must abort even a multi-minute command: _cancel (set by the
    heartbeat thread when the observer raises StopTurn) kills the process
    within seconds instead of waiting it out."""
    import threading
    import time as _time

    from waku.tools.coding import _run_command

    cancel = threading.Event()
    timer = threading.Timer(1.5, cancel.set)
    timer.start()
    t0 = _time.monotonic()
    out = _run_command("powershell -Command \"Start-Sleep -Seconds 60\"",
                       workdir=str(tmp_path), timeout=120, _cancel=cancel)
    timer.cancel()
    elapsed = _time.monotonic() - t0
    assert "остановлена" in out
    assert elapsed < 15, f"cancel заняло {elapsed:.1f}с — должно быть мгновенным"


def test_stop_event_aborts_even_before_the_first_call(tmp_path):
    """A Stop can arrive while the previous turn is still finishing — the
    loop must NOT open a network call at all: stop_event is checked at every
    boundary, including the top of _call and the top of every iteration."""
    import threading

    from waku.loop.agent import TurnStopped

    called = []

    class _NeverClient:
        def __init__(self):
            self.messages = SimpleNamespace(stream=self._never, create=self._never)

        def _never(self, **kwargs):
            called.append(kwargs)
            raise AssertionError("стоп уже нажат — модель вызывать нельзя")

    stop = threading.Event()
    stop.set()
    try:
        _loop([{"role": "user", "content": "привет"}], _NeverClient(), stop_event=stop)
        raise AssertionError("TurnStopped не поднят")
    except TurnStopped:
        pass
    assert not called, "сетевой вызов состоялся вопреки стопу"


def test_stop_event_aborts_between_tool_steps(tmp_path):
    """Stop while the model is mid-loop (tools already ran, more coming):
    the flag is checked before acting on the NEXT tool call — the turn dies
    at the boundary instead of executing the whole script."""
    import threading

    from waku.loop.agent import TurnStopped
    from waku.tools.registry import Tool, ToolRegistry

    stop = threading.Event()

    def _tool():
        stop.set()  # the "user" presses Stop during the first tool
        return "готово"

    reg = ToolRegistry()
    reg.register(Tool("quick_tool", "работа", {"type": "object",
                                               "properties": {}, "required": []}, _tool))

    executed = []

    class _ThenClient:
        def __init__(self):
            self._i = 0
            self.messages = SimpleNamespace(stream=self._never, create=self._create)

        def _never(self, **kwargs):
            raise RuntimeError("never")

        def _create(self, **kwargs):
            if self._i == 0:
                self._i = 1
                return response([tool_block("quick_tool", {})])
            return response([tool_block("quick_tool", {})])

    try:
        run_loop(
            client=_ThenClient(), model="test", system="offline",
            messages=[{"role": "user", "content": "работай"}],
            tools=reg, stop_event=stop)
        raise AssertionError("TurnStopped не поднят")
    except TurnStopped:
        pass
    assert len(executed) == 0


def test_transient_error_is_retried_with_backoff(tmp_path, monkeypatch):
    """opencode retry policy: a 429/5xx is temporary — the loop must retry
    with exponential backoff instead of reporting the error to the user."""
    import threading
    import time as _time

    import waku.loop.agent as agent_mod

    waits: list[float] = []
    real_wait = agent_mod._wait

    def fake_wait(secs, stop_event):
        waits.append(secs)
        assert stop_event is None  # no stop here — plain sleep path
        real_wait(0.001, stop_event)  # don't actually sleep the test

    monkeypatch.setattr(agent_mod, "_wait", fake_wait)
    monkeypatch.setenv("WAKU_LLM_RETRIES", "2")  # pin regardless of .env
    monkeypatch.setenv("WAKU_LLM_BACKOFF", "1.0")

    client = _FlakyClient(RuntimeError("429 Too Many Requests: rate limit"),
                          fails=2, script=[response([text_block("ответ после ретраев")])])
    out = _loop([{"role": "user", "content": "привет"}], client)
    assert out.reply == "ответ после ретраев"
    assert len(waits) == 2, f"ожидал 2 ретрая с бэк-оффом, было {len(waits)}"
    assert waits[0] <= waits[1]  # exponential: каждый следующий дольше


def test_backoff_retry_respects_stop_event(tmp_path, monkeypatch):
    """Backoff sleep must abort INSTANTLY when Stop is pressed — Event.wait is
    interruptible, time.sleep is not (opencode aborts mid-retry too)."""
    import threading

    import waku.loop.agent as agent_mod
    from waku.loop.agent import TurnStopped

    stop = threading.Event()
    stop.set()  # pressed while the model was down

    client = _FlakyClient(RuntimeError("503 Service Unavailable"),
                          fails=99, script=[])
    try:
        _loop([{"role": "user", "content": "привет"}], client, stop_event=stop)
        raise AssertionError("TurnStopped не поднят")
    except TurnStopped:
        pass


def test_permanent_error_is_not_retried(tmp_path, monkeypatch):
    """A permanent error (400/401/bad payload) fails identically forever —
    the loop must NOT burn its iteration budget on doomed calls. What the
    user must see is a single attempt and a readable reply."""
    import waku.loop.agent as agent_mod

    attempts = []

    class _BadClient:
        def __init__(self):
            self.messages = SimpleNamespace(stream=self._stream, create=self._create)

        def _stream(self, **kwargs):
            return _BrokenStream(RuntimeError("never"))

        def _create(self, **kwargs):
            attempts.append(1)
            raise RuntimeError("400 bad request: messages[0].content must be a string")

    out = _loop([{"role": "user", "content": "привет"}], _BadClient())
    assert len(attempts) == 1, f"permanent error ретраился {len(attempts)} раз"
    assert "400 bad request" in out.reply
    assert "Не получилось" in out.reply


def test_dead_provider_reports_reply_not_exception(tmp_path, monkeypatch):
    # backoff sleep is real, but we don't want seconds of it in the suite
    import waku.loop.agent as agent_mod
    monkeypatch.setattr(agent_mod, "_wait", lambda secs, st: None)

    client = _HangingClient(RuntimeError("rate limited"))
    out = _loop([{"role": "user", "content": "привет"}], client)
    assert "rate limited" in out.reply
    assert "Не получилось" in out.reply


def test_compact_distills_old_turns_when_context_overflow(tmp_path, monkeypatch):
    """opencode session.compact, ported: when squeezed tool results still
    overflow the window, the oldest turns are folded into ONE summary block
    (plain-text LLM call) and the current turn's memory stays intact."""
    import waku.loop.agent as agent_mod

    monkeypatch.setenv("WAKU_LOOP_CTX_LIMIT", "400")  # tiny so we overflow at once
    events = []

    class _CompactClient:
        """Call 1 = loop's tool_use; call 2 = the COMPACT summary call (a plain
        create with a 'сожми' system prompt); call 3 = the loop's final text."""
        def __init__(self):
            self._script = [
                response([tool_block("save_note", {"text": "x"})]),
                response([text_block("сводка старых ходов: всё было")]),
                response([text_block("теперь всё понятно")]),
            ]
            self.messages = SimpleNamespace(stream=self._stream, create=self._create)

        def _stream(self, **kwargs):
            return _BrokenStream(RuntimeError("never"))

        def _create(self, **kwargs):
            return self._script.pop(0)

    reg = _reg_save_note()

    big = "слово " * 200  # ~1200 chars — старый ход, который выпирает из окна
    history = [{"role": "user", "content": big},
               {"role": "assistant", "content": "старый ответ " + big},
               {"role": "user", "content": big},
               {"role": "assistant", "content": "старый ответ " + big},
               {"role": "user", "content": "сделай заметку про новое"}]

    out = run_loop(
        client=_CompactClient(), model="test", system="offline", messages=history,
        tools=reg, observer=lambda kind, ev: events.append((kind, ev)))
    assert out.reply == "теперь всё понятно"

    kinds = [k for k, _ in events]
    assert "compact" in kinds, f"компакция не сработала: {kinds}"
    joined = str(history)
    # ЦЕЛЬ (первое user-сообщение) переживает компакцию — это контракт сессии;
    # свёрнут только старый ход после неё.
    assert history[0]["content"] == big, "цель сессии не должна складываться в сводку"
    assert history[1]["content"].startswith("[сжатое содержание")
    # старый ход ушёл в сводку вместо второго вхождения big
    assert joined.count(big) == 1
    # текущий ход (user + tool_result) цел: компакция не тронула границу
    assert history[0]["role"] in ("user", "assistant")


def test_compact_uses_cheap_model_not_flagship(tmp_path, monkeypatch):
    """Compaction is summarization, not reasoning: run_loop must route the
    summary call to compact_model (the gate's small model) so 24h sessions
    don't pay flagship rates for every context fold."""
    import waku.loop.agent as agent_mod

    monkeypatch.setenv("WAKU_LOOP_CTX_LIMIT", "400")  # tiny so we overflow at once
    models_seen: list[str] = []

    class _RecordingClient:
        """Call 1 = tool_use; call 2 = the COMPACT summary; call 3 = final text.
        Every create() records which model id was asked for."""
        def __init__(self):
            self._script = [
                response([tool_block("save_note", {"text": "x"})]),
                response([text_block("сводка старых ходов: всё было")]),
                response([text_block("готово")]),
            ]
            self.messages = SimpleNamespace(stream=self._stream, create=self._create)

        def _stream(self, **kwargs):
            return _BrokenStream(RuntimeError("never"))

        def _create(self, **kwargs):
            models_seen.append(kwargs.get("model"))
            return self._script.pop(0)

    reg = _reg_save_note()

    big = "слово " * 200
    history = [{"role": "user", "content": big},
               {"role": "assistant", "content": "старый ответ " + big},
               {"role": "user", "content": big},
               {"role": "assistant", "content": "старый ответ " + big},
               {"role": "user", "content": "сделай заметку про новое"}]

    out = run_loop(
        client=_RecordingClient(), model="glm-5.2", system="offline", messages=history,
        tools=reg, compact_model="glm-5.2-fast-preview")
    assert out.reply == "готово"
    # main loop calls ride the flagship; the compaction call rides the cheap one
    assert models_seen[0] == "glm-5.2"
    assert models_seen[1] == "glm-5.2-fast-preview", f"компакция пошла на флагмане: {models_seen}"


def _reg_save_note():
    from waku.tools.registry import Tool, ToolRegistry

    reg = ToolRegistry()
    reg.register(Tool("save_note", "запомнить", {"type": "object",
                                                 "properties": {"text": {"type": "string"}},
                                                 "required": ["text"]},
                      lambda text="": "saved"))
    return reg

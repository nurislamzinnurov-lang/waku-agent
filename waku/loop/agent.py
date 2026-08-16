"""THE LOOP — observe → reason → act → repeat. This file is the whole trick.

Every agent framework is ultimately this while-loop with more indirection:

    while not done:
        response = llm(messages, tools)          # reason
        if response asks for tools:
            results = run(tool_calls)            # act
            messages += results                  # observe
        else:
            done                                 # reply to the human

End-loop guardrails (the orange box's exit conditions):
  1. the model stops asking for tools  → natural end of turn
  2. max_iterations reached            → hard stop, never spin forever
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import anthropic

from waku.tools.registry import ToolRegistry

# How often a long-running tool emits a heartbeat so the silence-watchdog
# never mistakes busy work for a dead turn (see the act step below).
HEARTBEAT_SECS = 20.0

# Observers let the gateway show tool calls live and let ops/tracing record
# them — without either being wired into the loop's logic.
LoopEvent = dict[str, Any]
Observer = Callable[[str, LoopEvent], None]

# Parallel chats share one provider: a flood of simultaneous streams trips
# rate limits and makes every chat slower. One semaphore per process keeps
# concurrent LLM calls bounded (queue the rest) instead of letting 3+ chats
# throttle each other.
import threading
_PARALLEL = threading.BoundedSemaphore(int(os.getenv("WAKU_MAX_PARALLEL", "3")))


@dataclass
class LoopResult:
    reply: str
    tool_calls: list[LoopEvent] = field(default_factory=list)
    iterations: int = 0


class TurnStopped(BaseException):
    """Raised by the loop itself when `stop_event` is set — the gateway
    catches it and reports the turn as stopped. Stops are checked at every
    boundary (before LLM calls, before/after tools, before the reply), so
    the button works even when observers are silent or the model hangs."""


def run_loop(
    client: anthropic.Anthropic,
    model: str,
    system: str,
    messages: list[dict],
    tools: ToolRegistry,
    max_iterations: int = 10,
    max_tokens: int = 2048,
    observer: Observer | None = None,
    stream: bool = False,
    stop_event: threading.Event | None = None,
) -> LoopResult:
    """Run one agent turn. `messages` is mutated in place — after the call it
    contains the full working memory of the turn (assistant thoughts, tool
    calls, tool results), which is exactly what gets traced.

    stream=True emits the assistant's text as it's generated (notify("text",
    {"delta": ...})) so a gateway can show it appear token by token — used by
    the dashboard. Falls back to a single call for clients without streaming.

    stop_event (optional): a threading.Event the gateway sets on Stop. Checked
    at every loop boundary — a set flag aborts instantly, no matter what phase
    the turn is in (LLM wait, tool run, reply)."""
    def _stopped() -> None:
        if stop_event is not None and stop_event.is_set():
            raise TurnStopped()
    notify = observer or (lambda kind, ev: None)
    result = LoopResult(reply="")
    can_stream = stream and hasattr(client.messages, "stream")
    ctx_limit = int(os.getenv("WAKU_LOOP_CTX_LIMIT", "90000"))
    last_seen: dict[str, Any] | None = None
    # The tool schema list is identical on every iteration — build it once
    # instead of re-serializing the whole registry per LLM call.
    tool_schemas = tools.schemas()
    # Cached character total of all messages: maintained incrementally by the
    # two append sites and _squeeze, so the context estimate is O(1) instead
    # of re-stringifying the whole working memory every iteration (which
    # re-scans 100k+ chars on every tool step of a long loop).
    total_chars = 0

    def _est_tokens() -> int:
        # cheap proxy: 4 chars ~ 1 token; good enough to keep the context
        # from blowing past the model's window mid-tool-loop. str() is used
        # instead of json.dumps: message content carries SDK objects that are
        # not JSON-serializable.
        return total_chars // 4

    def _squeeze() -> None:
        # Tool results of earlier iterations are already seen by the model;
        # once we approach the context limit, compress the OLDEST results so
        # later iterations still fit in the window. Each compression updates
        # the cached length O(1) — no full re-scan per squeezed message.
        nonlocal total_chars
        while _est_tokens() > ctx_limit:
            compressed = False
            for m in messages[1:][::-1]:
                content = m.get("content")
                if isinstance(content, list) and content and isinstance(content[0], dict) \
                        and content[0].get("type") == "tool_result":
                    before = len(str(m))
                    m["content"] = [{"type": "tool_result",
                                     "tool_use_id": content[0].get("tool_use_id", ""),
                                     "content": "[результат тула сжат: детали в трейсе]"}]
                    total_chars -= before - len(str(m))
                    compressed = True
                    break
            if not compressed:
                break
        notify("ctx_squeeze", {"est_tokens": _est_tokens(), "limit": ctx_limit})

    def _call() -> Any:
        with _PARALLEL:
            _stopped()  # a Stop that arrived while the model was thinking
            # one observer ping before the network call: a Stop pressed while
            # the model is still thinking aborts instantly instead of waiting
            # for the first token (or a 120s non-stream fallback)
            notify("pre_call", {})
            if can_stream:
                try:
                    with client.messages.stream(
                        model=model, system=system, messages=messages,
                        tools=tool_schemas, max_tokens=max_tokens,
                        on_open=lambda s: notify("stream_open", {"stream": s}),
                    ) as s:
                        for delta in s.text_stream:
                            notify("text", {"delta": delta})
                        return s.get_final_message()
                except Exception as exc:
                    # the original waku principle: ANY streaming hiccup falls
                    # back to one plain (non-streaming) call instead of dying
                    # or silently repeating the broken path
                    notify("stream_fallback", {"iteration": iteration, "error": str(exc)[:200]})
                    return client.messages.create(
                        model=model, system=system, messages=messages,
                        tools=tool_schemas, max_tokens=max_tokens,
                    )
            return client.messages.create(
                model=model, system=system, messages=messages,
                tools=tool_schemas, max_tokens=max_tokens,
            )

    for iteration in range(1, max_iterations + 1):
        _stopped()  # Stop sets the flag → abort instantly at every boundary
        result.iterations = iteration

        # ---- reason: one LLM call with the current working memory
        response = None
        try:
            response = _call()
        except Exception as exc:
            # A dead provider call must never kill the whole session: report
            # the failure as the reply and let the gateway stay alive.
            if not result.tool_calls and iteration == 1:
                err = str(exc)[:300]
                notify("loop_error", {"iteration": iteration, "error": err})
                result.reply = (f"Не получилось достучаться до модели: {err}\n"
                                "Проверь, жив ли ключ (Настройки → статус), и попробуй ещё раз.")
                return result
            # transient API hiccup mid-loop: one retry, then give up politely
            if iteration >= max_iterations:
                notify("loop_error", {"iteration": iteration, "error": str(exc)[:200]})
                result.reply = ("Похоже, я сломался посреди работы: "
                                f"{str(exc)[:200]}.\nПрогресс этой задачи сохранён — скажи "
                                "«продолжай», и я подниму всё заново.")
                result.tool_calls = result.tool_calls[-3:]
                return result
            continue
        notify("llm", {"iteration": iteration, "stop_reason": response.stop_reason,
                       "usage": {"in": response.usage.input_tokens, "out": response.usage.output_tokens}})

        # the assistant's turn (text and/or tool requests) joins working memory
        messages.append({"role": "assistant", "content": response.content})
        total_chars += len(str(messages[-1]))

        tool_uses = [b for b in response.content if b.type == "tool_use"]
        _stopped()  # Stop pressed while the model answered → don't act on it

        # ---- guardrail 1: no tool calls → the model is talking to the human
        if not tool_uses:
            _stopped()
            result.reply = "".join(b.text for b in response.content if b.type == "text")
            return result

        # ---- act: execute each requested tool; observe: feed results back
        tool_results = []
        for call in tool_uses:
            _stopped()  # Stop between tool steps → skip the rest
            # A LONG tool run (npm install, ffmpeg download, a slow deploy)
            # is silent to the gateway and the silence-watchdog would kill a
            # perfectly healthy turn. A background tick every HEARTBEAT_SECS
            # keeps the turn alive and tells the UI "still working, N sec in".
            # If the observer raises there (Stop pressed), the same tick sets
            # _cancel so a cancellable tool (run_command) aborts RIGHT NOW.
            _hb_stop = threading.Event()
            _cancel = threading.Event()
            _hb_started = time.monotonic()

            def _heartbeat(name: str = call.name) -> None:
                try:
                    while not _hb_stop.wait(HEARTBEAT_SECS):
                        notify("heartbeat", {"tool": name,
                                             "secs": int(time.monotonic() - _hb_started)})
                except BaseException:
                    _cancel.set()  # StopTurn from the observer → abort the tool
                    raise

            hb = threading.Thread(target=_heartbeat, daemon=True)
            hb.start()
            try:
                output = tools.execute(call.name, call.input, notify=notify,
                                       cancel=_cancel)
            finally:
                _hb_stop.set()
                hb.join(timeout=2.0)
            if output is not None and len(output) > 40_000:
                output = output[:40_000] + "\n[...вывод обрезан: слишком большой для контекста...]"
            event = {"tool": call.name, "args": call.input, "output": output}
            result.tool_calls.append(event)
            notify("tool", event)
            tool_results.append(
                {"type": "tool_result", "tool_use_id": call.id, "content": output}
            )
        messages.append({"role": "user", "content": tool_results})
        total_chars += len(str(messages[-1]))

        # ---- anti-spin: the same call twice in a row means the model is
        # going in circles (a tool that silently returns nothing); stop the
        # turn instead of burning the whole iteration budget on it
        def _sig(c: Any) -> str:
            return json.dumps({"t": c.name, "a": c.input}, ensure_ascii=False, sort_keys=True)
        sigs = [_sig(c) for c in tool_uses]
        if last_seen is not None and sigs and sigs == [_sig(x) for x in last_seen]:
            result.reply = ("Я зациклился на одном и том же действии и остановился. "
                            "Скажи «продолжай» — я перепроверю и пойду дальше.")
            notify("loop_guard", {"why": "repeat tool call", "sig": sigs[0][:120]})
            return result
        last_seen = tool_uses

        # keep the context window from growing forever on a long tool chain
        if _est_tokens() > ctx_limit:
            _squeeze()

    # ---- guardrail 2: ran out of iterations
    result.reply = ("Я упёрся в лимит шагов в этой задаче. Прогресс сохранён — скажи "
                    "«продолжай», и я продолжу с того места (или смотри вкладку «Задачи»).")
    return result

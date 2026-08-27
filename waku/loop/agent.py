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
import random
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import anthropic

from waku.tools import context as ctx_tools
from waku.tools.registry import ToolRegistry

# Transient provider errors are retried with backoff (opencode's loop does the
# same: 429/5xx/timeouts are temporary — a moment later the same call works).
# EVERYTHING else (400 bad request, 401 auth, malformed payload) is permanent:
# retrying it just burns the iteration budget on a call that will fail
# identically forever, so the loop stops the turn politely instead.
_RETRY_HINTS = ("429", "500", "502", "503", "504", "rate limit", "quota",
                "overload", "busy", "timeout", "timed out", "connection",
                "econnreset", "peer closed", "socket", "temporary", "try again")


def _is_transient(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(hint in msg for hint in _RETRY_HINTS)


def _wait(secs: float, stop_event: threading.Event | None) -> None:
    """Backoff sleep that a Stop aborts instantly: Event.wait is interruptible,
    time.sleep is not — a Stop pressed mid-backoff must not wait out the delay."""
    if stop_event is not None:
        if stop_event.wait(secs):
            raise TurnStopped()
    else:
        time.sleep(secs)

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
    compact_model: str | None = None,
    journal_home=None,
    session_id: str | None = None,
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
    repeat_count = 0  # consecutive identical tool calls; fires at >= 2
    _cont_used = 0  # truncation continuations per turn (bounded below)
    _compacted = False  # LLM-compaction of old turns runs AT MOST once per turn
    # The tool schema list is identical on every iteration — build it once
    # instead of re-serializing the whole registry per LLM call.
    tool_schemas = tools.schemas()
    # Cached character total of all messages: maintained incrementally by the
    # two append sites and _squeeze, so the context estimate is O(1) instead
    # of re-stringifying the whole working memory every iteration (which
    # re-scans 100k+ chars on every tool step of a long loop). The incoming
    # history is counted ONCE here — otherwise the window feels empty and the
    # squeeze/compact guards never fire on a long restored session.
    total_chars = sum(len(str(m)) for m in messages)

    def _est_tokens() -> int:
        # cheap proxy: 4 chars ~ 1 token; good enough to keep the context
        # from blowing past the model's window mid-tool-loop. str() is used
        # instead of json.dumps: message content carries SDK objects that are
        # not JSON-serializable.
        return total_chars // 4

    def _journal_facts() -> str:
        # The fact ledger for this session (tool journal tail on disk) — the
        # material Tier-1 compaction and grounded Tier-2 summaries use. Lives
        # on disk, survives compaction, and the system prompt re-injects it
        # every turn anyway; here it feeds the fold itself.
        if not journal_home:
            return ""
        try:
            from waku.ops.journal import tail as journal_tail
            from waku.ops.tracing import current_session
        except Exception:  # BLE001: never let the fold depend on journal plumbing
            return ""
        sid = session_id or current_session.get()
        try:
            return journal_tail(journal_home, sid, n=8)
        except Exception:  # BLE001
            return ""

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
                        and content[0].get("type") == "tool_result" \
                        and "[результат тула сжат" not in (content[0].get("content") or ""):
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

    def _compact() -> None:
        # opencode's session.compact, ported — and upgraded to Codex's TWO
        # tiers. Tier 1: the on-disk fact journal (what tools REALLY did) can
        # substitute for a summary — no LLM call at all (Codex CLI's
        # "session memory compact": most auto-compactions take this path).
        # Tier 2: if the journal can't cover the history, one plain LLM call
        # distills the OLDEST turns into a summary block — grounded in the
        # journal facts, so the fold reports what was DONE, not a plausible
        # paraphrase (the confabulation-after-compact bug). The current turn's
        # working memory (tool_use/tool_result pairing) stays intact — only
        # history BEFORE the current user message is folded. Best-effort.
        nonlocal total_chars, _compacted
        if _compacted:
            return
        boundary = None
        for i in range(len(messages) - 1, -1, -1):
            if messages[i].get("role") == "user" and isinstance(messages[i].get("content"), str):
                boundary = i
                break
        if boundary is None or boundary < 3:
            return  # nothing old enough to fold
        # THE GOAL SURVIVES COMPACTION: the FIRST user message is the session's
        # contract ("сделай мне курс из всего собранного"). It must never be
        # folded into a summary — folding it was the root cause of GORD
        # answering "роадмап" when the user asked for a "курс": the original
        # request was distilled into a vague paraphrase and the model lost it.
        keep = 0
        if messages[0].get("role") == "user" and isinstance(messages[0].get("content"), str) \
                and len(messages[0]["content"]) < 2000:
            keep = 1  # the goal is short — pin it, fold everything after it
        text_parts = []
        for m in messages[keep:boundary]:
            content = m.get("content")
            if isinstance(content, str):
                text_parts.append(f"{m['role']}: {content}")
        body = "\n".join(text_parts)
        if len(body) < 2000:
            return  # not worth a call
        # TIER 1 — journal-first, zero LLM calls: the fact ledger (tool journal
        # tail) often covers everything the fold would summarize. It is ALREADY
        # the faithful record; a summary would just paraphrase it worse.
        facts = _journal_facts()
        if len(facts) >= 400:
            _compacted = True
            removed = sum(len(str(m)) for m in messages[keep:boundary])
            messages[keep:boundary] = [{"role": "user",
                                        "content": "[сжатое содержание более ранних "
                                                    "сообщений — Компакция по журналу фактов]\n"
                                                    + facts}]
            total_chars = total_chars - removed + len(str(messages[keep]))
            notify("compact", {"tier": "journal", "kept": len(messages),
                               "summary": facts[:200]})
            return
        _stopped()
        try:
            with _PARALLEL:
                resp = client.messages.create(
                    # compaction is summarization, not reasoning: use the CHEAP
                    # model (the gate's small_model) so long sessions don't pay
                    # flagship rates for every fold
                    model=compact_model or model, max_tokens=1024,
                    system=("Сожми историю диалога в короткую сводку: о чём говорили, "
                            "что решено, что сделано. По-русски, 3-6 предложений, "
                            "только факты." + (f"\nФакты из журнала действий включи в сводку:\n{facts}"
                                               if facts else "")),
                    messages=[{"role": "user", "content": body[:80_000]}],
                )
            summary = "".join(b.text for b in resp.content if b.type == "text").strip()
        except Exception:
            return  # compaction is best-effort — the turn survives it
        if not summary:
            return
        _compacted = True
        removed = sum(len(str(m)) for m in messages[keep:boundary])
        messages[keep:boundary] = [{"role": "user",
                                    "content": f"[сжатое содержание более ранних сообщений]\n{summary}"}]
        total_chars = total_chars - removed + len(str(messages[keep]))
        notify("compact", {"tier": "llm", "kept": len(messages), "summary": summary[:200]})

    def _call() -> Any:
        nonlocal can_stream  # a retry after a stream death goes plain-create
        with _PARALLEL:
            _stopped()  # a Stop that arrived while the model was thinking
            # one observer ping before the network call: a Stop pressed while
            # the model is still thinking aborts instantly instead of waiting
            # for the first token (or a 120s non-stream fallback)
            notify("pre_call", {"iteration": iteration, "max_iterations": max_iterations})
            # Transient errors (429/5xx/timeouts) are retried with exponential
            # backoff + jitter — the opencode loop's retry policy: a rate
            # limit or a 502 is temporary, the next attempt often succeeds.
            # Permanent errors (400/401/bad payload) raise immediately: they
            # fail identically forever, so the loop reports them instead of
            # burning the iteration budget on doomed calls.
            max_retries = int(os.getenv("WAKU_LLM_RETRIES", "2"))
            backoff = float(os.getenv("WAKU_LLM_BACKOFF", "1.0"))

            _plain_timeout = float(os.getenv("WAKU_LLM_PLAIN_TIMEOUT", "300"))

            def _create() -> Any:
                # A plain call is the fallback after a stream died mid-answer:
                # it must deliver the WHOLE long reply in one request, so it
                # gets its own generous budget instead of the 120s streaming
                # read timeout (26.08 mute case: a ~20k-char deliverable can
                # never finish in 120s — the fallback timed out in a loop and
                # the chat sat silent for minutes).
                try:
                    return client.messages.create(
                        model=model, system=system, messages=messages,
                        tools=tool_schemas, max_tokens=max_tokens,
                        timeout=_plain_timeout,
                    )
                except TypeError:
                    # a scripted/alternative client without a timeout kwarg
                    return client.messages.create(
                        model=model, system=system, messages=messages,
                        tools=tool_schemas, max_tokens=max_tokens,
                    )

            def _attempt() -> Any:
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
                        return _create()
                return _create()

            attempt = 0
            while True:
                _stopped()
                try:
                    return _attempt()
                except Exception as exc:
                    if not _is_transient(exc) or attempt >= max_retries:
                        raise
                    attempt += 1
                    delay = backoff * (2 ** (attempt - 1)) + random.uniform(0, 0.5)
                    notify("llm_retry", {"iteration": iteration, "attempt": attempt,
                                         "of": max_retries, "error": str(exc)[:200],
                                         "backoff": round(delay, 2)})
                    _wait(delay, stop_event)
                    # A retry of a stream that just died usually dies the same
                    # way — and every stream attempt costs a full timeout of
                    # silence. On retries go straight to the plain call: the
                    # stream got its chance (and its fallback) already.
                    can_stream = False

    for iteration in range(1, max_iterations + 1):
        _stopped()  # Stop sets the flag → abort instantly at every boundary
        result.iterations = iteration
        # Publish the live context snapshot for the model's context_status
        # tool (thread-local: parallel chats never see each other's numbers).
        ctx_tools.set_ctx(chars=total_chars, limit=ctx_limit,
                          iteration=iteration, max_iterations=max_iterations,
                          compacted=_compacted)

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
            # a transient API hiccup mid-loop: either it got its backoff
            # retries inside _call already, or this is the last iteration —
            # give up politely either way (never spin the whole budget on a
            # call that will keep failing)
            if iteration >= max_iterations or not _is_transient(exc):
                notify("loop_error", {"iteration": iteration, "error": str(exc)[:200]})
                result.reply = ("Похоже, я сломался посреди работы: "
                                f"{str(exc)[:200]}.\nПрогресс этой задачи сохранён — скажи "
                                "«продолжай», и я подниму всё заново.")
                result.tool_calls = result.tool_calls[-3:]
                return result
            continue
        notify("llm", {"iteration": iteration, "stop_reason": response.stop_reason,
                       "usage": {"in": response.usage.input_tokens, "out": response.usage.output_tokens}})

        # A response that hit max_tokens was CUT mid-generation. Acting on it
        # is dangerous (a truncated tool_use JSON is garbage; a cut essay ends
        # mid-sentence with no text the user can read — the live "не дописывает
        # ответы" failure). Never finish the turn on a truncated response:
        # nudge the model to wrap up briefly and continue (bounded: 3 nudges).
        truncated = bool(response.usage and response.usage.output_tokens >= max_tokens)

        # the assistant's turn (text and/or tool requests) joins working memory
        messages.append({"role": "assistant", "content": response.content})
        total_chars += len(str(messages[-1]))

        tool_uses = [b for b in response.content if b.type == "tool_use"]
        _stopped()  # Stop pressed while the model answered → don't act on it

        # ---- guardrail 1: no tool calls → the model is talking to the human
        if not tool_uses:
            _stopped()
            result.reply = "".join(b.text for b in response.content if b.type == "text")
            if (truncated or not result.reply) and _cont_used < 3:
                # cut essay or empty finish: ask the model to close it briefly.
                # An empty reply must NEVER end the turn — that's the live
                # "не дописывает ответы" failure mode.
                _cont_used += 1
                notify("loop_guard", {"why": "truncated or empty reply, continuing",
                                      "blocks": [b.type for b in response.content],
                                      "out_tokens": (response.usage.output_tokens
                                                     if response.usage else None)})
                messages.append({"role": "user",
                                 "content": "[твой ответ оборвался или вышел пустым. "
                                            "Закончи мысль КРАТКО (2-3 предложения) и сразу "
                                            "переходи к делу]"})
                total_chars += len(str(messages[-1]))
                continue
            if not result.reply:
                result.reply = ("[ответ оборвался на лимите токенов — скажи «продолжай», "
                                "и я завершу]")
            return result
        if truncated and _cont_used < 3:
            # tool calls from a cut response are suspect: ignore them, let the
            # model finish its message first
            _cont_used += 1
            notify("loop_guard", {"why": "truncated with tool calls, continuing",
                                  "blocks": [b.type for b in response.content],
                                  "out_tokens": response.usage.output_tokens})
            messages.append({"role": "user",
                             "content": "[твой ответ оборвался на лимите, вызовы инструментов "
                                        "обрезаны. Продолжай с того места: либо закончи вызовы "
                                        "коротко, либо сразу делай следующий шаг]"})
            total_chars += len(str(messages[-1]))
            continue

        # ---- PHASE 1: GATHER (read-only) — collect context, no mutations
        # Tools marked with read-only semantics run first, in parallel if possible.
        # Detect read-only tools by their name (file_read, glob_search, grep_search,
        # web_fetch, web_extract, search_web, list_*, context_status).
        _READ_ONLY_TOOLS = {"file_read", "fs_read_text_file", "fs_read_file",
                           "glob_search", "grep_search", "list_dir", "list_tasks",
                           "web_fetch", "web_extract", "search_web",
                           "context_status", "list_events", "list_prompts",
                           "fs_list_directory", "fs_get_file_info",
                           "fs_list_directory_with_sizes", "fs_directory_tree",
                           "fs_read_multiple_files", "fs_read_media_file"}
        read_only_calls = [c for c in tool_uses if c.name in _READ_ONLY_TOOLS]
        write_calls = [c for c in tool_uses if c.name not in _READ_ONLY_TOOLS]

        if read_only_calls and write_calls:
            notify("phase", {"phase": "gather",
                              "tools": [c.name for c in read_only_calls],
                              "total": len(read_only_calls)})

        # ---- act: execute each requested tool; observe: feed results back
        tool_results = []
        for call in tool_uses:
            _stopped()  # Stop between tool steps → skip the rest
            # Notify phase for non-read-only calls
            if call in read_only_calls:
                notify("phase", {"phase": "gather_tool", "tool": call.name})
            else:
                notify("phase", {"phase": "act_tool", "tool": call.name})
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
                    payload = {"tool": name,
                               "secs": int(time.monotonic() - _hb_started)}
                    if name == "run_command" and isinstance(call.input, dict):
                        payload["cmd"] = str(call.input.get("command", ""))[:70]
                        payload["limit"] = int(call.input.get("timeout") or 0)
                    while not _hb_stop.wait(HEARTBEAT_SECS):
                        payload["secs"] = int(time.monotonic() - _hb_started)
                        notify("heartbeat", payload)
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

        # PROACTIVE COMPACT (Codex: /compact at task boundaries, not at the
        # wall): the model called compact_now → fold old turns at THIS natural
        # boundary, before the window ever gets tight. Squeeze the cheap way
        # first, then the two-tier fold (journal-first, LLM only as fallback).
        if ctx_tools.consume_compact_request():
            _squeeze()
            _compact()  # self-gates on body size; journal tier avoids an LLM call

        # ---- anti-spin: the same call THREE times in a row means the model is
        # going in circles (a tool that silently returns nothing). ONE repeat
        # is NOT a circle — re-reading a file after an edit or listing a
        # directory again after a change is legitimate work, and killing the
        # turn on the first repeat was the #1 cause of "я зациклился" on
        # normal tasks. Only a repeat of a repeat stops the turn.
        def _sig(c: Any) -> str:
            return json.dumps({"t": c.name, "a": c.input}, ensure_ascii=False, sort_keys=True)
        sigs = [_sig(c) for c in tool_uses]
        if last_seen is not None and sigs and sigs == [_sig(x) for x in last_seen]:
            repeat_count += 1
        else:
            repeat_count = 0
        last_seen = tool_uses
        if repeat_count >= 2:
            result.reply = ("Я зациклился на одном и том же действии и остановился. "
                            "Скажи «продолжай» — я перепроверю и пойду дальше.")
            notify("loop_guard", {"why": "repeat tool call", "sig": sigs[0][:120]})
            return result

        # keep the context window from growing forever on a long tool chain:
        # first squeeze (cheap, drops tool bodies), then compact (one LLM call
        # that distills the OLDEST turns into a summary — opencode's compact)
        if _est_tokens() > ctx_limit:
            _squeeze()
            if _est_tokens() > ctx_limit:
                _compact()

        # ---- VERIFY STEP — check result before declaring done
        if tool_uses and result.reply and iteration > 1:
            notify("phase", {"phase": "verify", "iteration": iteration})
            if len(tool_uses) <= 3 and not result.reply.strip().endswith("проверено"):
                messages.append({"role": "user",
                                 "content": "[проверь результат: соответствует ли он цели? "
                                            "Если нет — исправь. Если да — подтверди КРАТКО]"})
                total_chars += len(str(messages[-1]))
                continue

    # ---- guardrail 2: ran out of iterations
    result.reply = ("Я упёрся в лимит шагов в этой задаче. Прогресс сохранён — скажи "
                    "«продолжай», и я продолжу с того места (или смотри вкладку «Задачи»).")
    return result

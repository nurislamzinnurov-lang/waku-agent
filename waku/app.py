"""Wiring — builds one Waku from its parts. Gateways call `respond()`.

This file is the assembly diagram in code: config → db → tools → memory →
session → loop. If you want to understand the repo in one place, start here.
"""

from __future__ import annotations

import os
import re
import threading

from waku.config import Settings, load_settings
from waku.db import connect
from waku.loop.agent import LoopResult, Observer, run_loop
from waku.loop.models import get_client
from waku.ops.journal import append as journal_append
from waku.ops.tracing import Tracer, compose, current_session
from waku.runtime.session import Session
from waku.tools import build_registry


class Waku:
    def __init__(self, settings: Settings | None = None, client=None, conn=None,
                 memory=None, tools=None, session=None, tracer=None):
        # `client` and `conn` are injectable: evals swap in a scripted model,
        # the dashboard injects a cross-thread connection. Same seam either way.
        # `memory`/`tools`/`session`/`tracer` are injectable too: the GUI fans
        # one shared brain out into per-session views for parallel chats — each
        # view gets its OWN Session (one conversation each) on top of the shared
        # parts, instead of a second full brain with duplicate MCP bridges etc.
        # The tracer is shared as well: one set of file handles writes one
        # trace; a tracer per view would hold N duplicate handle pairs open.
        self.settings = settings or load_settings()
        self.settings.ensure_home()
        self.conn = conn or connect(self.settings.home)
        self.client = client or get_client(self.settings)

        # Memory first: the memory-management tools need it.
        from waku.memory import Memory

        self.memory = memory or Memory(self.conn, self.settings, self.client)
        self.tools = tools or build_registry(self.conn, self.settings, self.memory)
        self.mcp_bridge = getattr(self.tools, "mcp_bridge", None)
        self.session = session or Session(self.settings, memory=self.memory)
        self.tracer = tracer or Tracer(self.settings)

    def close(self) -> None:
        """Release external resources (MCP subprocesses). Called when the
        dashboard rebuilds the agent after a settings change."""
        if self.mcp_bridge is not None:
            self.mcp_bridge.close()

    def respond(self, user_message: str, observer: Observer | None = None,
                source: str = "cli", stream: bool = False,
                db_lock: threading.Lock | None = None,
                cons_lock: threading.Lock | None = None,
                stop_event: threading.Event | None = None) -> LoopResult:
        """One full turn: assemble working memory → run the loop → persist.        `source` tags which gateway the message arrived through (cli / voice /
        telegram / dashboard), so the unified chat can show its origin.
        `stream=True` streams the reply text token by token to the observer.
        `db_lock` serializes the chat-log WRITE across parallel turns, so
        concurrent chats feed one shared sqlite file without corrupting each
        other. `cons_lock` (optional) guards the HEAVY post-turn memory work
        (consolidation + MEMORY.md export): it must NOT run under db_lock —
        a slow consolidation (LLM call!) would stall every other chat that is
        just trying to save its exchange. The LLM call itself runs outside
        both locks — that's the whole point of parallel chats.
        Everything that happens is both shown (observer) and recorded (tracer)."""
        # capture the gate decision as it flows by, so we can persist it with
        # the turn (the reopened-thread telemetry the dashboard shows live)
        import time
        from contextlib import nullcontext
        captured: dict = {}
        draft_parts: list[str] = []  # streamed text, saved as a draft on abort
        draft_tools: list[str] = []  # tool names executed before an abort

        def _capture(kind, ev):
            if kind == "gate":
                captured["gate"] = {"decision": ev.get("decision"), "reason": ev.get("reason")}
            elif kind == "route":
                # the small-model route must not clobber a real retrieval-gate
                # decision: it's only the fallback when no gate decision came
                captured.setdefault("gate", {"decision": ev.get("decision"),
                                             "reason": ev.get("reason")})
            elif kind == "text":
                draft_parts.append(ev.get("delta", ""))
            elif kind == "tool":
                # Every executed tool lands in the on-disk journal: when the
                # loop's squeeze/compact erase tool results from working
                # memory (or the turn dies mid-loop), the next turn still
                # knows exactly what was done — no confabulation, and
                # "продолжай" resumes from facts, not from a guess.
                journal_append(self.settings.home, self.session.session_id,
                               ev.get("tool", ""), ev.get("args", {}),
                               ev.get("output", ""))
                # ...and its name goes into the interrupted-draft note below,
                # so a resumed turn never redoes completed steps blind.
                draft_tools.append(str(ev.get("tool", "")))
        notify = compose(observer, self.tracer.event, _capture)
        t0 = time.perf_counter()

        # Tag this turn's usage with its chat: the ledger is global, but the
        # contextvar follows THIS turn (even when several chats run in
        # parallel), so tokens land on the right conversation.
        token = current_session.set(self.session.session_id or "default")
        try:
            with self.tracer.turn(user_message):
                system = self.session.build_system(user_message, notify=notify)
                # Working memory is a bounded window: only the last N turns (2 rows
                # each) enter the prompt, so context/cost/latency stay flat no matter
                # how long the conversation runs. Older turns live in state.db and
                # come back via the retrieval gate + episodic memory when relevant.
                window = self.settings.history_turns * 2
                messages = self.session.history[-window:] + [{"role": "user", "content": user_message}]

                try:
                    # Long tasks used to die at the iteration limit with
                    # "скажи продолжай" — now the turn CONTINUES automatically:
                    # run_loop mutates `messages` in place, so a second round
                    # picks up the working memory exactly where the first hit
                    # the cap (same user message, no re-planning). The user
                    # sees one continuous job instead of a stopped one.
                    max_rounds = max(1, int(os.getenv("WAKU_MAX_ROUNDS", "4")))
                    # Chit-chat is cheap: a short message with no task words
                    # goes to the fast/small model instead of the big one —
                    # the #1 complaint ("GORD печатает" for minutes) was the
                    # big model doing a long prefix on a simple question.
                    task_hint = re.search(
                        r"\b(сделай|создай|напиши|почини|исправь|разработай|установи|"
                        r"поставь|настрой|собери|деплой|проверь|протестируй|запусти|"
                        r"скрипт|код|проект|задача|флоу|найди в интернете|поиск|"
                        r"запланируй|заблокируй|встреч|напомни|запомни|сохран|"
                        r"отправь|свяжись|сообщ|web|block|book|schedule|remind|"
                        r"remember|save|find|search|send|message|event|session|"
                        r"command|create|make|терминал|файл|папк)\b",
                        user_message.lower())
                    # A QUESTION is a real request even when short: "че дальше
                    # делать?" must hit the big model (25.08 case: it was read
                    # as an order to resume the old plan instead). "?" anywhere
                    # or a question word at the start is enough.
                    is_question = re.search(
                        r"\?|^[\s]*(?:что|че|чё|как|где|когда|почему|зачем|"
                        r"сколько|какой|какая|какие|какого|какую)\b",
                        user_message.lower())
                    # Continuation commands ("продолжай/начинай") are ORDERS to
                    # execute the next step of an existing plan — GAUNTLET/
                    # user case 24.08: routed to the small model they parroted
                    # the previous reply instead of working. Always the big one.
                    # BARE imperatives only (25.08): the WHOLE message must be
                    # the order, so "все запустил, че дальше делать?" is NOT
                    # one — it is a question, not "resume your old plan".
                    continuation = re.search(
                        r"^[\s,.!?(]*"
                        r"(?:(?:ну|да|ладно|хорошо|окей|ок|и|а|же|короче)[\s,.!?]*)*"
                        r"(?:продолж\w+|начни|начина\w+|давай(?:те)?|запускай|"
                        r"погнали|вперёд|дальше|го|go ?on|continue|start)"
                        r"[\s,.!?)]*$",
                        user_message.lower().strip())
                    use_small = (len(user_message) < 400 and not task_hint
                                 and not is_question and not continuation
                                 and self.settings.small_model)
                    model = self.settings.small_model if use_small else self.settings.model
                    if use_small:
                        notify("route", {"decision": "small_model",
                                         "reason": "короткое разговорное сообщение"})
                    elif continuation:
                        notify("route", {"decision": "main_model",
                                         "reason": "команда продолжения — полная модель"})
                    elif is_question:
                        notify("route", {"decision": "main_model",
                                         "reason": "вопрос юзера — полная модель"})
                    result = None
                    used_up = False
                    for _rnd in range(1, max_rounds + 1):
                        result = run_loop(
                            client=self.client,
                            model=model,
                            system=system,
                            messages=messages,
                            tools=self.tools,
                            max_iterations=self.settings.max_iterations,
                            max_tokens=self.settings.max_tokens,
                            observer=notify,
                            stream=stream,
                            stop_event=stop_event,
                            compact_model=self.settings.small_model,
                            journal_home=self.settings.home,
                            session_id=self.session.session_id,
                        )
                        if result.iterations < self.settings.max_iterations or not result.tool_calls:
                            break  # the model finished on its own — done
                        # A round hit the cap AND did real work: checkpoint the
                        # progress NOW, not only when every round is exhausted.
                        # A crash/reboot mid-24h-run must not lose the job.
                        if _rnd > 1 or not used_up:
                            from waku.ops.longrun import save as checkpoint_save
                            done = [f"{c['tool']}({c['args']}) -> {c['output'][:200]}"
                                    for c in result.tool_calls[-3:]]
                            checkpoint_save(self.settings.home, goal=user_message, done=done,
                                            notes=f"раунд {_rnd} исчерпал лимит шагов, работа продолжается")
                            notify("checkpoint", {"round": _rnd,
                                                  "note": "прогресс сохранён в чекпойнт"})
                        if _rnd == max_rounds:
                            used_up = True  # every round exhausted — checkpoint it
                        else:
                            notify("continue", {"round": _rnd,
                                                "note": "лимит шагов — продолжаю без остановки"})
                except BaseException:
                    # A turn interrupted mid-work (Stop, watchdog) must NOT lose
                    # what it already produced: whatever the observer streamed
                    # lives in result-less limbo — persist the partial text the
                    # turn had generated so "продолжай" can pick it up.
                    try:
                        partial = "".join(draft_parts)
                        if draft_tools and partial.strip():
                            done = ", ".join(dict.fromkeys(draft_tools))
                            partial += ("\n\n[уже выполнено до прерывания: "
                                        f"{done} — результаты в журнале тулов, "
                                        "не повторяй эти шаги вслепую]")
                        if partial.strip():
                            ctx = db_lock if db_lock is not None else nullcontext()
                            with ctx:
                                self.session.add_exchange(
                                    user_message, partial + "\n\n[ход прерван — это черновик, "
                                    "скажи «продолжай»]", tool_calls=[], source=source,
                                    meta={"gate": captured.get("gate"), "iterations": 0,
                                          "latency_ms": 0, "tools": [], "draft": True,
                                          "model": self.settings.model,
                                          "provider": self.settings.provider})
                    except Exception:  # BLE001 — saving a draft is best-effort
                        pass
                    raise

                # Long-run guard: only when EVERY round is exhausted (a single
                # cap hit is just an internal continue) the job is checkpointed
                # so `waku resume` (or the Tasks tab) can carry on the work.
                if used_up:
                    from waku.ops.longrun import save as checkpoint_save

                    done = [f"{c['tool']}({c['args']}) -> {c['output'][:200]}" for c in result.tool_calls[-3:]]
                    checkpoint_save(self.settings.home, goal=user_message, done=done,
                                    notes="исчерпаны все раунды итераций, задача не завершена")
                    if "лимит шагов" not in result.reply:
                        result.reply += ("\n\n[автосохранение] Прогресс сохранён в чекпойнт — "
                                         "скажи «продолжай» или открой вкладку «Задачи».")

                def _status(out: str) -> str:
                    low = (out or "").lower()
                    return "error" if ("failed" in low or "timed out" in low
                                       or low.startswith("error")) else "ok"
                meta = {
                    "gate": captured.get("gate"),
                    "iterations": result.iterations,
                    "latency_ms": int((time.perf_counter() - t0) * 1000),
                    "tools": [{"tool": c["tool"], "status": _status(c["output"])}
                              for c in result.tool_calls],
                    # which brain answered this turn — so a reopened thread (or a
                    # thread you switched models mid-way) shows it per card.
                    "model": self.settings.model,
                    "provider": self.settings.provider,
                }
                def _persist() -> None:
                    self.session.add_exchange(user_message, result.reply, tool_calls=result.tool_calls,
                                              source=source, meta=meta)

                if db_lock is None:
                    _persist()
                else:
                    with db_lock:
                        _persist()

                # The project chronicle (GORD_MEMORY.md) — one deterministic
                # line per finished turn, so decisions and results survive any
                # context surgery. Best-effort: never raises.
                from waku.ops import persona
                persona.log_turn(self.settings.home, self.session.session_id,
                                 user_message, result.reply,
                                 tools=result.tool_calls, source=source)

                # Heavy memory work stays OUT of the chat-log lock: a slow
                # consolidation must not stall a parallel chat that's just trying
                # to save. With cons_lock we run it non-blocking and skip the
                # round entirely if another turn is consolidating — leftovers
                # stay unconsolidated and the next run picks them up.
                # It ALSO must not hold the turn hostage: the user sees the full
                # reply and expects "GORD печатает" to end NOW. Consolidation
                # (an LLM call, up to 120s) used to run inside the turn, so the
                # busy badge, the typing indicator and the Stop button stayed
                # live for minutes after the answer — "кнопка остановить не
                # работает" was this phase, not the loop. It now runs on a
                # daemon thread: the turn ends, the UI clears instantly, and
                # memory catches up in the background.
                if self.memory is not None:
                    def _heavy() -> None:
                        try:
                            self.memory.maybe_consolidate(notify=notify)
                            self.memory.export_markdown()   # keep MEMORY.md in sync
                        finally:
                            if cons_lock is not None:
                                cons_lock.release()

                    if (stop_event is None or not stop_event.is_set()) \
                            and (cons_lock is None or cons_lock.acquire(blocking=False)):
                        threading.Thread(target=_heavy, daemon=True).start()

            self.tracer.end_turn(result.reply, result.iterations)
            return result
        finally:
            current_session.reset(token)

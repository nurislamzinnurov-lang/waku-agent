"""Context-awareness tools — Codex's `get_context_remaining` + `/compact`, ported.

GORD's loop knows how full its context window is, but the MODEL doesn't. These
two tools give the model the same instruments Codex agents have:

* `context_status` — "how much room is left?" (est tokens, limit, %, iterations,
  whether compaction already ran). Codex's harness hands the model tools named
  `get_context_remaining` / `new_context` for exactly this.
* `compact_now` — fold old turns at a TASK BOUNDARY proactively (Codex guidance:
  compact at ~60%, not at the wall — summaries made at natural stopping points
  are cleaner than emergency folds).

The loop keeps a thread-local snapshot before every LLM call; the tools read it.
Parallel chats live in separate threads, so TLS never mixes their numbers.
Outside a running loop the tools answer honestly instead of guessing.
"""

from __future__ import annotations

import threading

from waku.tools.registry import Tool

_CTX = threading.local()
_COMPACT_REQUEST = threading.local()


def set_ctx(**kw) -> None:
    """Snapshot published by run_loop() before each LLM call / tool batch."""
    _CTX.cur = dict(kw)


def clear_ctx() -> None:
    _CTX.cur = None


def get_ctx() -> dict | None:
    return getattr(_CTX, "cur", None)


def request_compact() -> None:
    """Model-facing flag: the loop honors it at the next tool-result boundary."""
    _COMPACT_REQUEST.flag = True


def consume_compact_request() -> bool:
    """True once if a compact was requested since the last check (per thread)."""
    if getattr(_COMPACT_REQUEST, "flag", False):
        _COMPACT_REQUEST.flag = False
        return True
    return False


def _status_text() -> str:
    ctx = get_ctx()
    if not ctx:
        return ("context_status: я сейчас вне рабочего цикла (прямой вызов) — "
                "данных о контексте нет.")
    limit = int(ctx.get("limit") or 0)
    used = int(ctx.get("chars") or 0)
    est = used // 4  # the loop's cheap proxy: ~4 chars per token
    iteration = ctx.get("iteration", "?")
    max_iter = ctx.get("max_iterations", "?")
    pct = round(100 * est / limit) if limit else 0
    status = "свободно много" if pct < 40 else ("нормально" if pct < 70 else "тесно")
    line = (f"Контекст этого хода: ~{est} токенов (~{used} символов) из ~{limit} "
            f"({pct}%). Сейчас {status}.")
    line += (f" Итерация {iteration}/{max_iter}.")
    if ctx.get("compacted"):
        line += " Компакция уже была."
    return line


def make_context_status_tool() -> Tool:
    """How full is my context window — and what may I still spend?"""
    def context_status() -> str:
        return _status_text()

    return Tool(
        name="context_status",
        description=("Ask how full THIS TURN's context window is: estimated tokens "
                     "used, the limit, the percent, and how many iterations of the "
                     "budget remain. Call this before starting a new large phase of "
                     "a long job — if the window is near ~60%+ full, call "
                     "compact_now first so old turns are folded while the work is at "
                     "a natural boundary."),
        input_schema={"type": "object", "properties": {}},
        fn=context_status,
    )


def make_compact_tool() -> Tool:
    """Proactive compaction at a task boundary — Codex's /compact, as a tool."""
    def compact_now() -> str:
        request_compact()
        return ("Компакция запрошена: сработаю на следующей границе цикла — старые "
                "ходы будут свёрнуты (сначала по журналу фактов, без лишнего "
                "LLM-вызова). Цель сессии и текущая задача не тронутся.")

    return Tool(
        name="compact_now",
        description=("Fold the OLD turns of this session into one summary now, "
                     "proactively, at a task boundary (not at the wall). Cheap: "
                     "prefers the on-disk fact journal, LLM summary only if the "
                     "journal can't cover it. The session goal and the current "
                     "task's working memory are never folded. Use before starting "
                     "a new large phase when context_status shows ~60%+ used."),
        input_schema={"type": "object", "properties": {}},
        fn=compact_now,
    )
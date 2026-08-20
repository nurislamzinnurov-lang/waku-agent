"""Consolidation — distilling chats into durable memory, but only sometimes.

The whiteboard's diamond: "only consolidate after N new chats". Running a
summarizer after every message is wasteful and noisy; batching N exchanges
gives the summarizer enough context to extract facts worth keeping.

A cheap model reads the unconsolidated chat log and produces:
  - facts   → semantic memory ("Alex prefers morning meetings")
  - episode → episodic memory ("2026-07-10: planned the Acme demo with Alex")
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date

import anthropic

from waku.memory.episodic.store import SqliteEpisodeStore
from waku.memory.semantic.store import SqliteFactStore

# Consolidation must NEVER grow with the whole unconsolidated chat log: a
# failed run (LLM hiccup, rate limit) leaves rows unconsolidated, and without
# a cap the next run would re-read EVERYTHING and send a giant prompt — the
# steady slowdown "it got slow after a while". Cap rows and prompt size.
MAX_ROWS = 120          # 60 exchanges per consolidation run, newest first
MAX_LOG_CHARS = 40_000  # prompt budget: older rows drop out first

SUMMARIZER_PROMPT = """\
You distill a personal assistant's recent conversation into long-term memory.

From the exchanges below, extract:
1. durable facts about the user, their people, projects, or preferences —
   only things worth remembering in a month; skip chit-chat and one-offs.
2. one single-sentence episode summarizing what happened in this conversation.

Reply with ONLY this JSON:
{{"facts": [{{"subject": "<who/what>", "content": "<one sentence>"}}], "episode": "<one sentence>"}}

Exchanges:
{log}"""


def consolidate_if_due(
    conn,
    client: anthropic.Anthropic,
    small_model: str,
    every_n: int,
    facts: SqliteFactStore,
    episodes: SqliteEpisodeStore,
) -> int:
    """Returns how many new facts were written (0 = not due or nothing worth keeping)."""
    try:
        rows = conn.execute(
            "SELECT id, role, content FROM chat_log WHERE consolidated = 0 "
            "ORDER BY id DESC LIMIT ?", (MAX_ROWS,)
        ).fetchall()
    except sqlite3.ProgrammingError:
        # Cross-thread access: the connection was created in another thread
        # (e.g. daemon _heavy thread in GUI). Open a fresh thread-local
        # connection to the same database and use it for the whole run.
        db_path = None
        try:
            db_path = conn.execute(
                "SELECT file FROM pragma_database_list() WHERE name='main'"
            ).fetchone()[0]
        except Exception:
            db_path = getattr(conn, "database", None)
        if not db_path:
            return 0  # can't recover without a path — leave for next time
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=10000")
        rows = conn.execute(
            "SELECT id, role, content FROM chat_log WHERE consolidated = 0 "
            "ORDER BY id DESC LIMIT ?", (MAX_ROWS,)
        ).fetchall()
    if len(rows) < every_n * 2:  # each exchange = 2 rows (user + assistant)
        return 0
    rows.sort(key=lambda r: r["id"])  # back to chronological for the prompt

    log_lines, budget = [], MAX_LOG_CHARS
    for r in rows[::-1]:  # keep the NEWEST exchanges, drop the oldest
        line = f"{r['role']}: {r['content']}"
        if len(line) > budget:
            break
        log_lines.append(line)
        budget -= len(line)
    log = "\n".join(log_lines)
    try:
        response = client.messages.create(
            model=small_model,
            max_tokens=600,
            messages=[{"role": "user", "content": SUMMARIZER_PROMPT.format(log=log)}],
        )
        text = "".join(b.text for b in response.content if b.type == "text")
        distilled = json.loads(text[text.index("{") : text.rindex("}") + 1])
    except Exception:
        return 0  # never lose the log — it stays unconsolidated for next time

    # Dedup happens inside facts.add (see store.py): MEMORY.md had literal
    # duplicate rows (inboxpulse x2, mira-ig-system x2, morning meetings x2)
    # because re-consolidations re-extract the same facts. So count what was
    # actually INSERTed, not what the model proposed.
    added = 0
    for fact in distilled.get("facts", []):
        if fact.get("subject") and fact.get("content"):
            if facts.add(fact["subject"], fact["content"], source="consolidation"):
                added += 1
    if distilled.get("episode"):
        episodes.add(distilled["episode"], happened_at=date.today().isoformat())

    conn.execute(
        f"UPDATE chat_log SET consolidated = 1 WHERE id IN ({','.join('?' * len(rows))})",
        [r["id"] for r in rows],
    )
    conn.commit()
    return added

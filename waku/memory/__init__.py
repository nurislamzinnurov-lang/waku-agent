"""Memory facade — the three pillars behind one small interface.

    procedural  SKILL.md files      how to act
    semantic    facts table (FTS5)  what is durably true
    episodic    episodes table      what happened, when

Plus the two agents that manage them:
    retrieval_gate   decides IF a turn needs memory   (hero moment #1)
    consolidation    distills chats into facts, every N exchanges
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import anthropic

from waku.config import Settings
from waku.memory import consolidation, retrieval_gate
from waku.memory.episodic.store import SqliteEpisodeStore
from waku.memory.procedural.loader import SkillLoader
from waku.memory.semantic.store import SqliteFactStore

REPO_SKILLS = Path(__file__).resolve().parents[2] / "skills"


class Memory:
    def __init__(self, conn: sqlite3.Connection, settings: Settings, client: anthropic.Anthropic,
                 episode_store=None):
        # episode_store: inject an already-built store (the dashboard caches ONE
        # NotionEpisodeStore process-wide — its constructor hits the network,
        # so building one per Memory would re-query Notion on every poll).
        self.conn = conn
        self.settings = settings
        self.client = client
        self.facts = self._make_fact_store(conn, settings)
        self.episodes = episode_store if episode_store is not None else self._make_episode_store(conn, settings)
        self.skills = SkillLoader([REPO_SKILLS, settings.home / "skills"])

    @staticmethod
    def _make_fact_store(conn, settings):
        if settings.semantic_store == "supabase":
            from waku.memory.semantic.supabase_store import SupabaseFactStore

            return SupabaseFactStore(settings)
        return SqliteFactStore(conn)

    @staticmethod
    def _make_episode_store(conn, settings):
        if settings.episodic_store == "notion":
            from waku.memory.episodic.notion_store import NotionEpisodeStore

            return NotionEpisodeStore()
        return SqliteEpisodeStore(conn)

    # ---- retrieval (gated — see retrieval_gate.py for why)
    def _memory_nonempty(self) -> bool:
        """Fast path: with an EMPTY memory store the gate LLM call is pure
        waste — it would decide "retrieve", search, and find nothing. Guarded
        to the local sqlite stores; remote stores (opt-in) keep the gate as-is."""
        if self.settings.semantic_store != "sqlite" \
                or self.settings.episodic_store != "sqlite":
            return True
        try:
            if self.conn.execute("SELECT 1 FROM facts LIMIT 1").fetchone():
                return True
            return self.conn.execute("SELECT 1 FROM episodes LIMIT 1").fetchone() is not None
        except Exception:  # BLE001: on any store hiccup, behave as before
            return True

    def gated_retrieve(self, message: str, notify=None) -> str:
        if not self._memory_nonempty():
            return ""
        # Short chitchat (under ~120 chars) without memory-relevant keywords
        # skips the gate call entirely — a 2-5s LLM round-trip just to hear
        # "no, don't retrieve" was the #1 latency killer on simple replies.
        _GATE_KEYWORDS = frozenset((
            "помни", "вспомн", "запомн", "когда", "где", "какой", "какая",
            "что за", "кто это", "проект", "задач", "план", "встреч",
            "напомн", "сохрани", "remember", "schedule", "meeting",
            "deadline", "дедлайн", " alex", "алекс", "наставник",
        ))
        if len(message) < 120 and not any(k in message.lower() for k in _GATE_KEYWORDS):
            if notify:
                notify("gate", {"decision": "skip", "reason": "короткое сообщение — gate пропущен"})
            return ""
        retrieve, query, reason = retrieval_gate.should_retrieve(
            self.client, self.settings.small_model, message
        )
        if notify:
            notify("gate", {"decision": "retrieve" if retrieve else "skip", "reason": reason})
        if not retrieve:
            return ""
        found = self.facts.search(query, self.settings.retrieval_top_k)
        found += self.episodes.search(query, top_k=3)
        return "\n".join(found)

    # ---- procedural
    def matching_skills(self, message: str) -> str:
        matched = self.skills.match(message)
        return "\n\n".join(f"### {s.name}\n{s.body}" for s in matched)

    # ---- write paths
    def log_chat(self, user_message: str, reply: str, session_id: str = "default",
                 source: str = "cli", meta: dict | None = None) -> None:
        import json as _json
        self.conn.execute(
            "INSERT INTO chat_log (role, content, session_id, source) VALUES ('user', ?, ?, ?)",
            (user_message, session_id, source),
        )
        # meta (gate/latency/iterations/tools) rides on the assistant row so a
        # reopened thread can render the full turn card, not just the text.
        self.conn.execute(
            "INSERT INTO chat_log (role, content, session_id, source, meta) VALUES ('assistant', ?, ?, ?, ?)",
            (reply, session_id, source, _json.dumps(meta) if meta else None),
        )
        self.conn.commit()

    # ---- sessions (for the dashboard's chat history + "New chat")
    def session_history(self, session_id: str, limit: int = 200) -> list[tuple[str, str]]:
        """The (user, assistant) exchanges of one past session, in order — used
        to reload working memory when the user switches back to a conversation.
        Only the LAST `limit` exchanges are loaded: opening a multi-day session
        with tens of thousands of rows must stay instant, and respond() windows
        the working memory further anyway (history_turns)."""
        rows = self.conn.execute(
            "SELECT role, content FROM chat_log WHERE session_id = ? "
            "ORDER BY id DESC LIMIT ?",
            (session_id, limit * 2),
        ).fetchall()
        rows.reverse()  # back to chronological for pair assembly
        pairs, pending = [], None
        for r in rows:
            if r["role"] == "user":
                pending = r["content"]
            elif pending is not None:
                pairs.append((pending, r["content"]))
                pending = None
        return pairs

    def first_user_message(self, session_id: str) -> str:
        """The very first user message of a conversation — the session goal.
        Read from chat_log (the durable record), not from working memory,
        whose window may have rolled past it long ago."""
        try:
            row = self.conn.execute(
                "SELECT content FROM chat_log WHERE session_id = ? AND role = 'user' "
                "ORDER BY id LIMIT 1", (session_id,)).fetchone()
        except sqlite3.Error:  # BLE001-like: DB hiccup must not kill the turn
            return ""
        return row["content"] if row else ""

    def list_sessions(self) -> list[dict]:
        """One row per conversation: id, first user message (the title), message
        count, and when it started — newest first. A single query: the title is
        a correlated subquery over the session_id index, NOT one query per
        session — the GUI calls this after every turn and with many sessions
        the old N+1 pattern made the sidebar crawl."""
        rows = self.conn.execute(
            """SELECT c.session_id,
                      COUNT(*) AS messages,
                      MIN(c.created_at) AS started_at,
                      MAX(c.created_at) AS last_at,
                      (SELECT t.content FROM chat_log t
                        WHERE t.session_id = c.session_id AND t.role = 'user'
                        ORDER BY t.id LIMIT 1) AS title
               FROM chat_log c
               GROUP BY c.session_id
               ORDER BY last_at DESC
               LIMIT 40"""
        ).fetchall()
        return [{
            "id": r["session_id"],
            "title": (r["title"][:60] if r["title"] else "(empty)"),
            "messages": r["messages"],
            "started_at": r["started_at"],
            "last_at": r["last_at"],
        } for r in rows]

    def export_markdown(self) -> None:
        """Mirror memory to a human-readable MEMORY.md next to state.db — so the
        whiteboard's `~/.waku/MEMORY.md` box is literally real, and "your memory
        is a file you can open" is true. state.db stays the queryable source of
        truth; this file is a generated view, refreshed after each turn."""
        try:
            facts = self.conn.execute(
                "SELECT subject, content FROM facts ORDER BY subject, id"
            ).fetchall()
            eps = self.conn.execute(
                "SELECT happened_at, summary FROM episodes ORDER BY happened_at DESC, id DESC"
            ).fetchall()
        except sqlite3.ProgrammingError:
            # Cross-thread: open a fresh read-only connection to the same db
            import sqlite3 as _s3
            db_path = self.settings.home / "state.db"
            _ro = _s3.connect(str(db_path))
            _ro.row_factory = sqlite3.Row
            facts = _ro.execute(
                "SELECT subject, content FROM facts ORDER BY subject, id"
            ).fetchall()
            eps = _ro.execute(
                "SELECT happened_at, summary FROM episodes ORDER BY happened_at DESC, id DESC"
            ).fetchall()
            _ro.close()
        lines = [
            "# Waku memory",
            "",
            ("_A human-readable mirror of what Waku remembers. The source of truth is "
            "`state.db` (the `facts` and `episodes` tables, keyword-searchable via FTS5); "
            "this file is regenerated after every turn._"),
            "",
            f"## Facts — semantic memory ({len(facts)})",
            "",
        ]
        lines += [f"- **{f['subject']}** — {f['content']}" for f in facts] or ["_none yet_"]
        lines += ["", f"## Episodes — episodic memory ({len(eps)})", ""]
        lines += [f"- **{e['happened_at']}** — {e['summary']}" for e in eps] or ["_none yet_"]
        (self.settings.home / "MEMORY.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def maybe_consolidate(self, notify=None) -> None:
        new_facts = consolidation.consolidate_if_due(
            self.conn,
            self.client,
            self.settings.small_model,
            self.settings.consolidate_every,
            self.facts,
            self.episodes,
        )
        if new_facts and notify:
            notify("consolidation", {"new_facts": new_facts})

r"""Semantic memory — durable facts, keyword-searched with SQLite FTS5.

The Hermes insight from the whiteboard: "keyword top-k, no embedding". For a
single user's facts, ranked keyword search (BM25) is fast, fully local, and —
crucially for teaching — you can read the whole index with sqlite3.
Want vectors? Set WAKU_SEMANTIC_STORE=supabase (see supabase_store.py).
"""

from __future__ import annotations

import re
import sqlite3


def _fts_query(text: str) -> str:
    r"""User text isn't a valid FTS5 query (quotes/punctuation break MATCH).
    Reduce it to `word OR word OR ...` over 2+ char tokens.

    \w (Unicode by default in Py3) keeps Cyrillic words: the old
    [a-zA-Z0-9] pattern dropped every Russian token, so queries like
    «рабочая папка ии» came back empty for a Russian-speaking user. FTS5's
    unicode61 tokenizer indexes those same words, so MATCH finds them.
    Words are wrapped in double quotes — safe against FTS5 reserved words
    (a bare "and"/"or" in a query is a syntax error, not a term)."""
    words = re.findall(r"\w{2,}", text.lower())
    return " OR ".join(f'"{w}"' for w in dict.fromkeys(words)) if words else ""


class SqliteFactStore:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def add(self, subject: str, content: str, source: str = "user") -> bool:
        """Insert a fact unless the same (subject, content) is already stored.
        Returns True when a row was actually added, False on a duplicate skip.

        Dedup on (subject, content): MEMORY.md had grown literal duplicates
        (inboxpulse x2, mira-ig-system x2, "morning meetings" x2) because
        consolidation re-extracts the same facts from overlapping context.
        Compare case/whitespace-insensitively — cosmetic differences should
        not mint a second row. (The supabase backend dedups by embedding
        similarity instead; this is the deliberately simpler SQL version.)"""
        subject = subject.lower().strip()
        existing = self.conn.execute(
            "SELECT 1 FROM facts WHERE subject = ? AND lower(trim(content)) = lower(trim(?))",
            (subject, content),
        ).fetchone()
        if existing:
            return False
        self.conn.execute(
            "INSERT INTO facts (subject, content, source) VALUES (?,?,?)",
            (subject, content, source),
        )
        self.conn.commit()
        return True

    def search(self, query: str, top_k: int = 4) -> list[str]:
        fts = _fts_query(query)
        if not fts:
            return []
        rows = self.conn.execute(
            "SELECT f.subject, f.content FROM facts_fts JOIN facts f ON f.id = facts_fts.rowid "
            "WHERE facts_fts MATCH ? ORDER BY rank LIMIT ?",
            (fts, top_k),
        ).fetchall()
        return [f"[{r['subject']}] {r['content']}" for r in rows]

    # --- CRUD: humans (dashboard) and the agent (manage_memory tool) edit memory.
    # The facts_au / facts_ad triggers keep the FTS index in sync automatically.
    def list(self, limit: int = 200) -> list[dict]:
        rows = self.conn.execute(
            "SELECT id, subject, content, source, created_at FROM facts ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]

    def search_with_ids(self, query: str, top_k: int = 8) -> list[dict]:
        fts = _fts_query(query)
        if not fts:
            return self.list(top_k)
        rows = self.conn.execute(
            "SELECT f.id, f.subject, f.content FROM facts_fts JOIN facts f ON f.id = facts_fts.rowid "
            "WHERE facts_fts MATCH ? ORDER BY rank LIMIT ?",
            (fts, top_k),
        ).fetchall()
        return [dict(r) for r in rows]

    def update(self, fact_id: int, content: str, subject: str | None = None) -> bool:
        if subject is None:
            cur = self.conn.execute("UPDATE facts SET content=? WHERE id=?", (content, fact_id))
        else:
            cur = self.conn.execute(
                "UPDATE facts SET content=?, subject=? WHERE id=?",
                (content, subject.lower().strip(), fact_id),
            )
        self.conn.commit()
        return cur.rowcount > 0

    def delete(self, fact_id: int) -> bool:
        cur = self.conn.execute("DELETE FROM facts WHERE id=?", (fact_id,))
        self.conn.commit()
        return cur.rowcount > 0

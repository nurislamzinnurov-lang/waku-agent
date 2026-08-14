"""sessions — own the opencode session archive.

opencode keeps every chat in ~/.local/share/opencode/opencode.db. This command
mirrors that database (SQLite backup — the live file is never touched) into
.waku/opencode.db, then lets you browse it: list sessions, read a session's
messages, search across every session from August onward.

Usage:
  waku sessions import             mirror opencode.db -> .waku/opencode.db
  waku sessions list [--after YYYY-MM-DD] [--limit N]
  waku sessions show <session_id>
  waku sessions search <text> [--after YYYY-MM-DD]
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path

from waku.config import load_settings

DEFAULT_SOURCE = os.path.expanduser(r"~\.local\share\opencode\opencode.db")


def _open_archive(settings) -> sqlite3.Connection:
    archive = settings.home / "opencode.db"
    if not archive.exists():
        raise SystemExit("архива нет — сначала: waku sessions import")
    conn = sqlite3.connect(archive)
    conn.row_factory = sqlite3.Row
    return conn


def import_archive(settings, source: str = "") -> tuple[int, int]:
    """Mirror opencode.db into .waku/opencode.db — but only the tables the
    archive UI actually reads (session, message, part). The live database
    carries a giant `event` table (raw SSE dumps, ~950MB in practice) that
    nothing here queries; copying it makes the import slow and the archive
    file enormous for no payoff. On top of that we build an FTS5 trigram
    index over part.data, so GUI/CLI search is millisecond-substring instead
    of a LIKE scan over the whole payload column."""
    source = source or DEFAULT_SOURCE
    src = Path(source)
    if not src.exists():
        raise SystemExit(f"opencode.db не найден: {src}")
    dst = settings.home / "opencode.db"
    dst_tmp = settings.home / "opencode.db.tmp"
    if dst_tmp.exists():
        dst_tmp.unlink()
    src_conn = sqlite3.connect(str(src))
    dst_conn = sqlite3.connect(str(dst_tmp))
    dst_conn.execute(f"ATTACH DATABASE ? AS src", (str(src),))
    try:
        with dst_conn:
            for table, cols in (("session", "id,title,model,time_created,time_updated"),
                                ("message", "id,session_id,time_created,time_updated,data"),
                                ("part", "id,message_id,session_id,time_created,time_updated,data")):
                dst_conn.execute(f"CREATE TABLE {table} AS SELECT {cols} FROM {table} WHERE 1=0")
                dst_conn.execute(
                    f"INSERT INTO {table} SELECT {cols} FROM src.{table}")
            dst_conn.execute("CREATE INDEX idx_message_session ON message (session_id)")
            dst_conn.execute("CREATE INDEX idx_part_message ON part (message_id)")
            dst_conn.execute(
                "CREATE VIRTUAL TABLE parts_fts USING fts5(message_id UNINDEXED, data, "
                "tokenize='trigram')")
            # NUL bytes exist inside opencode's payload rows; the trigram
            # tokenizer refuses embedded NULs, so strip them while indexing
            # (they carry no searchable meaning).
            dst_conn.execute(
                "INSERT INTO parts_fts(message_id, data) "
                "SELECT message_id, replace(data, char(0), ' ') FROM part")
    except Exception:
        dst_conn.close()
        src_conn.close()
        if dst_tmp.exists():
            dst_tmp.unlink()
        raise
    dst_conn.close()
    src_conn.close()
    dst_tmp.replace(dst)
    conn = sqlite3.connect(dst)
    sessions = conn.execute("SELECT count(*) FROM session").fetchone()[0]
    parts = conn.execute("SELECT count(*) FROM part").fetchone()[0]
    conn.close()
    return sessions, parts


def _title(row: sqlite3.Row) -> str:
    try:
        t = json.loads(row["title"])
        if isinstance(t, dict):
            return t.get("title") or "New session"
        return str(t)
    except Exception:  # noqa: BLE001
        return str(row["title"] or "New session")


def _fmt(ts_ms: int) -> str:
    if not ts_ms:
        return "?"
    return datetime.fromtimestamp(ts_ms / 1000, UTC).strftime("%Y-%m-%d %H:%M")


def list_sessions(settings, after: str = "", limit: int = 50) -> None:
    conn = _open_archive(settings)
    q = ("SELECT id, title, model, time_created FROM session"
         + (" WHERE time_created >= ?" if after else "")
         + " ORDER BY time_created DESC LIMIT ?")
    params = [int(datetime.strptime(after, "%Y-%m-%d").timestamp() * 1000)] if after else []
    params.append(limit)
    rows = conn.execute(q, params).fetchall()
    conn.close()
    if not rows:
        print("сессий нет")
        return
    print(f"сессий: {len(rows)}\n")
    for r in rows:
        try:
            model = json.loads(r["model"]).get("id", "")
        except Exception:  # noqa: BLE001
            model = str(r["model"] or "")
        print(f"{r['id']}  {_fmt(r['time_created'])}  [{model}]  {_title(r)[:70]}")


def show_session(settings, session_id: str, limit: int = 200) -> None:
    conn = _open_archive(settings)
    row = conn.execute("SELECT title, model FROM session WHERE id = ?",
                       (session_id,)).fetchone()
    if row is None:
        print(f"сессия не найдена: {session_id}")
        return
    print(f"=== {_title(row)} ===")
    print(f"model: {row['model']}\n")
    msg_rows = conn.execute(
        "SELECT id FROM message WHERE session_id = ? ORDER BY time_created LIMIT ?",
        (session_id, limit)).fetchall()
    for m in msg_rows:
        parts = conn.execute(
            "SELECT data FROM part WHERE message_id = ? ORDER BY time_created",
            (m["id"],)).fetchall()
        texts = []
        for p in parts:
            try:
                data = json.loads(p["data"])
            except Exception:  # noqa: BLE001
                continue
            if data.get("type") == "text" and data.get("text"):
                texts.append(data["text"])
            elif data.get("type") == "tool" and data.get("state", {}).get("status") == "completed":
                texts.append(f"[tool {data.get('tool')}]")
        if texts:
            joined = "\n".join(texts)
            role = "?"
            msg_data = json.loads(m["id"] and '{}' or '{}')
            print(f"\n--- msg {m['id']} ---\n{joined[:4000]}")
    conn.close()


def _trigram_query(q: str) -> str:
    """Sanitize a raw user query into a trigram-safe FTS match string: keep
    letters/digits only, so FTS operators (", *, AND... ) can't hijack it."""
    cleaned = " ".join(re.findall(r"\w+", q, flags=re.UNICODE)) or q
    return cleaned[:60]


def _has_fts(conn: sqlite3.Connection) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='parts_fts'"
    ).fetchone() is not None


def build_fts(conn: sqlite3.Connection) -> None:
    """One-time FTS5 trigram index over part.data (substring, case-insensitive
    search — LIKE semantics at millisecond cost). Old archives imported before
    this existed get it lazily on first search; import_archive builds it too.
    NUL bytes (present in opencode payloads) are stripped: the trigram
    tokenizer refuses embedded NULs and they carry no searchable meaning."""
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=10000")
        conn.execute("CREATE VIRTUAL TABLE parts_fts USING fts5("
                     "message_id UNINDEXED, data, tokenize='trigram')")
        conn.execute("INSERT INTO parts_fts(message_id, data) "
                     "SELECT message_id, replace(data, char(0), ' ') FROM part")
        conn.commit()
    except sqlite3.OperationalError:
        pass  # already exists / concurrent build — fine


def _archive_search(conn: sqlite3.Connection, text: str, after: str = "",
                    limit: int = 30) -> list[sqlite3.Row]:
    """Search sessions whose messages contain `text`. FTS5 trigram when the
    archive has the index (word/query >= 3 chars); otherwise falls back to a
    LIKE scan bounded to the most recent parts — a bare LIKE over the whole
    payload column (100s of MB) stalls every search."""
    if len(text) >= 3 and _has_fts(conn):
        q = ("SELECT DISTINCT m.session_id, s.time_created FROM message m "
             "JOIN session s ON s.id = m.session_id "
             "WHERE m.id IN (SELECT message_id FROM parts_fts WHERE parts_fts MATCH ?)"
             + (" AND m.time_created >= ?" if after else "")
             + " ORDER BY s.time_created DESC LIMIT ?")
        params = [_trigram_query(text)]
        if after:
            params.append(int(datetime.strptime(after, "%Y-%m-%d").timestamp() * 1000))
        params.append(limit)
        return list(conn.execute(q, params)) or []
    like = f"%{text}%"
    q = (f"SELECT DISTINCT m.session_id, s.time_created FROM message m "
         f"JOIN session s ON s.id = m.session_id "
         f"WHERE m.id IN (SELECT message_id FROM part WHERE time_updated >= "
         f"COALESCE((SELECT time_updated FROM part ORDER BY time_updated DESC "
         f"LIMIT 1 OFFSET 40000), 0) AND data LIKE ?)"
         + (" AND m.time_created >= ?" if after else "")
         + " ORDER BY s.time_created DESC LIMIT ?")
    params = [like]
    if after:
        params.append(int(datetime.strptime(after, "%Y-%m-%d").timestamp() * 1000))
    params.append(limit)
    try:
        return list(conn.execute(q, params))
    except sqlite3.OperationalError:
        return []


def search_sessions(settings, text: str, after: str = "") -> None:
    conn = _open_archive(settings)
    try:
        if not _has_fts(conn) and len(text) >= 3:
            print("(первый поиск: строю полнотекстовый индекс… это один раз)")
            build_fts(conn)
    except Exception:
        pass
    rows = _archive_search(conn, text, after)
    conn.close()
    if not rows:
        print(f"по запросу '{text}' ничего не найдено")
        return
    print(f"нашлось сессий: {len(rows)}\n")
    for r in rows:
        print(f"{r['session_id']}  {_fmt(r['time_created'])}")


def main() -> None:
    args = sys.argv[1:]
    if args and args[0] == "sessions":
        # invoked through `waku sessions ...` — drop the subcommand prefix so
        # the same CLI works from the console, uv run and python -m waku
        args = args[1:]
    settings = load_settings()
    cmd = args[0] if args else "list"
    rest = args[1:]
    if cmd == "import":
        n, p = import_archive(settings, rest[0] if rest else "")
        print(f"импортировано: {n} сессий, {p} частей сообщений в .waku/opencode.db")
    elif cmd == "list":
        after = ""
        limit = 50
        if "--after" in rest:
            after = rest[rest.index("--after") + 1]
        if "--limit" in rest:
            limit = int(rest[rest.index("--limit") + 1])
        list_sessions(settings, after=after, limit=limit)
    elif cmd == "show" and rest:
        show_session(settings, rest[0])
    elif cmd == "search" and rest:
        after = rest[rest.index("--after") + 1] if "--after" in rest else ""
        search_sessions(settings, rest[0], after)
    else:
        print(__doc__)
        sys.exit(1)

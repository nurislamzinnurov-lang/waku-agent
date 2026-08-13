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
    source = source or DEFAULT_SOURCE
    src = Path(source)
    if not src.exists():
        raise SystemExit(f"opencode.db не найден: {src}")
    dst = settings.home / "opencode.db"
    dst_tmp = settings.home / "opencode.db.tmp"
    src_conn = sqlite3.connect(str(src))
    dst_conn = sqlite3.connect(str(dst_tmp))
    with dst_conn:
        src_conn.backup(dst_conn)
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


def search_sessions(settings, text: str, after: str = "") -> None:
    conn = _open_archive(settings)
    q = ("SELECT DISTINCT m.session_id, s.time_created FROM message m "
         "JOIN session s ON s.id = m.session_id "
         "WHERE m.id IN (SELECT message_id FROM part WHERE data LIKE ?)"
         + (" AND m.time_created >= ?" if after else "")
         + " ORDER BY s.time_created DESC LIMIT 30")
    params = [f"%{text}%"]
    if after:
        params.append(int(datetime.strptime(after, "%Y-%m-%d").timestamp() * 1000))
    rows = conn.execute(q, params).fetchall()
    conn.close()
    if not rows:
        print(f"по запросу '{text}' ничего не найдено")
        return
    print(f"нашлось сессий: {len(rows)}\n")
    for r in rows:
        print(f"{r['session_id']}  {_fmt(r['time_created'])}")


def main() -> None:
    args = sys.argv[1:]
    settings = load_settings()
    cmd = args[0] if args else "list"
    rest = args[1:]
    if cmd == "import":
        n, p = import_archive(settings, rest[0] if rest else "")
        print(f"импортировано: {n} сессий, {p} частей сообщений → .waku/opencode.db")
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

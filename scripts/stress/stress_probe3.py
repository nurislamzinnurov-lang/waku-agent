import sqlite3
c = sqlite3.connect(r"C:\Users\1-PC\Desktop\ИИ\waku-agent\.waku\state.db")
rows = c.execute(
    "SELECT session_id, role, length(content), substr(content, 1, 200), created_at "
    "FROM chat_log WHERE session_id LIKE 'tui-20260814-1310%' ORDER BY session_id, id"
).fetchall()
for r in rows:
    print(r[0], "|", r[1], "| len:", r[2], "|", (r[3] or "").replace("\n", " "), "|", r[4])

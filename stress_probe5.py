import sqlite3, sys
sys.stdout.reconfigure(encoding="utf-8")
c = sqlite3.connect(r"C:\Users\1-PC\Desktop\ИИ\waku-agent\.waku\state.db")
row = c.execute(
    "SELECT role, content FROM chat_log WHERE session_id='tui-20260814-143527' ORDER BY id"
).fetchall()
for role, content in row:
    print("ROLE:", role)
    print(repr(content[:500]))
    print("---")
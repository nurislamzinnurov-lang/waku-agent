import json, urllib.request, time, sys
sys.stdout.reconfigure(encoding="utf-8")

BASE = "http://127.0.0.1:64700"

from pathlib import Path
_tok_f = Path(__file__).resolve().parents[2] / ".waku" / "gui.token"
TOK = _tok_f.read_text(encoding="utf-8").strip() if _tok_f.exists() else ""

def api(path, body=None):
    sep = "&" if "?" in path else "?"
    req = urllib.request.Request(BASE + path + sep + "t=" + TOK,
        data=json.dumps(body or {}).encode() if body is not None else None,
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode())

sid = api("/api/session", {"action": "new"})["session"]
print("sid:", sid)
api("/api/chat", {"sid": sid, "text": "Проверь проект waku-agent: размер state.db, список .bat в корне, есть ли chcp 65001 в gord.bat. Используй тулы. Ответь ОДНИМ абзацем, 2-3 строки."})
deadline = time.time() + 600
while time.time() < deadline:
    time.sleep(8)
    st = api("/api/state")
    busy = any(v for v in st["busy_sessions"].values())
    if not busy:
        break
print("ход завершён")
h = api(f"/api/history?sid={sid}")
print("строк в истории:", len(h["rows"]))
for row in h["rows"]:
    print("---", row["role"], "len:", len(row["content"]))
    print(row["content"][:600])

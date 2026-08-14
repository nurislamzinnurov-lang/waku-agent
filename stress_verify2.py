import json, urllib.request, time, sys
sys.stdout.reconfigure(encoding="utf-8")
BASE = "http://127.0.0.1:64700"

def api(path, body=None):
    req = urllib.request.Request(BASE + path,
        data=json.dumps(body or {}).encode() if body is not None else None,
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())

sid = api("/api/session", {"action": "new"})["session"]
api("/api/chat", {"sid": sid, "text": "Посмотри, что за файлы лежат в корне waku-agent и какой размер state.db. Потом коротко ответь, что нашёл."})
deadline = time.time() + 300
while time.time() < deadline:
    time.sleep(8)
    st = api("/api/state")
    if not any(v for v in st["busy_sessions"].values()):
        break
h = api(f"/api/history?sid={sid}")
rows = h.get("rows", [])
print("строк:", len(rows))
for r in rows:
    print("---", r["role"], "len:", len(r["content"]))
    print(r["content"][:600])

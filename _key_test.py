import json
import threading
import time
import urllib.request

from waku.config import load_settings
from waku.app import Waku
from waku.db import connect
from waku.gui import server

settings = load_settings()
settings.ensure_home()
conn = connect(settings.home, check_same_thread=False)
waku = Waku(settings=settings, conn=conn)
waku.session.session_id = "default"
url = server.start(settings, waku)
base = url.rstrip("/")

with urllib.request.urlopen(base + "/api/key", timeout=15) as r:
    k = json.loads(r.read())
print("key payload:", k)
assert "env" in k and "set" in k
assert k["env"] in ("DASHSCOPE_API_KEYS", "ANTHROPIC_API_KEY", "OPENROUTER_API_KEY", "WAKU_API_KEY")
with urllib.request.urlopen(base + "/api/state", timeout=15) as r:
    st = json.loads(r.read())
print("state ok, session:", st["session"], "busy:", st["busy"])
print("KEY API OK")
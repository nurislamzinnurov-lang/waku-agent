# -*- coding: utf-8 -*-
"""Speed test: re-probe first 30 nohtml entries, time it."""
import json, re, subprocess, time

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36"

def parse_num(s):
    s = (s or "").strip().upper().replace(",", "").replace(" ", "")
    m = re.match(r"([\d.]+)([KMB]?)", s)
    if not m: return None
    return int(float(m.group(1)) * {"K":1000,"M":1e6,"B":1e9,"":1}[m.group(2)])

def probe(user):
    url = f"https://imginn.com/{user}/"
    try:
        r = subprocess.run(["curl","-skL","-m","30","--socks5-hostname",
                            "127.0.0.1:10808","-A",UA,url],
                           capture_output=True, timeout=40)
        t = r.stdout.decode("utf-8","ignore")
    except Exception:
        return "timeout", None
    if not t: return "empty", None
    if "content has been deleted" in t.lower(): return "404", None
    m = re.search(r"([\d.,]+)\s*([KMBkmb]?)\s*Followers", t)
    if m: return "ok", parse_num(m.group(1)+m.group(2).upper())
    return "nohtml", None

d = json.load(open("dev/probes.json", encoding="utf-8"))
todo = [u for u,v in d.items() if v["status"] in ("nohtml","error")][:30]
t0 = time.time()
results = {}
for u in todo:
    s, f = probe(u)
    results[u] = (s, f)
    time.sleep(0.5)
el = time.time() - t0
ok = sum(1 for s,f in results.values() if s=="ok")
print(f"{len(todo)} probes in {el:.1f}s ({el/len(todo):.1f}s each), ok={ok}")
for u,(s,f) in list(results.items())[:15]:
    print(f"  {u}: {s} {f}")

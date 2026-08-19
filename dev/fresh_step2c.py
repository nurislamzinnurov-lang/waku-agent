# -*- coding: utf-8 -*-
"""Step 2c: re-probe nohtml with 3 workers (proxy-safe), checkpointed."""
import json, re, subprocess, time, os
from concurrent.futures import ThreadPoolExecutor, as_completed

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
OUT = "dev/probes.json"

def parse_num(s):
    s = (s or "").strip().upper().replace(",", "").replace(" ", "")
    m = re.match(r"([\d.]+)([KMB]?)", s)
    if not m: return None
    return int(float(m.group(1)) * {"K":1000,"M":1e6,"B":1e9,"":1}[m.group(2)])

def probe(user):
    url = f"https://imginn.com/{user}/"
    for attempt in range(2):
        try:
            r = subprocess.run(["curl","-skL","-m","30","--socks5-hostname",
                                "127.0.0.1:10808","-A",UA,url],
                               capture_output=True, timeout=40)
            t = r.stdout.decode("utf-8","ignore")
        except Exception:
            time.sleep(3); continue
        if not t:
            time.sleep(3); continue
        if "content has been deleted" in t.lower():
            return user, "404", None, None
        m = re.search(r"([\d.,]+)\s*([KMBkmb]?)\s*Followers", t)
        pm = re.search(r"([\d.,]+)\s*([KMBkmb]?)\s*Posts", t)
        if m:
            f = parse_num(m.group(1)+m.group(2).upper())
            p = parse_num(pm.group(1)+pm.group(2).upper()) if pm else None
            return user, "ok", f, p
        time.sleep(2)
    return user, "nohtml", None, None

d = json.load(open(OUT, encoding="utf-8"))
todo = [u for u,v in d.items() if v["status"] in ("nohtml","error")]
print(f"re-probing {len(todo)} with 3 workers", flush=True)

done_n = 0
with ThreadPoolExecutor(max_workers=3) as ex:
    futs = {ex.submit(probe, u): u for u in todo}
    for f in as_completed(futs):
        u, status, fl, po = f.result()
        d[u] = {"status": status, "followers": fl, "posts": po,
                "query": d[u].get("query")}
        done_n += 1
        if done_n % 100 == 0:
            json.dump(d, open(OUT, "w", encoding="utf-8"), ensure_ascii=False)
            ok = sum(1 for v in d.values() if v["status"]=="ok")
            fresh = sum(1 for v in d.values()
                        if v["status"]=="ok" and v["followers"] and 100<=v["followers"]<=2000)
            print(f"{done_n}/{len(todo)} ok={ok} fresh={fresh}", flush=True)

json.dump(d, open(OUT, "w", encoding="utf-8"), ensure_ascii=False)
fresh = {u:v for u,v in d.items()
         if v["status"]=="ok" and v["followers"] and 100<=v["followers"]<=2000}
json.dump(fresh, open("dev/fresh_filtered.json","w",encoding="utf-8"),
          ensure_ascii=False, indent=1)
ok = sum(1 for v in d.values() if v["status"]=="ok")
print(f"DONE ok={ok} FRESH(100-2000)={len(fresh)}")

# -*- coding: utf-8 -*-
"""Step 2: probe all candidates, extract follower counts from meta description."""
import json, re, subprocess, time, os
from concurrent.futures import ThreadPoolExecutor, as_completed

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
OUT = "dev/probes.json"

def parse_num(s):
    if not s:
        return None
    s = s.strip().upper().replace(",", "").replace(" ", "")
    m = re.match(r"([\d.]+)([KMB]?)", s)
    if not m:
        return None
    v = float(m.group(1))
    return int(v * {"K": 1000, "M": 1e6, "B": 1e9, "": 1}[m.group(2)])

def probe(user):
    url = f"https://imginn.com/{user}/"
    for attempt in range(2):
        try:
            r = subprocess.run(["curl", "-skL", "-m", "25", "--socks5-hostname",
                                "127.0.0.1:10808", "-A", UA, url],
                               capture_output=True, timeout=35)
            t = r.stdout.decode("utf-8", "ignore")
        except Exception:
            time.sleep(2)
            continue
        if not t:
            time.sleep(2)
            continue
        low = t.lower()
        if "content has been deleted" in low or "page not found" in low[:2000]:
            return user, "404", None, None
        m = re.search(r"([\d.,]+\s*[KMB]?)\s*Followers", t)
        pm = re.search(r"([\d.,]+\s*[KMB]?)\s*Posts", t)
        if m:
            return user, "ok", parse_num(m.group(1)), parse_num(pm.group(1)) if pm else None
        return user, "nohtml", None, None
    return user, "error", None, None

cands = json.load(open("dev/candidates.json", encoding="utf-8"))
users = list(cands.keys())

# resume from checkpoint
done = {}
if os.path.exists(OUT):
    done = json.load(open(OUT, encoding="utf-8"))
todo = [u for u in users if u not in done]
print(f"candidates {len(users)}, already probed {len(done)}, todo {len(todo)}", flush=True)

count = 0
with ThreadPoolExecutor(max_workers=6) as ex:
    futs = {ex.submit(probe, u): u for u in todo}
    for f in as_completed(futs):
        u, status, followers, posts = f.result()
        done[u] = {"status": status, "followers": followers, "posts": posts,
                   "query": cands.get(u)}
        count += 1
        if count % 150 == 0:
            json.dump(done, open(OUT, "w", encoding="utf-8"), ensure_ascii=False)
            ok = sum(1 for v in done.values() if v["status"] == "ok")
            fresh = sum(1 for v in done.values()
                        if v["status"] == "ok" and v["followers"] and 100 <= v["followers"] <= 2000)
            print(f"probed {count}/{len(todo)} ok={ok} fresh100-2000={fresh}", flush=True)

json.dump(done, open(OUT, "w", encoding="utf-8"), ensure_ascii=False)
ok = sum(1 for v in done.values() if v["status"] == "ok")
fresh = {u: v for u, v in done.items()
         if v["status"] == "ok" and v["followers"] and 100 <= v["followers"] <= 2000}
json.dump(fresh, open("dev/fresh_filtered.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(f"DONE probed={len(done)} ok={ok} FRESH(100-2000)={len(fresh)}")

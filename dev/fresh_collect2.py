# -*- coding: utf-8 -*-
"""Merged probe+reels: ONE request per candidate to /reels/.
Followers parsed from meta description, reels parsed from same page.
Ban-wave aware (rounds + pauses), checkpointed into dev/fresh_reels2.json.
Usage: python dev/fresh_collect2.py [workers]"""
import json, os, re, html, random, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor, as_completed

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
CAND = "dev/candidates.json"
OUT = "dev/fresh_reels2.json"
STATE = "dev/fresh_collect2_state.json"

def curl(url, timeout=30):
    cmd = ["curl", "-skL", "-m", str(timeout), "--socks5-hostname",
           "127.0.0.1:10808", "-A", UA, url]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout + 10)
        return r.stdout.decode("utf-8", "ignore")
    except Exception:
        return ""

def parse_num(s):
    s = (s or "").strip().upper().replace(",", "")
    m = re.match(r"([\d.]+)\s*([KMB]?)", s)
    if not m:
        return None
    return int(float(m.group(1)) * {"": 1, "K": 1000, "M": 1e6, "B": 1e9}[m.group(2)])

def parse_items(text):
    items = []
    blocks = re.split(r'class="item"', text)
    for b in blocks[1:]:
        b = b[:9000]
        code_m = re.search(r'/(?:p|reel)/([A-Za-z0-9_-]+)/', b)
        alt_m = re.search(r'alt="([^"]*)"', b)
        likes_m = re.search(r'likes">.*?<span>([\d.,]+[KMB]?)</span>', b, re.S)
        coms_m = re.search(r'comments">.*?<span>([\d.,]+[KMB]?)</span>', b, re.S)
        time_m = re.search(r'class="time">([^<]+)<', b)
        items.append({
            "code": code_m.group(1) if code_m else None,
            "caption": html.unescape(alt_m.group(1)).strip() if alt_m else "",
            "likes": likes_m.group(1) if likes_m else None,
            "likes_num": parse_num(likes_m.group(1)) if likes_m else None,
            "comments": coms_m.group(1) if coms_m else None,
            "comments_num": parse_num(coms_m.group(1)) if coms_m else None,
            "time": time_m.group(1).strip() if time_m else None,
        })
    return items

def fetch_user(u):
    t = curl(f"https://imginn.com/{u}/reels/")
    if not t:
        return {"user": u, "status": "empty"}
    if len(t) < 8000:
        return {"user": u, "status": "empty"}
    if "content has been deleted" in t.lower():
        return {"user": u, "status": "dead"}
    m = re.search(r'name="description" content="([^"]*)"', t)
    desc = m.group(1) if m else ""
    fm = re.search(r"([\d.,]+[KMB]?)\s*Followers", desc)
    f = parse_num(fm.group(1)) if fm else None
    if f is None:
        return {"user": u, "status": "nohtml"}
    if not (100 <= f <= 2000):
        return {"user": u, "status": "skip", "followers": f}
    return {"user": u, "status": "ok", "followers": f, "items": parse_items(t)}

workers = int(sys.argv[1]) if len(sys.argv) > 1 else 10
candidates = json.load(open(CAND, encoding="utf-8"))
res = json.load(open(OUT, encoding="utf-8")) if os.path.exists(OUT) else {}
st = json.load(open(STATE, encoding="utf-8")) if os.path.exists(STATE) else {}
retry = set(st.get("retry", []))
todo = [u for u in candidates if u not in res and u not in retry]
print(f"candidates {len(candidates)}, saved {len(res)}, retry {len(retry)}, todo {len(todo)}", flush=True)

def process_batch(batch, round_no, pause_heavy=True):
    global_ok = global_skip = global_empty = 0
    empty_in_row = 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(fetch_user, u): u for u in batch}
        for fu in as_completed(futs):
            r = fu.result()
            u = r["user"]
            empty_in_row = empty_in_row + 1 if r["status"] == "empty" else 0
            if r["status"] == "empty":
                global_empty += 1
                retry.add(u)
            else:
                res[u] = r
                if r["status"] == "ok":
                    global_ok += 1
                elif r["status"] == "skip":
                    global_skip += 1
            if pause_heavy and empty_in_row >= 8:
                print(f"round {round_no}: ban-wave, pause 45s", flush=True)
                time.sleep(45)
                empty_in_row = 0
    return global_ok, global_skip, global_empty

def save():
    json.dump(res, open(OUT, "w", encoding="utf-8"), ensure_ascii=False)
    json.dump({"retry": sorted(retry)}, open(STATE, "w", encoding="utf-8"))
    ok = sum(1 for v in res.values() if v.get("status") == "ok")
    skip = sum(1 for v in res.values() if v.get("status") == "skip")
    n_items = sum(len(v.get("items", [])) for v in res.values() if v.get("status") == "ok")
    print(f"checkpoint: saved {len(res)} (ok={ok} skip={skip} reels={n_items}) retry={len(retry)}", flush=True)

for round_no in (1, 2, 3):
    if not todo:
        break
    ok, skip, empty = process_batch(todo, round_no)
    print(f"round {round_no}: ok={ok} skip={skip} empty={empty} -> retry later {len(retry)}", flush=True)
    todo = sorted(retry)
    retry.clear()
    save()

ok = sum(1 for v in res.values() if v.get("status") == "ok")
skip = sum(1 for v in res.values() if v.get("status") == "skip")
items = sum(len(v.get("items", [])) for v in res.values() if v.get("status") == "ok")
print(f"DONE: ok={ok} skip={skip} empty={len(retry)} reels={items}", flush=True)
# -*- coding: utf-8 -*-
"""Step 3: scrape reels of the 165 fresh (100-2000 followers) accounts."""
import json, re, html, subprocess, time, os

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
OUT = "dev/fresh_reels.json"

def num(s):
    if not s: return None
    s = s.strip().upper().replace(",", "")
    m = re.match(r"([\d.]+)\s*([KMB]?)", s)
    if not m: return None
    return int(float(m.group(1)) * {"K":1000,"M":1e6,"B":1e9,"":1}[m.group(2)])

def curl(url, timeout=30):
    try:
        r = subprocess.run(["curl","-skL","-m",str(timeout),"--socks5-hostname",
                            "127.0.0.1:10808","-A",UA,url],
                           capture_output=True, timeout=timeout+10)
        return r.stdout.decode("utf-8","ignore")
    except Exception:
        return ""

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
            "likes_num": num(likes_m.group(1)) if likes_m else None,
            "comments": coms_m.group(1) if coms_m else None,
            "comments_num": num(coms_m.group(1)) if coms_m else None,
            "time": time_m.group(1).strip() if time_m else None,
        })
    return items

fresh = json.load(open("dev/fresh_filtered.json", encoding="utf-8"))
users = list(fresh.keys())
print(f"scraping reels of {len(users)} fresh accounts", flush=True)

res = {}
if os.path.exists(OUT):
    res = json.load(open(OUT, encoding="utf-8"))
todo = [u for u in users if u not in res]

for i, u in enumerate(todo):
    t = curl(f"https://imginn.com/{u}/reels/")
    items = parse_items(t) if t else []
    res[u] = {"followers": fresh[u]["followers"], "posts": fresh[u].get("posts"),
              "query": fresh[u].get("query"), "items": items}
    if (i+1) % 30 == 0:
        json.dump(res, open(OUT,"w",encoding="utf-8"), ensure_ascii=False)
        nr = sum(len(v["items"]) for v in res.values())
        print(f"{i+1}/{len(todo)}: reels so far {nr}", flush=True)
    time.sleep(1.2)

json.dump(res, open(OUT,"w",encoding="utf-8"), ensure_ascii=False)
with_reels = sum(1 for v in res.values() if v["items"])
nr = sum(len(v["items"]) for v in res.values())
print(f"DONE: {len(res)} accounts, {with_reels} with reels, {nr} reels total")

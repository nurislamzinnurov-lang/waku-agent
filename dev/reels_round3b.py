# -*- coding: utf-8 -*-
"""Round 3b: probe commenter profiles via ROOT page for followers."""
import re, json, html, subprocess, time

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"

def num(s):
    if not s: return None
    s = s.strip().upper().replace(",", ".")
    m = re.match(r'([\d.]+)([KMB]?)', s)
    if not m: return None
    v = float(m.group(1))
    return int(v * {"K": 1000, "M": 1e6, "B": 1e9, "": 1}[m.group(2)])

def curl(url, timeout=40):
    cmd = ["curl", "-sk", "-m", str(timeout), "--socks5-hostname", "127.0.0.1:10808", "-A", UA, url]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout + 10)
        return r.stdout.decode("utf-8", "ignore")
    except Exception:
        return ""

def followers_of(text):
    fm = re.search(r'class="num">([\d.,]+[KMB]?)</div><span>followers', text)
    return num(fm.group(1)) if fm else None

def parse_items(text):
    items = []
    blocks = re.split(r'class="item"', text)
    for b in blocks[1:]:
        b = b[:8000]
        code_m = re.search(r'/(?:p|reel)/([A-Za-z0-9_-]+)/', b)
        alt_m = re.search(r'alt="([^"]*)"', b)
        likes_m = re.search(r'likes">.*?<span>([\d.,]+[KMB]?)</span>', b, re.S)
        coms_m = re.search(r'comments">.*?<span>([\d.,]+[KMB]?)</span>', b, re.S)
        time_m = re.search(r'class="time">([^<]+)<', b)
        items.append({
            "code": code_m.group(1) if code_m else None,
            "caption": html.unescape(alt_m.group(1)) if alt_m else "",
            "likes": likes_m.group(1) if likes_m else None,
            "likes_num": num(likes_m.group(1)) if likes_m else None,
            "comments": coms_m.group(1) if coms_m else None,
            "comments_num": num(coms_m.group(1)) if coms_m else None,
            "time": time_m.group(1).strip() if time_m else None,
        })
    return items

# Collect commenter candidates from viral posts
users = []
for fn in ("dev/reels_dataset.json", "dev/reels_big2.json"):
    try:
        d = json.load(open(fn, encoding="utf-8"))
    except Exception:
        continue
    for u, v in d.items():
        if isinstance(v, dict) and v.get("items"):
            users.append((u, v))

top_posts = []
for u, v in users:
    for it in v["items"]:
        ln = it.get("likes_num") or 0
        if ln and ln >= 500 and it.get("code"):
            top_posts.append((ln, u, it["code"]))
top_posts.sort(reverse=True)

commenters = []
for ln, u, code in top_posts[:6]:
    t = curl(f"https://imginn.com/p/{code}/")
    names = re.findall(r'class="comment".*?href="/([a-z0-9._]{3,30})/"', t, re.S)
    for n in names:
        if n != u:
            commenters.append(n)
    print(f"post {code} ({ln} likes): +{len(names)}")
    time.sleep(1)

uniq = list(dict.fromkeys(commenters))[:18]
print("probing:", len(uniq))

fresh = {}
for i, user in enumerate(uniq):
    root = curl(f"https://imginn.com/{user}/")
    if not root or "content has been deleted" in root:
        print(f"[{i+1}] {user}: 404")
        continue
    f = followers_of(root)
    if f is None:
        print(f"[{i+1}] {user}: no data")
        continue
    if f < 15000:
        rt = curl(f"https://imginn.com/{user}/reels/")
        items = parse_items(rt or root)
        fresh[user] = {"followers": f, "items": items}
        print(f"[{i+1}] {user}: FRESH {f} followers, {len(items)} reels")
        time.sleep(1.5)
    else:
        print(f"[{i+1}] {user}: big {f}")
    time.sleep(1)

with open("dev/reels_fresh.json", "w", encoding="utf-8") as f:
    json.dump(fresh, f, ensure_ascii=False, indent=1)
nf = sum(len(v["items"]) for v in fresh.values())
print(f"FRESH: {len(fresh)} accounts, {nf} reels")

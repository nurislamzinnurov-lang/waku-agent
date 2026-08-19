# -*- coding: utf-8 -*-
"""Round 4: probe niche traffic/rassylka accounts."""
import re, json, html, subprocess, time

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"

CANDIDATES = [
    "beautymaster", "andrey.gorbunov", "psycholog_nechaeva", "oh_eta_nastya",
    "ddaria.browss", "alisa.kotlyar", "polina_beauty_boss", "beauty.alen.boss",
    "evdoki.mova", "metelitsaaaa", "katerina_ant21", "loginova_strateg",
    "svet_zueva", "theart_style", "academy_uta", "raskrutka.clients",
    "sokol_media", "direct_ru", "bruk_insta", "berezovskaya_pro",
    "sergey_pro_direct", "rassilka_instadirect", "mariastoriesmsk",
    "pechkin.post", "smm_trafing2", "insta_bez_vody", "traffic.v.insta",
    "martmedia_rassilka_direct", "direct_rem", "ymry951", "vika_rasylka",
    "topdirect_u",
]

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

fresh, mid = {}, {}
for i, user in enumerate(CANDIDATES):
    root = curl(f"https://imginn.com/{user}/")
    if not root or "content has been deleted" in root:
        print(f"[{i+1}] {user}: 404")
        time.sleep(1)
        continue
    f = followers_of(root)
    if f is None:
        print(f"[{i+1}] {user}: no data")
        time.sleep(1)
        continue
    if f < 15000:
        rt = curl(f"https://imginn.com/{user}/reels/")
        items = parse_items(rt or root)
        fresh[user] = {"followers": f, "items": items}
        print(f"[{i+1}] {user}: FRESH {f} followers, {len(items)} reels")
        time.sleep(2)
    elif f < 100000:
        rt = curl(f"https://imginn.com/{user}/reels/")
        items = parse_items(rt or root)
        mid[user] = {"followers": f, "items": items}
        print(f"[{i+1}] {user}: MID {f} followers, {len(items)} reels")
        time.sleep(2)
    else:
        print(f"[{i+1}] {user}: big {f}")
    time.sleep(1)

with open("dev/reels_fresh4.json", "w", encoding="utf-8") as fp:
    json.dump(fresh, fp, ensure_ascii=False, indent=1)
with open("dev/reels_mid4.json", "w", encoding="utf-8") as fp:
    json.dump(mid, fp, ensure_ascii=False, indent=1)
print(f"FRESH: {len(fresh)} ({sum(len(v['items']) for v in fresh.values())} reels) | MID: {len(mid)} ({sum(len(v['items']) for v in mid.values())} reels)")

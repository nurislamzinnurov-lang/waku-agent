# -*- coding: utf-8 -*-
"""Round 2: probe many niche accounts, keep reels of SMALL (<10K followers) = fresh accounts."""
import re, json, html, subprocess, time

CANDIDATES = [
    "zarabotok_dongi_online", "rinasmigllive", "imge.academy", "byviktoriaaa",
    "rzhevskaya777", "neuroarthurkz", "krasnov.mov", "dianka_usa",
    "alishopping_guru", "komovich.sasha", "saveollar", "ivan.loginov_ai",
    "manifestiren", "krystalin", "excel_mozgoezh", "dima.prav.video",
    "olga_osoba_psy", "korotylka", "ilia.paliy", "nasdemi",
    "seymurragimov", "irenabaron", "r.fenomen",
    "davis_offi", "anarbachoo", "agachkov2", "sudakovaa", "artemkey_new",
    "sashasence", "nikitamargiela", "skvorcovalexander", "irinakesaeva",
    "viral.systema", "juliesso", "agapov_sales", "the.onesystem",
]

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

def parse(text):
    out = {"followers": None, "followers_num": None, "posts_total": None, "items": []}
    fm = re.search(r'class="num">([\d.,]+[KMB]?)</div><span>followers', text)
    if fm:
        out["followers"] = fm.group(1)
        out["followers_num"] = num(fm.group(1))
    pm = re.search(r'class="num">([\d.,]+[KMB]?)</div><span>posts', text)
    if pm:
        out["posts_total"] = pm.group(1)
    blocks = re.split(r'class="item"', text)
    for b in blocks[1:]:
        b = b[:8000]
        code_m = re.search(r'/(?:p|reel)/([A-Za-z0-9_-]+)/', b)
        alt_m = re.search(r'alt="([^"]*)"', b)
        likes_m = re.search(r'likes">.*?<span>([\d.,]+[KMB]?)</span>', b, re.S)
        coms_m = re.search(r'comments">.*?<span>([\d.,]+[KMB]?)</span>', b, re.S)
        time_m = re.search(r'class="time">([^<]+)<', b)
        out["items"].append({
            "code": code_m.group(1) if code_m else None,
            "caption": html.unescape(alt_m.group(1)) if alt_m else "",
            "likes": likes_m.group(1) if likes_m else None,
            "likes_num": num(likes_m.group(1)) if likes_m else None,
            "comments": coms_m.group(1) if coms_m else None,
            "comments_num": num(coms_m.group(1)) if coms_m else None,
            "time": time_m.group(1).strip() if time_m else None,
        })
    return out

def main():
    fresh, big = {}, {}
    for i, user in enumerate(CANDIDATES):
        text = curl(f"https://imginn.com/{user}/reels/")
        if not text or "Page Not Found" in text or "content has been deleted" in text:
            print(f"[{i+1}] {user}: 404")
            continue
        d = parse(text)
        fn = d["followers_num"]
        if fn is None:
            print(f"[{i+1}] {user}: no follower data")
            continue
        if fn < 10000 and len(d["items"]) > 0:
            fresh[user] = d
            print(f"[{i+1}] {user}: FRESH {fn} followers, {len(d['items'])} reels")
        else:
            big[user] = d
            print(f"[{i+1}] {user}: big {fn} followers, {len(d['items'])} reels")
        time.sleep(1.5)
    with open("dev/reels_fresh.json", "w", encoding="utf-8") as f:
        json.dump(fresh, f, ensure_ascii=False, indent=1)
    with open("dev/reels_big2.json", "w", encoding="utf-8") as f:
        json.dump(big, f, ensure_ascii=False, indent=1)
    nf = sum(len(v["items"]) for v in fresh.values())
    nb = sum(len(v["items"]) for v in big.values())
    print(f"FRESH accounts: {len(fresh)}, reels: {nf} | BIG: {len(big)}, reels: {nb}")

if __name__ == "__main__":
    main()

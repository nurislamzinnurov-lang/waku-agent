# -*- coding: utf-8 -*-
"""Mass-scrape reels data from imginn via local SOCKS proxy + curl."""
import re, json, html, subprocess, time

ACCOUNTS = [
    "aganaev", "oksana_krat", "ryzov_igor", "alina_ozova",
    "igorzuevich", "sashbrin", "teyhan.koldoshov", "belochkina_nastassia",
    "masha_gurbanowa", "gleb_korolev", "nina.ogil", "ksyushafedorova",
]

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"

def curl(url, timeout=45):
    cmd = ["curl", "-sk", "-m", str(timeout), "--socks5-hostname", "127.0.0.1:10808",
           "-A", UA, url]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout + 10)
        return r.stdout.decode("utf-8", "ignore")
    except Exception:
        return ""

def parse_reels_page(text):
    out = {"followers": None, "posts_total": None, "items": []}
    fm = re.search(r'class="num">([\d.,]+[KMB]?)</div><span>followers', text)
    if fm:
        out["followers"] = fm.group(1)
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
            "comments": coms_m.group(1) if coms_m else None,
            "time": time_m.group(1).strip() if time_m else None,
        })
    return out

def main():
    dataset = {}
    for i, user in enumerate(ACCOUNTS):
        url = f"https://imginn.com/{user}/reels/"
        text = curl(url)
        if not text or "Page Not Found" in text:
            print(f"[{i+1}/{len(ACCOUNTS)}] {user}: FAIL/404")
            dataset[user] = {"error": True}
            continue
        data = parse_reels_page(text)
        dataset[user] = data
        print(f"[{i+1}/{len(ACCOUNTS)}] {user}: followers={data['followers']} reels={len(data['items'])}")
        time.sleep(2)
    with open("dev/reels_dataset.json", "w", encoding="utf-8") as f:
        json.dump(dataset, f, ensure_ascii=False, indent=1)
    total = sum(len(v.get("items", [])) for v in dataset.values() if isinstance(v, dict))
    print("TOTAL reels:", total)

if __name__ == "__main__":
    main()

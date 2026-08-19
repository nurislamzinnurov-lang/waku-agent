# -*- coding: utf-8 -*-
"""Scrape reels data from imginn for a list of accounts (stdlib only)."""
import re, sys, json, html, ssl, urllib.request

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.8,ru;q=0.6",
}
CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE

def fetch(url):
    req = urllib.request.Request(url, headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=30, context=CTX) as r:
            return r.status, r.read().decode("utf-8", "ignore")
    except Exception as e:
        return str(e), ""

def parse_full(html_text, limit=14):
    blocks = re.split(r'class="item"', html_text)
    out = []
    for b in blocks[1:limit+1]:
        b = b[:5000]
        code_m = re.search(r'/(?:p|reel)/([A-Za-z0-9_-]+)/', b)
        alt_m = re.search(r'alt="([^"]*)"', b)
        nums = re.findall(r'([\d.,KM]+)\s*</(?:span|div|p|a)>', b)
        date_m = re.search(r'(\d+ (?:second|minute|hour|day|week|month|year)s? ago|(?:a|an) (?:second|minute|hour|day|week|month|year) ago)', b)
        out.append({
            "code": code_m.group(1) if code_m else None,
            "caption": (html.unescape(alt_m.group(1)) if alt_m else "")[:350],
            "nums": nums,
            "date": date_m.group(1) if date_m else None,
        })
    return out

if __name__ == "__main__":
    user = sys.argv[1] if len(sys.argv) > 1 else "aganaev"
    url = f"https://imginn.com/{user}/reels/"
    code, text = fetch(url)
    print("STATUS", code, "len", len(text))
    if code == 200:
        data = parse_full(text)
        print(json.dumps(data, ensure_ascii=False, indent=1))

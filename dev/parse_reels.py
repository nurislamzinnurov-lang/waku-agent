# -*- coding: utf-8 -*-
"""Parse saved imginn reels HTML to understand structure."""
import re, json, html, sys

def parse_full(html_text, limit=16):
    blocks = re.split(r'class="item"', html_text)
    out = []
    for b in blocks[1:limit+1]:
        b = b[:6000]
        code_m = re.search(r'/(?:p|reel)/([A-Za-z0-9_-]+)/', b)
        alt_m = re.search(r'alt="([^"]*)"', b)
        nums = re.findall(r'>\s*([\d.,]+[KM]?)\s*</', b)
        date_m = re.search(r'(\d+ (?:second|minute|hour|day|week|month|year)s? ago|(?:a|an) (?:second|minute|hour|day|week|month|year) ago)', b)
        out.append({
            "code": code_m.group(1) if code_m else None,
            "caption": (html.unescape(alt_m.group(1)) if alt_m else "")[:400],
            "nums": nums,
            "date": date_m.group(1) if date_m else None,
        })
    return out

text = open(sys.argv[1], encoding="utf-8", errors="ignore").read()
print("len", len(text))
data = parse_full(text)
print(json.dumps(data, ensure_ascii=False, indent=1))

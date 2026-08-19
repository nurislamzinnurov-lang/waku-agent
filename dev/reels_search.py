# -*- coding: utf-8 -*-
"""Search imginn for niche accounts, list usernames + fullnames."""
import re, html, subprocess, json

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
KEYWORDS = ["лидген", "заработок", "нейросети", "бизнес с нуля", "фриланс",
            "наставник", "инфопродукт", "таргет", "продажи b2b", "ai контент",
            "маркетолог", "предприниматель"]

def curl(url, timeout=40):
    cmd = ["curl", "-sk", "-m", str(timeout), "--socks5-hostname", "127.0.0.1:10808", "-A", UA, url]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout + 10)
        return r.stdout.decode("utf-8", "ignore")
    except Exception:
        return ""

seen = {}
for kw in KEYWORDS:
    url = f"https://imginn.com/search/?q={kw}"
    t = curl(url)
    # tab-item blocks contain fullname + username
    for m in re.finditer(r'fullname[^>]*>.*?<span>(.*?)</span>.*?username[^>]*>@([a-z0-9._]+)</', t, re.S):
        name = html.unescape(m.group(1)).strip()
        uname = m.group(2)
        seen[uname] = name
    print(f"[{kw}] -> {len(seen)} total")

print(json.dumps(seen, ensure_ascii=False, indent=1))
print("COUNT", len(seen))

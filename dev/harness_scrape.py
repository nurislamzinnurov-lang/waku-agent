import re, sys, urllib.request

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126 Safari/537.36"}

def fetch(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=30) as r:
        return r.read().decode("utf-8", "replace")

def posts(html):
    """Return list of (unix_ts, iso, text) per message."""
    out = []
    # Each message wrapper: <div class="tgme_widget_message_wrap ..."><div ... data-post="HarnessLLM/123" ...>
    # datetime: <time datetime="2026-08-18T11:55:00+00:00">
    blocks = re.split(r'<div class="tgme_widget_message_wrap', html)[1:]
    for b in blocks:
        m = re.search(r'data-post="HarnessLLM/(\d+)"', b)
        t = re.search(r'datetime="([^"]+)"', b)
        if not (m and t):
            continue
        pid, iso = m.group(1), t.group(1)
        from datetime import datetime, timezone
        dt = datetime.fromisoformat(iso)
        ts = int(dt.timestamp())
        # extract text
        txt_m = re.search(r'<div class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>', b, re.S)
        txt = ""
        if txt_m:
            txt = txt_m.group(1)
            txt = re.sub(r'<br\s*/?>', '\n', txt)
            txt = re.sub(r'<[^>]+>', '', txt)
            txt = txt.replace('&amp;', '&').replace('&lt;', '<').replace('&gt;', '>').replace('&#39;', "'").replace('&quot;', '"')
            txt = re.sub(r'\n{3,}', '\n\n', txt).strip()
        out.append((int(pid), ts, iso, txt[:400]))
    return out

if __name__ == "__main__":
    url = sys.argv[1]
    html = fetch(url)
    with open(sys.argv[2], "w", encoding="utf-8") as f:
        f.write(html)
    ps = posts(html)
    print(f"posts on page: {len(ps)}")
    for pid, ts, iso, txt in ps:
        print(f"--- #{pid} ts={ts} {iso}")
        print(txt[:200])

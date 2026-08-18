import re, sys
from datetime import datetime

src, out_path = sys.argv[1], sys.argv[2]
html = open(src, encoding="utf-8").read()
blocks = re.split(r'<div class="tgme_widget_message_wrap', html)[1:]
lines = [f"blocks: {len(blocks)}"]
min_ts = None
for b in blocks:
    m = re.search(r'data-post="HarnessLLM/(\d+)"', b)
    t = re.search(r'datetime="([^"]+)"', b)
    if not (m and t):
        continue
    pid, iso = m.group(1), t.group(1)
    ts = int(datetime.fromisoformat(iso).timestamp())
    if min_ts is None or ts < min_ts:
        min_ts = ts
    txt_m = re.search(r'<div class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>', b, re.S)
    txt = ""
    if txt_m:
        txt = txt_m.group(1)
        txt = re.sub(r'<br\s*/?>', '\n', txt)
        txt = re.sub(r'<[^>]+>', '', txt)
        txt = txt.replace('&amp;', '&').replace('&#39;', "'").replace('&quot;', '"')
        txt = re.sub(r'\n{3,}', '\n\n', txt).strip()
    lines.append(f"=== #{pid} ts={ts} {iso}")
    lines.append(txt[:500])
    lines.append("")
lines.append(f"MIN_TS={min_ts}")
open(out_path, "w", encoding="utf-8").write("\n".join(lines))
print("ok", len(lines), "min_ts", min_ts)

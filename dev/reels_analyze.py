# -*- coding: utf-8 -*-
"""Analyze the merged reels dataset."""
import json, re, statistics

def load(*fns):
    rows = []
    for fn in fns:
        try:
            d = json.load(open(fn, encoding="utf-8"))
        except Exception:
            continue
        for u, v in d.items():
            if not isinstance(v, dict):
                continue
            items = v.get("items") or []
            fn_ = v.get("followers_num") or v.get("followers")
            for it in items:
                ln = it.get("likes_num")
                cn = it.get("comments_num")
                rows.append({
                    "user": u,
                    "followers": fn_,
                    "likes": ln,
                    "comments": cn,
                    "caption": it.get("caption") or "",
                    "time": it.get("time") or "",
                    "code": it.get("code"),
                })
    return rows

rows = load("dev/reels_dataset.json", "dev/reels_big2.json", "dev/reels_fresh4.json", "dev/reels_mid4.json")
# fresh files store followers as int under 'followers'
for fn in ("dev/reels_fresh4.json", "dev/reels_mid4.json"):
    pass  # already merged

print("TOTAL reels:", len(rows))
with_cap = [r for r in rows if r["caption"].strip()]
with_metrics = [r for r in rows if r["likes"] is not None]
print("with caption:", len(with_cap), "with likes:", len(with_metrics))

likes = sorted([r["likes"] for r in with_metrics], reverse=True)
def pct(lst, p):
    if not lst: return 0
    return lst[min(len(lst)-1, int(len(lst)*p))]
print("\nLIKES distribution (all):")
print(f"  p90={pct(likes,0.1)} p75={pct(likes,0.25)} median={pct(likes,0.5)} p25={pct(likes,0.75)} p10={pct(likes,0.9)}")
print(f"  max={likes[0]} min={likes[-1]}")

# engagement ratio: likes/followers
er = []
for r in with_metrics:
    f = r["followers"]
    if isinstance(f, str):
        f = None
    if f and f > 0 and r["likes"] is not None:
        er.append((r["likes"]/f, r))
er.sort(key=lambda x: x[0], reverse=True)
print("\nTOP engagement ratio (likes/followers) — reels that OUTPERFORM:")
for ratio, r in er[:15]:
    print(f"  {ratio:.2f}x | {r['user']} ({r['followers']}) | {r['likes']} likes | {r['caption'][:70].replace(chr(10),' ')}")

print("\nBOTTOM engagement (flops):")
for ratio, r in er[-10:]:
    print(f"  {ratio:.4f}x | {r['user']} ({r['followers']}) | {r['likes']} likes | {r['caption'][:60].replace(chr(10),' ')}")

# Caption features
def feats(cap):
    c = cap.strip()
    first_line = c.split("\n")[0][:200]
    return {
        "len": len(c),
        "first_line_len": len(first_line),
        "has_question": "?" in c[:120],
        "has_cta": bool(re.search(r'(подпис|сохран|комментируй|пиши|директ|ссылк|бесплатн|забир|переход|листай|читай|ставь|лайк)', c.lower())),
        "has_emoji": bool(re.search(r'[\U0001F300-\U0001FAFF\u2600-\u27BF]', c)),
        "starts_upper_or_hook": bool(re.match(r'[А-ЯA-Z]', first_line)),
        "has_number": bool(re.search(r'\d', first_line)),
    }

def feat_stats(group, name):
    n = len(group)
    if n == 0:
        print(f"\n{name}: empty"); return
    fs = [feats(r["caption"]) for r in group]
    avg_len = sum(f["len"] for f in fs)/n
    avg_first = sum(f["first_line_len"] for f in fs)/n
    q = sum(f["has_question"] for f in fs)/n*100
    cta = sum(f["has_cta"] for f in fs)/n*100
    emo = sum(f["has_emoji"] for f in fs)/n*100
    num = sum(f["has_number"] for f in fs)/n*100
    print(f"\n{name} (n={n}): avg caption {avg_len:.0f} chars, first line {avg_first:.0f} | question {q:.0f}% | CTA {cta:.0f}% | emoji {emo:.0f}% | number in hook {num:.0f}%")

# Split by performance within dataset
top25 = sorted(with_metrics, key=lambda r: r["likes"], reverse=True)[:len(with_metrics)//4]
bottom25 = sorted(with_metrics, key=lambda r: r["likes"])[:len(with_metrics)//4]
feat_stats(top25, "TOP 25% по лайкам")
feat_stats(bottom25, "BOTTOM 25% по лайкам")

# fresh vs big comparison
fresh_rows = [r for r in with_metrics if isinstance(r["followers"], int) and r["followers"] < 15000]
big_rows = [r for r in with_metrics if r["followers"] and (isinstance(r["followers"], int) or 0) and r["followers"] >= 100000]
feat_stats(fresh_rows, "СВЕЖИЕ аккаунты <15K подписчиков")

# posting frequency
print("\nСВЕЖИЕ аккаунты — последние рилсы (даты):")
import collections
times = collections.Counter()
for r in fresh_rows:
    times[r["time"]] += 1
for t, c in times.most_common(12):
    print(f"  {t}: {c}")

# Top captions from fresh accounts (highest likes)
print("\nTOP рилсы СВЕЖИХ аккаунтов (по лайкам):")
for r in sorted(fresh_rows, key=lambda r: r["likes"] or 0, reverse=True)[:20]:
    print(f"  {r['likes']} лайков | {r['user']} ({r['followers']}) | {r['caption'][:90].replace(chr(10),' | ')}")

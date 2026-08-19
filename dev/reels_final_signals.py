# -*- coding: utf-8 -*-
"""Final signals: caption length buckets vs likes for fresh accounts; comment ratio; series signals."""
import json, re, collections

d = json.load(open("dev/reels_merged.json", encoding="utf-8"))
fresh = []
for u, v in d.items():
    f = v["followers"]
    if isinstance(f, int) and f < 15000:
        for it in v["items"]:
            if it.get("likes_num") is not None:
                fresh.append({**it, "user": u, "followers": f})

print("fresh reels with metrics:", len(fresh))

# caption length buckets
buckets = collections.defaultdict(list)
for r in fresh:
    L = len(r["caption"])
    if L < 60: b = "<60"
    elif L < 150: b = "60-150"
    elif L < 400: b = "150-400"
    else: b = "400+"
    buckets[b].append(r["likes_num"])
print("\nДлина подписи vs лайки (свежие аккаунты):")
for b in ("<60", "60-150", "150-400", "400+"):
    v = buckets.get(b, [])
    if v:
        print(f"  {b}: n={len(v)} avg={sum(v)/len(v):.0f} max={max(v)}")

# comment ratio on top fresh
fresh.sort(key=lambda r: r["likes_num"], reverse=True)
print("\nТоп-10 свежих: лайки/комменты (высокий коммент-рейт = вовлечение/спор):")
for r in fresh[:10]:
    cr = (r["comments_num"] or 0) / max(r["likes_num"], 1)
    print(f"  {r['likes_num']} лайков, {r['comments_num']} комм ({cr:.0%}) | {r['user']} | {r['caption'][:60].replace(chr(10),' ')}")

# series / serial signals
series = [r for r in fresh if re.search(r'(серия|часть \d|продолжение|\d+/?\d+|день \d+)', r["caption"].lower()[:100])]
print(f"\nСерийный контент (серия/часть/день): {len(series)} из {len(fresh)}")
for r in series[:8]:
    print(f"  {r['likes_num']} лайков | {r['caption'][:70].replace(chr(10),' ')}")

# UGC-style 'location/место' content
loc = [r for r in fresh if re.search(r'(📍|location|место|где|заведение)', r["caption"].lower()[:150])]
print(f"\nЛокация/место контент: {len(loc)}")

# posting recency of fresh accounts
recent = [r for r in fresh if re.search(r'(day|hour|week)s? ago|a (day|week)', r["time"])]
print(f"Свежих постов (за месяц): {len(recent)} из {len(fresh)}")

# -*- coding: utf-8 -*-
"""Merge all datasets into one clean file."""
import json

def load(fn):
    try:
        return json.load(open(fn, encoding="utf-8"))
    except Exception:
        return {}

merged = {}
for fn in ("dev/reels_dataset.json", "dev/reels_big2.json", "dev/reels_fresh4.json", "dev/reels_mid4.json"):
    d = load(fn)
    for u, v in d.items():
        if not isinstance(v, dict) or not v.get("items"):
            continue
        followers = v.get("followers_num")
        if followers is None:
            followers = v.get("followers")
        if u not in merged or len(v["items"]) > len(merged[u]["items"]):
            merged[u] = {"followers": followers, "items": v["items"]}

with open("dev/reels_merged.json", "w", encoding="utf-8") as f:
    json.dump(merged, f, ensure_ascii=False, indent=1)

total = sum(len(v["items"]) for v in merged.values())
fresh = sum(len(v["items"]) for v in merged.values() if isinstance(v["followers"], int) and v["followers"] < 15000)
print(f"accounts: {len(merged)}, reels: {total}, fresh(<15K) reels: {fresh}")

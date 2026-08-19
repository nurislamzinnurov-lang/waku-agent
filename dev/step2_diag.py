# -*- coding: utf-8 -*-
import json
from collections import Counter

d = json.load(open("dev/probes.json", encoding="utf-8"))
c = Counter(v["status"] for v in d.values())
print("status dist:", dict(c))

# follower distribution of ok
oks = [(u, v["followers"]) for u, v in d.items() if v["status"] == "ok"]
buckets = Counter()
for u, f in oks:
    if f < 100: buckets["<100"] += 1
    elif f < 1000: buckets["100-1K"] += 1
    elif f <= 2000: buckets["1K-2K"] += 1
    elif f < 10000: buckets["2K-10K"] += 1
    elif f < 100000: buckets["10K-100K"] += 1
    else: buckets["100K+"] += 1
print("follower buckets:", dict(buckets))

# sample failures
fails = [(u, v["status"]) for u, v in d.items() if v["status"] not in ("ok",)]
print("sample fails:", fails[:15])

# -*- coding: utf-8 -*-
"""Check imginn search page structure: are followers inline?"""
import re

t = open("dev/search_test.html", encoding="utf-8", errors="ignore").read()
t = re.sub(r"<style.*?</style>", "", t, flags=re.S)
t = re.sub(r"<script.*?</script>", "", t, flags=re.S)

# look for account links
links = re.findall(r'href="/([a-zA-Z0-9._]{2,30})/"', t)
from collections import Counter
c = Counter(links)
print("top links:", c.most_common(15))

# check for follower counts near account names
i = t.find("followers")
print("\nfollowers context:", repr(t[i-300:i+200]) if i >= 0 else "NOT FOUND")

# check for K/M counts
km = re.findall(r">([\d.,]+[KMB]?)\s*(?:followers|подписч)", t)
print("\nfollower numbers found:", km[:30])

# dump a chunk around user blocks
i2 = t.find("userinfo")
print("\nuserinfo context:", repr(t[i2-100:i2+600]) if i2 >= 0 else "no userinfo")

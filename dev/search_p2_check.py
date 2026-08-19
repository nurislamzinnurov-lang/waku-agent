# -*- coding: utf-8 -*-
import re
a = open("dev/search_test.html", encoding="utf-8", errors="ignore").read()
b = open("dev/search_p2.html", encoding="utf-8", errors="ignore").read()
la = set(re.findall(r'href="/([a-zA-Z0-9._]{2,30})/"', a))
lb = set(re.findall(r'href="/([a-zA-Z0-9._]{2,30})/"', b))
print("same page:", la == lb)
# hashtags in search page?
tags = re.findall(r'href="/tags?/([^"/]+)', a)
print("tag links:", tags[:20])
h = re.findall(r'#([a-zа-яё0-9_]{3,30})', a)
from collections import Counter
print("hashtags:", Counter(h).most_common(10))

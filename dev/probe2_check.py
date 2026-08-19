# -*- coding: utf-8 -*-
import re
t = open("dev/probe2.html", encoding="utf-8", errors="ignore").read()
m = re.search(r'name="description" content="([^"]+)"', t)
print("DESC:", m.group(1)[:300] if m else None)
m2 = re.search(r'"description":"([^"]{10,300})"', t)
print("JSON DESC:", m2.group(1)[:300] if m2 else None)
# og tags
og = re.findall(r'property="og:(\w+)" content="([^"]*)"', t)
for k, v in og[:8]:
    print("og:", k, "=", v[:150])

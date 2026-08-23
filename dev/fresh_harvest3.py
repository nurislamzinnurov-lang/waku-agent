# -*- coding: utf-8 -*-
"""Wave 3 harvest: businesses/services x cities + more niches. Resumable."""
import re, subprocess, time, urllib.parse, json, os, sys

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
SKIP = {"about","remove","botmachin","fastdl","igram","mollygram","picuki",
        "storiesig","topnine","de","es","fr","it","ja","ko","pl","pt","tr","uk","zh","search"}

BIZ = [
    "салон красоты", "барбершоп", "кофейня", "цветочный магазин", "автошкола",
    "школа танцев", "детский центр", "студия красоты", "стоматология",
    "ветеринарная клиника", "фитнес клуб", "йога студия", "тату салон",
    "ногтевая студия", "студия растяжки", "школа вокала", "фотошкола",
    "языковая школа", "школа английского", "частный детский сад",
    "ателье", "ювелирная мастерская", "автосервис", "детейлинг студия",
    "школа рисования", "художественная школа", "театральная студия",
    "вокальная студия", "школа гитары", "школа фортепиано",
    "бьюти студия", "студия массажа", "спа салон", "солярий",
    "студия шугаринга", "брови салон", "ресницы студия",
]
CITIES = [
    "москва", "спб", "екатеринбург", "казань", "новосибирск",
    "нижний новгород", "самара", "ростов", "краснодар", "уфа",
    "пермь", "воронеж", "челябинск", "омск", "красноярск",
    "тюмень", "сочи", "калининград", "смоленск", "белгород",
    "липецк", "курск", "томск", "кемерово", "астрахань",
    "оренбург", "магнитогорск", "нижний тагил", "мурманск", "якутск",
]
EN_BIZ = [
    "nail salon", "beauty salon", "hair salon", "barbershop", "coffee shop",
    "bakery shop", "flower shop", "florist studio", "tattoo studio",
    "piercing parlor", "yoga studio", "pilates studio", "dance academy",
    "music academy", "art school", "language academy", "driving school",
    "gym studio", "crossfit box", "spa studio", "massage therapy",
    "skincare clinic", "dental clinic", "vet clinic", "pet store",
    "dog grooming", "kids club", "preschool", "montessori",
    "fashion boutique", "vintage shop", "thrift store", "jewelry store",
    "home bakery", "cupcake shop", "donut shop", "pizza place",
    "sushi restaurant", "vegan cafe", "gluten free bakery",
    "event agency", "wedding agency", "photo studio", "film studio",
    "creative agency", "branding agency", "seo agency", "web studio",
]
EXTRA_RU = [
    "бьюти блог", "мастер маникюра на дому", "брови на дому", "ресницы на дому",
    "массаж на дому", "репетитор на дому", "няня", "сиделка",
    "клининг", "уборка квартир", "ремонт квартир", "мебель на заказ",
    "кухни на заказ", "шкафы купе", "окна пластиковые", "натяжные потолки",
    "торты караваево", "доставка еды", "суши доставка", "пицца доставка",
    "фитнес онлайн", "тренировки онлайн", "йога онлайн", "медитация онлайн",
    "курсы маникюра", "курсы бровиста", "курсы визажиста", "обучение маникюру",
    "курсы кондитера", "обучение торты", "курсы бариста", "обучение кофе",
    "курсы флористики", "обучение массажу", "курсы тату",
]

queries = []
for b in BIZ:
    for c in CITIES:
        queries.append(f"{b} {c}")
queries += EN_BIZ
queries += EXTRA_RU
print(f"total queries: {len(queries)}", flush=True)

def curl(url, timeout=30):
    cmd = ["curl","-skL","-m",str(timeout),"--socks5-hostname","127.0.0.1:10808","-A",UA,url]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout+10)
        return r.stdout.decode("utf-8","ignore")
    except Exception:
        return ""

def extract(html):
    html = re.sub(r"<style.*?</style>", "", html, flags=re.S)
    names = set(re.findall(r'href="/([a-zA-Z0-9._]{2,30})/"', html))
    return {n for n in names if n.lower() not in SKIP and not n.endswith(".png")}

OUT = "dev/candidates.json"
seen = json.load(open(OUT, encoding="utf-8")) if os.path.exists(OUT) else {}
print(f"baseline: {len(seen)}", flush=True)

start = int(sys.argv[1]) if len(sys.argv) > 1 else 0
for i in range(start, len(queries)):
    q = queries[i]
    url = "https://imginn.com/search/?q=" + urllib.parse.quote(q)
    got = set()
    for attempt in range(3):
        t = curl(url)
        got = extract(t)
        if got: break
        time.sleep(2 + attempt*3)
    new = 0
    for n in got:
        if n not in seen:
            seen[n] = q; new += 1
    if (i+1) % 25 == 0:
        json.dump(seen, open(OUT,"w",encoding="utf-8"), ensure_ascii=False)
        print(f"q {i+1}/{len(queries)}: unique {len(seen)} (new {new})", flush=True)
    time.sleep(2.2)

json.dump(seen, open(OUT,"w",encoding="utf-8"), ensure_ascii=False)
print(f"DONE: {len(seen)}")

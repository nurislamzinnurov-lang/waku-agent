# -*- coding: utf-8 -*-
"""Parallel imginn search harvest. Usage: python dev/fresh_harvest3.py [start] [workers]
Checkpointed into dev/candidates.json every 10 queries. Ban-wave aware."""
import json, os, random, re, subprocess, sys, time, urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
SKIP = {"about", "remove", "botmachin", "fastdl", "igram", "mollygram",
        "picuki", "storiesig", "topnine", "de", "es", "fr", "it", "ja",
        "ko", "pl", "pt", "tr", "uk", "zh", "search"}

PROF = [
    "мастер маникюра", "бровист", "визажист", "косметолог", "парикмахер",
    "барбер", "массажист", "массаж", "тату мастер", "перманентный макияж",
    "кондитер", "пекарь", "фитнес тренер", "тренер", "йога инструктор",
    "репетитор", "логопед", "детский психолог", "семейный психолог",
    "фотограф", "свадебный фотограф", "видеограф", "стилист",
    "дизайнер интерьера", "флорист", "керамист", "портной",
    "швея", "кондитерская", "стоматолог", "косметолог эстетист",
    "мастер по ресницам", "мастер ногтевого сервиса", "эпиляция",
    "лазерная эпиляция", "шугаринг", "нутрициолог", "диетолог",
    "бизнес тренер", "коуч по жизни", "астролог", "таролог",
    "учитель английского", "учитель математики", "репетитор егэ",
]
CITIES_RU = [
    "москва", "спб", "санкт петербург", "екатеринбург", "казань",
    "новосибирск", "нижний новгород", "самара", "ростов на дону",
    "краснодар", "уфа", "пермь", "воронеж", "челябинск", "омск",
    "красноярск", "тюмень", "саратов", "волгоград", "сочи",
    "иркутск", "хабаровск", "владивосток", "ярославль", "тверь",
    "тула", "калуга", "рязань", "пенза", "барнаул",
]
CRAFTS = [
    "мыло ручной работы", "авторская керамика", "украшения ручной работы",
    "вязаная одежда", "амини куклы", "эпоксидные часы", "свечи соевые",
    "макраме панно", "картины на заказ", "портрет на заказ",
    "авторские духи", "букеты из конфет", "сухоцветы декор",
    "кожаные изделия ручной работы", "деревянная посуда",
    "живопись масло", "скетчинг", "каллиграфия", "леттеринг",
    "бенто торты", "капкейки на заказ", "пряники на заказ",
    "медовики на заказ", "муссовые торты", "торт на день рождения",
    "микрозелень выращивание", "рассада", "огород",
]
EN_EXTRA = [
    "nail tech", "lash artist", "estetician", "barber shop",
    "personal trainer", "gym coach", "yoga studio", "meditation coach",
    "tattoo artist", "piercing studio", "pastry chef", "cake designer",
    "wedding dress", "bridal makeup", "event planner", "photographer portfolio",
    "interior designer", "home staging", "ceramics studio", "pottery class",
    "crochet artist", "knitting patterns", "embroidery art", "resin art",
    "candle maker", "soap maker", "small business owner", "etsy shop",
    "florist shop", "plant shop", "coffee roaster", "specialty coffee",
    "baker life", "sourdough bread", "vegan recipes", "keto recipes",
    "nutritionist", "holistic health", "reiki", "energy healing",
    "astrologer", "tarot reader", "spiritual coach", "life coach",
    "career coach", "business coach", "marketing tips", "instagram growth",
    "content marketing", "email marketing", "copywriting", "graphic design",
    "ui ux design", "web designer", "branding designer", "illustration art",
    "digital art", "procreate art", "watercolor painting", "oil painting",
    "street photography", "portrait photography", "family photographer",
    "newborn photography", "boudoir photography", "travel couple",
    "van life", "camping life", "hiking adventures", "mountain guide",
    "surf instructor", "dive instructor", "ski instructor", "dance teacher",
    "ballet class", "hip hop dance", "vocal coach", "guitar teacher",
    "piano teacher", "drum lessons", "music producer", "beat maker",
    "dog trainer", "cat cafe", "pet groomer", "veterinarian",
    "horse riding", "equestrian life", "beekeeping", "farm life",
]
EMOTION_EXTRA = [
    "собака смешное", "кот смешное", "мемы", "юмор подборка",
    "приколы жизни", "детство воспоминания", "школа мемы",
    "девяностые ностальгия", "советское детство", "осень атмосфера",
    "зима снег красиво", "деревня жизнь", "ферма утро",
    "бабушка готовит", "мама рукоделие", "дети играют",
    "ребенок смех", "семья застолье", "готовка домашняя",
    "выпечка хлеб", "огород урожай", "дача растения",
    "аквариум рыбки", "птицы природа", "грибы лес",
    "грибники", "рыбалка утро", "поход костер",
    "палатка природа", "домашний уют", "ремонт своими руками",
    "поделки своими руками", "полимерная глина", "мыло ручной",
    "бисероплетение", "вышивка крестом", "вязание крючок",
    "закат красиво", "дождь окно", "снегопад",
    "звезды ночь", "луна", "море волны",
    "горы туман", "лес тишина", "осень листья",
    "котик мяу", "щенок милота", "лошади прогулка",
    "велосипед прогулка", "бег утро", "зож привычки",
    "уборка порядок", "день из жизни", "утро кофе",
    "планы на день", "мотивация утро",
]

queries = [f"{p} {c}" for p in PROF for c in CITIES_RU] + CRAFTS + EN_EXTRA + EMOTION_EXTRA

OUT = "dev/candidates.json"
PROGRESS = "dev/harvest3_progress.json"

def curl(url, timeout=30):
    cmd = ["curl", "-skL", "-m", str(timeout), "--socks5-hostname",
           "127.0.0.1:10808", "-A", UA, url]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout + 10)
        return r.stdout.decode("utf-8", "ignore")
    except Exception:
        return ""

def extract(html):
    html = re.sub(r"<style.*?</style>", "", html, flags=re.S)
    names = set(re.findall(r'href="/([a-zA-Z0-9._]{2,30})/"', html))
    return {n for n in names if n.lower() not in SKIP and not n.endswith(".png")}

def fetch_query(i, q):
    url = "https://imginn.com/search/?q=" + urllib.parse.quote(q)
    for attempt in range(3):
        t = curl(url)
        names = extract(t)
        if names:
            return names
        time.sleep(random.uniform(3, 7) + attempt * 3)
    return set()

start = int(sys.argv[1]) if len(sys.argv) > 1 else 0
workers = int(sys.argv[2]) if len(sys.argv) > 2 else 8

seen = json.load(open(OUT, encoding="utf-8")) if os.path.exists(OUT) else {}
print(f"run {start}..{len(queries)} of {len(queries)}, baseline {len(seen)}, workers {workers}", flush=True)

done_n = 0
empty_streak = 0
with ThreadPoolExecutor(max_workers=workers) as ex:
    futs = {ex.submit(fetch_query, i, q): i for i, q in enumerate(queries) if i >= start}
    for fu in as_completed(futs):
        i = futs[fu]
        try:
            names = fu.result()
        except Exception:
            names = set()
        new = 0
        if names:
            for n in names:
                if n not in seen:
                    seen[n] = queries[i]
                    new += 1
        empty_streak = empty_streak + 1 if not names else 0
        if empty_streak >= 10:
            print("ban-wave: pause 30s", flush=True)
            time.sleep(30)
            empty_streak = 0
        done_n += 1
        if done_n % 10 == 0:
            json.dump(seen, open(OUT, "w", encoding="utf-8"), ensure_ascii=False)
            json.dump({"last": i}, open(PROGRESS, "w", encoding="utf-8"))
            print(f"q {i+1}/{len(queries)}: unique {len(seen)} (new {new})", flush=True)

json.dump(seen, open(OUT, "w", encoding="utf-8"), ensure_ascii=False)
json.dump({"last": len(queries)}, open(PROGRESS, "w", encoding="utf-8"))
print(f"DONE: {len(seen)} unique candidates", flush=True)
# -*- coding: utf-8 -*-
"""Step 1: harvest candidate usernames from imginn search across MANY niches."""
import re, subprocess, time, urllib.parse, json

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"

QUERIES = [
    # бизнес/деньги
    "заработок", "заработок онлайн", "бизнес с нуля", "доход", "инвестиции",
    "предприниматель", "удаленка", "фриланс", "маркетолог", "продажи",
    "таргет", "воронка продаж", "инфобизнес", "коуч", "наставник",
    # AI/тех
    "нейросети", "chatgpt", "автоматизация", "ноукод", "ai контент",
    "нейросеть для бизнеса", "промпты",
    # бьюти
    "маникюр", "бровист", "ресницы", "визажист", "косметолог",
    "мастер маникюра", "бьюти мастер", "nails",
    # еда
    "рецепты", "кондитер", "торты на заказ", "выпечка", "рецепт дня",
    "здоровое питание", "нутрициолог",
    # фитнес/здоровье
    "фитнес тренер", "йога", "растяжка", "похудение", "пилатес",
    "тренировка дома", "нутрициология",
    # психология/эзотерика
    "психолог", "психология отношений", "таро", "астролог", "гороскоп",
    "самопознание", "энергия",
    # семья/дети
    "мама в декрете", "мамский блог", "детская психология", "воспитание",
    "беременность",
    # дом/быт/хобби
    "ремонт квартиры", "дизайн интерьера", "дача", "огород", "цветы дома",
    "вязание", "шитье", "свечи ручной работы", "ручная работа", "handmade",
    "декор дома", "уборка",
    # творчество
    "рисование", "художник", "фотограф", "видеограф", "монтаж видео",
    "дизайнер", "иллюстратор", "музыкант", "гитара", "вокал",
    # лайфстайл/путешествия
    "путешествия", "блог о путешествиях", "переезд", "жизнь за границей",
    "эмиграция",
    # животные
    "собака", "кошка", "щенок", "котики", "животные",
    # образование
    "репетитор", "английский язык", "изучение английского", "егэ",
    "студент", "обучение",
    # авто/спорт/хобби мужчин
    "авто", "рыбалка", "баня", "футбол", "бокс", "спорт",
    # англ запросы (другая аудитория)
    "small business", "handmade jewelry", "skincare routine", "makeup artist",
    "home decor", "plant mom", "crochet", "pottery", "candle business",
    "fitness motivation", "gym girl", "pilates instructor", "yoga teacher",
    "food blogger", "baking", "recipe", "travel blogger", "wanderlust",
    "dog mom", "cat lover", "booktok", "study motivation", "student life",
    "mom life", "parenting", "digital marketing", "content creator",
    "social media tips", "ai art", "ai tools", "midjourney",
    "fashion blogger", "style tips", "thrift flip", "diy",
    "wedding planner", "florist", "barista", "coffee",
]

def curl(url, timeout=30):
    cmd = ["curl", "-skL", "-m", str(timeout), "--socks5-hostname",
           "127.0.0.1:10808", "-A", UA, url]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout + 10)
        return r.stdout.decode("utf-8", "ignore")
    except Exception:
        return ""

SKIP = {"about", "remove", "botmachin", "fastdl", "igram", "mollygram",
        "picuki", "storiesig", "topnine", "de", "es", "fr", "it", "ja",
        "ko", "pl", "pt", "tr", "uk", "zh", "search"}

seen = {}
for i, q in enumerate(QUERIES):
    url = "https://imginn.com/search/?q=" + urllib.parse.quote(q)
    t = curl(url)
    names = set(re.findall(r'href="/([a-zA-Z0-9._]{2,30})/"', t))
    names = {n for n in names if n.lower() not in SKIP and not n.endswith(".png")}
    new = 0
    for n in names:
        if n not in seen:
            seen[n] = q
            new += 1
    if (i + 1) % 10 == 0:
        print(f"queries {i+1}/{len(QUERIES)}: total unique {len(seen)}", flush=True)
    time.sleep(0.6)

json.dump(seen, open("dev/candidates.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(f"DONE: {len(QUERIES)} queries -> {len(seen)} unique candidates")

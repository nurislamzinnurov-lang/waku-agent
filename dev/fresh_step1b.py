# -*- coding: utf-8 -*-
"""Step 1b: harvest candidates with retry + slow pace. Merges with existing."""
import re, subprocess, time, urllib.parse, json, os

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"

QUERIES = [
    "заработок", "заработок онлайн", "бизнес с нуля", "доход", "инвестиции",
    "предприниматель", "удаленка", "фриланс", "маркетолог", "продажи",
    "таргет", "воронка продаж", "инфобизнес", "коуч", "наставник",
    "нейросети", "chatgpt", "автоматизация", "ноукод", "ai контент",
    "нейросеть для бизнеса", "промпты",
    "маникюр", "бровист", "ресницы", "визажист", "косметолог",
    "мастер маникюра", "бьюти мастер", "nails",
    "рецепты", "кондитер", "торты на заказ", "выпечка", "рецепт дня",
    "здоровое питание", "нутрициолог",
    "фитнес тренер", "йога", "растяжка", "похудение", "пилатес",
    "тренировка дома", "нутрициология",
    "психолог", "психология отношений", "таро", "астролог", "гороскоп",
    "самопознание", "энергия",
    "мама в декрете", "мамский блог", "детская психология", "воспитание",
    "беременность",
    "ремонт квартиры", "дизайн интерьера", "дача", "огород", "цветы дома",
    "вязание", "шитье", "свечи ручной работы", "ручная работа", "handmade",
    "декор дома", "уборка",
    "рисование", "художник", "фотограф", "видеограф", "монтаж видео",
    "дизайнер", "иллюстратор", "музыкант", "гитара", "вокал",
    "путешествия", "блог о путешествиях", "переезд", "жизнь за границей",
    "эмиграция",
    "собака", "кошка", "щенок", "котики", "животные",
    "репетитор", "английский язык", "изучение английского", "егэ",
    "студент", "обучение",
    "авто", "рыбалка", "баня", "футбол", "бокс", "спорт",
    "small business", "handmade jewelry", "skincare routine", "makeup artist",
    "home decor", "plant mom", "crochet", "pottery", "candle business",
    "fitness motivation", "gym girl", "pilates instructor", "yoga teacher",
    "food blogger", "baking", "recipe", "travel blogger", "wanderlust",
    "dog mom", "cat lover", "booktok", "study motivation", "student life",
    "mom life", "parenting", "digital marketing", "content creator",
    "social media tips", "ai art", "ai tools", "midjourney",
    "fashion blogger", "style tips", "thrift flip", "diy",
    "wedding planner", "florist", "barista", "coffee",
    # новые
    "микрозелень", "огород на подоконнике", "комнатные растения",
    "авторские украшения", "украшения ручной работы", "мыло ручной работы",
    "керамика", "гончарное дело", "эпоксидная смола", "макраме",
    "детская одежда", "вязаные игрушки", "амигуруми",
    "семейный психолог", "детский психолог", "логопед",
    "репетитор математики", "подготовка к экзамену", "курсы английского",
    "фитнес для женщин", "кроссфит", "бег", "плавание",
    "барбер", "парикмахер", "окрашивание волос", "прическа",
    "стоматолог", "гинеколог", "терапевт", "нутрициология",
    "бариста", "кондитерская", "десерты", "веган", "пп рецепты",
    "фотограф москва", "свадебный фотограф", "фотосессия",
    "стилист", "шопинг", "капсульный гардероб",
    "интерьерный дизайнер", "архитектор", "ландшафтный дизайн",
    "автомеханик", "детейлинг", "мотоцикл", "велосипед",
    "музыкальная школа", "фортепиано", "скрипка", "барабаны",
    "театр", "актерское мастерство", "стендап", "импровизация",
    "книжный блог", "книги", "литература", "поэзия",
    "экология", "осознанное потребление", "минимализм",
    "финансовая грамотность", "трейдинг", "криптовалюта",
    "недвижимость", "ипотека", "аренда жилья",
    "карьерный рост", "собеседование", "резюме",
    "тайм менеджмент", "продуктивность", "самодисциплина",
    "медитация", "дыхательные практики", "сон",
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

# load existing
out = "dev/candidates.json"
seen = {}
if os.path.exists(out):
    seen = json.load(open(out, encoding="utf-8"))
print(f"start with {len(seen)} existing", flush=True)

def extract(html):
    html = re.sub(r"<style.*?</style>", "", html, flags=re.S)
    names = set(re.findall(r'href="/([a-zA-Z0-9._]{2,30})/"', html))
    return {n for n in names if n.lower() not in SKIP and not n.endswith(".png")}

for i, q in enumerate(QUERIES):
    url = "https://imginn.com/search/?q=" + urllib.parse.quote(q)
    got = set()
    for attempt in range(3):
        t = curl(url)
        got = extract(t)
        if got:
            break
        time.sleep(2 + attempt * 2)
    new = 0
    for n in got:
        if n not in seen:
            seen[n] = q
            new += 1
    if (i + 1) % 20 == 0:
        json.dump(seen, open(out, "w", encoding="utf-8"), ensure_ascii=False)
        print(f"q {i+1}/{len(QUERIES)}: unique {len(seen)}", flush=True)
    time.sleep(2.5)

json.dump(seen, open(out, "w", encoding="utf-8"), ensure_ascii=False)
print(f"DONE: {len(seen)} unique candidates")

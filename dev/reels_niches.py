# -*- coding: utf-8 -*-
"""What topics do ALL scraped accounts actually cover? Full inventory."""
import json, re
from collections import defaultdict

d = json.load(open("dev/reels_merged.json", encoding="utf-8"))

# broad topic keywords (Russian content, generic — not just lead-gen)
TOPICS = {
    "деньги/заработок/бизнес": r"(заработ|доход|денеж|тыс|миллион|рубл|зарплат|прибыл|монетиз|бизнес|стартап|инвестиц)",
    "нейросети/AI": r"(нейросет|chatgpt|gpt|ии\b|искусств|автоматиз|бот\b|парсер|скрипт|api|midjourney|suno|kling)",
    "маркетинг/продажи": r"(маркетинг|продаж|клиент|воронк|трафик|лид|таргет|реклам|охват|подписчик|рассылк|аутрич)",
    "инстаграм/соцсети": r"(инстаграм|instagram|reels|рилс|блог|соцсет|контент|аккаунт|сторис|телеграм|tiktok|тикток)",
    "психология/отношения": r"(психолог|отношени|эмоц|страх|тревог|любовь|партнёр|брак|самоцен|границ)",
    "саморазвитие/мотивация": r"(мотивац|дисциплин|мышлени|саморазвит|успех|цел[ьи]|привычк|майндсет|личност|осознан|энерги)",
    "красота/внешность": r"(красот|макияж|брови|ресниц|маникюр|волос|кожа|уход|стиль|образ|бьюти|beauty)",
    "фитнес/здоровье": r"(фитнес|спорт|трениров|похуд|здоровь|питани|диет|тело|вес)",
    "еда/рецепты": r"(рецепт|готов|блюд|еда|кухн|торт|выпечк|завтрак|ужин)",
    "дом/быт/уют": r"(дом|ремонт|интерьер|уборк|уют|декор|мебел|квартир)",
    "дети/семья": r"(ребён|дет[ьи]|мама|семь|воспитан|школ|беремен)",
    "путешествия": r"(путешеств|поездк|город|стран|отел|отпуск|тур|бали|дубай)",
    "юмор/жиза": r"(смешн|юмор|прикол|жиза|мем|😂|🤣)",
    "кино/музыка/творчество": r"(фильм|кино|сериал|музык|трек|песн|снимаю|сцен|актёр|арт|рисую|дизайн|фото)",
    "образование/карьера": r"(обучени|курс|урок|экзамен|универ|работ[аеу]|карьер|собесед|професси|навык)",
    "эзотерика/астрология": r"(гороскоп|астрол|таро|карт таро|ретроград|энерги|вселенн|манифест)",
}

# per-account inventory
print(f"{'аккаунт':<28} {'подп':>8} {'рилс':>4} {'лайки':>6}  темы")
rows = []
for u, v in sorted(d.items(), key=lambda x: -(int(x[1].get("followers") or 0) if str(x[1].get("followers") or 0).isdigit() else 0)):
    caps = " ".join((it.get("caption") or "").lower() for it in v["items"])
    counts = {}
    for t, pat in TOPICS.items():
        n = len(re.findall(pat, caps))
        if n: counts[t] = n
    top = sorted(counts, key=lambda k: -counts[k])[:3]
    likes = [it.get("likes_num") or 0 for it in v["items"]]
    mx = max(likes) if likes else 0
    f = v.get("followers")
    try: f = int(f)
    except Exception: pass
    rows.append((u, f, len(v["items"]), mx, top))
    print(f"{u:<28} {f or 0:>8} {len(v['items']):>4} {mx:>6}  {', '.join(top) if top else '—'}")

# aggregate: how many reels hit each topic
print("\nСуммарно по всем рилсам (тег по ключевым словам в подписи):")
tot = defaultdict(int)
n_caps = 0
for u, v in d.items():
    for it in v["items"]:
        cap = (it.get("caption") or "").lower()
        if not cap: continue
        n_caps += 1
        for t, pat in TOPICS.items():
            if re.search(pat, cap): tot[t] += 1
for t, n in sorted(tot.items(), key=lambda x: -x[1]):
    print(f"  {t}: {n} ({n/n_caps:.0%})")
print(f"\nвсего аккаунтов: {len(d)}, рилсов с подписью: {n_caps}")

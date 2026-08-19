# -*- coding: utf-8 -*-
"""Classify reels by theme, compare engagement. Which topics fly, which are dead."""
import json, re, statistics

d = json.load(open("dev/reels_merged.json", encoding="utf-8"))

THEMES = {
    "деньги/заработок": r"(заработ|доход|денеж|тыс|миллион|\$|рубл|зарплат|прибыл|монетиз)",
    "кейс/результат": r"(кейс|результат|клиент|заявк|лид|сделк|продал|запустил|окупа|ROI|рост)",
    "AI/нейросети": r"(нейросет|chatgpt|gpt|ии|искусств|автоматиз|бот|парсер|скрипт|api)",
    "как сделать (how-to)": r"(как (сделать|найти|написать|запустит|настроит|получит|создат|продат|подключ)|пошагов|инструкц|гайд|туториал|лайфхак|способ)",
    "история/сторителлинг": r"(история|однажды|тогда|случил|начинал|вспомнил|жизн|мой путь|неделю назад|месяц назад|в 202[0-9])",
    "негатив/ошибки": r"(ошибк|не делай|провал|убива|перестань|хватит|заебал|сгорел|потерял|развод|мусор)",
    "мотивация/саморазвитие": r"(мотивац|дисциплин|мышлени|саморазвит|верь в себя|успех|цель|привычк|майндсет|осознан)",
    "инструменты/подборки": r"(сервис|инструмент|топ|подборк|список|бесплатн|приложени|сайт)",
    "закулисье/процесс": r"(за кадром|процесс|записываю|снимаю|монтирую|бэкстейдж|внутри|как мы|у меня|у нас)",
    "новости/хайп": r"(новост|обновлен|вышл|запустили|анонс|скоро|сегодня|только что)",
}

rows = []
for u, v in d.items():
    f = v.get("followers")
    for it in v["items"]:
        cap = (it.get("caption") or "").lower()
        if not cap: continue
        ln = it.get("likes_num")
        if ln is None: continue
        cn = it.get("comments_num") or 0
        themes = [t for t, pat in THEMES.items() if re.search(pat, cap)]
        if not themes: themes = ["прочее"]
        rows.append({"user": u, "followers": f, "likes": ln, "comments": cn,
                     "themes": themes, "cap": it.get("caption") or ""})

print(f"reels with likes+caption: {len(rows)}")
print()

# median likes per theme
from collections import defaultdict
by_theme = defaultdict(list)
for r in rows:
    for t in r["themes"]:
        by_theme[t].append(r["likes"])

print("Тема | n | медиана лайков | p90")
stats = []
for t, arr in by_theme.items():
    arr.sort()
    med = statistics.median(arr)
    p90 = arr[int(len(arr)*0.9)] if len(arr) > 3 else arr[-1]
    stats.append((t, len(arr), med, p90))
stats.sort(key=lambda x: -x[2])
for t, n, med, p90 in stats:
    print(f"  {t}: n={n} med={int(med)} p90={p90}")

# ratio: how often theme lands in top-10% vs its share overall
all_sorted = sorted(rows, key=lambda r: -r["likes"])
top10 = all_sorted[:len(all_sorted)//10]
print()
print("Доля тем в топ-10% (залетевшие) vs общая доля:")
tot = defaultdict(int); top = defaultdict(int)
for r in rows:
    for t in r["themes"]: tot[t] += 1
for r in top10:
    for t in r["themes"]: top[t] += 1
comp = []
for t in tot:
    share_all = tot[t]/len(rows)
    share_top = top[t]/len(top10) if top10 else 0
    comp.append((t, share_top/share_all if share_all else 0, share_top, share_all))
comp.sort(key=lambda x: -x[1])
for t, ratio, st, sa in comp:
    print(f"  {t}: overindex={ratio:.2f}x (топ {st:.0%} vs база {sa:.0%})")

# sample top-15 hooks by theme winner
print()
print("Топ-15 рилсов по лайкам (темы):")
for r in all_sorted[:15]:
    print(f"  {r['likes']} | {','.join(r['themes'][:2])} | {r['cap'][:70].replace(chr(10),' ')}")

# fresh accounts only
fresh = [r for r in rows if r["followers"] and r["followers"] < 15000]
print(f"\nСвежие аккаунты (<15K): {len(fresh)} рилсов")
bt = defaultdict(list)
for r in fresh:
    for t in r["themes"]: bt[t].append(r["likes"])
fs = sorted(((t, len(a), statistics.median(a)) for t, a in bt.items()), key=lambda x: -x[2])
for t, n, med in fs:
    print(f"  {t}: n={n} med={int(med)}")

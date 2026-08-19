# -*- coding: utf-8 -*-
"""Analysis of the expanded fresh dataset (fresh_reels2.json). Same methodology as fresh_analyze.py."""
import json, re, statistics
from collections import defaultdict

d = json.load(open("dev/fresh_reels2.json", encoding="utf-8"))

rows = []
for u, v in d.items():
    if v.get("status") != "ok":
        continue
    f = v.get("followers") or 0
    try:
        f = int(f)
    except Exception:
        f = 0
    for it in v.get("items", []):
        cap = (it.get("caption") or "").strip()
        ln = it.get("likes_num")
        cn = it.get("comments_num")
        if ln is None:
            continue
        rows.append({"user": u, "followers": f, "likes": ln, "comments": cn or 0,
                     "cap": cap, "code": it.get("code"), "time": it.get("time")})

n_cap = sum(1 for r in rows if r["cap"])
print(f"reels total: {len(rows)}, with caption: {n_cap}, accounts: {len(d)} (ok={sum(1 for v in d.values() if v.get('status')=='ok')})")
likes = sorted(r["likes"] for r in rows)
def pct(arr, p):
    return arr[min(len(arr) - 1, int(len(arr) * p))]
if likes:
    print(f"likes: p10={pct(likes,.1)} p25={pct(likes,.25)} median={pct(likes,.5)} p75={pct(likes,.75)} p90={pct(likes,.9)} max={likes[-1]}")

THEMES = {
    "деньги/заработок": r"(заработ|доход|денеж|тыс|миллион|рубл|зарплат|прибыл|монетиз|\\$|сома)",
    "негатив/ошибки": r"(ошибк|не делай|провал|перестань|хватит|заебал|потерял|развод|мусор|убива)",
    "история/сторителлинг": r"(история|однажды|случил|начинал|вспомнил|мой путь|неделю назад|месяц назад|в 202[0-9])",
    "кейс/результат": r"(кейс|результат|клиент|заявк|лид|сделк|продал|запустил|окупа|рост)",
    "как сделать": r"(как (сделать|найти|написать|запустит|настроит|получит|создат|продат|подключ)|пошагов|инструкц|гайд|лайфхак|способ|секрет)",
    "инструменты/подборки": r"(сервис|инструмент|топ|подборк|список|бесплатн|приложени|сайт)",
    "закулисье/процесс": r"(за кадром|процесс|записываю|снимаю|монтирую|бэкстейдж|внутри|упаковываю|готовлю заказ)",
    "мотивация": r"(мотивац|дисциплин|мышлени|саморазвит|верь в себя|успех|цел[ьи]|привычк|майндсет)",
    "AI/нейросети": r"(нейросет|chatgpt|gpt|ии\\b|автоматиз|бот\\b|midjourney)",
    "питомцы": r"(кот|котик|кошка|собака|щенок|пес|хомяк|попугай)",
    "дети/семья": r"(ребен|ребён|малыш|сын|дочь|мама|папа|семь[яи]|детство)",
    "еда/готовка": r"(рецепт|готовлю|выпечк|торт|хлеб|вари|жарю|печень)",
    "природа/атмосфера": r"(осень|зима|снег|закат|рассвет|горе|море|лес|гриб|рыба)",
    "ностальгия": r"(девяност|советск|ностальг|вспом|раньше было|детств[ао])",
    "юмор/мемы": r"(мем|прикол|смешн|хаха|лол|ржака|шутк)",
    "вопрос-хук": r"^\\s*(а |и )?[^?]{5,80}\\?",
    "цифра в начале": r"^\\s*(\\d|top|топ|5 |3 |7 |10 )",
    "спам-CTA": r"(пиши|напиши|скинь|оставь) (слово|коммент|сообщени|код)",
    "отметь друга": r"(отметь|отправь|скинь) (подруг|друг)",
}

with_cap = [r for r in rows if r["cap"]]
for r in with_cap:
    low = r["cap"].lower()
    r["themes"] = [t for t, pat in THEMES.items() if re.search(pat, low)]
    if not r["themes"]:
        r["themes"] = ["прочее"]

print(f"\n=== ТЕМЫ (n={len(with_cap)}) ===")
by_theme = defaultdict(list)
for r in with_cap:
    for t in r["themes"]:
        by_theme[t].append(r["likes"])
tot = len(with_cap)
sorted_all = sorted(with_cap, key=lambda r: -r["likes"])
top10 = sorted_all[:max(1, tot // 10)]
tstats = []
for t, arr in by_theme.items():
    topn = sum(1 for r in top10 if t in r["themes"])
    share_top = topn / len(top10)
    share_all = len(arr) / tot
    over = share_top / share_all if share_all else 0
    tstats.append((t, len(arr), statistics.median(arr), over, share_top))
tstats.sort(key=lambda x: -x[3])
print("тема | n | медиана | overindex топ10% | доля в топе")
for t, n, med, over, st in tstats:
    print(f"  {t}: n={n} med={int(med)} over={over:.2f}x топ={st:.0%}")

print(f"\n=== ХУКИ ПЕРВОЙ СТРОКИ: топ-25% vs низ-25% ===")
HOOKS = {
    "цифра/список": r"^\\s*(\\d+|top|топ)",
    "вопрос": r"^\\s*[^?]{5,100}\\?",
    "КАПС": r"^\\s*[A-ZА-ЯЁЁ«]{4,}",
    "негатив": r"(не |никогда|ошибк|перестань|хватит|❌|запрещ)",
    "интрига/обрыв": r"(этот момент|никто не|секрет|только что|не повер|в итоге|оказал|шок)",
    "прямое обращение": r"(если ты|ты тоже|для тех кто|девочки|девчонки|подруги)",
    "результат/деньги": r"(\\$|руб|тыс|миллион|заработал|выручк|доход|получил\\w* заказ)",
    "эмодзи в начале": r"^[\\s\\W]*(🔥|💰|❌|✅|😱|🤯|❤|🎁|👇|🚀|⚡)",
    "эмоция/милота": r"(мило|милота|люблю|обожа|сердце|умиля|тако[ей]й)",
}
def hook_tags(first_line):
    return [h for h, pat in HOOKS.items() if re.search(pat, first_line)]

for r in with_cap:
    first = r["cap"].split("\n")[0][:120]
    r["hooks"] = hook_tags(first) or ["обычное начало"]

q = len(with_cap) // 4
topq = sorted_all[:q]
botq = sorted_all[-q:]
if q:
    print(f"top={len(topq)} (лайки>={topq[-1]['likes']}) bottom={len(botq)} (лайки<={botq[-1]['likes']})")
    for h in list(HOOKS) + ["обычное начало"]:
        tt = sum(1 for r in topq if h in r["hooks"]) / len(topq)
        bb = sum(1 for r in botq if h in r["hooks"]) / len(botq)
        flag = " <<< РАБОТАЕТ" if tt > bb * 1.5 else (" <<< ПРОВАЛ" if bb > tt * 1.5 else "")
        print(f"  {h}: топ={tt:.0%} низ={bb:.0%}{flag}")

print(f"\n=== ДЛИНА ПОДПИСИ ===")
buckets = [("<60", 0, 60), ("60-150", 60, 150), ("150-400", 150, 400), ("400-1000", 400, 1000), ("1000+", 1000, 10 ** 9)]
for name, lo, hi in buckets:
    arr = [r["likes"] for r in with_cap if lo <= len(r["cap"]) < hi]
    if arr:
        print(f"  {name}: n={len(arr)} avg={statistics.mean(arr):.0f} med={statistics.median(arr):.0f} max={max(arr)}")

print(f"\n=== КОММЕНТ-РЕЙТ (комменты/лайки) ===")
hi_cr = [r for r in with_cap if r["likes"] and r["likes"] >= 5 and r["comments"] / max(r["likes"], 1) >= 0.15]
lo_cr = [r for r in with_cap if r["likes"] and r["likes"] >= 5 and r["comments"] / max(r["likes"], 1) < 0.15]
print(f"  высокий CR(>=15%): n={len(hi_cr)} med likes={statistics.median([r['likes'] for r in hi_cr]):.0f}" if hi_cr else "  hi: none")
print(f"  обычный CR(<15%): n={len(lo_cr)} med likes={statistics.median([r['likes'] for r in lo_cr]):.0f}" if lo_cr else "  lo: none")

print(f"\n=== ТОП-20 ЗАЛЕТЕВШИХ (100-2000 подписчиков) ===")
for r in sorted_all[:20]:
    ratio = r["likes"] / max(r["followers"], 1)
    print(f"  {r['likes']} лайков ({ratio:.1f}x от {r['followers']} подп) @{r['user']}: {r['cap'][:80]}".replace("\n", " "))

json.dump(with_cap, open("dev/fresh_analysis_rows2.json", "w", encoding="utf-8"), ensure_ascii=False)
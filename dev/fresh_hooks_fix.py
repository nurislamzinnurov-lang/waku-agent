# -*- coding: utf-8 -*-
"""Fixed hook analysis (regex was double-escaped). Re-run on fresh rows."""
import json, re, statistics

rows = json.load(open("dev/fresh_analysis_rows.json", encoding="utf-8"))

HOOKS = {
    "цифра/список в начале": r"^\s*(\d+|top|топ)",
    "вопрос в первой строке": r"^[^?]{5,100}\?",
    "КАПС-заголовок": r"^\s*[A-ZА-ЯЁ«]{4,}",
    "негатив/запрет": r"(не делай|никогда|ошибк|перестань|хватит|❌|запрещ|нельзя)",
    "интрига/обрыв": r"(этот момент|никто не|секрет|только что|не повер|в итоге|оказал|шок|неожидан)",
    "прямое обращение": r"(если ты|ты тоже|для тех кто|девочки|девчонки|подруг)",
    "деньги/результат": r"(\$|руб|тыс|миллион|заработал|выручк|доход|заказ)",
    "эмодзи в начале": r"^\s*(🔥|💰|❌|✅|😱|🤯|❤|🎁|👇|🚀|⚡|💔|🥹)",
}

for r in rows:
    first = r["cap"].split("\n")[0][:120]
    r["hooks"] = [h for h, pat in HOOKS.items() if re.search(pat, first)] or ["обычное начало"]

srt = sorted(rows, key=lambda r: -r["likes"])
q = len(rows)//4
topq, botq = srt[:q], srt[-q:]
print(f"top n={len(topq)} (>={topq[-1]['likes']} лайков), bottom n={len(botq)} (<={botq[-1]['likes']})")
print()
for h in list(HOOKS) + ["обычное начало"]:
    tt = sum(1 for r in topq if h in r["hooks"]) / len(topq)
    bb = sum(1 for r in botq if h in r["hooks"]) / len(botq)
    flag = "  <<< РАБОТАЕТ" if tt > bb*1.5 else ("  <<< ПРОВАЛ" if bb > tt*1.5 else "")
    print(f"  {h}: топ={tt:.0%} низ={bb:.0%}{flag}")

# series/serial signals
serial = [r for r in rows if re.search(r"(серия|день \d|часть \d|продолжени|продолжение)", r["cap"].lower())]
print(f"\nсерийный контент: n={len(serial)} med likes={statistics.median([r['likes'] for r in serial]):.0f}" if serial else "\nсерийный контент: 0")

# hashtags count effect
def tags_n(cap): return len(re.findall(r"#\w+", cap))
b0 = [r["likes"] for r in rows if tags_n(r["cap"]) == 0]
b1 = [r["likes"] for r in rows if 1 <= tags_n(r["cap"]) <= 5]
b2 = [r["likes"] for r in rows if tags_n(r["cap"]) > 5]
print(f"хэштеги 0: n={len(b0)} med={statistics.median(b0):.0f}" if b0 else "хэштеги 0: нет")
print(f"хэштеги 1-5: n={len(b1)} med={statistics.median(b1):.0f}" if b1 else "хэштеги 1-5: нет")
print(f"хэштеги 5+: n={len(b2)} med={statistics.median(b2):.0f}" if b2 else "хэштеги 5+: нет")

# accounts posting frequency proxy: reels count vs likes
print("\nаккаунты-рекордсмены (кто реально растёт):")
by_acc = {}
for r in rows:
    by_acc.setdefault(r["user"], []).append(r["likes"])
best = sorted(by_acc.items(), key=lambda x: -max(x[1]))[:12]
for u, arr in best:
    print(f"  @{u}: рилсов={len(arr)} max={max(arr)} med={int(statistics.median(arr))} sum={sum(arr)}")

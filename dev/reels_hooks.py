# -*- coding: utf-8 -*-
"""Hook pattern analysis: first line classification of top vs bottom reels."""
import json, re

def load(*fns):
    rows = []
    for fn in fns:
        try:
            d = json.load(open(fn, encoding="utf-8"))
        except Exception:
            continue
        for u, v in d.items():
            if not isinstance(v, dict):
                continue
            fn_ = v.get("followers_num") or v.get("followers")
            for it in v.get("items") or []:
                rows.append({
                    "user": u, "followers": fn_,
                    "likes": it.get("likes_num"),
                    "caption": it.get("caption") or "",
                })
    return rows

rows = load("dev/reels_dataset.json", "dev/reels_big2.json", "dev/reels_fresh4.json", "dev/reels_mid4.json")
rows = [r for r in rows if r["likes"] is not None and r["caption"].strip()]
rows.sort(key=lambda r: r["likes"], reverse=True)

HOOKS = {
    "цифра/список в начале": lambda c: bool(re.match(r'^\s*(\d+|#?\d)', c)) or bool(re.search(r'^[^\n]{0,40}\b\d+\b', c.split("\n")[0])),
    "вопрос": lambda c: "?" in c.split("\n")[0][:100],
    "КАПС (полностью)": lambda c: bool(re.match(r'^\s*[А-ЯЁA-Z\s«»!]{10,}', c.split("\n")[0])) and not re.search(r'[а-яёa-z]', c.split("\n")[0][:30]),
    "негатив/ошибка ('не делай', 'ошибки')": lambda c: bool(re.search(r'(не (?:делай|повтор|стоит|нужно|надо|верь|покупай)|ошибк|кринж|провал|худш)', c.lower()[:150])),
    "результат/деньги ('$500k', '1 млн')": lambda c: bool(re.search(r'(\d+\s*(?:к|тыс|млн|mln|k\b)|\$\s?\d+|рублей|доход|заработ)', c.lower()[:150])),
    "интрига/обрыв ('этот момент', 'никто не', 'секрет')": lambda c: bool(re.search(r'(этот момент|никто не|секрет|почему-то|вдруг|оказалось|не могла представить|не повери)', c.lower()[:150])),
    "прямое обращение ('если ты', 'для тех кто')": lambda c: bool(re.search(r'(если ты|для тех кто|ты (?:знаешь|хочешь|делаешь)|вы (?:знаете|хотите)|тебе (?:нужно|надо))', c.lower()[:150])),
    "CTA в первой строке": lambda c: bool(re.search(r'(подпис|сохраняй|отметь|пиши|комментируй|отправь|попробуй)', c.lower()[:80])),
    "эмоциональный эмодзи в хуке": lambda c: bool(re.search(r'[\U0001F300-\U0001FAFF]', c.split("\n")[0][:60])),
}

def profile(group, name):
    n = len(group)
    print(f"\n=== {name} (n={n}) ===")
    for hname, fn in HOOKS.items():
        c = sum(1 for r in group if fn(r["caption"]))
        print(f"  {hname}: {c/n*100:.0f}%")
    # print sample first lines
    print("  образцы первых строк:")
    for r in group[:12]:
        print("   -", r["caption"].split("\n")[0][:80].replace("  ", " "))

n4 = len(rows)//4
profile(rows[:n4], "TOP 25% (залетевшие)")
profile(rows[-n4:], "BOTTOM 25% (провалившиеся)")

# Fresh-only top
fresh = [r for r in rows if isinstance(r["followers"], int) and r["followers"] < 15000]
fresh.sort(key=lambda r: r["likes"], reverse=True)
profile(fresh[:len(fresh)//4], "СВЕЖИЕ аккаунты TOP 25%")
profile(fresh[-len(fresh)//4:], "СВЕЖИЕ аккаунты BOTTOM 25%")

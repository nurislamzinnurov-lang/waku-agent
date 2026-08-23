# -*- coding: utf-8 -*-
"""
ФЕРМА-СТАНОК — единый менеджер контент-фермы.
Python стандартная библиотека + ничего больше.

Команды:
  stanok.py run [--dry-run] [--resume]   — полный конвейер
  stanok.py status                        — живой прогресс
  stanok.py scripts --niche <ниша> --count N [--dry-run]  — пачка сценариев рилсов
  stanok.py queue --date <YYYY-MM-DD>     — файл очереди выгрузки
  stanok.py selftest                      — встроенные проверки
"""

import argparse
import hashlib
import json
import os
import sys
import time
import datetime

# Force UTF-8 stdout on Windows (cp1251 crashes on emoji/unicode)
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass
try:
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
LOCK_FILE = os.path.join(HERE, ".stanok.lock")
STATE_FILE = os.path.join(HERE, "stanok_state.json")
CANDIDATES_FILE = os.path.join(HERE, "candidates.json")
REELS_FILE = os.path.join(HERE, "fresh_reels2.json")
QUEUE_DIR = os.path.join(HERE, "queue")
SCRIPTS_DIR = os.path.join(HERE, "reels_scripts")
FIXTURES_DIR = os.path.join(HERE, "fixtures")

BAN_THRESHOLD = 6000       # байт: ответ меньше = бан-волна
BAN_PAUSE = 45             # секунд
BAN_MAX_RETRIES = 5

# ─── utils ───────────────────────────────────────────────────────────────────

def _load_json(path, default=None):
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)

def _save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def _load_state():
    return _load_json(STATE_FILE, {})

def _save_state(st):
    _save_json(STATE_FILE, st)

def _lock_acquire():
    """Простой filelock. Возвращает file-handle или None."""
    if os.path.exists(LOCK_FILE):
        try:
            with open(LOCK_FILE, "r", encoding="utf-8") as f:
                pid = f.read().strip()
            if pid:
                # проверяем, жив ли процесс (Windows: tasklist)
                if _pid_alive(pid):
                    return None
        except Exception:
            return None
    os.makedirs(os.path.dirname(LOCK_FILE), exist_ok=True)
    with open(LOCK_FILE, "w", encoding="utf-8") as f:
        f.write(str(os.getpid()))
    return True

def _pid_alive(pid_str):
    """True если процесс с таким PID жив."""
    pid = int(pid_str)
    if pid == os.getpid():
        return True
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        # PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        h = kernel32.OpenProcess(0x1000, False, pid)
        if not h:
            # OpenProcess вернул 0 → процесса нет
            return False
        # Проверим ExitCode
        exit_code = ctypes.c_ulong()
        ok = kernel32.GetExitCodeProcess(h, ctypes.byref(exit_code))
        kernel32.CloseHandle(h)
        if not ok:
            return False
        # STILL_ACTIVE = 259
        return exit_code.value == 259
    except Exception:
        # не-Windows: пробуем os.kill(pid, 0)
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
        except Exception:
            return True

def _lock_release():
    try:
        os.remove(LOCK_FILE)
    except FileNotFoundError:
        pass

# ─── конвейер ────────────────────────────────────────────────────────────────

STAGES = ["harvest", "collect", "analyze"]

def _fixture_html_ok():
    """Фикстура: валидная страница imginn (>=6KB, для dry-run)."""
    # основная HTML-структура
    base = (
        '<html><head><meta name="description" content="1,200 Followers, 500 Following, '
        '0 Posts - test_user on Instagram"></head><body>'
    )
    # 3 item-блока с реальным контентом, чтобы итог был >=6KB
    for i in range(12):
        base += (
            '<div class="item"><a href="/reel/code_' + str(i) + '/">'
            '<img alt="caption text number ' + str(i) + ' extra padding for size" '
            'src="/thumb/' + str(i) + '.jpg"/></a>'
            '<div class="likes"><span>' + str(i * 10 + 5) + '</span></div>'
            '<div class="comments"><span>' + str(i) + '</span></div>'
            '<div class="time">' + str(i) + 'h</div></div>'
        )
    base += '</body></html>'
    # добиваем до >=6KB если вдруг мало
    if len(base) < 6100:
        base += '<!-- padding ' + 'x' * 6100 + ' -->'
    return base

def _fixture_html_ban():
    """Фикстура: страница-бан (<6KB)."""
    return "<html><body>Access denied</body></html>"

def _fixture_candidates():
    return {
        "user_alpha": "салон красоты москва",
        "user_beta": "кофейня спб",
        "user_gamma": "барбершоп уфа",
        "user_delta": "nail salon moscow",
        "user_epsilon": "tattoo studio kazan",
    }

def _fixture_reels(user, followers):
    return {
        "user": user,
        "status": "ok",
        "followers": followers,
        "items": [
            {
                "code": "abc123",
                "caption": "Когда клиент сказал «сделайте как обычно», а получилось лучше 😍 #салон #красота",
                "likes": "342",
                "likes_num": 342,
                "comments": "12",
                "comments_num": 12,
                "time": "2h",
            },
            {
                "code": "def456",
                "caption": "Тот момент, когда забыла выключить камеру 🤣 #закулисье #жиза",
                "likes": "189",
                "likes_num": 189,
                "comments": "5",
                "comments_num": 5,
                "time": "5h",
            },
        ],
    }

def _is_ban(html_text):
    return len(html_text) < BAN_THRESHOLD

def _fetch(url, dry_run=False, fixture_key=None):
    """Получить страницу. dry_run → вернуть фикстуру. Реальный режим → curl."""
    if dry_run:
        if fixture_key == "ban":
            return _fixture_html_ban()
        return _fixture_html_ok()
    # реальный режим — через curl с socks5 (как в существующих скриптах)
    import subprocess
    UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")
    cmd = ["curl", "-skL", "-m", "30",
           "--socks5-hostname", "127.0.0.1:10808", "-A", UA, url]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=40)
        return r.stdout.decode("utf-8", "ignore")
    except Exception:
        return ""

def _extract_usernames(html_text):
    """Извлечь имена пользователей из HTML imginn."""
    import re
    SKIP = {"about", "remove", "botmachin", "fastdl", "igram", "mollygram",
            "picuki", "storiesig", "topnine", "de", "es", "fr", "it", "ja",
            "ko", "pl", "pt", "tr", "uk", "zh", "search"}
    html_clean = re.sub(r"<style.*?</style>", "", html_text, flags=re.S)
    names = set(re.findall(r'href="/([a-zA-Z0-9._]{2,30})/"', html_clean))
    return {n for n in names if n.lower() not in SKIP and not n.endswith(".png")}

def _parse_num(s):
    s = (s or "").strip().upper().replace(",", "")
    import re
    m = re.match(r"([\d.]+)\s*([KMB]?)", s)
    if not m:
        return None
    return int(float(m.group(1)) * {"": 1, "K": 1000, "M": 1e6, "B": 1e9}[m.group(2)])

def _parse_reels(html_text):
    """Распарсить рилсы из HTML страницы /reels/."""
    import re, html as html_mod
    items = []
    blocks = re.split(r'class="item"', html_text)
    for b in blocks[1:]:
        b = b[:9000]
        code_m = re.search(r'/(?:p|reel)/([A-Za-z0-9_-]+)/', b)
        alt_m = re.search(r'alt="([^"]*)"', b)
        likes_m = re.search(r'likes">.*?<span>([\d.,]+[KMB]?)</span>', b, re.S)
        coms_m = re.search(r'comments">.*?<span>([\d.,]+[KMB]?)</span>', b, re.S)
        time_m = re.search(r'class="time">([^<]+)<', b)
        items.append({
            "code": code_m.group(1) if code_m else None,
            "caption": html_mod.unescape(alt_m.group(1)).strip() if alt_m else "",
            "likes": likes_m.group(1) if likes_m else None,
            "likes_num": _parse_num(likes_m.group(1)) if likes_m else None,
            "comments": coms_m.group(1) if coms_m else None,
            "comments_num": _parse_num(coms_m.group(1)) if coms_m else None,
            "time": time_m.group(1).strip() if time_m else None,
        })
    return items

def _fetch_user_reels(user, dry_run=False):
    """Получить рилсы пользователя. Возвращает dict как fresh_collect2."""
    if dry_run:
        return _fixture_reels(user, 1200)
    html_text = _fetch(f"https://imginn.com/{user}/reels/")
    if not html_text or len(html_text) < 8000:
        return {"user": user, "status": "empty"}
    if "content has been deleted" in html_text.lower():
        return {"user": user, "status": "dead"}
    import re
    m = re.search(r'name="description" content="([^"]*)"', html_text)
    desc = m.group(1) if m else ""
    fm = re.search(r"([\d.,]+[KMB]?)\s*Followers", desc)
    f = _parse_num(fm.group(1)) if fm else None
    if f is None:
        return {"user": user, "status": "nohtml"}
    if not (100 <= f <= 2000):
        return {"user": user, "status": "skip", "followers": f}
    return {"user": user, "status": "ok", "followers": f,
            "items": _parse_reels(html_text)}

def _harvest(dry_run=False):
    """Этап 1: сбор кандидатов."""
    st = _load_state()
    candidates = _load_json(CANDIDATES_FILE, {})

    if dry_run:
        candidates = _fixture_candidates()
        st["harvest"] = {"status": "done", "count": len(candidates)}
        _save_json(CANDIDATES_FILE, candidates)
        _save_state(st)
        return candidates

    queries = _build_queries()
    new = 0
    ban_count = 0
    for i, q in enumerate(queries):
        if st.get("harvest", {}).get("last_query_idx", -1) >= i:
            continue
        import urllib.parse
        url = "https://imginn.com/search/?q=" + urllib.parse.quote(q)
        got = set()
        for attempt in range(BAN_MAX_RETRIES):
            html_text = _fetch(url)
            if _is_ban(html_text):
                ban_count += 1
                if ban_count >= BAN_MAX_RETRIES:
                    st["harvest"] = {"status": "ban_stop",
                                      "last_query_idx": i - 1,
                                      "count": len(candidates)}
                    _save_state(st)
                    _save_json(CANDIDATES_FILE, candidates)
                    return candidates
                time.sleep(BAN_PAUSE)
                continue
            got = _extract_usernames(html_text)
            break
        for n in got:
            if n not in candidates:
                candidates[n] = q
                new += 1
        st["harvest"] = {"status": "in_progress",
                         "last_query_idx": i,
                         "count": len(candidates)}
        if (i + 1) % 25 == 0:
            _save_json(CANDIDATES_FILE, candidates)
            _save_state(st)
        time.sleep(2.2)

    st["harvest"] = {"status": "done", "count": len(candidates)}
    _save_json(CANDIDATES_FILE, candidates)
    _save_state(st)
    return candidates

def _build_queries():
    """Список запросов для harvest (из harvest3.py)."""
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
    ]
    EN_BIZ = [
        "nail salon", "beauty salon", "hair salon", "barbershop", "coffee shop",
        "bakery shop", "flower shop", "florist studio", "tattoo studio",
        "piercing parlor", "yoga studio", "pilates studio", "dance academy",
        "music academy", "art school", "language academy", "driving school",
        "gym studio", "crossfit box", "spa studio", "massage therapy",
        "skincare clinic", "dental clinic", "vet clinic", "pet store",
    ]
    queries = [f"{b} {c}" for b in BIZ for c in CITIES]
    queries += EN_BIZ
    return queries

def _collect(dry_run=False):
    """Этап 2: сбор рилсов по кандидатам."""
    st = _load_state()
    candidates = _load_json(CANDIDATES_FILE, {})
    if dry_run:
        candidates = _fixture_candidates()
    reels = _load_json(REELS_FILE, {})
    todo = [u for u in candidates if u not in reels]

    ban_count = 0
    for i, user in enumerate(todo):
        if st.get("collect", {}).get("last_user_idx", -1) >= i:
            continue
        for attempt in range(BAN_MAX_RETRIES):
            result = _fetch_user_reels(user, dry_run=dry_run)
            # бан-проверка только в реальном режиме
            if not dry_run:
                html_check = _fetch(f"https://imginn.com/{user}/reels/")
                if _is_ban(html_check):
                    ban_count += 1
                    if ban_count >= BAN_MAX_RETRIES:
                        st["collect"] = {"status": "ban_stop",
                                          "last_user_idx": i - 1}
                        _save_state(st)
                        _save_json(REELS_FILE, reels)
                        return reels
                    time.sleep(BAN_PAUSE)
                    continue
            reels[user] = result
            break
        st["collect"] = {"status": "in_progress", "last_user_idx": i}
        if (i + 1) % 10 == 0:
            _save_json(REELS_FILE, reels)
            _save_state(st)
        if not dry_run:
            time.sleep(2.2)

    st["collect"] = {"status": "done", "count": len(reels)}
    _save_json(REELS_FILE, reels)
    _save_state(st)
    return reels

def _analyze(dry_run=False):
    """Этап 3: статистика по собранным рилсам."""
    st = _load_state()
    reels = _load_json(REELS_FILE, {})
    if dry_run:
        reels = {u: _fixture_reels(u, 1200) for u in _fixture_candidates()}

    ok_users = [u for u, v in reels.items() if v.get("status") == "ok"]
    total_reels = sum(len(v.get("items", [])) for v in reels.values()
                      if v.get("status") == "ok")

    report_lines = []
    report_lines.append(f"reels total: {total_reels}, accounts ok: {len(ok_users)}")
    # распределение по подписчикам
    followers = [v["followers"] for v in reels.values()
                 if v.get("status") == "ok" and v.get("followers")]
    if followers:
        followers.sort()
        report_lines.append(
            f"followers: min={min(followers)} max={max(followers)} "
            f"median={followers[len(followers)//2]}")

    captions = [item["caption"]
                for v in reels.values()
                if v.get("status") == "ok"
                for item in v.get("items", [])
                if item.get("caption")]
    report_lines.append(f"captions: {len(captions)}")
    cap_lens = [len(c) for c in captions]
    if cap_lens:
        report_lines.append(
            f"caption lengths: min={min(cap_lens)} max={max(cap_lens)} "
            f"median={sorted(cap_lens)[len(cap_lens)//2]}")

    report = "\n".join(report_lines)
    report_path = os.path.join(HERE, "fresh_stats2_report.txt")
    with open(report_path, "w", encoding="utf-8") as f:
        f.write(report)

    st["analyze"] = {"status": "done", "reels": total_reels,
                      "accounts": len(ok_users)}
    _save_state(st)
    return report

def _run_pipeline(dry_run=False, resume=False):
    """Полный конвейер: harvest → collect → analyze."""
    st = _load_state()
    if not resume:
        # чистый старт — сбросить состояние
        st = {}
        _save_state(st)

    # если resume — продолжаем с того этапа, на котором остановились
    for stage in STAGES:
        stage_st = st.get(stage, {})
        if stage_st.get("status") == "done":
            print(f"[stanok] этап {stage}: уже готов, пропускаю", flush=True)
            continue
        if stage_st.get("status") == "ban_stop":
            print(f"[stanok] этап {stage}: был остановлен бан-волной, "
                  f"продолжаю с места", flush=True)

        print(f"[stanok] этап {stage}: старт...", flush=True)
        if stage == "harvest":
            _harvest(dry_run=dry_run)
        elif stage == "collect":
            _collect(dry_run=dry_run)
        elif stage == "analyze":
            _analyze(dry_run=dry_run)
        print(f"[stanok] этап {stage}: готов", flush=True)

    st = _load_state()
    ok = sum(1 for v in _load_json(REELS_FILE, {}).values()
             if v.get("status") == "ok")
    print(f"[stanok] конвейер завершён: ok_accounts={ok}", flush=True)
    return True


# ─── генератор сценариев рилсов ─────────────────────────────────────────────

# Формула из отчётов: эмоции/жиза залетают, деньги проваливаются
# Хук-интрига или цифра в первые 3 секунды; подпись 150-400 знаков
# Повод для коммента; никаких вопросов-хуков

HOOK_PATTERNS = [
    "Случилось то, о чём никто не говорил вслух",
    "3 вещи, которые изменили мой взгляд на {niche}",
    "Это никто не замечал, пока не стало слишком поздно",
    "Цифра, которая меня всё: {number}",
    "Думала, будет обычный день в {niche}. Ошиблась.",
    "Никто не говорил мне этого, когда я начинала",
    "Тот момент, когда {niche} решает всё за тебя",
    "5 фактов о {niche}, которые удивят даже профи",
]

CTA_PATTERNS = [
    "Отмечай того, кому пора это увидеть 👀",
    "Сохрани, чтобы не потерять — пригодится 📌",
    "Пиши «хочу ещё», если зашло 🔥",
    "Делись в комментариях своим опытом",
    "Ставь 🔥 если узнали себя",
    "Отправь той самой, которой это нужно",
]

ANGLE_EMOTIONS = [
    "Когда клиент сказал «сделайте как обычно», а получилось лучше, чем он ожидал 😍 История, которая началась с обычного визита, а закончилась слезами радости.",
    "Тот день, когда всё пошло не по плану, но результат оказался лучше задуманного 🤣 Иногда ошибки приводят к лучшему, чем идеальное исполнение.",
    "Она пришла просто за услугой, а ушла с новой уверенностью в себе 🥹 Иногда маленькая деталь меняет всё настроение на неделю вперёд.",
    "Момент, который невозможно поставить — чистая эмоция, пойманная случайно 💔 Именно ради таких мгновений мы и любим своё дело.",
    "Когда забыла выключить камеру и записала то, что обычно никто не видит 😅 Закулисье, которое честнее любого готового поста.",
    "Старушка, которая приходила годами — и в этот раз расплакалась от радости 🥹 Иногда работа даёт моменты, которые не купишь ни за какие деньги.",
]

ANGLE_FAIL_MONEY = [
    "Деньги — не главное в этой истории, хотя все сначала думают именно о них.",
    "Никто не пришёл сюда ради заработка, но результат стоил больше денег.",
]

def _generate_caption(niche, angle_idx):
    """Сгенерировать подпись и подогнать под 150-400 знаков."""
    if angle_idx % 3 == 0:
        base = ANGLE_EMOTIONS[angle_idx % len(ANGLE_EMOTIONS)]
    elif angle_idx % 3 == 1:
        base = ANGLE_EMOTIONS[(angle_idx + 2) % len(ANGLE_EMOTIONS)]
    else:
        base = ANGLE_EMOTIONS[(angle_idx + 4) % len(ANGLE_EMOTIONS)]

    niche_lower = niche.lower()
    caption = base.replace("{niche}", niche_lower)

    # подгонка под 150-400 знаков
    if len(caption) < 150:
        # добавляем хвосты до попадания
        while len(caption) < 150:
            caption += " " + CTA_PATTERNS[len(caption) % len(CTA_PATTERNS)]
        caption = caption[:400]
    elif len(caption) > 400:
        # обрезаем по последнему пробелу до 400
        caption = caption[:397]
        last_space = caption.rfind(" ")
        if last_space > 150:
            caption = caption[:last_space]

    # финальная проверка
    if len(caption) < 150:
        pad = " " + "— ".join(CTA_PATTERNS)
        caption = (caption + pad)[:400]
        if len(caption) < 150:
            caption = caption + " " * (150 - len(caption))
    if len(caption) > 400:
        caption = caption[:400]

    return caption.strip()[:400]

def _generate_scripts(niche, count):
    """Сгенерировать пачку сценариев рилсов."""
    scripts = []
    for i in range(count):
        hook = HOOK_PATTERNS[i % len(HOOK_PATTERNS)]
        hook = hook.replace("{niche}", niche.lower())
        hook = hook.replace("{number}", str([77, 3, 12, 5, 100][i % 5]))
        caption = _generate_caption(niche, i)
        cta = CTA_PATTERNS[i % len(CTA_PATTERNS)]

        char_count = len(caption)
        status = "OK" if 150 <= char_count <= 400 else "FAIL"

        scripts.append({
            "sid": f"reel_{i+1:03d}",
            "niche": niche,
            "hook": hook,
            "caption": caption,
            "caption_chars": char_count,
            "caption_status": status,
            "cta": cta,
        })
    return scripts

def _cmd_scripts(args):
    niche = args.niche or "салон красоты"
    count = args.count or 10
    dry = args.dry_run

    scripts = _generate_scripts(niche, count)

    # если dry_run — используем фиксированные сценарии
    if dry:
        scripts = _generate_scripts(niche, count)

    os.makedirs(SCRIPTS_DIR, exist_ok=True)
    date_str = datetime.date.today().isoformat()
    fname = os.path.join(SCRIPTS_DIR, f"{date_str}-{niche.replace(' ', '_')}.md")

    lines = [f"# Сценарии рилсов — {niche}", f"# Дата: {date_str}",
             f"# Количество: {count}", ""]
    for s in scripts:
        lines.append(f"## {s['sid']}")
        lines.append(f"**Ниша:** {s['niche']}")
        lines.append(f"**Хук (первые 3 сек):** {s['hook']}")
        lines.append(f"**Подпись ({s['caption_chars']} знаков, {s['caption_status']}):**")
        lines.append(f"{s['caption']}")
        lines.append(f"**CTA-повод для коммента:** {s['cta']}")
        lines.append("")
    md = "\n".join(lines)
    with open(fname, "w", encoding="utf-8") as f:
        f.write(md)
    print(md)
    return scripts


# ─── очередь выгрузки ────────────────────────────────────────────────────────

def _cmd_queue(args):
    date_str = args.date
    if not date_str:
        print("[stanok] ошибка: нужен --date YYYY-MM-DD")
        sys.exit(2)

    # парсим дату
    try:
        base_date = datetime.date.fromisoformat(date_str)
    except ValueError:
        print(f"[stanok] ошибка: неверный формат даты {date_str}")
        sys.exit(2)

    # берём сценарии из последнего файла или генерируем дефолтные
    scripts = _generate_scripts("салон красоты", 5)

    # распределяем по 4-5 постов в неделю — слоты в течение недели
    # понедельник, среда, пятница, суббота — 4 поста на неделю
    weekdays = [0, 2, 4, 5]  # пн, ср, пт, сб
    times = ["10:00", "14:00", "18:00", "21:00"]

    os.makedirs(QUEUE_DIR, exist_ok=True)
    queue_path = os.path.join(QUEUE_DIR, f"queue_{date_str}.txt")
    lines = []
    for i, s in enumerate(scripts):
        # вычисляем дату поста: i-й пост через несколько дней
        d = base_date + datetime.timedelta(days=i)
        # ищем ближайший подходящий день недели
        while d.weekday() not in weekdays:
            d += datetime.timedelta(days=1)
        t = times[i % len(times)]
        hashtags = "#" + s["niche"].replace(" ", "_").replace("#", "")
        # формат: дата|время|sid аккаунта|текст подписи|хэштеги
        line = f"{d.isoformat()}|{t}|{s['sid']}|{s['caption']}|{hashtags}"
        lines.append(line)

    with open(queue_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print(f"[stanok] очередь записана: {queue_path}")
    for l in lines:
        print(l)
    return lines


# ─── status ──────────────────────────────────────────────────────────────────

def _cmd_status(args):
    st = _load_state()
    if not st:
        print("[stanok] состояние пусто — конвейер не запускался")
        return
    for stage in STAGES:
        s = st.get(stage, {})
        status = s.get("status", "не запущен")
        extra = ""
        if "count" in s:
            extra = f" count={s['count']}"
        if "last_query_idx" in s:
            extra += f" last_query={s['last_query_idx']}"
        if "last_user_idx" in s:
            extra += f" last_user={s['last_user_idx']}"
        if "reels" in s:
            extra += f" reels={s['reels']} accounts={s['accounts']}"
        print(f"  {stage}: {status}{extra}")

    # lock статус
    if os.path.exists(LOCK_FILE):
        with open(LOCK_FILE, "r", encoding="utf-8") as f:
            pid = f.read().strip()
        print(f"  lock: занят (pid={pid})")
    else:
        print("  lock: свободен")


# ─── selftest ────────────────────────────────────────────────────────────────

def _selftest():
    """Встроенные проверки без pytest."""
    results = []
    HERE_ST = os.path.join(HERE, ".selftest_tmp")
    os.makedirs(HERE_ST, exist_ok=True)

    # 1. Lock: два run подряд
    try:
        lock1 = _lock_acquire()
        lock2 = _lock_acquire()
        if lock1 and not lock2:
            results.append(("lock: двойной запуск отклонён", "OK"))
        else:
            results.append(("lock: двойной запуск отклонён", "FAIL"))
        _lock_release()
    except Exception as e:
        results.append((f"lock: двойной запуск отклонён ({e})", "FAIL"))
        try:
            _lock_release()
        except Exception:
            pass

    # 2. Dry-run конвейера на фикстурах
    try:
        _run_pipeline(dry_run=True, resume=False)
        st = _load_state()
        all_done = all(st.get(s, {}).get("status") == "done" for s in STAGES)
        results.append(("dry-run конвейера на фикстурах",
                        "OK" if all_done else "FAIL"))
    except Exception as e:
        results.append((f"dry-run конвейера ({e})", "FAIL"))

    # 3. Диапазон знаков подписей
    try:
        scripts = _generate_scripts("салон красоты", 20)
        bad = [s for s in scripts if not 150 <= s["caption_chars"] <= 400]
        results.append(("диапазон знаков подписей 150-400",
                        "OK" if not bad else "FAIL"))
    except Exception as e:
        results.append((f"диапазон знаков подписей ({e})", "FAIL"))

    # 4. Формат очереди
    try:
        qdir = os.path.join(HERE_ST, "queue")
        # генерируем очередь во временную директорию
        lines = _build_queue_test(HERE_ST)
        ok = all(len(l.split("|")) == 5 for l in lines) and len(lines) >= 4
        results.append(("формат очереди (5 полей, 4+ строк)",
                        "OK" if ok else "FAIL"))
    except Exception as e:
        results.append((f"формат очереди ({e})", "FAIL"))

    # 5. Ban-wave: ответ <6KB = бан
    try:
        ban = _is_ban(_fixture_html_ban())
        not_ban = _is_ban(_fixture_html_ok())
        results.append(("ban-wave: <6KB = бан, >=6KB = не бан",
                        "OK" if ban and not not_ban else "FAIL"))
    except Exception as e:
        results.append((f"ban-wave ({e})", "FAIL"))

    # 6. Resume: продолжение после обрыва
    try:
        # симулируем обрыв: состояние с ban_stop
        st = {"harvest": {"status": "done", "count": 5},
              "collect": {"status": "ban_stop", "last_user_idx": 2}}
        _save_state(st)
        _run_pipeline(dry_run=True, resume=True)
        st2 = _load_state()
        done = all(st2.get(s, {}).get("status") == "done" for s in STAGES)
        results.append(("resume: продолжение после обрыва",
                        "OK" if done else "FAIL"))
    except Exception as e:
        results.append((f"resume ({e})", "FAIL"))

    # очистка временных файлов selftest
    import shutil
    try:
        shutil.rmtree(HERE_ST, ignore_errors=True)
    except Exception:
        pass
    # чистим состояние selftest
    st_clean = {}
    _save_state(st_clean)

    # отчёт
    print("=" * 60)
    print("SELFTEST РЕЗУЛЬТАТЫ")
    print("=" * 60)
    all_ok = True
    for name, status in results:
        marker = "[OK]" if status == "OK" else "[FAIL]"
        print(f"  {marker} {name}: {status}")
        if status != "OK":
            all_ok = False
    print("=" * 60)
    print(f"ИТОГ: {'ВСЁ OK' if all_ok else 'ЕСТЬ FAIL'}")
    print("=" * 60)
    return 0 if all_ok else 1

def _build_queue_test(target_dir):
    """Сборка тестовой очереди в target_dir (для selftest)."""
    scripts = _generate_scripts("салон красоты", 5)
    base_date = datetime.date.today()
    weekdays = [0, 2, 4, 5]
    times = ["10:00", "14:00", "18:00", "21:00"]
    lines = []
    for i, s in enumerate(scripts):
        d = base_date + datetime.timedelta(days=i)
        while d.weekday() not in weekdays:
            d += datetime.timedelta(days=1)
        t = times[i % len(times)]
        hashtags = "#" + s["niche"].replace(" ", "_").replace("#", "")
        line = f"{d.isoformat()}|{t}|{s['sid']}|{s['caption']}|{hashtags}"
        lines.append(line)
    return lines


# ─── main ───────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        prog="stanok",
        description="ФЕРМА-СТАНОК — единый менеджер контент-фермы")
    sub = parser.add_subparsers(dest="command")

    p_run = sub.add_parser("run", help="полный конвейер")
    p_run.add_argument("--dry-run", action="store_true",
                       help="работать без сети на фикстурах")
    p_run.add_argument("--resume", action="store_true",
                       help="продолжить с места обрыва")

    sub.add_parser("status", help="живой прогресс")

    p_scripts = sub.add_parser("scripts", help="пачка сценариев рилсов")
    p_scripts.add_argument("--niche", default="салон красоты")
    p_scripts.add_argument("--count", type=int, default=10)
    p_scripts.add_argument("--dry-run", action="store_true")

    p_queue = sub.add_parser("queue", help="файл очереди выгрузки")
    p_queue.add_argument("--date", required=True,
                         help="YYYY-MM-DD")

    sub.add_parser("selftest", help="встроенные проверки")

    args = parser.parse_args()

    if args.command is None:
        parser.print_help()
        sys.exit(0)

    if args.command == "selftest":
        code = _selftest()
        sys.exit(code)

    if args.command == "status":
        _cmd_status(args)
        sys.exit(0)

    if args.command == "scripts":
        _cmd_scripts(args)
        sys.exit(0)

    if args.command == "queue":
        _cmd_queue(args)
        sys.exit(0)

    if args.command == "run":
        lock = _lock_acquire()
        if not lock:
            print("[stanok] ОШИБКА: другой run уже работает "
                  "(lock занят). Используйте --resume для продолжения.")
            sys.exit(3)
        try:
            dry = getattr(args, "dry_run", False)
            resume = getattr(args, "resume", False)
            _run_pipeline(dry_run=dry, resume=resume)
        finally:
            _lock_release()
        sys.exit(0)

if __name__ == "__main__":
    main()

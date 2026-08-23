"""MARATHON-10: десять сложнейших долговыполнимых сценариев против живого
GORD (127.0.0.1:64700). Стресс + нагрузкоустойчивость на полную.

Сценарии:
  1  code-forge     написать проект+тесты и сам их починить (долгий loop)
  2  web-deep       веб-расследование канала через search+web_extract
  3  fanout-6       delegate_parallel: 6 чанков анализа кода
  4  big-context    прочитать два больших файла, арх. разбор + каверзный вопрос
  5  selfextend     GORD добавляет себе новый скилл сам
  6  memory-drill   5 фактов последовательно -> контрольный вопрос
  7  stop-storm     3 цикла «задача -> Stop» + проверка восстановления
  8  marathon-audit аудит проекта целиком с отчётом в файл
  9  creative-long  полный лендинг одним файлом (~длинный контент)
  10 model-hop      переключение модели на лету + пинг (финальная фаза)

Отчёт: docs/stress/run-4/REPORT.md + transcripts + RESULT.json
Запуск:  python scripts/stress/marathon_10.py [--quick]
"""
from __future__ import annotations

import json
import sys
import time
from datetime import datetime
from pathlib import Path

import urllib.request

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[2]
BASE = "http://127.0.0.1:64700"
OUT = ROOT / "docs" / "stress" / "run-4"
OUT.mkdir(parents=True, exist_ok=True)

_tok_f = ROOT / ".waku" / "gui.token"
TOK = _tok_f.read_text(encoding="utf-8").strip() if _tok_f.exists() else ""

QUICK = "--quick" in sys.argv
SCALE = 0.35 if QUICK else 1.0


def api(path: str, body: dict | None = None, timeout: int = 60) -> dict:
    sep = "&" if "?" in path else "?"
    req = urllib.request.Request(
        BASE + path + sep + "t=" + TOK,
        data=json.dumps(body or {}).encode() if body is not None else None,
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def new_sid(tag: str) -> str:
    return f"m10-{tag}-{datetime.now():%H%M%S}"


def post_and_wait(sid: str, text: str, deadline_s: float, log: list) -> tuple[bool, float]:
    """Отправить сообщение и ждать конца хода (busy ушёл И появился ответ).
    Возвращает (ok, секунд)."""
    t0 = time.monotonic()
    try:
        api("/api/chat", {"sid": sid, "text": text})
    except Exception as exc:
        log.append(f"POST fail: {exc}")
        return False, 0.0
    baseline = len(api(f"/api/history?sid={sid}").get("rows", []))
    while time.monotonic() - t0 < deadline_s:
        time.sleep(10)
        try:
            st = api("/api/state")
            busy = bool(st.get("busy_sessions", {}).get(sid))
            rows = api(f"/api/history?sid={sid}").get("rows", [])
        except Exception as exc:
            log.append(f"poll fail: {exc}")
            continue
        if not busy and len(rows) > baseline:
            # последняя строка — ассистентский ответ?
            if any(r["role"] == "assistant" for r in rows[-1:]):
                return True, time.monotonic() - t0
    return False, time.monotonic() - t0


def transcript(sid: str) -> str:
    try:
        rows = api(f"/api/history?sid={sid}").get("rows", [])
    except Exception as exc:
        return f"(history недоступна: {exc})"
    out = []
    for r in rows:
        who = "USER" if r["role"] == "user" else "GORD"
        out.append(f"[{who}] {r['content']}\n")
    return "\n".join(out)


RESULTS: list[dict] = []


def record(name: str, ok: bool, secs: float, detail: str, sid: str = ""):
    RESULTS.append({"name": name, "ok": ok, "secs": round(secs), "detail": detail[:400],
                    "sid": sid})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {secs:.0f}s — {detail}", flush=True)


# ------------------------------------------------------------------ задачи

def t_code_forge():
    sid = new_sid("forge")
    d = int((25 * 60) * SCALE)
    task = ("Создай в новой папке dev/forge_game полноценную CLI-игру «Быки и коровы» "
            "на Python: модуль game.py с логикой, cli.py с интерфейсом, тесты test_game.py "
            "(минимум 8 pytest-тестов на логику: угадывание, дубликаты, длину, историю). "
            "Запусти тесты сам, починись до полного зелёного. Финал: одна строка — "
            "сколько тестов прошло.")
    ok, secs = post_and_wait(sid, task, d, (log := []))
    txt = transcript(sid) if ok else ""
    good = ok and ("8" in txt or "9" in txt or "pass" in txt.lower()) 
    record("code-forge", bool(good), secs, "тесты зелёные" if good else f"log:{log[-1:]}", sid)


def t_web_deep():
    sid = new_sid("webd")
    d = int((18 * 60) * SCALE)
    task = ("Расследование: YouTube-канал @syomaboss (https://www.youtube.com/@syomaboss) "
            "и связанный Telegram @admgiftsider. Кто автор, что продаёт, цены, признаки "
            "скама/надёжности. Используй search_web с разными запросами И web_extract "
            "на канал и телеграм. Ответ строго: ПОДТВЕРЖДЕНО / НЕ ПОДТВЕРЖДЕНО / НЕ УДАЛОСЬ "
            "ПРОВЕРИТЬ — по каждому пункту, с ссылками.")
    ok, secs = post_and_wait(sid, task, d, (log := []))
    txt = transcript(sid) if ok else ""
    good = ok and "ПОДТВЕРЖД" in txt and "web_extract" not in txt.split("[GORD]")[-1][:100]
    record("web-deep", bool(good), secs,
           "формат соблюдён" if good else f"log:{log[-1:]} | tail:{txt[-160:]!r}", sid)


def t_fanout():
    sid = new_sid("fan")
    d = int((22 * 60) * SCALE)
    root = str(ROOT)
    task = (f"Используй delegate_parallel РОВНО с 6 задачами (role=explore): проанализировать "
            f"папки {root}\\waku\\tools, \\waku\\memory, \\waku\\ops, \\waku\\loop, "
            f"\\waku\\gui, \\waku\\gateway. По каждой: топ-3 риска качества кода одной строкой. "
            f"Финал: 6 строк [папка] риски.")
    ok, secs = post_and_wait(sid, task, d, (log := []))
    txt = transcript(sid) if ok else ""
    good = ok and txt.count("delegate_parallel") >= 1 and ("[waku" in txt or "tools" in txt)
    record("fanout-6", bool(good), secs, "fan-out отработал" if good else f"log:{log[-1:]}", sid)


def t_big_context():
    sid = new_sid("ctx")
    d = int((20 * 60) * SCALE)
    task = (f"Прочитай ЦЕЛИКОМ два файла: {ROOT}\\waku\\loop\\agent.py и "
            f"{ROOT}\\waku\\gui\\server.py. Объясни в 5 предложениях, как устроен один ход "
            f"(turn). Затем точный ответ: что произойдёт, если пользователь нажмёт Стоп ВОРЕМЯ "
            f"консолидации памяти после хода? Называй конкретные функции.")
    ok, secs = post_and_wait(sid, task, d, (log := []))
    txt = transcript(sid) if ok else ""
    good = ok and ("consolidat" in txt.lower() or "консолид" in txt.lower())
    record("big-context", bool(good), secs, "ответ по существу" if good else f"log:{log[-1:]}", sid)


def t_selfextend():
    sid = new_sid("selfx")
    d = int((15 * 60) * SCALE)
    task = ("Расширь себя: создай файл skills/tg-cold-outreach/SKILL.md — навык холодной "
            "рассылки в Telegram: лимиты (FloodWait>600с = стоп), прогрев аккаунта, бан-ворды, "
            "шаблон первого сообщения. Формат как у skills/web-research/SKILL.md (frontmatter "
            "name/description). Затем проверь context_status и скажи, подхватился ли навык.")
    ok, secs = post_and_wait(sid, task, d, (log := []))
    created = (ROOT / "skills" / "tg-cold-outreach" / "SKILL.md").exists()
    record("selfextend", bool(ok and created), secs,
           "скилл создан" if created else f"файла нет, log:{log[-1:]}", sid)


def t_memory_drill():
    sid = new_sid("mem")
    facts = [
        "Запомни: мой племянник Артём родился 14 марта 2019 года.",
        "Ещё факт: наш партнёр по ресейлу — компания ЛунаТрейд, менеджер Ольга, отвечает по вечерам.",
        "Правило работы: любые отчеты по рассылкам присылать не раньше 10 утра по Уфе.",
        "Факт: сервер перепродажи стоит в Франкфурте, логин deploy@lunatrade, пароль писать НЕ надо нигде.",
        "И последнее: я предпочитаю короткие ответы без таблиц.",
    ]
    t0 = time.monotonic()
    log = []
    for i, f in enumerate(facts, 1):
        ok, secs = post_and_wait(sid, f, 6 * 60 * SCALE, log)
        if not ok:
            record("memory-drill", False, time.monotonic() - t0, f"факт {i} не лёг, log:{log[-1:]}", sid)
            return
    q_ok, q_secs = post_and_wait(
        sid, "Кто менеджер ЛунаТрейд и когда можно присылать отчёты по рассылкам?",
        6 * 60 * SCALE, log)
    txt = transcript(sid) if q_ok else ""
    good = q_ok and "Ольга" in txt and "10" in txt
    record("memory-drill", bool(good), time.monotonic() - t0,
           "факты вспомнены" if good else f"log:{log[-1:]} tail:{txt[-140:]!r}", sid)


def t_stop_storm():
    sid = new_sid("storm")
    t0 = time.monotonic()
    heavy = ("Посчитай и запиши в файл dev/storm_calc.txt сумму всех простых чисел до 300000, "
             "методом перебора с file_write результата, подробно комментируя шаги.")
    log, stops_ok = [], 0
    for i in range(3):
        try:
            api("/api/chat", {"sid": sid, "text": heavy})
        except Exception as exc:
            log.append(f"post fail {i}: {exc}")
            continue
        time.sleep(18)
        r = api("/api/stop", {"sid": sid})
        freed = None
        for _ in range(24):  # 24*1.5с = 36с на освобождение
            time.sleep(1.5)
            st = api("/api/state")
            if not st.get("busy_sessions", {}).get(sid):
                freed = True
                break
        if freed:
            stops_ok += 1
        else:
            log.append(f"цикл {i}: busy не освободился за 36с")
    ok_ping, ping_secs = post_and_wait(sid, "Стоп-тест окончен. Ответь одним словом: живой?", 8 * 60, log)
    record("stop-storm", stops_ok == 3 and ok_ping, time.monotonic() - t0,
           f"{stops_ok}/3 stop'ов мгновенны, ping={'ok' if ok_ping else 'fail'}, log:{log[-1:]}", sid)


def t_marathon_audit():
    sid = new_sid("audit")
    target = r"C:\Users\1-PC\Desktop\ИИ\autopost"
    d = int((28 * 60) * SCALE)
    task = (f"Полный аудит безопасности проекта {target}: ключи в коде/.env/git-истории, "
            f"опасные вызовы (shell=True, eval), зависимости без фиксации версий. "
            f"Отчёт запиши в {ROOT}\\dev\\audit_autopost.md (разделы: критично/внимание/ок), "
            f"в чат — только 3 главные находки одной строкой каждая.")
    ok, secs = post_and_wait(sid, task, d, (log := []))
    report = (ROOT / "dev" / "audit_autopost.md").exists()
    record("marathon-audit", bool(ok and report), secs,
           "отчёт записан" if report else f"log:{log[-1:]}", sid)


def t_creative_long():
    sid = new_sid("land")
    d = int((20 * 60) * SCALE)
    task = ("Напиши ПОЛНЫЙ одностраничный лендинг для SaaS InboxPulse (холодные B2B-рассылки "
            "под РФ): тёмная тема, персиковый акцент #f0a878, секции hero/проблема/как работает/"
            "тарифы(3)/FAQ(5)/CTA, вся копирайт-русская, без lorem ipsum. Один файл "
            "dev/landing_pulse.html. Не сокращай тексты секций.")
    ok, secs = post_and_wait(sid, task, d, (log := []))
    f = ROOT / "dev" / "landing_pulse.html"
    size = f.stat().st_size if f.exists() else 0
    record("creative-long", bool(ok and size > 6000), secs,
           f"лендинг {size} байт" if size else f"log:{log[-1:]}", sid)


def t_model_hop():
    sid = new_sid("hop")
    t0 = time.monotonic()
    log = []
    st = api("/api/state")
    prov, small = st.get("provider"), st.get("small_model", "")
    alt = "qwen-turbo" if "deepseek" in small else "deepseek-v4-flash"
    ok1 = api("/api/model", {"provider": prov, "model": st.get("model"), "small": alt})
    ping1, s1 = post_and_wait(sid, "Ответь одним словом: пинг", 6 * 60, log)
    ok2 = api("/api/model", {"provider": prov, "model": st.get("model"), "small": small})
    ping2, s2 = post_and_wait(sid, "Ещё раз: пинг", 6 * 60, log)
    record("model-hop", bool(ok1.get("ok") and ok2.get("ok") and ping1 and ping2),
           time.monotonic() - t0, f"switch->{alt} ok, обе эхо {'ok' if ping1 and ping2 else 'fail'}, log:{log[-1:]}", sid)


# ------------------------------------------------------------------ runner

ALL = [t_code_forge, t_web_deep, t_fanout, t_big_context, t_selfextend,
       t_stop_storm, t_marathon_audit, t_creative_long, t_memory_drill]


def main():
    started = time.monotonic()
    print(f"MARATHON-10 start {datetime.now():%H:%M:%S}, quick={QUICK}", flush=True)
    threads = []
    import threading
    for fn in ALL:
        th = threading.Thread(target=fn, daemon=True)
        th.start()
        threads.append(th)
        print(f"  launched {fn.__name__}", flush=True)
        time.sleep(15)  # стаггер старта — честная нагрузка, не залп
    for th in threads:
        th.join(timeout=(50 * 60) * SCALE)
    print("all scenarios joined, running model-hop...", flush=True)
    t_model_hop()

    passed = sum(1 for r in RESULTS if r["ok"])
    total_secs = time.monotonic() - started
    lines = ["# MARATHON-10 REPORT", "",
             f"Дата: {datetime.now():%Y-%m-%d %H:%M}, режим: {'QUICK' if QUICK else 'FULL'}, "
             f"общее время: {total_secs/60:.0f} мин, итог: {passed}/{len(RESULTS)} PASS", ""]
    for r in RESULTS:
        lines.append(f"- [{'PASS' if r['ok'] else 'FAIL'}] {r['name']} ({r['secs']}s) — {r['detail']}")
    lines.append("")
    rep = "\n".join(lines)
    (OUT / "REPORT.md").write_text(rep, encoding="utf-8")
    (OUT / "RESULT.json").write_text(json.dumps(RESULTS, ensure_ascii=False, indent=2), encoding="utf-8")
    for r in RESULTS:
        sid = r.get("sid")
        if sid:
            try:
                (OUT / f"{r['name']}.transcript.txt").write_text(transcript(sid), encoding="utf-8")
            except Exception:
                pass
    print(rep, flush=True)
    print(f"DONE {passed}/{len(RESULTS)} in {total_secs/60:.1f} min", flush=True)


if __name__ == "__main__":
    main()

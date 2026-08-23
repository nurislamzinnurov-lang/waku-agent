"""Stress-test driver: 5 GORD audit chats, each auditing ALL projects with a
different method. Creates sessions, posts tasks, then polls until all done
(or timeout), saving each chat's transcript to stress_report/."""

import json
import time
from pathlib import Path

import urllib.request

PORT = 64700
BASE = f"http://127.0.0.1:{PORT}"
OUT = Path(__file__).parent / "stress_report"
OUT.mkdir(exist_ok=True)

PROJECTS = [
    r"C:\Users\1-PC\Desktop\ИИ\waku-agent",
    r"C:\Users\1-PC\Desktop\PROJECT",
    r"C:\Users\1-PC\Desktop\ИИ\autopost",
    r"C:\Users\1-PC\Desktop\INSTAGRAM_AUTOPOST",
    r"C:\Users\1-PC\Desktop\traffic-machine",
    r"C:\Users\1-PC\Desktop\ИИ\assistant",
    r"C:\Users\1-PC\Desktop\ИИ\b2b_cards",
    r"C:\Users\1-PC\Desktop\TG_CRM",
]

TASKS = {
    "audit-security": (
        "Стресс-тест. Твой метод аудита: БЕЗОПАСНОСТЬ. Проверь ВСЕ 8 проектов: "
        + "; ".join(PROJECTS)
        + ". Ищи: случайно закоммиченные ключи/токены/пароли (API_KEY, token, secret, password в коде и конфигах), "
        "открытые .env с реальными ключами, утечки в git-логах, опасный код (eval, subprocess с shell=True, "
        "алгоритмы шифрования руками, SQL-инъекции в f-string). Метод работы: для каждого проекта — grep_search по паттернам ключей, "
        "проверка .env/.gitignore, при наличии git — git log --oneline -10 и grep по diff. Итог: по 1-2 главные находки на проект, "
        "одной строкой каждая. Не углубляйся дальше первой находки в проекте. Потом сводка: топ-5 уязвимостей в целом. Весь аудит — максимум 12 тулов, потом сразу ответ."
    ),
    "audit-performance": (
        "Стресс-тест. Твой метод аудита: ПРОИЗВОДИТЕЛЬНОСТЬ И ЗАВИСИМОСТИ. Проверь ВСЕ 8 проектов: "
        + "; ".join(PROJECTS)
        + ". Ищи: модули, которые не компилируются (попробуй python -m py_compile для каждого .py — но не более 3 файлов на проект), "
        "битые импорты, грубые циклы/слепые sleep, огромные файлы (>300KB), раздутые логи, дубли зависимостей, отсутствие кэша. "
        "Метод: run_command с py_compile, list/размеры файлов через run_command (powershell Get-ChildItem), чтение pyproject/requirements. "
        "Итог: по 1 находке на проект одной строкой + сводка топ-3 бутылочных горлышка. Максимум 12 тулов."
    ),
    "audit-architecture": (
        "Стресс-тест. Твой метод аудита: АРХИТЕКТУРА И МЁРТВЫЙ КОД. Проверь ВСЕ 8 проектов: "
        + "; ".join(PROJECTS)
        + ". Ищи: TODO/FIXME/HACK (grep_search), неиспользуемые функции и импорты, дублирующиеся блоки, рассинхрон документации "
        "(README/CLAUDE.md не совпадает с реальным кодом: упомянутые модули, которых нет), асимметричные структуры папок, "
        "устаревшие скрипты в корне. Метод: grep_search TODO, чтение README/CLAUDE.md (первые 40 строк), glob_search структуры, "
        "grep неиспользуемых имён. Итог: по 1-2 находки на проект одной строкой + сводка из трёх главных архитектурных долгов. "
        "Максимум 12 тулов."
    ),
    "audit-infra": (
        "Стресс-тест. Твой метод аудита: СТАБИЛЬНОСТЬ ЗАПУСКА И ИНФРАСТРУКТУРА. Проверь ВСЕ 8 проектов: "
        + "; ".join(PROJECTS)
        + ". Ищи: проблемы в скриптах запуска (.bat/.cmd/.ps1: кодировка cp866 vs utf-8, chcp 65001, битые пути, отсутствие проверок), "
        "конфиги портов/хостов, err-логи с ошибками (прочитай *.log если есть), файловые блокировки (state.db-wal/-shm без владельца), "
        "зависающие фоновые процессы, отсутствие таймаутов. Метод: чтение каждого .bat (file_read), list_dir логов, grep по err-логам. "
        "Итог: по 1 находке на проект + сводка: какие проекты запустятся, а какие сломаются. Максимум 12 тулов."
    ),
    "audit-data": (
        "Стресс-тест. Твой метод аудита: ДАННЫЕ И ДОЛГОЛЕТИЕ. Проверь ВСЕ 8 проектов: "
        + "; ".join(PROJECTS)
        + ". Ищи: раздутые базы (state.db и пр. >10MB), мусор после тестов (tmp/, cache/, __pycache__ в репо, *.log в репо), "
        "дублирующиеся копии данных, потерянные артефакты (старые .db, session_titles.json, странные файлы в корнях), "
        "чувствительные данные на диске, отсутствие бекапов для баз. Метод: run_command с замером размеров больших файлов "
        "(powershell: Get-ChildItem -Recurse | Sort Size -Desc | Select -First 10), список каталогов через list_dir. "
        "Итог: по 1 находке на проект + сводка: сколько места забирают данные и что чистить. Максимум 12 тулов."
    ),
}


def api(path: str, body: dict | None = None, ok_check: bool = True) -> dict:
    tok_f = Path(__file__).resolve().parents[2] / ".waku" / "gui.token"
    tok = tok_f.read_text(encoding="utf-8").strip() if tok_f.exists() else ""
    sep = "&" if "?" in path else "?"
    req = urllib.request.Request(BASE + path + sep + "t=" + tok,
                                 data=json.dumps(body or {}).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        out = json.loads(r.read().decode())
    if ok_check and isinstance(out, dict) and out.get("ok") is False:
        raise RuntimeError(f"{path} -> {out}")
    return out


def main():
    log = []
    sids = {}
    for name, task in TASKS.items():
        sid = api("/api/session", {"action": "new"}).get("session")
        sids[name] = sid
        log.append(f"{name}: session {sid} created")
        api("/api/chat", {"sid": sid, "text": task})
        log.append(f"{name}: task posted at {time.strftime('%H:%M:%S')}")
        time.sleep(2)  # let each turn start its own thread

    log.append("ALL POSTED — polling…")
    deadline = time.time() + 30 * 60  # 30 min max
    done_prev = ""
    while time.time() < deadline:
        time.sleep(25)
        try:
            st = api("/api/state")
        except Exception as e:
            log.append(f"poll error: {e}")
            continue
        busy = st.get("busy_sessions") or {}
        sessions = {s["id"]: s for s in st.get("sessions", [])}
        cur = []
        for name, sid in sids.items():
            s = sessions.get(sid)
            if s:
                cur.append(f"{name}={s.get('count', 0)}")
        status = " | ".join(cur)
        if status != done_prev:
            log.append(f"[{time.strftime('%H:%M:%S')}] busy={len(busy)} {status}")
            done_prev = status
        if not any(busy.values()):  # sid keys may stay with False after turns finish
            log.append("ALL IDLE — collecting reports…")
            break

    for name, sid in sids.items():
        try:
            h = api(f"/api/history?sid={sid}")
            rows = h.get("rows", [])
            with open(OUT / f"{name}.md", "w", encoding="utf-8") as f:
                f.write(f"# {name} (session {sid})\n\n")
                for row in rows:
                    f.write(f"## {row.get('role', '?')} · {str(row.get('when', ''))[:19]}\n")
                    f.write(str(row.get("content", "")) + "\n\n")
            log.append(f"{name}: saved {len(rows)} rows")
        except Exception as e:
            log.append(f"{name}: history failed: {e}")

    with open(OUT / "driver.log", "w", encoding="utf-8") as f:
        f.write("\n".join(log))
    print("\n".join(log))


if __name__ == "__main__":
    main()
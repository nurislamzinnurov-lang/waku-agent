"""GAUNTLET: цикл самопрокачки GORD по мотивам реальных задач юзера.

Механика (идея юзера, 24.08.2026):
  берём задачи из истории его сессий -> усложняем x2/x3 -> прогон против живого
  GORD (GUI API) -> детерминированная проверка результата -> журнал метрик ->
  лестница сложности (3 PASS подряд на уровне = уровень вверх) ->
  цель: 1000 чистых (PASS) сессий накопительно.

Хаос-режим (--chaos P): с вероятностью P% в середине хода прилетает Стоп,
проверяется освобождение, затем «Продолжи» — тест восстановления контекста.

Запуск:
  python scripts/stress/gauntlet.py --status
  python scripts/stress/gauntlet.py --batch 6 --parallel 3 [--chaos 20] [--level N] [--seed S]
  python scripts/stress/gauntlet.py --batch 4 --ensure   # поднять GUI, если лежит

Артефакты: docs/stress/gauntlet/{state.json,journal.jsonl,failures/}
Результаты сессий: waku_workspace/gauntlet/<sid>/
"""
from __future__ import annotations

import argparse
import json
import random
import re
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import datetime
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).parent))
from gauntlet_bank import BANK, checks_for, prompt_for  # noqa: E402

BASE = "http://127.0.0.1:64700"
OUT = ROOT / "docs" / "stress" / "gauntlet"
FAIL_DIR = OUT / "failures"
ART = ROOT / "waku_workspace" / "gauntlet"
STATE_F = OUT / "state.json"
JOURNAL_F = OUT / "journal.jsonl"
PENDING_F = OUT / "pending.json"
CLEAN_GOAL = 1000
LEVEL_DEADLINE = {1: 900, 2: 1500, 3: 2100}
LOCK = threading.Lock()


def tok() -> str:
    f = ROOT / ".waku" / "gui.token"
    return f.read_text(encoding="utf-8").strip() if f.exists() else ""


def api(path: str, body: dict | None = None, timeout: int = 60) -> dict:
    t = tok()
    sep = "&" if "?" in path else "?"
    req = urllib.request.Request(
        BASE + path + sep + "t=" + t,
        data=json.dumps(body or {}).encode() if body is not None else None,
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def healthy() -> bool:
    try:
        return bool(api("/api/health", timeout=5).get("ok"))
    except Exception:
        return False


def ensure_gui() -> bool:
    if healthy():
        return True
    print("[gauntlet] GUI не отвечает, поднимаю gord-restart.bat ...", flush=True)
    bat = ROOT / "gord-restart.bat"
    if not bat.exists():
        print("[gauntlet] нет gord-restart.bat — подними GUI вручную")
        return False
    subprocess.Popen(["cmd", "/c", str(bat)], cwd=str(ROOT),
                     creationflags=subprocess.CREATE_NO_WINDOW)
    for _ in range(40):
        time.sleep(5)
        if healthy():
            print("[gauntlet] GUI поднялся", flush=True)
            return True
    print("[gauntlet] GUI так и не поднялся за 200с")
    return False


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


def final_answer(sid: str) -> str:
    try:
        rows = api(f"/api/history?sid={sid}").get("rows", [])
    except Exception:
        return ""
    for r in reversed(rows):
        if r["role"] == "assistant":
            return r.get("content") or ""
    return ""


# ------------------------------------------------------------------ judge

def run_checks(task: dict, level: int, sid: str) -> tuple[bool, list[str]]:
    problems: list[str] = []
    ws = ART / sid
    txt = transcript(sid)
    fin = final_answer(sid)

    def check(c: dict):
        kind = c["type"]
        if kind == "file_exists":
            if not (ws / c["rel"]).exists():
                problems.append(f"нет файла {c['rel']}")
        elif kind == "file_min_size":
            p = ws / c["rel"]
            size = p.stat().st_size if p.exists() else 0
            if size < c["size"]:
                problems.append(f"{c['rel']} слишком мал ({size} < {c['size']})")
        elif kind == "file_regex":
            p = ws / c["rel"]
            if not p.exists():
                problems.append(f"regex: нет файла {c['rel']}")
                return
            blob = ""
            if p.is_dir():
                for f in sorted(p.rglob("*")):
                    if f.is_file():
                        try:
                            blob += f.read_text(encoding="utf-8", errors="replace")
                        except Exception:
                            pass
            else:
                blob = p.read_text(encoding="utf-8", errors="replace")
            if not re.search(c["pattern"], blob):
                problems.append(f"regex не найден в {c['rel']}: {c['pattern'][:60]}")
        elif kind == "transcript_any":
            if not any(s.lower() in txt.lower() for s in c["any"]):
                problems.append(f"в транскрипте нет следа: {c['any']}")
        elif kind == "final_min_chars":
            if len(fin.strip()) < c["n"]:
                problems.append(f"финальный ответ короче {c['n']} символов")

    for c in checks_for(task, level):
        check(c)
    if len(fin.strip()) < 30:
        problems.append("финальный ответ пустой/слишком короткий")
    return (not problems), problems


# ------------------------------------------------------------------ runner

def post_and_wait(sid: str, text: str, deadline_s: float,
                  chaos_p: float = 0.0) -> tuple[bool, float, str]:
    """Отправить задачу и ждать конца хода. chaos_p% -> Стоп в середине + продолжи."""
    t0 = time.monotonic()
    try:
        api("/api/chat", {"sid": sid, "text": text})
    except Exception as exc:
        return False, 0.0, f"POST fail: {exc}"
    baseline = len(api(f"/api/history?sid={sid}").get("rows", []))
    chaos_done = False
    while time.monotonic() - t0 < deadline_s:
        time.sleep(8)
        try:
            st = api("/api/state")
            busy = bool(st.get("busy_sessions", {}).get(sid))
            rows = api(f"/api/history?sid={sid}").get("rows", [])
        except Exception as exc:
            continue
        if busy and not chaos_done and chaos_p > 0 and random.random() * 100 < chaos_p \
                and time.monotonic() - t0 > 60:
            chaos_done = True
            time.sleep(random.randint(45, 90))
            try:
                api("/api/stop", {"sid": sid})
            except Exception:
                pass
            freed = False
            for _ in range(28):
                time.sleep(1.5)
                if not api("/api/state").get("busy_sessions", {}).get(sid):
                    freed = True
                    break
            note = "stop-freed" if freed else "stop-STUCK"
            print(f"  [chaos] {sid}: {note}", flush=True)
            if not freed:
                return False, time.monotonic() - t0, "chaos: busy не освободился после Stop"
            api("/api/chat", {"sid": sid, "text":
                "Продолжи выполнение ЗАДАЧИ ИЗ ЭТОГО ДИАЛОГА (она выше в истории чата). "
                "Не бери задачи из других сессий или памяти."})
            deadline_s += 300
            continue
        if not busy and len(rows) > baseline:
            if any(r["role"] == "assistant" for r in rows[-1:]):
                return True, time.monotonic() - t0, ("chaos-survived" if chaos_done else "")
    return False, time.monotonic() - t0, "таймаут хода"


def apply_result(st: dict, r: dict):
    """Одно правило для absorb и для реплея журнала."""
    st["total_done"] += 1
    used_key = f"{r['task']}-L{r['level']}"
    st["used"][used_key] = st["used"].get(used_key, 0) + 1
    if r["ok"]:
        st["total_pass"] += 1
        st["current_streak"] += 1
        st["streak_at_level"] += 1
        st["best_streak"] = max(st["best_streak"], st["current_streak"])
        if st["streak_at_level"] >= 3 and st["level"] < 3:
            st["level"] += 1
            st["streak_at_level"] = 0
    else:
        st["current_streak"] = 0
        st["streak_at_level"] = 0


def state_from_journal() -> dict:
    """Истина — журнал: убитый процесс больше не теряет статистику."""
    st = {"level": 1, "streak_at_level": 0, "total_done": 0, "total_pass": 0,
          "current_streak": 0, "best_streak": 0, "used": {},
          "clean_target": CLEAN_GOAL}
    if not JOURNAL_F.exists():
        return st
    rows = []
    for ln in JOURNAL_F.read_text(encoding="utf-8").splitlines():
        ln = ln.strip()
        if ln:
            try:
                rows.append(json.loads(ln))
            except Exception:
                pass
    rows.sort(key=lambda r: r.get("ts", ""))
    for r in rows:
        apply_result(st, r)
    return st


def load_state() -> dict:
    st = state_from_journal()
    save_state(st)
    return st


def save_state(st: dict):
    OUT.mkdir(parents=True, exist_ok=True)
    STATE_F.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")


def journal_append(entry: dict):
    OUT.mkdir(parents=True, exist_ok=True)
    with JOURNAL_F.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": datetime.now().isoformat(timespec="seconds"),
                            **entry}, ensure_ascii=False) + "\n")


def pending_load() -> list[dict]:
    if PENDING_F.exists():
        try:
            return json.loads(PENDING_F.read_text(encoding="utf-8"))
        except Exception:
            return []
    return []


def pending_save(items: list[dict]):
    OUT.mkdir(parents=True, exist_ok=True)
    PENDING_F.write_text(json.dumps(items, ensure_ascii=False, indent=2),
                         encoding="utf-8")


def pick_task(st: dict, rng: random.Random, level: int | None) -> dict:
    lvl = level or st["level"]
    pool = [t for t in BANK if t.get("min_level", 1) <= lvl]
    used = st.setdefault("used", {})
    key = lambda t: used.get(f"{t['id']}-L{lvl}", 0)
    rng.shuffle(pool)
    pool.sort(key=key)
    return pool[0]


def run_one(idx: int, task: dict, level: int, chaos_p: float, results: list):
    ts = datetime.now().strftime("%H%M%S")
    sid = f"gt-{task['id']}-L{level}-{ts}-{idx}"
    ws_abs = ART / sid
    ws_abs.mkdir(parents=True, exist_ok=True)
    (ws_abs / "_sandbox.txt").write_text(
        "Работа в этой сессии ещё не выполнялась. Папка пуста и ждёт артефакты задачи.",
        encoding="utf-8")
    with LOCK:
        pend = pending_load()
        pend.append({"sid": sid, "task": task["id"], "level": level})
        pending_save(pend)
    text = prompt_for(task, level, str(ws_abs))
    ok_turn, secs, turn_note = post_and_wait(sid, text, LEVEL_DEADLINE[level], chaos_p)
    ok, problems = (False, ["ход не завершился: " + turn_note])
    if ok_turn:
        ok, problems = run_checks(task, level, sid)
    verdict = "PASS" if ok else "FAIL"
    detail = "; ".join(problems[:4]) or turn_note or "ок"
    entry = {"task": task["id"], "level": level, "ok": ok, "secs": round(secs),
             "sid": sid, "detail": detail[:300]}
    with LOCK:
        results.append(entry)
        journal_append(entry)
        pend = [p for p in pending_load() if p["sid"] != sid]
        pending_save(pend)
    print(f"[{verdict}] #{idx} {task['id']} L{level} ({secs:.0f}s) — {detail[:160]}", flush=True)
    if not ok:
        FAIL_DIR.mkdir(parents=True, exist_ok=True)
        rep = (f"# FAIL {task['id']} L{level} @ {datetime.now():%Y-%m-%d %H:%M}\n\n"
               f"- sid: {sid}\n- секунд: {secs:.0f}\n- вердикт: {detail}\n\n"
               f"## Транскрипт\n\n```\n{transcript(sid)[:20000]}\n```\n")
        (FAIL_DIR / f"{datetime.now():%m%d-%H%M%S}-{task['id']}-L{level}.md").write_text(
            rep, encoding="utf-8")


def absorb(results: list, st: dict):
    """Обновить лестницу сложности по итогам батча (журнал пишет run_one сразу)."""
    for r in results:
        prev_level = st["level"]
        apply_result(st, r)
        if st["level"] > prev_level:
            print(f"[ladder] уровень повышен до L{st['level']} "
                  f"(3 подряд на предыдущем)", flush=True)
    save_state(st)


def cmd_status():
    st = load_state()
    n = len(BANK) * 3
    print(f"Уровень: L{st['level']} (стрик на уровне {st['streak_at_level']}/3)")
    print(f"Всего сессий: {st['total_done']}, чистых PASS: {st['total_pass']} "
          f"({100 * st['total_pass'] / max(1, st['total_done']):.0f}%)")
    print(f"Текущий стрик: {st['current_streak']}, лучший: {st['best_streak']}")
    pct = 100 * st["total_pass"] / CLEAN_GOAL
    bar = "#" * int(pct // 2.5) or "."
    print(f"Прогресс до {CLEAN_GOAL} чистых: [{bar}] {pct:.1f}%")
    print(f"Банк: {len(BANK)} задач x 3 уровня = {n} уникальных сценариев")
    if JOURNAL_F.exists():
        lines = JOURNAL_F.read_text(encoding="utf-8").strip().splitlines()
        for ln in lines[-10:]:
            r = json.loads(ln)
            mark = "PASS" if r["ok"] else "FAIL"
            print(f"  [{mark}] {r['ts'][5:16]} {r['task']} L{r['level']} "
                  f"{r.get('secs', '?')}s")


def main():
    ap = argparse.ArgumentParser(description="GAUNTLET self-improvement loop")
    ap.add_argument("--batch", type=int, default=6)
    ap.add_argument("--parallel", type=int, default=3)
    ap.add_argument("--chaos", type=float, default=0.0, help="%% сессий со Стопом в середине")
    ap.add_argument("--level", type=int, choices=[1, 2, 3], default=None)
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--ensure", action="store_true", help="поднять GUI если лежит")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--task", default=None,
                    help="ретрай задач по id, можно списком через запятую")
    ap.add_argument("--resume", action="store_true",
                    help="докатить недоделанные сессии из pending.json")
    args = ap.parse_args()

    if args.status:
        cmd_status()
        return

    OUT.mkdir(parents=True, exist_ok=True)
    run_log_f = OUT / f"run_{datetime.now():%m%d-%H%M%S}.log"

    class _Tee:
        def __init__(self, *streams):
            self.streams = streams

        def write(self, data):
            for s in self.streams:
                s.write(data)
                s.flush()

        def flush(self):
            for s in self.streams:
                s.flush()

    run_log_f.write_text("", encoding="utf-8")
    sys.stdout = _Tee(sys.stdout, run_log_f.open("a", encoding="utf-8"))

    rng = random.Random(args.seed)
    if args.ensure and not ensure_gui():
        sys.exit(2)
    if not healthy():
        print("GUI не запущен (127.0.0.1:64700). Запусти gord-restart.bat или --ensure.")
        sys.exit(2)

    st = load_state()
    level = args.level or st["level"]
    started = time.monotonic()
    print(f"GAUNTLET batch={args.batch} parallel={args.parallel} level=L{level} "
          f"chaos={args.chaos:.0f}% seed={args.seed}", flush=True)

    jobs: list[tuple[int, dict, int]] = []
    seen_in_batch: set[str] = set()
    with LOCK:
        if args.resume:
            for p in pending_load():
                match = [t for t in BANK if t["id"] == p["task"]]
                if match:
                    jobs.append((len(jobs) + 1, match[0], p["level"]))
            print(f"resume: {len(jobs)} недоделанных сессий", flush=True)
        else:
            task_ids = [s.strip() for s in args.task.split(",")] if args.task else None
            for i in range(args.batch):
                task = pick_task(st, rng, level)
                if task_ids:
                    match = [t for t in BANK if t["id"] in task_ids]
                    if not match:
                        print(f"нет задач {args.task!r} в банке")
                        sys.exit(1)
                    task = match[(i) % len(match)]
                elif task["id"] in seen_in_batch:
                    alts = [t for t in BANK
                            if t["id"] not in seen_in_batch
                            and t.get("min_level", 1) <= level]
                    if alts:
                        task = rng.choice(alts)
                seen_in_batch.add(task["id"])
                jobs.append((i + 1, task, level))
    results: list[dict] = []
    threads = []
    for j_idx, (num, task, lvl) in enumerate(jobs):
        th = threading.Thread(target=run_one, args=(num, task, lvl, args.chaos, results),
                              daemon=True)
        th.start()
        threads.append(th)
        print(f"  launched #{num} {task['id']} L{lvl}", flush=True)
        time.sleep(20)
    for th in threads:
        th.join(timeout=max(LEVEL_DEADLINE.values()) + 600)

    absorb(results, st)
    passed = sum(1 for r in results if r["ok"])
    total_min = (time.monotonic() - started) / 60
    print(f"\nBATCH DONE: {passed}/{len(results)} PASS за {total_min:.0f} мин | "
          f"накопительно: {st['total_pass']}/{st['total_done']} PASS, "
          f"стрик {st['current_streak']}, цель {CLEAN_GOAL}", flush=True)


if __name__ == "__main__":
    main()

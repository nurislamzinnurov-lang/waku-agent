"""Long-run support — GORD keeps working on one goal across many turns,
even when a turn hits the iteration limit or the chat is closed.

State lives in .waku/longrun.json (gitignored home dir): the goal, the
step plan, what is done, free-form notes, and when it was last saved.
The agent drives it with the `checkpoint` tool; `waku resume` reloads
the state into a fresh turn so work continues exactly where it stopped.

Usage:
  waku goal "<описание цели>"   start a long-run task + work on it
  waku resume                   continue the interrupted task
  waku longrun show|clear       inspect / reset the checkpoint
"""

from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path


def _path(home: Path) -> Path:
    return home / "longrun.json"


def load(home: Path) -> dict:
    p = _path(home)
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def save(home: Path, goal: str, plan: list[str] | None = None,
         done: list[str] | None = None, notes: str = "") -> None:
    """Write the checkpoint. An existing checkpoint is merged, not replaced:
    an agent that only wants to add a note keeps its goal and plan."""
    state = load(home)
    state.update({
        "goal": goal or state.get("goal", ""),
        "plan": plan or state.get("plan", []),
        "done": done or state.get("done", []),
        "notes": notes,
        "updated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    })
    _path(home).write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def clear(home: Path) -> bool:
    p = _path(home)
    if p.exists():
        p.unlink()
        return True
    return False


def render(state: dict) -> str:
    """Human-readable view of the checkpoint (used by `waku resume` to
    rebuild the context of the interrupted task)."""
    parts = [f"Цель: {state.get('goal', '—')}"]
    plan = state.get("plan") or []
    if plan:
        parts.append("План:")
        parts += [f"  {i + 1}. {s}" for i, s in enumerate(plan)]
    done = state.get("done") or []
    if done:
        parts.append("Сделано:")
        parts += [f"  - {s}" for s in done]
    if state.get("notes"):
        parts.append(f"Заметки: {state['notes']}")
    parts.append(f"Сохранено: {state.get('updated_at', '—')}")
    return "\n".join(parts)


def main() -> None:
    args = sys.argv[1:]
    cmd = args[0] if args else "show"
    from waku.config import load_settings

    settings = load_settings()
    settings.ensure_home()

    if cmd == "show":
        state = load(settings.home)
        if not state:
            print("Чекпойнт не найден (.waku/longrun.json). Поставь цель: waku goal \"...\"")
            return
        print(render(state))
    elif cmd == "clear":
        print("Чекпойнт удалён." if clear(settings.home) else "Чекпойнт не найден.")
    else:
        print(__doc__)
        sys.exit(1)


def goal_main() -> None:
    """waku goal <text>: set the long-run goal, split it into tasks and keep
    working turn after turn (auto-resume until the plan is done or the
    safety ceiling of consecutive rounds is reached)."""
    goal = " ".join(sys.argv[1:]).strip()
    if not goal:
        print("Usage: waku goal \"описание задачи\"")
        sys.exit(1)
    from waku.app import Waku
    from waku.config import load_settings

    settings = load_settings()
    save(settings.home, goal=goal, notes="только поставлена цель")
    print("[longrun] цель сохранена — начинаю работу, прогресс можно вести тулзой checkpoint")

    waku = Waku(settings)
    waku.session.session_id = "goal"
    _work(waku, goal,
          "(Это долгосрочная цель. Спланируй шаги, начни выполнять; "
          "если не успеешь за цикл — сохрани прогресс тулзой checkpoint.)")


def resume_main() -> None:
    """waku resume: continue the interrupted task from its checkpoint, and
    keep going until the goal is finished (with a rounds safety ceiling)."""
    from waku.app import Waku
    from waku.config import load_settings

    settings = load_settings()
    state = load(settings.home)
    if not state:
        print("Чекпойнт не найден (.waku/longrun.json). Поставь цель: waku goal \"...\"")
        sys.exit(1)
    print("[longrun] продолжаю прерванную задачу:\n" + render(state))
    print("=" * 60)
    waku = Waku(settings)
    waku.session.session_id = "goal"
    prompt = ("Продолжи прерванную долгосрочную задачу. Текущее состояние чекпойнта:\n"
              + render(state)
              + "\n\nПродолжай с того места, где остановился. Сначала обнови план в "
                "чекпойнте (тулза checkpoint), если нужно, затем работай дальше. "
                "Подтверди в конце, что сделано.")
    _work(waku, prompt, "")


def _work(waku, prompt: str, suffix: str) -> None:
    """Drive goal turns back-to-back: after each turn, if the checkpoint still
    has unfinished steps, resume automatically — up to MAX_ROUNDS per run, so
    an endless goal can't spin forever on its own."""
    import time
    from waku.ops.longrun import load as checkpoint_load

    MAX_ROUNDS = int(__import__("os").getenv("WAKU_GOAL_MAX_ROUNDS", "10"))
    rounds = 0
    while rounds < MAX_ROUNDS:
        rounds += 1
        print(f"\n[longrun] раунд {rounds}/{MAX_ROUNDS}")
        result = waku.respond(prompt + (suffix if rounds == 1 else ""), source="goal")
        print("\n" + result.reply)
        if result.iterations < waku.settings.max_iterations and result.tool_calls:
            # finished this round inside the budget — the agent decided to stop
            if "продолжай" in (result.reply or "").lower() or "resume" in (result.reply or "").lower():
                pass  # model asked to continue → let it run another round
            else:
                state = checkpoint_load(waku.settings.home)
                plan = state.get("plan") or []
                done = state.get("done") or []
                if plan and len(done) >= len(plan) or not plan:
                    print("[longrun] план завершён. Работа окончена.")
                    return
        state = checkpoint_load(waku.settings.home)
        plan = state.get("plan") or []
        done = state.get("done") or []
        if plan and len(done) >= len(plan):
            print("[longrun] все шаги плана отмечены сделанными. Работа окончена.")
            return
        if not state.get("goal") and not plan:
            print("[longrun] чекпойнт пуст — останавливаюсь.")
            return
        time.sleep(2)
        prompt = ("Продолжай долгосрочную задачу. Состояние чекпойнта:\n"
                  + render(checkpoint_load(waku.settings.home))
                  + "\n\nРаботай дальше по плану, по одной задаче за раз. "
                    "Когда план будет завершён — явно напиши, что всё готово.")
    print(f"\n[longrun] достигнут предел раундов ({MAX_ROUNDS}) — работа поставлена на паузу. "
          "Запусти `waku resume`, чтобы продолжить.")

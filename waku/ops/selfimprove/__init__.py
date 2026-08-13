"""selfimprove — GORD: the agent improving its own shell.

A staged agent system, not a single loop:
  plan (read-only strategist, returns a JSON task list)
  implement (engineer executes the plan; --deep splits it across parallel workers)
  verify (compileall + the repo's deterministic evals)
  repair (up to 2 fix rounds when verification failed)
  report (git diff stat, backlog update, SELFIMPROVE.md)

Everything is traceable in .waku/SELFIMPROVE.md, reversible via git (a
checkpoint commit is made before touching anything, --no-commit to skip).

Usage:
  waku selfimprove              dry run: strategist only, returns a plan
  waku selfimprove --apply      plan + implement + verify + repair
  waku selfimprove --apply --deep    parallel workers (2 batches)
  waku selfimprove --focus FILE      start investigation from one file/dir
  waku selfimprove --no-commit       skip the checkpoint/final commits
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

from waku.config import load_settings
from waku.loop.models import get_client
from waku.ops.selfimprove import context as ctx
from waku.ops.selfimprove import stages

MAX_REPAIR_ROUNDS = 2

# A backlog line looks like "- [x] title" / "- [ ] title" — strip the checkbox
# so the same task isn't re-appended (and duplicated) on every run.
_CHECKBOX = re.compile(r"^-\s*\[[ xX]\]\s*")


def _git(here: Path, *args: str) -> str:
    try:
        r = subprocess.run(["git", "-C", str(here), *args], capture_output=True,
                           text=True, timeout=120, encoding="utf-8", errors="replace")
        return (r.stdout or r.stderr or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def _is_git(here: Path) -> bool:
    return _git(here, "rev-parse", "--is-inside-work-tree") == "true"


def _verify() -> str:
    checks: list[str] = []
    py = sys.executable
    here = Path(__file__).resolve().parents[3]
    try:
        r = subprocess.run([py, "-m", "compileall", "-q", str(here / "waku")],
                           capture_output=True, text=True, timeout=300)
        checks.append(f"compileall waku: {'OK' if r.returncode == 0 else 'FAIL'}")
    except Exception as exc:  # noqa: BLE001
        checks.append(f"compileall: ERROR {exc}")
    evals_dir = here / "evals" / "deterministic"
    if evals_dir.exists():
        try:
            r = subprocess.run([py, "-m", "pytest", "-q", "-x", str(evals_dir)],
                               capture_output=True, text=True, timeout=600)
            tail = (r.stdout or r.stderr or "")[-600:].strip()
            status = "OK" if r.returncode == 0 else "FAIL"
            checks.append(f"pytest evals/deterministic: {status}\n{tail}")
        except Exception as exc:  # noqa: BLE001
            checks.append(f"pytest: ERROR {exc}")
    return "\n".join(checks)


def _normalize_task(line: str) -> str:
    """Checkbox-free form of a backlog line — used for dedup."""
    return _CHECKBOX.sub("", line.strip()).strip()


def _update_backlog(settings, plan: dict, apply: bool, ok: bool = True) -> None:
    backlog = settings.home / "BACKLOG.md"
    existing = backlog.read_text(encoding="utf-8") if backlog.exists() else ""
    tasks = plan.get("tasks", [])
    if not tasks:
        return
    # A task is only "[x]" if it was actually applied AND verification passed —
    # otherwise it stays open so a later run picks it up again.
    mark = "[x]" if (apply and ok) else "[ ]"
    lines = [f"- {mark} {t.get('title', t.get('action', ''))[:120]}" for t in tasks]
    # Drop lines already present in the backlog (checkbox-insensitive) — every
    # run used to re-append the whole plan, growing the file with duplicates.
    seen = {_normalize_task(l) for l in existing.splitlines() if _CHECKBOX.match(l.strip())}
    lines = [l for l in lines if _normalize_task(l) not in seen]
    if not lines:
        return  # nothing new — leave the file untouched
    block = "\n".join(lines)
    header = "## BACKLOG GORD\n"
    if header in existing:
        existing = existing.replace(header, header + block + "\n")
    else:
        existing = (existing + "\n" if existing else "") + header + "\n" + block + "\n"
    backlog.write_text(existing, encoding="utf-8")


def run(apply: bool = False, deep: bool = False, focus: str = "",
        commit: bool = True) -> str:
    settings = load_settings()
    settings.coding = True
    client = get_client(settings)
    here = Path(__file__).resolve().parents[3]
    max_iter = int(os.getenv("WAKU_MAX_ITERATIONS", "25"))
    context = ctx.build_context(settings, focus=focus)

    if apply and commit and _is_git(here):
        _git(here, "add", "-A")
        _git(here, "commit", "-m", "selfimprove: checkpoint before run", "--allow-empty")
    elif apply and commit:
        print("[selfimprove] не git-репозиторий — контрольных коммитов не будет")

    print(f"[selfimprove] model={settings.model} apply={apply} deep={deep} iterations={max_iter}")
    report: list[str] = ["# SELFIMPROVE GORD", f"model: {settings.model}", ""]

    # ---- stage 1: strategist (always)
    print("[1/4] стратег: план...")
    plan, plan_text = stages.plan_stage(client, settings.model, context, max_iter)
    report.append(f"## ПЛАН\n{plan_text}")

    if not apply:
        report.append("\n## РЕЖИМ dry run — план записан, изменения НЕ вносились.\n"
                      "Запусти: waku selfimprove --apply")
        _save(settings, "\n".join(report))
        return "\n".join(report)

    # ---- stage 2: implement
    print("[2/4] инженер: исполнение...")
    impl_log = stages.implement_stage(
        client, settings.model, plan, write=True,
        max_iterations=max_iter, workers=2 if deep else 1)
    report.append(f"## ИСПОЛНЕНИЕ\n{impl_log}")

    # ---- stages 3-4: verify + repair loop
    ok = False
    for round_no in range(1, MAX_REPAIR_ROUNDS + 1):
        print(f"[3/4] верификация (раунд {round_no})...")
        verify_log = _verify()
        ok = "FAIL" not in verify_log
        report.append(f"## ПРОВЕРКИ (раунд {round_no})\n{verify_log}")
        if ok:
            break
        if round_no == MAX_REPAIR_ROUNDS:
            report.append("\n## ПОСЛЕ ПОСЛЕДНЕГО РЕМОНТА ВСЁ ЕЩЁ ЕСТЬ ПРОВАЛЫ — "
                          "см. выше, откатиться: git checkout -- .")
            break
        print("[4/4] ремонт...")
        fix = stages.repair_stage(client, settings.model, plan, impl_log,
                                  verify_log, max_iter)
        report.append(f"## РЕМОНТ\n{fix.reply}")

    # ---- report + git summary
    if _is_git(here):
        report.append("\n## ИЗМЕНЕНИЯ (git diff --stat)\n" +
                      (_git(here, "diff", "--stat") or "(нет изменений)"))
    _update_backlog(settings, plan, apply=True, ok=ok)
    if commit and _is_git(here):
        _git(here, "add", "-A")
        _git(here, "commit", "-m", "selfimprove: applied improvements", "--allow-empty")

    report_path = _save(settings, "\n".join(report))
    print(f"\n[save] {report_path}")
    return "\n".join(report)


def _save(settings, text: str) -> Path:
    path = settings.home / "SELFIMPROVE.md"
    path.write_text(text, encoding="utf-8")
    return path


def main() -> None:
    args = sys.argv[1:]
    apply = "--apply" in args
    deep = "--deep" in args
    commit = "--no-commit" not in args
    focus = ""
    if "--focus" in args:
        i = args.index("--focus")
        if i + 1 < len(args):
            focus = args[i + 1]
    print("GORD selfimprove — " +
          ("ПОЛНЫЙ ЦИКЛ (apply)" if apply else "dry run (только план)"))
    if apply and not commit:
        print("git-коммиты отключены (--no-commit)")
    text = run(apply=apply, deep=deep, focus=focus, commit=commit)
    print(text)

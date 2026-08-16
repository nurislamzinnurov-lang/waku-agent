"""Rail flows — deterministic stages driven by the agent via CLI (the
dd-flow idea: whatever can be done deterministically is done by the CLI,
not by the model; the model only calls `flow begin` / `flow end`).

A flow is a fixed sequence of stages ("rails") defined in
.waku/flows/defs/<name>.json. Every run (RUN) walks those rails once:
  - `waku flow begin <flow>`    deterministic pre-stage work: timestamp,
    cwd, git state, project files, what already happened — handed to the
    agent ready-made, plus the exact end command to call later.
  - `waku flow end <flow> --stage <id> --json '{...}'`    validates the
    agent's JSON payload, writes a .md report (and a self-contained .html
    for the dashboard) into .waku/flows/reports/, marks the stage done and
    tells the agent what stage comes next.
  - `waku flow resume [<run>]`  a run interrupted mid-stage: where it
    stopped and the command to pick it back up.

Runs live in .waku/flows/runs/<id>-<flow>.json (gitignored home), so an
interrupted job is never lost and never needs "скажи продолжай".
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

_FIELDS = ("summary", "done", "issues", "next")


def _home() -> Path:
    return Path(os.getenv("WAKU_HOME", ".waku"))


def _defs_dir(home: Path) -> Path:
    return home / "flows" / "defs"


def _runs_dir(home: Path) -> Path:
    return home / "flows" / "runs"


def _reports_dir(home: Path) -> Path:
    return home / "flows" / "reports"


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


# ---------------------------------------------------------------- helpers

def new(name: str, stages: list[str], title: str = "") -> Path:
    """Create (or overwrite) a flow definition. IDs are the stage names
    lowercased; each must be unique, at least two stages."""
    path = _defs_dir(_home()) / f"{name}.json"
    done: list[str] = []
    for s in stages:
        sid = s.strip().lower().replace(" ", "-")
        if not sid or sid in done:
            raise ValueError(f"стадии должны быть уникальными: '{s}'")
        done.append(sid)
    if len(done) < 2:
        raise ValueError("нужно минимум две стадии")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "name": name,
        "title": title or name,
        "stages": [{"id": sid, "title": s.strip()} for sid, s in zip(done, stages)],
        "created_at": _now(),
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _load_def(name: str) -> dict:
    path = _defs_dir(_home()) / f"{name}.json"
    if not path.exists():
        raise FileNotFoundError(f"флоу '{name}' не найден (создай: waku flow new {name} --stages ...)")
    return json.loads(path.read_text(encoding="utf-8"))


def _load_run(runs_dir: Path, run_id: int, flow: str) -> dict:
    path = runs_dir / f"{run_id}-{flow}.json"
    if not path.exists():
        raise FileNotFoundError(f"run #{run_id} не найден")
    return json.loads(path.read_text(encoding="utf-8"))


def _save_run(run: dict) -> None:
    (runs_dir := _runs_dir(_home())).mkdir(parents=True, exist_ok=True)
    (runs_dir / f"{run['run_id']}-{run['flow']}.json").write_text(
        json.dumps(run, ensure_ascii=False, indent=2), encoding="utf-8")


def _git_snapshot(cwd: str) -> list[str]:
    """Deterministic project state: branch, last commit, changes. Never
    raises — not being a git repo is fine."""
    lines: list[str] = []
    for cmd, label in (
        (["git", "branch", "--show-current"], "ветка"),
        (["git", "log", "-1", "--format=%h %s"], "коммит"),
        (["git", "status", "--short"], "изменения"),
    ):
        try:
            r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True,
                               timeout=10, check=False, encoding="utf-8", errors="replace")
        except (OSError, subprocess.TimeoutExpired):
            continue
        out = r.stdout.strip()
        if not r.returncode and out:
            lines.append(f"{label}: {out.splitlines()[0][:160]}")
            if label == "изменения" and len(out.splitlines()) > 1:
                lines.append(f"изменения (+{len(out.splitlines()) - 1} ещё):")
                lines += [f"  {l[:120]}" for l in out.splitlines()[1:41]]
    return lines or ["(не git-репозиторий или git недоступен)"]


def _stage_label(def_: dict, stage_id: str) -> str:
    for i, st in enumerate(def_["stages"], 1):
        if st["id"] == stage_id:
            return f"{i}/{len(def_['stages'])}: {st['title']}"
    return stage_id


def _summary_of_done(run: dict) -> str:
    parts = ["итоги пройденных стадий:"]
    for st in run.get("stages", []):
        if st.get("status") == "done":
            parts.append(f"- [{st['id']}] {st.get('summary', '')[:200]}")
    return "\n".join(parts) if len(parts) > 1 else "итоги пройденных стадий: (пока нет)"


# ---------------------------------------------------------------- commands

def begin(flow_name: str) -> str:
    """Start (or resume the latest) run and prepare the current stage."""
    def_ = _load_def(flow_name)
    runs_dir = _runs_dir(_home())
    runs_dir.mkdir(parents=True, exist_ok=True)

    run = None
    for old in sorted(runs_dir.glob(f"*-{flow_name}.json")):
        try:
            candidate = json.loads(old.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        if candidate.get("status") == "running" and run is None:
            run = candidate
    if run is None:
        run = {
            "run_id": max([int(p.name.split("-")[0]) for p in runs_dir.glob("*.json")]
                          or [0]) + 1,
            "flow": flow_name,
            "flow_title": def_.get("title", flow_name),
            "status": "running",
            "created_at": _now(),
            "stages": [{"id": st["id"], "title": st["title"], "status": "todo"}
                       for st in def_["stages"]],
            "log": [],
        }
        _save_run(run)

    stage = next((st for st in run["stages"] if st.get("status") != "done"), None)
    if stage is None:
        return (f"RUN #{run['run_id']} · {run['flow_title']} уже завершён. "
                f"Посмотреть итоги: waku flow show {run['run_id']}")
    stage["status"] = "in_progress"
    stage["began_at"] = _now()
    run["log"].append({"at": _now(), "what": f"begin {stage['id']}"})
    _save_run(run)

    cwd = os.getcwd()
    idx = [i for i, st in enumerate(def_["stages"]) if st["id"] == stage["id"]][0]
    nl = "\n"
    return (
        f"RUN #{run['run_id']} · ФЛОУ: {run['flow_title']} · "
        f"СТАДИЯ {_stage_label(def_, stage['id'])}\n"
        f"время: {_now()}\n"
        f"cwd: {cwd}\n"
        + "\n".join(_git_snapshot(cwd)) + "\n"
        + _summary_of_done(run) + "\n"
        f"—\nИнструкция: выполни стадию «{stage['title']}», затем заверши её одной командой:\n"
        f"  waku flow end {flow_name} --stage {stage['id']} --json "
        f"'{{\\\"summary\\\":\\\"что сделано\\\",\\\"done\\\":\\\"чем закончили\\\","
        f"\\\"issues\\\":\\\"проблемы (или пусто)\\\",\\\"next\\\":\\\"что дальше\\\"}}'\n"
        f"Примечание: git-статус, время и отчёты собирает flow — руками это не делать."
    )


def end(flow_name: str, stage_id: str, payload_json: str) -> str:
    """Validate the agent's stage summary and close the stage."""
    def_ = _load_def(flow_name)
    runs_dir = _runs_dir(_home())
    run = None
    for old in sorted(runs_dir.glob(f"*-{flow_name}.json"), reverse=True):
        try:
            candidate = json.loads(old.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        if candidate.get("status") == "running":
            run = candidate
            break
    if run is None:
        raise ValueError(f"нет активного run для флоу '{flow_name}' — начни: waku flow begin {flow_name}")

    try:
        payload = json.loads(payload_json)
    except json.JSONDecodeError as exc:
        raise ValueError(f"JSON не распарсился ({exc}). Пришли аргумент --json валидным JSON "
                         "со строками summary, done, issues, next.") from exc
    if not isinstance(payload, dict):
        raise ValueError("--json должен быть объектом {...}")
    required = ("summary", "done")  # issues/next are optional, default ""
    missing = [f for f in required if not isinstance(payload.get(f), str) or not payload[f].strip()]
    if missing:
        raise ValueError(f"в --json не хватает непустых строк: {', '.join(missing)}")

    stage = next((st for st in run["stages"] if st.get("status") == "in_progress" or
                  (st["id"] == stage_id and st.get("status") != "done")), None)
    if stage is None or stage["id"] != stage_id:
        cur = next((st for st in run["stages"] if st.get("status") == "in_progress"), None)
        expected = cur["id"] if cur else "— (флоу завершён)"
        raise ValueError(f"завершать надо стадию '{expected}', а не '{stage_id}'")

    stage.update(status="done", ended_at=_now(),
                 summary=str(payload["summary"]).strip(),
                 done=str(payload["done"]).strip(),
                 issues=str(payload.get("issues") or "").strip(),
                 next=str(payload.get("next") or "").strip())
    run["log"].append({"at": _now(), "what": f"end {stage['id']}"})
    _write_reports(run, stage)
    _save_run(run)

    following = next((st for st in run["stages"] if st.get("status") != "done"), None)
    if following is None:
        run["status"] = "done"
        run["ended_at"] = _now()
        _save_run(run)
        return (f"ФЛОУ {run['flow_title']} ЗАВЕРШЁН (RUN #{run['run_id']}). "
                f"Отчёты: {_reports_dir(_home())}. Итог флоу — по последней стадии.")
    report_path = _reports_dir(_home()) / f"{run['run_id']}-{stage['id']}.md"
    return (f"Стадия «{stage['title']}» закрыта, отчёт: {report_path}\n"
            f"Следующая стадия: {_stage_label(def_, following['id'])}. "
            f"Начни её: waku flow begin {flow_name}")


def _write_reports(run: dict, stage: dict) -> None:
    reports = _reports_dir(_home())
    reports.mkdir(parents=True, exist_ok=True)
    stem = f"{run['run_id']}-{stage['id']}"
    git = "\n".join(_git_snapshot(os.getcwd()))
    md = f"""# {run['flow_title']} — стадия «{stage['title']}»

- RUN: #{run['run_id']} · {run['flow_title']}
- Стадия: {stage['id']} ({stage['began_at']} → {stage['ended_at']})
- Сводка: {stage.get('summary', '')}
- Сделано: {stage.get('done', '')}
- Проблемы: {stage.get('issues') or '—'}
- Дальше: {stage.get('next') or '—'}

## Срез окружения

{git}
"""
    html = f"""<!DOCTYPE html>
<html lang="ru"><head><meta charset="utf-8"><title>{run['flow_title']} · {stage['id']}</title>
<style>body{{font-family:system-ui,sans-serif;max-width:860px;margin:2rem auto;padding:0 1rem;
line-height:1.6;color:#222}}h1{{border-bottom:2px solid #eee;padding-bottom:.4rem}}
pre{{background:#f6f6f6;padding:.8rem;border-radius:8px;overflow-x:auto}}</style></head>
<body><h1>{run['flow_title']} — {stage['title']}</h1>
<p><b>RUN</b> #{run['run_id']} · <b>стадия</b> {stage['id']} ({stage['began_at']} → {stage['ended_at']})</p>
<p><b>Сводка:</b> {stage.get('summary', '')}</p>
<p><b>Сделано:</b> {stage.get('done', '')}</p>
<p><b>Проблемы:</b> {stage.get('issues') or '—'}</p>
<p><b>Дальше:</b> {stage.get('next') or '—'}</p>
<h2>Срез окружения</h2><pre>{git}</pre></body></html>"""
    (reports / f"{stem}.md").write_text(md, encoding="utf-8")
    (reports / f"{stem}.html").write_text(html, encoding="utf-8")


def resume(run_id: int | None = None) -> str:
    """Where the interrupted run stopped + how to continue."""
    runs_dir = _runs_dir(_home())
    if run_id:
        runs = sorted(runs_dir.glob("*.json"))
        target = next((p for p in runs if p.name.startswith(f"{run_id}-")), None)
        if target is None:
            raise FileNotFoundError(f"run #{run_id} не найден")
        run = json.loads(target.read_text(encoding="utf-8"))
    else:
        runs = sorted(runs_dir.glob("*.json"), reverse=True)
        if not runs:
            raise FileNotFoundError("пока нет ни одного run")
        run = json.loads(runs[0].read_text(encoding="utf-8"))
    lines = [f"RUN #{run['run_id']} · {run.get('flow_title', run['flow'])} · статус: {run['status']}"]
    for st in run["stages"]:
        mark = {"done": "[x]", "in_progress": "[>]", "todo": "[ ]"}.get(st.get("status"), "[?]")
        lines.append(f" {mark} {st['id']}: {st.get('summary', '')[:100]}")
    lines.append(f"Продолжить: waku flow begin {run['flow']}")
    return "\n".join(lines)


def list_flows() -> str:
    defs_dir = _defs_dir(_home())
    if not defs_dir.exists():
        return "флоу пока нет (создай: waku flow new <имя> --stages 'а,б,в')"
    out = []
    for p in sorted(defs_dir.glob("*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        stages = ", ".join(f"{st['id']}" for st in d.get("stages", []))
        runs = _runs_dir(_home()).glob(f"*-{d['name']}.json")
        last = "—"
        for r in sorted(runs, reverse=True):
            try:
                rr = json.loads(r.read_text(encoding="utf-8"))
                last = f"RUN #{rr['run_id']}: {rr['status']}"
            except (json.JSONDecodeError, OSError):
                continue
            break
        out.append(f"{d['name']} — {d.get('title', '')} [{stages}] · последний {last}")
    return "\n".join(out) or "флоу пока нет"


# ---------------------------------------------------------------- CLI

def main() -> None:
    # Console codepages (cp1251) mangle the reports for pipelines that read
    # UTF-8 (the GUI's run_command, tests) — force UTF-8 when possible.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        print("  waku flow new|begin|end|resume|list")
        sys.exit(0)
    cmd = args[0]
    try:
        if cmd == "new":
            name, stages, title = args[1], [], ""
            i = 2
            while i < len(args):
                if args[i] in ("--stages", "--stages=") and i + 1 < len(args):
                    stages = [s.strip() for s in args[i + 1].split(",") if s.strip()]
                    i += 2
                elif args[i].startswith("--stages="):
                    stages = [s.strip() for s in args[i].split("=", 1)[1].split(",") if s.strip()]
                    i += 1
                elif args[i].startswith("--title="):
                    title = args[i].split("=", 1)[1]
                    i += 1
                else:
                    i += 1
            if not stages:
                raise ValueError("укажи стадии: --stages 'а,б,в'")
            path = new(name, stages, title)
            print(f"Флоу '{name}' создан: {path}\nНачать: waku flow begin {name}")
        elif cmd == "begin":
            if len(args) < 2:
                raise ValueError("укажи флоу: waku flow begin <имя>")
            print(begin(args[1]))
        elif cmd == "end":
            if len(args) < 2:
                raise ValueError("укажи флоу: waku flow end <имя> --stage <id> --json '{...}'")
            stage_id, payload = None, None
            i = 2
            while i < len(args):
                if args[i] == "--stage" and i + 1 < len(args):
                    stage_id = args[i + 1]; i += 2
                elif args[i] == "--json" and i + 1 < len(args):
                    payload = args[i + 1]; i += 2
                else:
                    i += 1
            if not stage_id or not payload:
                raise ValueError("нужны --stage <id> и --json '{...}'")
            print(end(args[1], stage_id, payload))
        elif cmd == "resume":
            rid = int(args[1]) if len(args) > 1 and args[1].isdigit() else None
            print(resume(rid))
        elif cmd == "list":
            print(list_flows())
        else:
            print(__doc__)
            sys.exit(1)
    except (ValueError, FileNotFoundError) as exc:
        print(f"ошибка: {exc}")
        sys.exit(2)
"""Roadmap tools — the whiteboard boxes beyond the flagship task.

TWO sub-agent boxes are now ALIVE:

* `delegate_task` (the Sub-Agents box) hands a coding job to a local coding
  agent in headless mode. The engine is pluggable — `opencode` by default
  (it is the stronger agent and already installed on this machine), falling
  back to `pi` (https://github.com/earendil-works/pi, `pi -p "task"`).
  Set WAKU_DELEGATE_ENGINE=pi|opencode|auto (default auto: opencode first).
  The division of labor is the teaching point: Waku is the orchestrator
  (memory, working-memory assembly, evals, the human's context) and the
  sub-agent is the specialist contractor (read/bash/edit/write, pure craft).
  Waku hires; the contractor codes; Waku's release gate can inspect the work.

* `delegate_parallel` (new) fans a job out to N sub-agents at once — each in
  its own dated workspace folder — and merges the summaries. Use it when a
  task splits cleanly into independent chunks (analyze these 4 folders,
  write these 4 report sections, summarize these 4 files). The orchestrator
  composes the chunks; the tool runs them concurrently.

Both stream live events (kind="subagent") through the loop's observer, and
their token spend lands in the SAME usage.jsonl ledger as the loop's own
calls (kind="subagent"), so the arena's cost picture stays honest.

The other three boxes are still SKELETONS on purpose. Everything here is OFF
by default; set `WAKU_EXPERIMENTAL=1` to register these tools.
"""

from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

from waku.config import Settings
from waku.tools.registry import Tool

PI_INSTALL_HINT = "npm install -g --ignore-scripts @earendil-works/pi-coding-agent"
OPENCODE_INSTALL_HINT = "npm install -g opencode-ai"

# engine name -> (binary name, install hint). `auto` prefers opencode: it is
# the stronger contractor and the one installed on this machine.
_ENGINES = {
    "opencode": ("opencode", OPENCODE_INSTALL_HINT),
    "pi": ("pi", PI_INSTALL_HINT),
}

# Sub-agent ROLE profiles (Codex custom agents, ported): the same engine, but
# a different instruction appended to the task and an optional separate model.
# explore — cheap/fast recon, read-only; implement — the full coding job;
# review — read-only critique with a hard list of findings.
_ROLES = ("explore", "implement", "review")
_ROLE_MODEL_ENV = {"explore": "WAKU_DELEGATE_MODEL_EXPLORE",
                   "implement": "WAKU_DELEGATE_MODEL",
                   "review": "WAKU_DELEGATE_MODEL_REVIEW"}
_ROLE_INSTRUCTIONS = {
    "explore": ("РОЛЬ: explore (разведка). Собери ФАКТЫ: карту кода/данных, "
                "ключевые места, цифры, зависимости. НЕ меняй файлы и НЕ запускай "
                "долгие команды без нужды. Верни сжатый структурированный отчёт "
                "с выводами, не больше 30 строк."),
    "implement": ("РОЛЬ: implement (инженер). Сделай задачу ПОЛНОСТЬЮ и аккуратно: "
                  "пойми требования, внеси правки, прогнай доступные проверки "
                  "(компиляция/тесты), верни краткий итог — что сделано и чем "
                  "проверено."),
    "review": ("РОЛЬ: review (ревьюер). Прочитай код и изменения в проекте, найди "
               "баги, риски, плохие практики, незакрытые кейсы. НЕ вноси правки — "
               "верни нумерованный список проблем с приоритетами (критично/важно/"
               "косметика) и конкретный способ исправления каждой."),
}


def _resolve_role(role: str) -> str:
    r = (role or "implement").strip().lower()
    return r if r in _ROLES else "implement"


def _role_model(role: str) -> str | None:
    """Role-specific model override: WAKU_DELEGATE_MODEL_<ROLE> → WAKU_DELEGATE_MODEL."""
    env = _ROLE_MODEL_ENV.get(_resolve_role(role))
    return (os.getenv(env, "").strip() if env else "") or os.getenv("WAKU_DELEGATE_MODEL", "").strip() or None


def _role_banner(role: str) -> str:
    return _ROLE_INSTRUCTIONS[_resolve_role(role)]


def _resolve_bin(name: str) -> str | None:
    """Windows npm ships shims (opencode.ps1/.cmd) — resolve one Popen can
    actually launch: the .cmd/.exe/.bat, never the .ps1."""
    for cand in (name, f"{name}.cmd", f"{name}.exe", f"{name}.bat"):
        p = shutil.which(cand)
        if p:
            return p
    return None


def _pick_engine() -> tuple[str, str, str]:
    """Return (engine_name, binary_path, install_hint)."""
    want = os.getenv("WAKU_DELEGATE_ENGINE", "auto").strip().lower()
    if want == "auto":
        for name in ("opencode", "pi"):
            bin_path = _resolve_bin(name)
            if bin_path:
                return name, bin_path, _ENGINES[name][1]
        return "opencode", "opencode", OPENCODE_INSTALL_HINT
    if want in _ENGINES:
        bin_path = _resolve_bin(want)
        return want, (bin_path or want), _ENGINES[want][1]
    return "opencode", "opencode", OPENCODE_INSTALL_HINT


def _engine_works(engine: str) -> bool:
    return os.path.isfile(engine) or shutil.which(engine) is not None


def _record_subagent_usage(settings: Settings, tin: int, tout: int) -> None:
    """Append the sub-agent's spend to the SAME permanent ledger the loop uses
    (see Tracer._record_usage — tokens are the ground truth, dollars are
    derived). kind="subagent" so the ledger stays auditable line by line."""
    if not (tin or tout):
        return
    from waku.ops.tracing import current_session
    record = {"ts": datetime.now(UTC).isoformat(timespec="milliseconds"),
              "provider": settings.provider, "model": settings.model or "",
              "kind": "subagent", "session": current_session.get(),
              "in": tin, "out": tout}
    path = settings.home / "usage.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")


def _kill(proc: subprocess.Popen) -> None:
    """kill() + reap: without wait() the OS keeps the process as a zombie and
    the pipe handles leak — one per stopped/timed-out delegate (23.08 audit)."""
    try:
        proc.kill()
        proc.wait(timeout=5)
    except Exception:  # BLE001 — already dead is fine
        pass


# Cap on stored raw NDJSON events: a runaway sub-agent printing megabytes of
# JSON must not eat RAM — the transcript keeps the first 5000 lines.
_RAW_MAX = 5000


def _run_json_stream(cmd: list, workdir: Path, timeout: int, notify,
                     parse, label: str, cancel=None, env=None):
    """Run a sub-agent in --format json, relaying curated events through
    `notify` as they stream. `parse(ev) -> (text_delta|None, tool_name|None,
    usage|None)` where usage = (tin, tout, cost). Returns
    (returncode|None, reply, stderr, raw_lines, tin, tout, cost) —
    returncode None means we killed it at the deadline.

    A reader thread feeds a queue so the deadline holds even if the agent
    goes silent mid-line (a blocking readline can't be interrupted; a
    queue.get(timeout) can)."""

    # Decode STRICTLY as UTF-8 with errors swallowed: on Windows a text-mode
    # pipe defaults to the ANSI codepage (cp1251), and the sub-agent's JSON
    # lines routinely carry bytes that codepage cannot represent — a
    # UnicodeDecodeError would kill the reader thread, the queue would never
    # see its sentinel, and the delegate would hang until the deadline with
    # no Stop able to break in (the 2026-08-20 "delegate stuck" bug).
    proc = subprocess.Popen(cmd, cwd=workdir, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            encoding="utf-8", errors="replace",
                            env=env or None)
    lines: queue.Queue = queue.Queue()
    stderr_parts: list[str] = []

    def _pump_stdout():
        try:
            for ln in proc.stdout:
                lines.put(ln)
        finally:
            # sentinel: stdout closed OR the loop died — the main loop must
            # never wait on a queue whose producer is gone
            lines.put(None)

    def _pump_stderr():
        try:
            stderr_parts.append(proc.stderr.read() or "")
        except Exception:  # BLE001: stderr is best-effort, never blocks the turn
            pass

    threading.Thread(target=_pump_stdout, daemon=True).start()
    threading.Thread(target=_pump_stderr, daemon=True).start()

    deadline = time.monotonic() + timeout
    raw, reply, tin, tout, cost = [], "", 0, 0, 0.0
    try:
        while True:
            if cancel is not None and cancel.is_set():  # Stop aborts the sub-agent NOW
                _kill(proc)
                return None, reply, "".join(stderr_parts), raw, tin, tout, cost
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                _kill(proc)
                return None, reply, "".join(stderr_parts), raw, tin, tout, cost
            try:
                line = lines.get(timeout=min(0.5, remaining))
            except queue.Empty:
                continue
            if line is None:  # stdout closed — agent is done
                break
            if len(raw) < _RAW_MAX:
                raw.append(line)
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            delta, tool, usage = parse(ev)
            if delta:
                notify("subagent", {"agent": label, "type": "text", "delta": delta})
                reply += delta
            if tool:
                notify("subagent", {"agent": label, "type": "tool", "tool": tool})
            if ev.get("type") == "turn_end":
                notify("subagent", {"agent": label, "type": "turn_end"})
            if usage:
                tin += int(usage[0] or 0)
                tout += int(usage[1] or 0)
                cost += float(usage[2] or 0)
    except BaseException:
        _kill(proc)  # StopTurn (observer) or a crash: never leave it alive
        raise
    return proc.wait(), reply, "".join(stderr_parts), raw, tin, tout, cost


def _parse_opencode(ev: dict):
    """opencode `run --format json` NDJSON: text parts stream the reply,
    step_finish carries the token ledger."""
    t = ev.get("type", "")
    part = ev.get("part") or {}
    if t == "text" and part.get("type") == "text":
        return part.get("text", ""), None, None
    if part.get("type") == "tool" and part.get("tool"):
        return None, str(part.get("tool")), None
    if t == "step_finish":
        tok = ev.get("tokens") or {}
        return None, None, (tok.get("input", 0), tok.get("output", 0),
                            float(tok.get("cost", 0) or 0))
    return None, None, None


# Does this pi understand --mode json? Checked once per process (via --help so
# no model call is made); None = not probed yet.
_PI_JSON_MODE: bool | None = None


def _pi_supports_json(pi_bin: str) -> bool:
    global _PI_JSON_MODE
    if _PI_JSON_MODE is None:
        try:
            probe = subprocess.run([pi_bin, "--help"], capture_output=True, text=True,
                                   timeout=10, check=False)
            _PI_JSON_MODE = "--mode" in (probe.stdout or "")
        except (OSError, subprocess.TimeoutExpired):
            _PI_JSON_MODE = False
    return _PI_JSON_MODE


def _parse_pi(ev: dict):
    """pi `--mode json` NDJSON: message_update streams text deltas,
    message_end carries the final assistant text AND usage."""
    kind = ev.get("type", "")
    if kind == "message_update":
        delta = (ev.get("assistantMessageEvent") or {})
        if delta.get("type") == "text_delta" and delta.get("delta"):
            return delta["delta"], None, None
        return None, None, None
    if kind == "message_end":
        msg = ev.get("message") or {}
        text, tool = "", None
        if msg.get("role") == "assistant":
            for block in msg.get("content") or []:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "text":
                    text += block.get("text", "")
                elif block.get("type") in ("toolCall", "tool_call") and block.get("name"):
                    tool = block.get("name")
        usage = msg.get("usage") or {}
        return (text or None), tool, (int(usage.get("input", 0) or 0),
                                      int(usage.get("output", 0) or 0),
                                      float(((usage.get("cost") or {}).get("total", 0)) or 0))
    return None, None, None


def _project_pi_flags() -> list[str]:
    """Hand the delegated pi this repo's own extensions and skills."""
    root = Path(__file__).resolve().parents[2]
    flags: list[str] = []
    for ext in sorted((root / ".pi" / "extensions").glob("*.ts")):
        flags += ["--extension", str(ext)]
    skills = root / ".agents" / "skills"
    if skills.is_dir():
        flags += ["--skill", str(skills)]
    return flags


# pi provider id -> the standard env var its SDK reads. The key travels via
# the process ENVIRONMENT, never the command line: argv is visible to every
# local process (task manager, WMI) and used to be written verbatim into the
# transcript log — a live API key on disk (23.08 audit).
_PI_KEY_ENV = {
    "anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY",
    "google": "GEMINI_API_KEY", "moonshotai": "MOONSHOT_API_KEY",
    "xai": "XAI_API_KEY", "zai": "ZAI_API_KEY", "deepseek": "DEEPSEEK_API_KEY",
    "minimax": "MINIMAX_API_KEY", "openrouter": "OPENROUTER_API_KEY",
}


def _mask_cmd(cmd: list) -> str:
    """Command line for logs/transcripts with any secret-looking argument
    masked (--api-key style flags and sk-/nvapi- shaped tokens)."""
    out, mask_next = [], False
    for c in cmd:
        c = str(c)
        if mask_next:
            out.append("***"); mask_next = False; continue
        if c.lower() in ("--api-key", "-k", "--key"):
            out.append(c); mask_next = True; continue
        if c.startswith(("sk-", "nvapi-", "cfat_", "ghp_", "xox")) and len(c) > 12:
            out.append(c[:6] + "***"); continue
        out.append(c)
    return " ".join(out)


def _build_cmd(engine: str, binary: str, task: str, workdir: Path, timeout: int,
               settings: Settings, auto_approve: bool, role: str = "implement") -> tuple[list, str, dict]:
    """Compose the headless sub-agent command. The role banner is appended to
    the task text — it is the headless agent's system prompt, so it goes with
    the task. Returns (cmd, json_format_hint, extra_env)."""
    task_text = f"{task}\n\n{_role_banner(role)}"
    if engine == "opencode":
        cmd = [binary, "run", "--format", "json", "--dir", str(workdir)]
        model = _role_model(role)
        if model:
            cmd += ["--model", model]
        if auto_approve:
            cmd += ["--auto"]
        cmd += [task_text]
        return cmd, "json", {}
    # pi
    cmd = [binary]
    from waku.ops.coding_eval import PI_PROVIDER, _key_for
    pi_prov = PI_PROVIDER.get(settings.provider)
    model = _role_model(role) or settings.model
    extra_env: dict = {}
    if pi_prov and model:
        cmd += ["--provider", pi_prov, "--model", model]
        key = _key_for(settings.provider)
        key_var = _PI_KEY_ENV.get(pi_prov)
        if key and key_var:
            # env, not argv — see _PI_KEY_ENV note above
            extra_env[key_var] = key
    if _pi_supports_json(binary):
        cmd += ["--mode", "json"]
    cmd += _project_pi_flags()
    cmd += ["-p", task_text, "-a", "--no-session"]
    return cmd, ("json" if _pi_supports_json(binary) else "text"), extra_env


def _verify_workdir(workdir: Path) -> str:
    """Best-effort verification of delegated work (verify-before-done on the
    harness level): py_compile every .py the job could have touched, pytest if
    a suite exists. Hard timeout, kills on expiry, never raises — a failed or
    skipped check must not kill the turn, only report honestly."""
    try:
        import sys
        py_files = sorted(
            p for p in workdir.rglob("*.py")
            if not any(part in (".venv", "venv", "node_modules", ".waku",
                                "__pycache__", "site-packages") for part in p.parts)
        )[:60]
        if not py_files:
            return "ПРОВЕРКА: нет .py файлов — проверка пропущена"
        limit = int(os.getenv("WAKU_DELEGATE_VERIFY_TIMEOUT", "180"))
        python = sys.executable
        res = subprocess.run([python, "-m", "py_compile"] + [str(p) for p in py_files],
                             capture_output=True, text=True, timeout=limit, check=False)
        if res.returncode != 0:
            err = (res.stderr or res.stdout or "").strip()[-300:]
            return f"ПРОВЕРКА: py_compile FAIL — {err}"
        # pytest only when a suite plausibly exists (markers + test files)
        has_suite = ((workdir / "pyproject.toml").exists()
                     or (workdir / "pytest.ini").exists()
                     or (workdir / "tox.ini").exists()) \
            and list(workdir.rglob("*test*.py"))[:1]
        if not has_suite:
            return "ПРОВЕРКА: py_compile OK (тестов в проекте нет)"
        try:
            res2 = subprocess.run([python, "-m", "pytest", "-q", "-x", "--no-header",
                                   str(workdir)],
                                  capture_output=True, text=True, timeout=limit, check=False)
            tail = ((res2.stdout or "").strip().splitlines() or [""])[-1]
            if res2.returncode == 0:
                return f"ПРОВЕРКА: py_compile OK, pytest OK ({tail.strip()})"
            return (f"ПРОВЕРКА: py_compile OK, pytest FAIL "
                    f"({tail.strip() or (res2.stderr or '').strip()[-200:]})")
        except subprocess.TimeoutExpired:
            return "ПРОВЕРКА: py_compile OK, pytest не уложился в таймаут — проверь руками"
    except subprocess.TimeoutExpired:
        return "ПРОВЕРКА: не уложилась в таймаут — проверь руками"
    except Exception as exc:  # BLE001: verification is best-effort
        return f"ПРОВЕРКА: не удалась ({exc})"


def _delegate_one(task: str, cwd: str, timeout: int, settings: Settings,
                  auto_approve: bool, notify, cancel=None, role: str = "implement",
                  verify: bool = False) -> dict:
    """Run one sub-agent job. Returns a result dict for the orchestrator."""
    engine, binary, install_hint = _pick_engine()
    if not _engine_works(binary):
        return {"ok": False, "summary": f"sub-agent engine '{engine}' isn't installed. "
                f"Install it with: {install_hint}"}
    from waku.tools import workspace
    if cwd:
        workdir = Path(cwd).expanduser()
        if not workdir.is_dir():
            return {"ok": False, "summary": f"delegate_task: the working directory '{cwd}' doesn't exist."}
        in_workspace = False
    else:
        workdir = workspace.new_run_folder(settings.model or settings.provider, task)
        in_workspace = True

    cmd, json_hint, extra_env = _build_cmd(engine, binary, task, workdir, timeout,
                                           settings, auto_approve, role=role)
    raw_events, cost = [], 0.0
    sub_env = {**os.environ, **extra_env} if extra_env else None
    if json_hint == "json":
        parse = _parse_opencode if engine == "opencode" else _parse_pi
        try:
            code, reply, stderr, raw_events, tin, tout, cost = _run_json_stream(
                cmd, workdir, timeout, notify, parse, label=engine, cancel=cancel,
                env=sub_env)
        except OSError as exc:
            return {"ok": False, "summary": f"Couldn't launch {engine}: {exc}"}
        _record_subagent_usage(settings, tin, tout)
        if code is None:
            return {"ok": False, "summary": (f"{engine} was still working after {timeout}s so I "
                                             f"stopped it — try a smaller task, or raise "
                                             f"WAKU_DELEGATE_TIMEOUT.")}
    else:
        try:
            result = subprocess.run(cmd, cwd=workdir, stdin=subprocess.DEVNULL,
                                    capture_output=True, text=True, timeout=timeout,
                                    check=False, env=sub_env)
        except subprocess.TimeoutExpired:
            return {"ok": False, "summary": (f"{engine} was still working after {timeout}s so I "
                                             f"stopped it — try a smaller task, or raise "
                                             f"WAKU_DELEGATE_TIMEOUT.")}
        except OSError as exc:
            return {"ok": False, "summary": f"Couldn't launch {engine}: {exc}"}
        code, reply, stderr = result.returncode, result.stdout, result.stderr

    transcript = (workdir / "subagent-transcript.log") if in_workspace else (
        settings.home / "outbox" / f"delegate-{datetime.now():%Y%m%d-%H%M%S}.log")
    transcript.parent.mkdir(parents=True, exist_ok=True)
    cmd_line = _mask_cmd(cmd)  # never a raw key on disk (23.08 audit)
    if len(cmd_line) > 400:
        cmd_line = cmd_line[:400] + "..."
    transcript.write_text(f"$ {cmd_line}   (cwd: {workdir})\n\n"
                          f"--- reply ---\n{reply}\n--- stderr ---\n{stderr}",
                          encoding="utf-8")
    if raw_events:
        transcript.with_name(transcript.stem + "-events.jsonl").write_text(
            "".join(raw_events), encoding="utf-8")

    if code != 0:
        err = (stderr or reply).strip()[-200:] or "no output"
        return {"ok": False, "summary": f"{engine} hit an error: {err} (full log: {transcript})",
                "workdir": str(workdir)}
    summary = (reply or "").strip()[-500:] or f"({engine} finished but printed nothing)"
    if verify:
        summary += "\n" + _verify_workdir(workdir)
    if cost:
        summary += f"\n(sub-agent spend: ~${cost:.4f}, logged to usage.jsonl)"
    return {"ok": True, "summary": summary, "workdir": str(workdir),
            "in_workspace": in_workspace, "reply": reply, "cost": cost}


def make_delegate_tool(settings: Settings) -> Tool:
    """The Sub-Agents box, wired for real: delegate a coding task to a local
    coding agent (opencode by default, pi as fallback)."""

    def delegate_task(task: str = "", cwd: str = "", timeout_seconds: int = 0,
                      auto_approve: bool = True, role: str = "implement",
                      verify: bool = False, _notify=None, _cancel=None) -> str:
        notify = _notify or (lambda kind, ev: None)
        if not task.strip():
            return ("delegate_task needs a 'task' — a plain-English description of the "
                    "coding job, e.g. 'fix the failing test in this repo'.")
        role = _resolve_role(role)
        timeout = int(timeout_seconds) or int(os.getenv("WAKU_DELEGATE_TIMEOUT", "600"))
        timeout = min(timeout, 3600)  # sane ceiling: no runaway day-jobs
        res = _delegate_one(task, cwd, timeout, settings, auto_approve, notify, _cancel,
                            role=role, verify=verify)
        if not res["ok"]:
            return res["summary"]
        workdir = Path(res["workdir"])
        if not res["in_workspace"]:
            return f"sub-agent finished the delegated task in {workdir}.\n{res['summary']}"
        # Scratch task: document the run (dated MANIFEST) and auto-run the script.
        from waku.tools import workspace
        files = workspace.created_files(workdir)
        run = workspace.autorun(workdir)
        workspace.write_manifest(workdir, settings.provider, settings.model or "(default)",
                                 task, files, run)
        made = ", ".join(p.name for p in files[:6]) or "no files"
        lines = [f"sub-agent finished. Files saved to {workdir} ({made}).", res["summary"]]
        if run is not None:
            entry, code, out, secs = run
            verdict = "still running (interactive)" if code is None else ("ran clean" if code == 0 else f"exited {code}")
            lines.append(f"\nAuto-ran {entry}: {verdict} in {secs}s.\n{out[-400:]}")
        return "\n".join(lines)

    return Tool(
        name="delegate_task",
        description=("Delegate a CODING task (fixing tests, multi-file edits, writing "
                     "programs) to a specialist coding agent running locally on this "
                     "machine (opencode by default, pi as fallback). Give it a "
                     "self-contained task and, when the work targets an existing "
                     "project, that project's absolute path as cwd. Use this for real "
                     "programming work instead of describing code in chat.\n"
                     "role: 'explore' (read-only recon, cheap model), 'implement' "
                     "(the coding job, default), or 'review' (read-only critique "
                     "with a finding list). Role models come from "
                     "WAKU_DELEGATE_MODEL_EXPLORE/_REVIEW or WAKU_DELEGATE_MODEL.\n"
                     "verify: after the job, check the result (py_compile + pytest "
                     "when present) and attach the verdict to the summary. "
                     "Default false; set true for implemented work you are about "
                     "to ship."),
        input_schema={
            "type": "object",
            "properties": {
                "task": {"type": "string",
                         "description": "Plain-English description of the coding job, self-contained"},
                "cwd": {"type": "string",
                        "description": "Absolute path of the repo/directory to work in; omit for a scratch sandbox"},
                "timeout_seconds": {"type": "integer",
                                    "description": "Max seconds to let the sub-agent work (default 600)"},
                "auto_approve": {"type": "boolean",
                                 "description": "Auto-approve the sub-agent's tool calls (default true)"},
                "role": {"type": "string",
                         "description": "'explore' | 'implement' | 'review' (default 'implement')"},
                "verify": {"type": "boolean",
                           "description": "Run py_compile/pytest on the result and report the verdict (default false)"},
            },
            "required": ["task"],
        },
        fn=delegate_task,
        wants_notify=True,
        wants_cancel=True,
    )


def make_parallel_tool(settings: Settings) -> Tool:
    """The parallel fan-out box: N independent chunks -> N sub-agents at once."""

    def delegate_parallel(tasks: list = [], workers: int = 0,
                          timeout_seconds: int = 0, auto_approve: bool = True,
                          role: str = "implement", verify: bool = False,
                          _notify=None, _cancel=None) -> str:
        notify = _notify or (lambda kind, ev: None)
        tasks = [t for t in (tasks or []) if (t or "").strip()]
        if not tasks:
            return ("delegate_parallel needs 'tasks' — an array of self-contained "
                    "chunks (max 8), each in plain English. They run simultaneously, "
                    "each in its own workspace folder.")
        tasks = tasks[:8]
        role = _resolve_role(role)
        n = max(1, min(int(workers or 0) or len(tasks), len(tasks)))
        timeout = int(timeout_seconds) or int(os.getenv("WAKU_DELEGATE_TIMEOUT", "600"))
        timeout = min(timeout, 3600)  # sane ceiling: no runaway day-jobs
        results: list[dict] = [None] * len(tasks)

        def run_one(idx: int):
            results[idx] = _delegate_one(tasks[idx], "", timeout, settings,
                                         auto_approve, notify, _cancel,
                                         role=role, verify=verify)

        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=n) as ex:
            futs = [ex.submit(run_one, i) for i in range(len(tasks))]
            for fu in futs:
                fu.result()

        lines = []
        for i, (task, res) in enumerate(zip(tasks, results), 1):
            head = task.strip().split("\n")[0][:70]
            if res is None:
                lines.append(f"[{i}] {head} ... TIMEOUT")
                continue
            body = res["summary"].replace("\n", " ")[:220]
            lines.append(f"[{i}] {head} ... {'OK' if res['ok'] else 'FAIL'}: {body}")
        return "\n".join(lines)

    return Tool(
        name="delegate_parallel",
        description=("Run up to 8 independent sub-agent jobs AT THE SAME TIME, each "
                     "in its own workspace folder. Pass 'tasks' as an array of "
                     "self-contained chunks (e.g. 'analyze the bottlenecks in folder "
                     "X', 'write the report section about Y', 'summarize file Z'). "
                     "Use when a job splits cleanly into parallel work — this is how "
                     "you finish a big job N times faster instead of one long loop. "
                     "role/verify behave exactly as in delegate_task."),
        input_schema={
            "type": "object",
            "properties": {
                "tasks": {"type": "array",
                          "items": {"type": "string"},
                          "description": "Self-contained sub-tasks (max 8)"},
                "workers": {"type": "integer",
                            "description": "How many to run at once (default: all of them)"},
                "timeout_seconds": {"type": "integer",
                                    "description": "Max seconds per sub-agent (default 600)"},
                "auto_approve": {"type": "boolean",
                                 "description": "Auto-approve tool calls (default true)"},
                "role": {"type": "string",
                         "description": "'explore' | 'implement' | 'review' (default 'implement')"},
                "verify": {"type": "boolean",
                           "description": "Run py_compile/pytest on each result and report verdicts"},
            },
            "required": ["tasks"],
        },
        fn=delegate_parallel,
        wants_notify=True,
        wants_cancel=True,
    )


def _stub(name: str, description: str, box: str) -> Tool:
    def fn(**kwargs) -> str:
        return (f"'{name}' maps to the '{box}' box on the architecture chart and isn't wired "
                f"in yet — it's on the roadmap (coming soon). Tell the user honestly.")

    return Tool(name=name, description=f"[coming soon] {description}",
                input_schema={"type": "object", "properties": {}}, fn=fn)


def make_tools(settings: Settings) -> list[Tool]:
    """Experimental tools, registered only when WAKU_EXPERIMENTAL=1."""
    return [make_delegate_tool(settings), make_parallel_tool(settings)] + [
        _stub(p["name"], p["description"], p["box"]) for p in PLANNED
    ]


PLANNED = [
    {"name": "run_command", "box": "Terminal tool",
     "description": "Run a shell command in a sandbox and read the output — Hermes's 'Terminal' "
                    "tool. Needs a real sandbox + safety surface first."},
    {"name": "browse_web", "box": "Browser tool",
     "description": "Open a page and read/click it — Hermes's 'Browser' tool. (search_web already "
                    "covers read-only web lookups.)"},
    {"name": "schedule_task", "box": "Cron Job",
     "description": "Let the agent schedule its own recurring runs. Today `make brief` + a system "
                    "cron line already does scheduled runs; this would move it in-app."},
]
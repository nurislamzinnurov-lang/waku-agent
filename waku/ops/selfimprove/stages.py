"""Agent stages: plan → implement (optionally parallel workers) → repair.

Each stage is a fresh agent session with its own system prompt and tool set,
so one exhausted context never poisons the next. The plan stage is read-only
and must return a JSON task list; implementation executes it; repair gets the
verification failures and must fix them. Everything flows between stages as
plain text (the only contract), so a stage can be re-run or replaced freely."""

from __future__ import annotations

import json
import re
import threading
from typing import Any

from waku.loop.agent import LoopResult, run_loop
from waku.tools.coding import make_tools
from waku.tools.registry import ToolRegistry

PLAN_SYSTEM = """Ты — стратег GORD. Изучи контекст и верни ТОЛЬКО JSON план улучшений,
без вступления и объяснений (ничего до { и после }):
{
  "summary": "одна строка: что делаем",
  "tasks": [
    {"id": 1, "title": "...", "files": ["waku/tools/xxx.py"], "action": "что именно изменить/добавить, как", "risk": "low|medium|high"}
  ]
}
Правила:
- Задачи маленькие и конкретные, каждая про 1-2 файла. 3-8 задач на запуск.
- Сначала бери идеи из BACKLOG (если есть), потом из анализа кода/ошибок.
- Не предлагай правки .env с ключами, не ломай существующий API без необходимости.
- Если явных проблем нет — найди хотя бы 1-2 улучшения (стиль, надёжность, новые возможности), но не выдумывай бесполезное."""

IMPL_SYSTEM = """Ты — инженер GORD. Тебе дан план (JSON) и контекст. ВЫПОЛНИ план:
- Изучай код перед правкой (file_read / grep_search / glob_search).
- Правь только файлы из плана. Каждую правку делай через file_write (переписывай файл целиком с учётом существующего кода!) или run_command.
- После каждой правки запускай быструю проверку: python -m compileall -q <файл>.
- Правь небольшими шагами. Завершай ответом: что сделано по каждой задаче плана (id: статус done/skipped/частично + почему)."""

REPAIR_SYSTEM = """Ты — ремонтная бригада GORD. Ниже — план, правки и провал проверок.
Найди причину падения (читай код!), почини файлы, снова прогони проверки.
Отвечай: причины падений, какие файлы исправлены, результат повторной проверки."""

_READ_ONLY = {"file_read", "list_dir", "glob_search", "grep_search", "web_fetch"}


def _tools(write: bool) -> ToolRegistry:
    registry = ToolRegistry()
    for t in make_tools():
        if not write and t.name not in _READ_ONLY:
            continue
        registry.register(t)
    return registry


def _extract_json(text: str) -> dict | None:
    for m in re.finditer(r"\{[\s\S]*\}", text):
        candidate = m.group(0)
        try:
            data = json.loads(candidate)
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            continue
    return None


def _call(client, model: str, system: str, messages: list[dict],
           write: bool, max_iterations: int, observer=None) -> LoopResult:
    return run_loop(
        client=client, model=model, system=system, messages=messages,
        tools=_tools(write), max_iterations=max_iterations,
        max_tokens=8192, observer=observer,
    )


def plan_stage(client, model: str, context: str, max_iterations: int) -> tuple[dict, str]:
    result = _call(client, model, PLAN_SYSTEM, [{"role": "user", "content": context}],
                   write=False, max_iterations=max_iterations)
    plan = _extract_json(result.reply)
    if plan is None or "tasks" not in plan:
        return {"summary": result.reply[:500], "tasks": []}, result.reply
    return plan, result.reply


def _task_batches(plan: dict, n: int) -> list[list[dict]]:
    tasks = plan.get("tasks", [])
    if n <= 1 or not tasks:
        return [tasks]
    return [tasks[i::n] for i in range(n)]


def _run_batch(client, model: str, plan: dict, batch: list[dict], write: bool,
               max_iterations: int, observer) -> LoopResult:
    prompt = json.dumps({"summary": plan.get("summary", ""), "tasks": batch},
                        ensure_ascii=False, indent=2)
    return _call(client, model, IMPL_SYSTEM,
                 [{"role": "user", "content": prompt}],
                 write=write, max_iterations=max_iterations, observer=observer)


def implement_stage(client, model: str, plan: dict, write: bool,
                    max_iterations: int, workers: int = 1, observer=None) -> str:
    """Execute the plan. With workers>1 the task list is split and executed by
    that many parallel agent sessions (each with its own client-safe thread)."""
    batches = _task_batches(plan, workers)
    if not batches or all(not b for b in batches):
        return "plan: нет задач для исполнения"
    results: list[LoopResult] = []
    if len(batches) == 1:
        results.append(_run_batch(client, model, plan, batches[0], write,
                                  max_iterations, observer))
    else:
        lock = threading.Lock()

        def work(batch: list[dict], out: list[LoopResult], slot: int) -> None:
            r = _run_batch(client, model, plan, batch, write, max_iterations, observer)
            with lock:
                out.append(r)

        threads = [threading.Thread(target=work, args=(b, results, i))
                   for i, b in enumerate(batches)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        results.sort(key=lambda r: r.iterations)
    return "\n\n---\n\n".join(
        f"[batch {i + 1} · {r.iterations} итераций]\n{r.reply}" for i, r in enumerate(results))


def repair_stage(client, model: str, plan: dict, impl_log: str, verify_log: str,
                 max_iterations: int, observer=None) -> LoopResult:
    prompt = (
        f"ПЛАН:\n{json.dumps(plan, ensure_ascii=False, indent=2)}\n\n"
        f"ОТЧЁТ ИСПОЛНЕНИЯ:\n{impl_log}\n\n"
        f"ПРОВАЛ ПРОВЕРОК:\n{verify_log}"
    )
    return _call(client, model, REPAIR_SYSTEM, [{"role": "user", "content": prompt}],
                 write=True, max_iterations=max_iterations, observer=observer)

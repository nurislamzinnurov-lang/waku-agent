# CODE MAP — где что лежит в этом репозитории (читай ПЕРЕД поиском файлов)

Ты — агент ВНУТРИ этого кода. Не угадывай пути файлов: сначала посмотри сюда.
Все модули под `waku/`. Корень проекта = рабочая директория инструментов.

## Точки входа (CLI)
- `waku/__main__.py` — ЕДИНСТВЕННАЯ точка входа CLI (файла `waku/cli.py` НЕТ, не ищи его). Команды: tui, gui, dashboard, router, sessions, aggregator, selfimprove, voice, telegram, discord, whatsapp, brief, goal, resume, longrun, skill install.
- `waku/gui/app.py` — окно GORD (webview), boot/teardown, убийство процессов.
- `waku/gui/server.py` — HTTP-сервер окна (API + SSE), `_run_turn` (один ход), watchdog, стоп.

## Ядро цикла (Loop Engineering)
- `waku/loop/agent.py` — run_loop: ЕДИНЫЙ цикл хода (reason → act → observe). Здесь: фолбэк стрим→create, ctx_squeeze, антиспин, лимит итераций.
- `waku/loop/models.py` — клиенты провайдеров (OpenAICompatClient, PooledClient), таймауты.

## Память
- `waku/memory/__init__.py` — Memory: гейт, консолидация, MEMORY.md.
- `waku/memory/retrieval_gate.py` — герой-гейт «искать ли память».
- `waku/memory/consolidation.py` — консолидация фактов/эпизодов.
- `waku/memory/procedural/` — скиллы (SKILL.md).

## Репозиторий задач и расходов
- `waku/tools/tasks.py` — задачи (tasks.json): читай/пиши через тулы, НЕ парси файл руками.
- `waku/ops/tracing.py` — трейс-леджер (traces/*.jsonl); сессия пишется через contextvar `current_session` (не ищи поле в файле — оно в поле `session` каждой JSON-записи).
- `waku/ops/pricing.py` — `usage_summary(home)` = агрегация usage.jsonl (by_chat!); GUI отдаёт `/api/usage`.

## Остальное
- `waku/tools/registry.py` — реестр тулов (там регистрируются имена тулов).
- `waku/tools/experimental.py` — сабагенты, спецтулы.
- `waku/ops/longrun.py` — долгие задачи: save/resume (longrun.json).
- `waku/ops/router/` — свой LLM-роутер (отдельный процесс, порт 8787).
- `waku/ops/selfimprove/` — самосовершенствование (dry/apply/deep).
- `.env` — ключи/настройки (WAKU_MAX_ITERATIONS, WAKU_GUI_SILENCE_TIMEOUT, WAKU_MAX_PARALLEL).

## Правила поиска
1. Сначала сюда, потом grep/glob по реальным путям из карты.
2. Если путь не существует (404/not found) — не повторяй его вариации, возьми путь из карты.
3. Команду из задачи можно часто выполнить СРАЗУ (например `uv run waku usage`), а код трогать не надо.

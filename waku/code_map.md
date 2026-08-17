# CODE MAP — где что лежит в этом репозитории (читай ПЕРЕД поиском файлов)

Ты — агент ВНУТРИ этого кода. Не угадывай пути файлов: сначала посмотри сюда.
Все модули под `waku/`. Корень проекта = рабочая директория инструментов.

## Точки входа (CLI)
- `waku/__main__.py` — ЕДИНСТВЕННАЯ точка входа CLI (файла `waku/cli.py` НЕТ, не ищи его). Команды: tui, gui, dashboard, router, sessions, aggregator, selfimprove, voice, telegram, discord, whatsapp, brief, goal, resume, longrun, flow, skill install.
- `waku/gui/app.py` — окно GORD (webview), boot/teardown, убийство процессов.
- `waku/gui/server.py` — HTTP-сервер окна (API + SSE), `_run_turn` (один ход), watchdog, стоп.
- `waku/gui/sse.py` — SSE-кольцо (ring buffer 2000 событий), вынесено из server.py.
- `waku/gui/static/` — фронт окна: index.html + app.js (вся логика) + style.css; `static/pages/` — вкладка «Справочник» (5 HTML).

## Гейтвеи (входы текста)
- `waku/gateway/cli.py` — терминальный чат; `_observer` — ОБЩИЙ обсервер для всех гейтвеев.
- `waku/gateway/tui.py` — Textual-кокпит (чаты, Агенты, Операции).
- `waku/gateway/telegram.py` / `discord.py` / `whatsapp.py` / `voice.py` — боты и голос (voice/apple — macOS-only).

## Ядро цикла (Loop Engineering)
- `waku/loop/agent.py` — run_loop: ЕДИНЫЙ цикл хода (reason → act → observe). Здесь: фолбэк стрим→create, ctx_squeeze, антиспин, лимит итераций.
- `waku/loop/models.py` — клиенты провайдеров (OpenAICompatClient, PooledClient), таймауты.

## Память
- `waku/memory/__init__.py` — Memory: гейт, консолидация, MEMORY.md, session_history, list_sessions, export_markdown.
- `waku/memory/retrieval_gate.py` — герой-гейт «искать ли память».
- `waku/memory/consolidation.py` — консолидация фактов/эпизодов.
- `waku/memory/procedural/` — скиллы (SKILL.md); `semantic/` — факты FTS5 (+supabase опт-ин); `episodic/` — эпизоды sqlite/notion.

## Репозиторий задач и расходов
- `waku/tools/tasks.py` — задачи (tasks.json): читай/пиши через тулы, НЕ парси файл руками.
- `waku/ops/tracing.py` — трейс-леджер (traces/*.jsonl); сессия пишется через contextvar `current_session` (не ищи поле в файле — оно в поле `session` каждой JSON-записи).
- `waku/ops/pricing.py` — `usage_summary(home)` = агрегация usage.jsonl (by_chat!); GUI отдаёт `/api/usage`.

## Тулы
- `waku/tools/registry.py` — реестр тулов (там регистрируются имена тулов); `tools/__init__.py` — build_registry (фабрика по флагам).
- `waku/tools/tasks.py` — задачи (tasks.json); `experimental.py` — delegate_task в pi; `mcp_client.py` — MCP-мост; `calendar.py` — create_event (флагман); `coding.py` — файлы/команды; `search.py` — веб-поиск; `memory_admin.py` — manage_memory/update_soul; `apple.py`/`google_calendar.py` — календари macOS/Google (опт-ин).

## Ops (сервисный слой)
- `waku/ops/longrun.py` — долгие задачи: save/resume (longrun.json).
- `waku/ops/router/` — свой LLM-роутер (отдельный процесс, порт 8787).
- `waku/ops/selfimprove/` — самосовершенствование (dry/apply/deep).
- `waku/ops/journal.py` — per-session tool-журнал (.waku/journal/*.jsonl), tail в system-промпт.
- `waku/ops/dashboard.py` — дашборд :7777 (второй HTTP-сервер, монолит); `ops/static/` — его фронт.
- `waku/ops/sessions.py` — зеркало opencode.db (FTS-поиск по архиву); `ops/tracing.py` — трейсы; `ops/usage_cli.py` — расходы; `ops/pricing.py` — прайсы; `ops/catalog.py` — каталог моделей; `ops/arena.py`/`judge.py`/`scoring.py`/`compare_history.py`/`coding_eval.py` — эвалы; `ops/flow.py` — rail-флоу; `ops/brief.py` — бриф; `ops/aggregators.py` — управление внешними агентами; `ops/settings_api.py` — настройки; `ops/release_gate.py` — гейт; `ops/show_trace.py` — просмотр трейсов; `ops/whiteboard/` — генераторы Excalidraw.
- `waku/runtime/session.py` — сборка рабочей памяти (SOUL + TASK_DISCIPLINE + история), build_system.
- `.env` — ключи/настройки (WAKU_MAX_ITERATIONS, WAKU_GUI_SILENCE_TIMEOUT, WAKU_MAX_PARALLEL).

## Тесты и документация
- `evals/deterministic/` — 45 pytest-файлов (0/1, оффлайн; live-тир только test_tool_trigger.py); `evals/judge/` — LLM-as-judge; `evals/dataset.jsonl` — 11 тул-кейсов.
- `docs/stress/` — 3 прогона стресс-аудита (run-1/2/3); `scripts/stress/` — драйверы/проверки стресса (разовые).
- Полный аудит каждого файла: `docs/AUDIT-GORD.md` (17.08.2026).

## Правила поиска
1. Сначала сюда, потом grep/glob по реальным путям из карты.
2. Если путь не существует (404/not found) — не повторяй его вариации, возьми путь из карты.
3. Команду из задачи можно часто выполнить СРАЗУ (например `uv run waku usage`), а код трогать не надо.

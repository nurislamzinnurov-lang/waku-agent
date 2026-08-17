# АУДИТ GORD — полный обход каждого файла

Дата: 17.08.2026. База: ветка main, HEAD 9ab272d. Метод: чтение кода по файлам + git-история + 3 параллельных аудитора. Репозиторий: форк waku-agent (origin=ShenSeanChen/waku-agent, gord=nurislamzinnurov-lang/GORD).

## Как читать

Аудит сгруппирован по папкам — каждая папка это логическая зона. В каждой таблице: файл | строк | назначение | статус/риски. Статусы: ✅ ок, ⚠️ внимание, 🔴 проблема.

## Сводка (топ-проблемы)

1. 🔴 `waku/gui/server.py` (1487 стр.) — монолит №1: ~70 функций, 25+ роутов, ~15 глобальных словарей. Кандидат на разбиение (sse.py уже вынесен). Разбивать по секциям `_model*`/`_agents*`/`_tasks*`/`_term*`.
2. 🔴 `waku/ops/dashboard.py` (989 стр.) + два независимых фронта (`gui/static/` и `ops/static/`) — монолит №2, дублирует архитектуру gui/server.py. В code_map.md/ops/README.md заявлено «dashboard — единственный модуль, знающий про HTTP» — уже неверно.
3. 🔴 Тройное дублирование «провайдеры + пул ключей + ретраи»: `loop/models.py` PROVIDERS (13 провайдеров), `ops/router/` (defaults.py + models.json + server.py) — три параллельные реализации с расходящимися списками моделей.
4. 🔴 **Секрет в git-истории**: `tmp/domains/deploy2.ps1` содержал живой Cloudflare API-токен (`cfat_...`) и account ID. Файл удалён из индекса, но остался в истории — нужен ротация токена и чистка истории (git filter-repo + force push).
5. ⚠️ Незакоммиченный WIP в hot path: `waku/ops/journal.py` + `evals/deterministic/test_journal.py` (untracked) и правки в 5 файлах (test_loop_resilience.py, app.py, loop/agent.py, memory/__init__.py, runtime/session.py) — нарушает правило проекта «никогда не оставлять незакоммиченное».
6. ⚠️ macOS-мёртвый код на Windows-машине: `gateway/voice.py`, `tools/apple.py` (осознанно, опт-ин).
7. ⚠️ Хардкод машины юзера: `ops/aggregators.py` `_SEED` — абсолютные пути `C:\Users\1-PC\...` закоммичены.
8. ⚠️ Ловушка `tools/registry.py` execute(): тул с флагами `wants_notify` И `wants_cancel` получит только `_notify`, `_cancel` потеряется (сейчас таких тулов нет).
9. ⚠️ `FUNDING.yml` — аккаунт апстрима (ShenSeanChen), у форка ведёт не на того.

---

## waku/ — ядро (корень пакета)

| Файл | Строк | Назначение | Статус |
|---|---|---|---|
| `app.py` | 262 | Сборочный чертёж: Waku.respond() = один полный ход (окно истории, роутинг на small-модель, max_rounds-чекпойнты, консолидация на daemon-потоке) | ⚠️ незакоммичен (journal); regex task_hint — хрупкая эвристика |
| `config.py` | 109 | Settings: все ручки как env, документированы | ✅ чисто (env читается на импорт) |
| `db.py` | 141 | state.db: SQLite WAL + FTS5-триггеры, индексы, аддитивная миграция, connect-ретраи 5x | ✅ чисто; FTS-триггеры синхронные |
| `__init__.py` | 8 | __version__ + docstring 4 столпов | ✅ |
| `__main__.py` | 106 | Единственная CLI-точка входа, 20 команд | ✅ кандидат на dict-диспетчер |
| `code_map.md` | 37 | Карта путей для агента | ⚠️ была устаревшей — обновлена 17.08 |

## waku/gateway/ — входы текста

| Файл | Строк | Назначение | Статус |
|---|---|---|---|
| `cli.py` | 102 | Терминальный чат + /memory, /resume, /checkpoint; `_observer` — общий для всех гейтвеев | ✅ |
| `tui.py` | 847 | Textual-кокпит: чат, вкладки Агенты/Операции | ⚠️ монолит UI (3 вкладки + CSS в одном файле) |
| `telegram.py` | 148 | Long-polling, allowlist, фоновый поллер для дашборда | ✅ |
| `discord.py` | 231 | Бот deny-by-default (TurnBudget, allowlist, изоляция DISCORD_HOME) | ✅ образцовый should_answer |
| `whatsapp.py` | 322 | WhatsApp Business webhook (HMAC, 24h-окно) | ✅ самый капризный в настройке |
| `voice.py` | 360 | Голос: push-to-talk, wake word, TTS | ⚠️ macOS-only (say/Kokoro) — на этой машине мёртвый код |

## waku/gui/ — окно GORD

| Файл | Строк | Назначение | Статус |
|---|---|---|---|
| `server.py` | 1487 | HTTP-бэкенд окна: 25+ роутов, per-session views (MAX_VIEWS=60), watchdog, hard-stop | 🔴 монолит №1, известный кандидат на разбиение |
| `sse.py` | 84 | SSE ring-buffer (2000 событий, cursor per conn) | ✅ вынесен из server.py 14.08 |
| `app.py` | 386 | Окно: boot/teardown, single-instance (gord.pid), kill-деревья, watchdog 45s | ✅ много Windows-специфики осознанно |
| `static/index.html` | 268 | Shell окна: сайдбар, 10 вкладок | ✅ |
| `static/app.js` | 1426 | Вся логика фронта одним файлом | ⚠️ второй монолит фронта |
| `static/style.css` | 1187 | Дизайн-токены opencode-палитры (почти монохром) | ✅ |
| `static/pages/*` | 5 файлов | Вкладка «Справочник»: index/cheats/keys/models/setup + pages.css | ✅ |

## waku/loop/ — цикл

| Файл | Строк | Назначение | Статус |
|---|---|---|---|
| `agent.py` | 396 | THE LOOP: стрим→create фолбэк, ретраи с backoff, ctx_squeeze + LLM-компакция, антиспин, семафор параллельности, heartbeat, cancel | ⚠️ ядро, всё протестировано; незакоммиченные правки |
| `models.py` | 442 | 13 провайдеров, PooledClient (round-robin), OpenAICompatClient, reassembly tool_calls | ✅; hardcoded id моделей устаревают |

## waku/memory/ — память

| Файл | Строк | Назначение | Статус |
|---|---|---|---|
| `__init__.py` | 204 | Фасад Memory: гейт-ретревл, matching_skills, log_chat, session_history, list_sessions (один SQL), export_markdown, maybe_consolidate | ⚠️ незакоммиченные правки |
| `consolidation.py` | 97 | Дистилляция чатов в факты/эпизоды, капы MAX_ROWS=120/40k, дедуп | ✅ failed-run не теряет лог |
| `retrieval_gate.py` | 69 | «искать ли память» — одно решение small-моделью, timeout 5s, fail-open | ✅ |
| `episodic/store.py` | 57 | Эпизоды SQLite + FTS | ✅ |
| `episodic/notion_store.py` | 164 | Notion-адаптер | ⚠️ `_query_all()` тянет ВСЕ страницы без кэша (опт-ин) |
| `procedural/loader.py` | 109 | Загрузчик SKILL.md, рескан по mtime раз в 2s | ✅ |
| `procedural/installer.py` | 54 | `waku skill install` (github/gist→raw) | ✅ |
| `semantic/store.py` | 102 | Факты FTS5 (BM25), кириллица, дедуп | ✅ |
| `semantic/supabase_store.py` | 58 | pgvector-путь (RPC match_chunks) | ✅ без CRUD-полноты |

## waku/ops/ — сервисный слой

| Файл | Строк | Назначение | Статус |
|---|---|---|---|
| `aggregators.py` | 188 | Управление внешними агентами (router/HermesOps): probe/start/stop | 🔴 `_SEED` — абсолютные пути юзера закоммичены |
| `arena.py` | 245 | Гонка N моделей, изолированные temp-home, live-SSE | ✅ |
| `brief.py` | 35 | Утренний бриф + outbox | ✅ |
| `browser_agent.py` | 162 | Синглтон Waku для браузерного гейтвея, ротация сессий | ✅ |
| `catalog.py` | 211 | Каталог моделей (3 источника), кэш 5 мин, pinned-шортлист | ✅ |
| `coding_eval.py` | 183 | SWE-bench-стиль через pi, вердикт = exit code verify | ✅ |
| `compare_history.py` | 140 | JSONL-скорборд гонок (50 runs) | ✅ |
| `dashboard.py` | 989 | Дашборд :7777 — кокпит всех столпов | 🔴 монолит №2; импортирует приватные `aggregators._load/_pid_file/_pid_alive` |
| `flow.py` | 394 | Rail-флоу: стадии через CLI, отчёты md/html | ✅ свежая фича |
| `journal.py` | 67 | per-session tool-журнал (.waku/journal/*.jsonl), tail в system-промпт | 🔴 НЕ ЗАКОММИЧЕН, работает в hot path |
| `judge.py` | 101 | LLM-судья 0-10, семафор 2, ретраи 429 | ✅ |
| `longrun.py` | 184 | Чекпойнт долгих задач, goal/resume CLI | ✅ |
| `pricing.py` | 188 | Прайс-таблицы, кэш из каталога, usage_summary | ✅ |
| `release_gate.py` | 92 | make gate: deterministic 100%, judge при ключе | ✅ |
| `scoring.py` | 59 | Единственный детерминированный скорер | ✅ |
| `sessions.py` | 275 | Зеркало opencode.db (без 950MB event), FTS trigram | ✅ |
| `settings_api.py` | 177 | read/write настроек, whitelist env-имён, rebuild без рестарта | ✅ |
| `show_trace.py` | 177 | Терминальный просмотр трейсов | ✅ |
| `tracing.py` | 190 | Трейс-леджер JSONL + OTel, contextvar current_session | ✅ |
| `usage_cli.py` | 82 | `waku usage` | ⚠️ импортирует приватные `tasks._load/_present` |
| `README.md` | 54 | Карта стрелок зависимостей | ⚠️ устарела («dashboard — единственный HTTP») |
| `router/defaults.py` | 50 | DEFAULT_PROVIDERS + цепочка фолбэков | ⚠️ третья копия списка провайдеров |
| `router/server.py` | 276 | FastAPI роутер :8787, OpenAI-совместимый, _Upstream с пулом ключей | ⚠️ свой пул ключей и _RETRY_HINTS — дубль models.py |
| `router/models.json` | 261 | Ручной каталог моделей (200+ id dashscope) | ⚠️ будет устаревать |
| `selfimprove/*` | 3+90+140+196 | dry/apply/deep, verify (compileall+pytest), git-чекпойнты | ✅ |
| `whiteboard/*` | 4 генератора | Excalidraw-доски для docs (разовые скрипты) | ✅ |
| `static/*` | 10 файлов | Фронт дашборда :7777 (js/: util, memory, models, render, diagram, views 518, compare 547, dock, main) | ✅ по README-карте |

## waku/runtime/

| Файл | Строк | Назначение | Статус |
|---|---|---|---|
| `session.py` | 299 | Сборка рабочей памяти: DEFAULT_SOUL + TASK_DISCIPLINE (системный промпт ~170 строк правил «акт, не обещай»), build_system + journal tail | ⚠️ незакоммичен; промпт живёт в .py-строке, трудно править |

## waku/tools/ — тулы

| Файл | Строк | Назначение | Статус |
|---|---|---|---|
| `__init__.py` | 92 | build_registry — фабрика по флагам настроек + MCP-мост | ✅ |
| `apple.py` | 224 | Calendar/Mail/Reminders/Notes через AppleScript | ⚠️ macOS-only на Windows |
| `calendar.py` | 431 | create_event (флагман), list_events; SQLite+ICS всегда, Apple/Google опт-ин | ⚠️ три бэкенда в одном файле — кандидат на разбиение |
| `coding.py` | 193 | file_read/write, list_dir, glob/grep, run_command (cancel), web_fetch | ✅ |
| `experimental.py` | 333 | delegate_task в pi (json-mode), честный учёт токенов; скелеты terminal/browser/cron | ✅ |
| `google_calendar.py` | 182 | Google OAuth клиент | ✅ CLIENT_ID/CLIENT_SECRET пустые осознанно |
| `mcp_client.py` | 100 | Мост sync-loop ↔ async MCP | ✅ таймауты, скип битых |
| `memory_admin.py` | 146 | manage_memory CRUD, update_soul (append-only), create_skill | ✅ |
| `messages.py` | 39 | send_message в outbox | ✅ |
| `notes.py` | 40 | save_note в facts | ✅ |
| `registry.py` | 67 | Tool + ToolRegistry (register/schemas/execute) | ⚠️ ловушка wants_notify/wants_cancel |
| `search.py` | 99 | search_web: DDG HTML / Tavily | ✅ DDG-парсинг хрупкий (осознанно) |
| `tasks.py` | 102 | create_task/update_task/list_tasks, анти-дубликаты | ✅ |
| `workspace.py` | 120 | Датированный workspace для pi + MANIFEST + авто-ран | ✅ |

---

## evals/ — тесты (45 детерминированных + judge + датасеты)

Детерминированные: 45 файлов, 273 тест-функции (~350+ с параметризацией), 1 live-файл (test_tool_trigger.py, 11 кейсов из dataset.jsonl, скипается без ключа). Все оффлайн-тесты гоняют фейк-LLM (ScriptedClient), без сети и ключей.

| Файл | Тестов | Дата | Назначение |
|---|---|---|---|
| test_all_history.py | 3 | 08-13 | Таймлайн «All messages» через `__all__` |
| test_apple_calendar.py | 3 | 08-13 | Генерация AppleScript (2 кейса скипаются вне macOS) |
| test_apple_tools.py | 7 | 08-13 | Запрет `whose`, таймауты osascript (регрессия «висели 75с») |
| test_browser_agent.py | 3 | 08-13 | rebuild агента не теряет сессию |
| test_cli_memory.py | 2 | 08-13 | CLI /memory |
| test_coding_eval.py | 9 | 08-14 | Вердикт = exit code verify, pi застаблен |
| test_compare_history.py | 6 | 08-13 | JSONL-скорборд арены |
| test_consolidation.py | 11 | 08-13 | Порог консолидации, никогда не терять лог |
| test_dashboard_routes.py | 6 | 08-13 | Характеризационная сетка роутов (для рефакторинга) |
| test_delegate.py | 9 | 08-14 | delegate_task: флаги, токены, таймауты |
| test_discord_access.py | 11 | 08-13 | should_answer + TurnBudget (регрессия инцидента) |
| test_episodic_store_switch.py | 15 | 08-13 | Переключатель sqlite↔notion |
| test_experimental_toggle.py | 4 | 08-13 | WAKU_EXPERIMENTAL |
| test_flow.py | 6 | 08-16 | CLI flow, сабпроцессы |
| test_gcal_oauth.py | 4 | 08-13 | OAuth InstalledAppFlow |
| test_google_calendar.py | 7 | 08-13 | Google опт-ин, local-first |
| test_gui_backend.py | 13 | 08-17 | SSE-кольцо, /api/health, watchdog, hard-stop |
| test_history_window.py | 2 | 08-13 | Скользящее окно истории |
| test_journal.py | 6 | 🔴 нет коммита | Журнал тулов + цель сессии в промпт |
| test_judge.py | 5 | 08-13 | Парсинг JSON судьи, clamp, деградация |
| test_loop_resilience.py | 15 | 08-17 (M) | Фолбэк стрима, ретраи, анти-спин, компакция, heartbeat |
| test_models.py | 5 | 08-13 | xai/deepseek/minimax конфиги |
| test_notion_episodes.py | 11 | 08-13 | Notion add/recent/search/delete |
| test_parallel_chats.py | 3 | 08-15 | 3 параллельных чата, sid-изоляция, Stop |
| test_pinned_models.py | 12 | 08-14 | Шортлист models.json |
| test_postturn_bg.py | 1 | 08-16 | Консолидация не блокирует respond |
| test_providers.py | 9 | 08-13 | Таблица PROVIDERS + PRICING |
| test_retrieval_gate.py | 11 | 08-13 | Гейт fail-open |
| test_runtime_data_is_ignored.py | 4 | 08-13 | git check-ignore секретов (критично) |
| test_scoring.py | 6 | 08-13 | check_case + dataset.jsonl |
| test_session_resume.py | 5 | 08-13 | Ресьюм после рестарта |
| test_session_rotation.py | 5 | 08-13 | Ротация тредов + сброс оверрайдов |
| test_shootout.py | 6 | 08-13 | Импорт scripts/shootout.py, markdown-отчёт |
| test_show_trace.py | 4 | 08-13 | Рендер trace.jsonl |
| test_skill_encoding.py | 4 | 08-13 | SKILL.md всегда UTF-8 (GBK-ловушка) |
| test_soul_dupes.py | 2 | 08-17 | update_soul без дублей правил |
| test_soul_rules.py | 7 | 08-17 | SOUL-правила GORD (без «не могу», EXECUTIVE) |
| test_speakable.py | 2 | 08-13 | Стрип эмодзи перед TTS |
| test_static_assets.py | 3 | 08-13 | index.html ↔ js-файлы: битые ссылки |
| test_tool_trigger.py | 6+11 | 08-13 | 🔴 LIVE-тир: весь dataset.jsonl на реальной модели (worldcup-final флейкает) |
| test_trace_encoding.py | 5 | 08-13 | Трейсы UTF-8 |
| test_turn_meta.py | 3 | 08-14 | Мета хода в chat_log |
| test_wake_word.py | 2 | 08-13 | Фаззи-матчер |
| test_working_memory.py | 4 | 08-16 | Часы HH:MM, «ACT NEVER PROMISE» |
| test_workspace.py | 6 | 08-13 | Воркспейс pi: dated-папки, автозапуск |

Инфраструктура: `conftest.py` (sys.path-шим), `helpers.py` (ScriptedClient, make_waku, HAS_KEY — ворота live-тира), `dataset.jsonl` (11 тул-кейсов), `coding.jsonl` (2 кейса), `judge/` (test_response_quality.py + anthropic_judge.py, live DeepEval, `make eval-judge`). Дубли: test_shootout↔test_scoring (осознанно), test_episodic_store_switch↔test_notion_episodes (почти одинаковые фейки).

## scripts/, sql/, examples/, docs/

| Файл | Назначение | Статус |
|---|---|---|
| `scripts/demo_seed.py` | 🔴 Сброс .waku в демо-состояние (бэкап + --yes-гейт). Только с явного разрешения! | опасный деструктор |
| `scripts/shootout.py` | Live-бенчмарк моделей, тратит деньги | ✅ |
| `scripts/validate_skills.py` | CI-валидация SKILL.md | ✅ |
| `scripts/stress/*` (6 файлов) | Разовые инструменты стресс-аудита: драйвер (гоняет 5 чатов по 8 проектам юзера!), probe3/4/5 (дампы chat_log с поломанными хардкод-путями), verify/2 (поллинг busy) | ⚠️ разовые, probe-пути сломаны кодировкой — не запускать |
| `sql/init_supabase.sql` | pgvector-RAG схема, в GORD не используется | ⚠️ апстрим-путь апгрейда |
| `examples/mcp.demo.json` + `mcp_demo_server.py` | Демо MCP-сервера (2 тула) | ✅ при `[mcp]` |
| `docs/architecture.md`, `benchmarks.md`, `DEMO-CHECKLIST.md`, `filming-prompts.md`, `kimi-k3-explained.md`, `pi-agent.md`, `stack-report.md`, `whiteboards/*`, `architecture.html`, `architecture-whiteboard.png` | Учебные материалы апстрима (видео Sean) | ⚠️ для GORD-юзера не нужны; specs/2026-08-14-gui-harden-design.md — ЕДИНСТВЕННЫЙ форк-документ, актуален |
| `docs/stress/run-1/2/3/` | 3 прогона стресс-аудита 8 проектов юзера (run-1 недозаписан, run-2 потерян — только driver.log, run-3 полный) | ✅ перемещены сюда 17.08 |

## skills/ — скиллы

21 SKILL.md + TEMPLATE.md + community/. 14 системных суперпауэрсов (using-superpowers, brainstorming, writing/executing-plans, systematic-debugging, TDD, verification-before-completion, requesting/receiving-code-review, subagent-driven-development, dispatching-parallel-agents, using-git-worktrees, finishing-a-development-branch, writing-skills) + 7 кастомных GORD: customize-opencode, hallmark, keys-hunter (95 стр. + keys_hunter.py 449 + web_keys.py 316), long-run, weekly-brief, schedule-meeting, community/meeting-prep. Все в UTF-8, валидны.

## Корень проекта

| Файл | Назначение | Статус |
|---|---|---|
| `CLAUDE.md` | Конвенции + GORD-window recovery (gord.bat force/kill/status) | ✅ актуально |
| `README-GORD.md` | Инструкция юзера GORD | ✅ актуально |
| `README.md` | Оригинальный README апстрима | ⚠️ апстрим-материал |
| `pyproject.toml` | База + extras; fastapi/uvicorn/httpx добавлены GORD (роутер) | ✅ |
| `Makefile` | 15 целей | ⚠️ дубль .PHONY (строки 11-12) |
| `gord.bat` / `gord-menu.bat` / `install.bat` / `dashboard.bat` / `waku.bat` | Лаунчеры Windows | ⚠️ gord.bat CP866: кириллица в эхо — кракозябры (косметика) |
| `.env.example` | Полный шаблон env (11 ключей + guardrails + опт-ины) | ✅ пиннут тестом без значений |
| `.gitignore` | Покрывает .waku, секреты, кэши | ✅ дополнен 17.08 (router_*.log, .deepeval/) |
| `.github/` | CI validate-skills.yml, шаблоны | ⚠️ FUNDING.yml — аккаунт апстрима |
| `.agents/`, `.claude/`, `.pi/`, `pi-pokedex/` | Покедекс-демо: полные дубли хешей между .agents/skills/pokedex ↔ pi-pokedex/skills/pokedex и .pi/extensions/pokemon-battle.ts ↔ pi-pokedex/extensions | ⚠️ дубли, канон — pi-pokedex/ |

## Что сделано при реорганизации (17.08)

1. `stress_*.py` (6 файлов) → `scripts/stress/`
2. `stress_report/` → `docs/stress/run-1/`, `stress_report_r1/` → `run-2/`, `stress_report_r2/` → `run-3/` (driver.log внутри соответствующих)
3. `tmp/` (4 файла: лендинги zinnurov-tv/Novikov TV + deploy2.ps1 с CF-токеном) → вынесены в `C:\Users\1-PC\Desktop\ИИ\tmp\gord-out\` и удалены из git-индекса
4. `router_err.log`, `router_out.log` (пустые), `.deepeval/` (телеметрия) — удалены из индекса, добавлены в .gitignore
5. `.waku-dash.log`, `__pycache__/` — удалены с диска
6. `waku/code_map.md` — обновлён (добавлены whatsapp, journal, flow, sse, pages, whiteboard, docs/stress, scripts/stress)

## Рекомендации (по приоритету)

1. 🔴 Ротировать Cloudflare-токен из deploy2.ps1 и почистить историю git (filter-repo + force push) — токен до сих пор в истории.
2. 🔴 Закоммитить journal-связку (waku/ops/journal.py + test_journal.py + 5 файлов) — работает в hot path незакоммиченным.
3. ⚠️ Разбивать gui/server.py и ops/dashboard.py по секциям (после закрытия GUI-регрессий).
4. ⚠️ Выпилить `_SEED` с путями юзера из aggregators.py (в .waku/config или env).
5. ⚠️ FUNDING.yml → аккаунт юзера.
6. ⚠️ Убрать дубли покедекса (канон — pi-pokedex/, удалить .pi/extensions и .agents/skills/pokedex).
7. ⚠️ Makefile: убрать дубль .PHONY.
8. Понадобится ли: sql/init_supabase.sql, examples/mcp, docs-материалы апстрима — решать юзеру.

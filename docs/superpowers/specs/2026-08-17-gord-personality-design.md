# Спека: слой личности GORD — порт из opencode (17.08.2026)

Цель: встроить в GORD рабочий механизм моих чатов (opencode): правила тона
(PERSONALITY.md), файловую хронику (GORD_MEMORY.md) и вопрос-тул (ask_user).
Стабильность = «всегда отвечает как надо, ничего не теряется».

## Пакет 1 — Личность
- `.waku/PERSONALITY.md` (создаётся из DEFAULT_PERSONALITY в `ops/persona.py`).
- Правила: макс 2-3 предложения, сначала действия, без жирного/списков,
  тёплый тон, один вопрос за ответ, важное — на диск, при неуверенности —
  ask_user, не додумывать.
- Инжекция в `runtime/session.py:build_system` (mtime-кэш как SOUL.md).

## Пакет 2 — GORD_MEMORY.md
- `.waku/GORD_MEMORY.md`: хроника «дата — тема — итог» каждого хода.
- `ops/persona.py:log_turn()` — детерминированная запись без LLM (тема =
  первые 80 символов запроса, итог = первые 120 символов ответа, имена тулов).
- Хук в `app.py:respond()` после persist (best-effort, never raise).
- Tail (~10k символов) инжектится в build_system каждый ход.
- Кап файла 200k символов (остаётся хвост).

## Пакет 3 — ask_user
- `ops/ask.py`: `.waku/ask.json` — save/load/answer/consume (lock, best-effort).
- `tools/ask.py` + регистрация в `tools/__init__.py`: ask_user(question, options).
- Инжект в build_system: pending → «заверши ход, жду ответа»; answered →
  «ответ юзера: …» + consume.
- GUI: `GET/POST /api/ask` в `gui/server.py`; модалка в `app.js`/`style.css`
  (показ после done/stopped и при старте).
- CLI: при pending — печать вопроса + input() перед ходом.

## Пакет 4 — правила в промпт
Текст в DEFAULT_PERSONALITY (запись на диск, вопрос вместо додумывания).

## Тесты (evals/deterministic/)
- `test_personality.py`: создание файла, инжекция, mtime-кэш, memory tail.
- `test_memory_log.py`: log_turn пишет строку, кап, respond() логирует.
- `test_ask_tool.py`: save не дублирует pending, answer+consume, инжект блоков.

Порядок: 1 → 2 → 3 → 4, гейт, коммит «feat(persona): opencode personality layer».

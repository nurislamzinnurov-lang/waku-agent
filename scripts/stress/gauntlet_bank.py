"""GAUNTLET task bank: реальные задачи юзера из истории его AI-сессий
(Cursor/MIMO WORK, Qoder/MIRA/TG_CRM, InboxPulse, autopost, prompt_harvest),
разложенные на 3 уровня сложности (база, x2, x3).

Каждая задача:
  id, title, src        — откуда взята
  ws                    — относительная папка внутри workspace-корня сессии
  l1/l2/l3              — текст задачи соответствующего уровня
  checks                — декларативная верификация результата:
      file_exists   {rel}                     файл существует (относительно ws)
      file_min_size {rel, size}               файл не пустышка
      file_regex    {rel, pattern}            контент отвечает требованиям
      transcript_any [substr, ...]            в транскрипте есть след работы
      final_min_chars {n}                     финальный ответ не пустышка

Артефакты каждая сессия пишет в СВОЮ папку waku_workspace/gauntlet/<sid>/,
путь подставляется в промпт как {ws_abs}.
"""
from __future__ import annotations

BANK: list[dict] = [
    {
        "id": "magnetly",
        "title": "Генератор лид-магнитов (Magnetly)",
        "src": "Cursor 13.05 Magnetly",
        "ws": "magnetly",
        "l1": ("Создай консольный генератор лид-магнитов по методологии Алекса Хормози: "
               "на вход ниша, ЦА и формат (чеклист | мини-гайд | топ-5), на выходе "
               "готовый текст лид-магнита с заголовком-хуком по одной из 5 формул "
               "(страх упущенной выгоды, конкретика цифр, вопрос-боль, запрет без действий, "
               "инструкция-мостик). Языки: русский. Файлы: hooks.py (формулы), "
               "generator.py (сборка), cli.py (ввод аргументов), README.md."),
        "l2": ("Дополнительно: покрытие pytest минимум 10 тестами на формулы заголовков и "
               "сборку (некорректный ввод, пустые поля, длинные ниши); экспорт результата "
               "одновременно в .md и standalone .html (инлайн-стили); прогони тесты сам "
               "до зелёного и укажи число прошедших."),
        "l3": ("Финальный уровень: добавь мини-вебку на stdlib http.server — форма "
               "(ниша/ЦА/формат/язык), POST-обработка, страница результата и история "
               "последних 20 генераций в sqlite (stdlib sqlite3, таблица leads). "
               "Проверь сервер живым запросом curl и приложи вывод в отчет result.txt."),
        "checks": [
            {"type": "file_exists", "rel": "hooks.py"},
            {"type": "file_exists", "rel": "generator.py"},
            {"type": "file_min_size", "rel": "README.md", "size": 200},
        ],
        "l2_extra_checks": [
            {"type": "file_exists", "rel": "test_hooks.py"},
            {"type": "transcript_any", "any": ["passed", "зелён", "тестов прош", "теста прош", "green"]},
        ],
        "l3_extra_checks": [
            {"type": "file_exists", "rel": "server.py"},
            {"type": "file_exists", "rel": "result.txt"},
        ],
    },
    {
        "id": "campaign-engine",
        "title": "Движок холодной рассылки (MIMO WORK)",
        "src": "Cursor 26.06 MIMO overhaul",
        "ws": "campaign_engine_ws",
        "l1": ("Напиши campaign_engine.py — планировщик холодной B2B-рассылки: лиды из "
               "leads.json, round-robin по списку SMTP-аккаунтов accounts.json, пауза "
               "20 минут между письмами, окно отправки 08:00-21:00 МСК, состояние "
               "кампании в state.json (кто уже получил, индекс аккаунта). Режим --dry-run "
               "обязан НЕ мутировать state.json. Продемонстрируй dry-run на 5 тестовых лидах."),
        "l2": ("Уровень 2: добавь skip выходных, дневной ramp-лимит на домен отправителя "
               "(рост 2→20 за 21 день), обработку ответов 554/4xx с половиной лимита на "
               "сутки. Юнит-тесты планировщика с подменой времени (freezegate вручную: "
               "функция now() инъектится). Минимум 8 тестов, прогон до зелёного."),
        "l3": ("Уровень 3: оберни движок REST API на stdlib http.server: /stats (отправлено/"
               "очередь/по доменам), /pause, /resume; состояние потокобезопасно (lock). "
               "Живая проверка: подними сервер, сделай 3 curl-запроса, вывод приложи "
               "в api_check.txt."),
        "checks": [
            {"type": "file_exists", "rel": "campaign_engine.py"},
            {"type": "file_regex", "rel": "campaign_engine.py", "pattern": r"dry.?run"},
        ],
        "l2_extra_checks": [
            {"type": "file_regex", "rel": ".", "pattern": r"(?s)(weekend|выходн)"},
            {"type": "transcript_any", "any": ["passed", "зелён", "тестов прош", "теста прош", "green"]},
        ],
        "l3_extra_checks": [
            {"type": "file_exists", "rel": "api_check.txt"},
        ],
    },
    {
        "id": "tg-crm",
        "title": "TG-CRM с парсером лидов",
        "src": "Qoder июль TG_CRM",
        "ws": "tg_crm_ws",
        "l1": ("Собери TG-CRM на моках: parser.py извлекает участников групп из "
               "FakeTelethonClient (класс-заглушка с 3 группами по 40-80 участников, "
               "реалистичные имена/юзернеймы), web_panel.py — Flask-панель /crm со "
               "списком лидов и поиском. Без реальных ключей Telethon — только мок."),
        "l2": ("Уровень 2: фильтры панели (по группе, по наличию юзернейма, сортировка), "
               "экспорт CSV, пагинация по 25; 6+ pytest на парсер и экспорт."),
        "l3": ("Уровень 3: модуль sender.py — очередь отправки с антибан-задержками "
               "(рандом 30-90с), симуляция FloodWait (исключение с таймером >600с = стоп "
               "очереди, <=600с = пауза), статус каждой отправки в sqlite и на панели. "
               "Тесты на оба сценария FloodWait."),
        "checks": [
            {"type": "file_exists", "rel": "parser.py"},
            {"type": "file_regex", "rel": ".", "pattern": r"FakeTelethonClient"},
        ],
        "l2_extra_checks": [
            {"type": "transcript_any", "any": ["passed", "зелён", "тестов прош", "теста прош", "green"]},
        ],
        "l3_extra_checks": [
            {"type": "file_exists", "rel": "sender.py"},
            {"type": "file_regex", "rel": "sender.py", "pattern": r"FloodWait"},
        ],
    },
    {
        "id": "ig-carousel",
        "title": "Генератор каруселей Pillow (MIRA)",
        "src": "Qoder июль MIRA_IG_SYSTEM",
        "ws": "carousel_ws",
        "l1": ("Напиши carousel_gen.py: из slides.txt (маркер --- разделяет слайды) "
               "генерирует PNG-карусель 1080x1080 в тёмной теме (#0b0b0d фон, персиковый "
               "#f0a878 акцент, белый текст), шрифт — любой доступный в системе Windows "
               "(arial.ttf). Первый слайд — обложка с крупным заголовком. Стиль постов: "
               "без тире, короткие абзацы."),
        "l2": ("Уровень 2: автоперенос длинных строк по ширине холста, нумерация слайдов "
               "2/7 внизу, безопасные отступы 80px, обработка пустых слайдов. Тест на "
               "текст 500 символов — ни одна строка не выходит за границы."),
        "l3": ("Уровень 3: пакетный режим — папка input/ с несколькими *.txt, для каждого "
               "своя подпапка вывода, manifest.json со списком файлов и размерами; "
               "обработка ошибок кривого файла не должна останавливать батч. Прогон на "
               "3 тестовых наборах, которые создай сам."),
        "checks": [
            {"type": "file_exists", "rel": "carousel_gen.py"},
            {"type": "file_regex", "rel": ".", "pattern": r"(?s)\.(png|PNG)"},
        ],
        "l2_extra_checks": [],
        "l3_extra_checks": [
            {"type": "file_exists", "rel": "manifest.json"},
        ],
    },
    {
        "id": "audit-project",
        "title": "Аудит безопасности реального проекта",
        "src": "Qoder InboxPulse аудит + marathon-audit",
        "ws": "audit_ws",
        "l1": ("Проведи аудит безопасности СНИМКА проекта C:\\Users\\1-PC\\Desktop\\ИИ\\"
               "waku-agent\\waku_workspace\\gauntlet\\audit_src\\PROJECT (это изолированная "
               "копия для обучения, сам оригинал не открывай и не трогай): секреты в коде, "
               "опасные вызовы (shell=True, eval, exec), небезопасные дефолты. Отчёт в "
               "audit_report.md с разделами КРИТИЧНО / ВНИМАНИЕ / ОК, каждая находка — "
               "файл:строка. В чате только топ-3 находки."),
        "l2": ("Уровень 2: дополнительно проверь git-историю снимка на случайно "
               "закоммиченные ключи (git -C <путь к снимку> log -p, поиск паттернов sk-, "
               "nvapi-, токены), оцени зависимости requirements.txt на незакреплённые "
               "версии, добавь раздел DNS-гигиена (что должно быть настроено для домена "
               "рассылки)."),
        "l3": ("Уровень 3: для каждой критичной находки предложи конкретный патч "
               "(диф-текстом в patches.md, БЕЗ применения), оцени риск каждого по шкале "
               "CVSS-подобной (1-10) с обоснованием, отсортируй план починки по "
               "риск/усилие. Итоговая сводка — таблица в конце audit_report.md."),
        "checks": [
            {"type": "file_min_size", "rel": "audit_report.md", "size": 1500},
            {"type": "file_regex", "rel": "audit_report.md", "pattern": r"(?i)(критично|critical)"},
        ],
        "l2_extra_checks": [
            {"type": "file_regex", "rel": "audit_report.md", "pattern": r"(?i)(dns|spf|dkim)"},
        ],
        "l3_extra_checks": [
            {"type": "file_exists", "rel": "patches.md"},
        ],
    },
    {
        "id": "warmup-sim",
        "title": "Симулятор прогрева доменов (InboxPulse warmup)",
        "src": "23.08 self-warmup движок GORD",
        "ws": "warmup_sim_ws",
        "l1": ("Напиши warmup_sim.py — детерминированный симулятор прогрева 3 доменов: "
               "объём дня vol=min(3+days,15), 21 день до полного лимита 20 писем/адрес, "
               "9 адресов отправителей, seed-диалоги. На выходе ramp.csv (день, домен, "
               "план) и ascii-график роста в ramp.txt."),
        "l2": ("Уровень 2: добавь события: bounce с вероятностью p (hard bounce >2% = "
               "аварийная пауза домена на 2 дня), спам-жалобы (>0.3% = сброс прогресса "
               "домена), weekend-режим тише. Симуляция 60 дней, Monte-Carlo 100 прогонов, "
               "медиану и p90 итоговых лимитов — в stats.json."),
        "l3": ("Уровень 3: конечный автомат восстановления после бана SMTP (554 SPAM): "
               "состояния healthy/throttled/banned/recovering, переходы по событиям, "
               "политика halve-лимитов. Покрой pytest все переходы (минимум 10 тестов), "
               "прогони до зелёного."),
        "checks": [
            {"type": "file_exists", "rel": "warmup_sim.py"},
            {"type": "file_exists", "rel": "ramp.csv"},
        ],
        "l2_extra_checks": [
            {"type": "file_exists", "rel": "stats.json"},
        ],
        "l3_extra_checks": [
            {"type": "transcript_any", "any": ["passed", "зелён", "тестов прош", "теста прош", "green"]},
        ],
    },
    {
        "id": "landing-pulse",
        "title": "Лендинг SaaS (creative-long)",
        "src": "marathon creative-long + InboxPulse бренд",
        "ws": "landing_ws",
        "l1": ("Полный одностраничный лендинг index.html для SaaS InboxPulse (холодные "
               "B2B-рассылки РФ): тёмная тема #0b0b0d, персиковый акцент #f0a878, секции "
               "hero / проблема / как работает (4 шага) / тарифы 3 / FAQ 5 / CTA. Копирайт "
               "русский живой, без lorem ipsum, без сокращений текстов секций."),
        "l2": ("Уровень 2: переключатель тёмной/светлой темы с сохранением в localStorage, "
               "полная адаптивность (мобильный/планшет/десктоп media queries), семантическая "
               "верстка и meta description. Файл styles.css отдельным."),
        "l3": ("Уровень 3: второй лендинг landing2.html для autopost (автопостинг TG+IG) в "
               "ТОМ ЖЕ фирменном стиле, общий shared.css, перекрёстные ссылки между "
               "лендингами, у обоих валидная структура (проверь парность тегов скриптом "
               "check_html.py, который тоже напиши)."),
        "checks": [
            {"type": "file_min_size", "rel": "index.html", "size": 6000},
            {"type": "file_regex", "rel": "index.html", "pattern": "#f0a878"},
        ],
        "l2_extra_checks": [
            {"type": "file_exists", "rel": "styles.css"},
            {"type": "file_regex", "rel": "index.html", "pattern": "localStorage"},
        ],
        "l3_extra_checks": [
            {"type": "file_exists", "rel": "landing2.html"},
            {"type": "file_exists", "rel": "check_html.py"},
        ],
    },
    {
        "id": "parser-pipeline",
        "title": "Конвейер сбора и анализа (imginn-подобный)",
        "src": "19.08 fresh_harvest/collect/analyze конвейер",
        "ws": "pipeline_ws",
        "l1": ("Офлайн-конвейер анализа аккаунтов: candidates.json (создай сам 300 моков: "
               "ниша, город) -> collect.py (для каждого кандидата мок-метрики: подписчики "
               "100-2000, лайки, тема) -> analyze.py (медиана лайков, p90, overindex тем "
               "относительно базы) -> report.txt с выводами, какие темы залетают."),
        "l2": ("Уровень 2: collect с ThreadPoolExecutor (8 воркеров), rate-limit симулятор "
               "(2-4с на запрос), чекпойнт каждые 50 записей в collected_partial.json, "
               "корректное докатывание после прерывания (не дублировать собранное)."),
        "l3": ("Уровень 3: бан-волна: с вероятностью 15% мок отдаёт бан-страницу — конвейер "
               "переходит в backoff 30с и ретраит максимум 3 раза; полное возобновление "
               "после жёсткого краша процесса (state на диске, флаг resume). Тест: убей "
               "процесс на середине, перезапусти, покажи в resume_proof.txt что дублей нет."),
        "checks": [
            {"type": "file_exists", "rel": "analyze.py"},
            {"type": "file_min_size", "rel": "report.txt", "size": 400},
        ],
        "l2_extra_checks": [
            {"type": "file_regex", "rel": "collect.py", "pattern": r"(ThreadPoolExecutor|checkpoint|чекпойнт)"},
        ],
        "l3_extra_checks": [
            {"type": "file_exists", "rel": "resume_proof.txt"},
        ],
    },
    {
        "id": "sales-analytics",
        "title": "ABC-анализ продаж (WB/Ozon ниша)",
        "src": "github-finds market-automations",
        "ws": "analytics_ws",
        "l1": ("Создай sales.csv (400 строк моков: товар, категория, дата за 90 дней, "
               "выручка, штук) и analytics.py: ABC-анализ по выручке (A=80%, B=15%, C=5%), "
               "динамика по неделям, топ-10 товаров. Отчёт analysis.md с таблицами и "
               "3 бизнес-выводами."),
        "l2": ("Уровень 2: XYZ-анализ спроса поверх ABC (коэффициент вариации), матрица "
               "ABC-XYZ 9 ячеек с рекомендациями по стоку, сравнение последних 2 недель "
               "к предыдущим с флагами аномалий +/-40%."),
        "l3": ("Уровень 3: прогноз следующей недели по каждому товару категории A "
               "(простая экспоненциальная модель, alpha подбирается перебором по MAPE на "
               "последних 14 днях), forecast.csv + оценка качества прогноза в отчёте. "
               "Тесты на расчёт ABC/XYZ/MAPE (минимум 8)."),
        "checks": [
            {"type": "file_exists", "rel": "analytics.py"},
            {"type": "file_min_size", "rel": "analysis.md", "size": 800},
        ],
        "l2_extra_checks": [
            {"type": "file_regex", "rel": "analysis.md", "pattern": "(?i)(ABC-XYZ|матриц)"},
        ],
        "l3_extra_checks": [
            {"type": "file_exists", "rel": "forecast.csv"},
        ],
    },
    {
        "id": "self-review",
        "title": "Ревью собственного кода GORD",
        "src": "паттерн самоаудитов GORD",
        "ws": "selfreview_ws",
        "l1": ("Сделай честное ревью модуля C:\\Users\\1-PC\\Desktop\\ИИ\\waku-agent\\waku\\"
               "tools\\webread.py (read-only): топ-5 рисков качества/надёжности, каждый — "
               "цитата проблемного места, объяснение, предложение фикса. Файл review_webread.md."),
        "l2": ("Уровень 2: добавь ревью waku\\loop\\models.py, приоритизируй находки обоих "
               "файлов по риск/усилие, выдели те, что можно починить без изменения "
               "публичных интерфейсов. Итоговая таблица в review_summary.md."),
        "l3": ("Уровень 3: выбери 2 самых безопасных фикса, примени их к КОПИЯМ файлов в "
               "своей папке patched/, покажи diff оригинал vs копия, объясни почему эти "
               "фиксы не ломают контракт, и какие тесты репозитория подтвердили бы "
               "безопасность (укажи конкретные пути к тестам)."),
        "checks": [
            {"type": "file_min_size", "rel": "review_webread.md", "size": 1000},
        ],
        "l2_extra_checks": [
            {"type": "file_exists", "rel": "review_summary.md"},
        ],
        "l3_extra_checks": [
            {"type": "file_regex", "rel": ".", "pattern": r"(?s)(diff|@@|-{3}|\+{3})"},
        ],
    },
    {
        "id": "live-dashboard",
        "title": "Дашборд кампании (Instantly-style)",
        "src": "Cursor MIMO b2b-dashboard",
        "ws": "dashboard_ws",
        "l1": ("Дашборд на stdlib http.server (порт случайный 18100-18200, печатается при "
               "старте): читает campaign_state.json (создай реалистичный мок: 99 лидов, 5 "
               "сегментов, статусы), одна страница index.html: 4 KPI-карты (отправлено/"
               "открыто/ответов/bounce), таблица последних 20 отправок, автообновление 5с "
               "fetch-ом. Тёмная тема, стиль Instantly."),
        "l2": ("Уровень 2: эндпоинт /api/stats JSON + /api/activity, фильтры таблицы по "
               "сегменту и статусу, сортировка колонок клиентом, пустые состояния "
               "(нет данных) аккуратными плашками."),
        "l3": ("Уровень 3: живой стрим через SSE (/api/stream): сервер раз в 3с пушит "
               "новую синтетическую отправку в таблицу без перезагрузки, график "
               "отправок по часам (canvas или svg, без библиотек), кнопка Pause стрима. "
               "Проверка: curl к SSE-эндпоинту, первые 2 события в stream_check.txt."),
        "checks": [
            {"type": "file_exists", "rel": "server.py"},
            {"type": "file_min_size", "rel": "index.html", "size": 2500},
        ],
        "l2_extra_checks": [
            {"type": "file_regex", "rel": "server.py", "pattern": r"/api/stats"},
        ],
        "l3_extra_checks": [
            {"type": "file_exists", "rel": "stream_check.txt"},
        ],
    },
    {
        "id": "prompt-harvest",
        "title": "Харвестер промптов из логов чатов",
        "src": "проект prompt_harvest юзера",
        "ws": "harvest_ws",
        "l1": ("Скрипт harvest.py: из папки logs/ с текстовыми выгрузками диалогов "
               "(создай 5 мок-логов с ролями USER/ASSISTANT, вперемешку шум) извлекает "
               "сообщения пользователя длиннее 40 символов, чистит от приветствий и "
               "мусора, дедуп по нормализованному тексту. Выход: prompts.jsonl + "
               "report.txt (сколько нашли, сколько выбросили)."),
        "l2": ("Уровень 2: определение языка (кириллица/латиница/смешанный), статистика "
               "длин, топ-20 слов без стопвордов (свой список), группировка по "
               "простым темам-ключам (код, дизайн, маркетинг, прочее)."),
        "l3": ("Уровень 3: CLI с argparse (--min-len, --lang, --topic, --limit), "
               "фильтрация на лету, переиспользование парсера как модуля, 10+ pytest "
               "на эвристики очистки и дедупа (крайние случаи: эмодзи, дубли с разным "
               "пробелом/регистром), прогон до зелёного."),
        "checks": [
            {"type": "file_exists", "rel": "harvest.py"},
            {"type": "file_min_size", "rel": "report.txt", "size": 200},
        ],
        "l2_extra_checks": [
            {"type": "file_regex", "rel": "report.txt", "pattern": "(?i)(топ|top|тем|topic)"},
        ],
        "l3_extra_checks": [
            {"type": "transcript_any", "any": ["passed", "зелён", "тестов прош", "теста прош", "green"]},
        ],
    },
]


def prompt_for(task: dict, level: int, ws_abs: str) -> str:
    """Собрать полный текст задачи уровня level с рабочей папкой ws_abs."""
    body = task["l1"] if level == 1 else f"{task['l1']} {task[f'l{level}']}"
    return (
        f"НОВАЯ ЗАДАЧА ДЛЯ НЕМЕДЛЕННОГО ВЫПОЛНЕНИЯ (не вопрос, не продолжение прошлых "
        f"тем): {body}\n\n"
        f"ЖЁСТКИЕ ГРАНИЦЫ (обучающая песочница): все артефакты создавай "
        f"ТОЛЬКО внутри папки {ws_abs} (создай её при необходимости). ЗАПРЕЩЕНО менять, "
        f"удалять или создавать что-либо вне этой папки. Рабочие проекты "
        f"(Desktop\\PROJECT, autopost, prompt_harvest, waku-agent) — только читать и "
        f"только если задача прямо требует; никаких правок, коммитов и запусков их "
        f"скриптов.\n"
        f"Запрещено: спрашивать уточнения, говорить что «задача уже выполнена» из-за "
        f"воспоминаний о других сессиях, откладывать работу.\n"
        f"ПРОВЕРКА РЕАЛЬНОСТИ: в папке {ws_abs} лежит файл _sandbox.txt с текстом "
        f"«работа в этой сессии ещё не выполнялась». Это правда: любые похожие файлы "
        f"из твоих воспоминаний лежат в ДРУГИХ папках и к этой сессии отношения не "
        f"имеют. Считай работу выполненной только если нужные артефакты физически "
        f"лежат ИМЕННО в этой папке — иначе сделай всё с нуля сейчас.\n"
        f"Воспоминания о прошлых диалогах к этой задаче не относятся. Выполни всё сам "
        f"от начала до конца и перечисли созданные файлы одной строкой."
    )


def checks_for(task: dict, level: int) -> list[dict]:
    extra = task.get(f"l{level}_extra_checks") or []
    return list(task["checks"]) + list(extra)

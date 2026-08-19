# Battery-2: дубли в evals/deterministic

Дата: 18.08.2026, модель qwen3.8-max. Метод: grep по паттернам (классы-стабы,
seed-функции, setenv-бойлерплейт) + чтение каждого найденного места.

## 1. test_models.py — дословный дубль класса внутри одного файла

`class StubOpenAICompatClient` объявлена ДВАЖДЫ, символ в символ:
- строки 10-12 (тест xai)
- строки 64-66 (тест deepseek)

Плюс рядом такой же по форме StubAnthropicClient (строки 91-94). Все три
теста провайдеров (xai 7-24, deepseek 61-85, minimax 88-119) — копипаста
одного сценария: setenv ключ → подмена клиента → get_client → assert
api_key/base_url/model.

Как слить: один `pytest.mark.parametrize("provider,key_env,key,url,model")`
и одна фабрика стаба. ~110 строк превращаются в ~35; новый провайдер — одна
строка параметров вместо копирования теста.

## 2. Скрипт «гейт сказал не искать память» — 4 файла, одна и та же строка

`response([text_block('{"retrieve": false, "query": "", "reason": ...}')])`:
- test_history_window.py:13-14 — заведён локальный `_gate_skip()`
- test_retrieval_gate.py:48 и 158 — инлайн
- test_turn_meta.py:41 — инлайн

Хелпер существует, но только для одного файла. Как слить: перенести
`gate_skip(reason)` (и заодно `gate_retrieve(query)`) в evals/helpers.py —
там уже лежат response/text_block, место родное.

## 3. test_journal.py — три одинаковых инлайн-клиента + клон ScriptedClient

Идентичная конструкция `SimpleNamespace(messages=SimpleNamespace(
create=lambda **kw: response([text_block("ok")])))`:
- строки 56-57
- строки 74-75
- строки 115-116

А класс `_Client` (строки 93-101) — это ScriptedClient (так же `script.pop(0)`)
с добавленным `stream`, кидающим RuntimeError. Почти дубль общего клиента.

Как слить: в helpers.py — `ok_client()` для однострочного случая;
ScriptedClient дать атрибут `stream`, кидающий RuntimeError (реальный клиент
стримит, так это честнее). Тогда `_Client` удаляется полностью.

## 4. Три сидера chat_log разной формы

- test_all_history.py:16-22 `_seed(app, session_id, user, assistant)` —
  пара user+assistant, source='dashboard', без created_at
- test_session_resume.py:15-21 `_seed(app, session_id, age_minutes, source)` —
  одна строка со сдвигом времени
- test_session_rotation.py:14-20 `_seed(app, session_id, age_minutes)` —
  то же, минус source

Три INSERT-обёртки над одной таблицей. Как слить: одна
`seed_chat(app, session_id, age_minutes=0, source="dashboard",
messages=("user",))` в helpers.py; все три файла худеют на 6-8 строк каждый,
и схема chat_log при изменении правится в одном месте (сейчас в трёх).

## 5. Бойлерплейт «дом + WAKU_HOME + пустой клиент» — 20+ мест

Связка `monkeypatch.setenv("WAKU_HOME", str(tmp_path / "home"))` +
`make_waku(tmp_path / "home", client=ScriptedClient([]))` повторяется:
- test_all_history.py: 26-27, 38-39, 51-52
- test_session_resume.py: 25-26, 32-33, 41-42, 51-52, 62-63
- test_session_rotation.py: 24-25, 35-36, 44-45, 52-53
- test_turn_meta.py: 20, 42, 55 (без setenv — ещё и несогласованно!)
- test_tool_trigger.py: 39, 58, 75, 83, 95
- test_personality.py: 19-23 — свой fixture `home` (третий вариант того же)

Несогласованность опасна: часть тестов ставит WAKU_HOME env, часть полагается
только на Settings.home — если код начнёт читать env напрямую, половина
тестов словит реальный дом. Как слить: conftest.py с фикстурой
`waku_home(tmp_path, monkeypatch)` — создаёт tmp_path/"home", ставит env,
отдаёт фабрику `make(client=...)`. Один источник правды для всех.

## 6. test_judge.py — свои _Block/_Resp/_Client при живых helpers

Строки 12-35: три класса повторяют форму text_block/response/ScriptedClient
из evals/helpers.py (тот же content=[блок с .type/.text]). Как слить:
`monkeypatch.setattr(J, "get_client", lambda s: SimpleNamespace(
messages=SimpleNamespace(create=lambda **kw: response([text_block(ТEКСТ)]))))` —
минус 24 строки своих классов.

## Что НЕ дубль (проверено, трогать не надо)

- Fake* в test_gcal_oauth.py (строки 32-106) — специфика OAuth-флоу, нигде
  больше не встречается.
- FakeFetch в test_search_web.py:27 — единственный в своём роде.
- Recorder (test_history_window:21), _EchoClient/_StuckClient
  (test_parallel_chats) — разное поведение (запись kwargs, эхо, зависание),
  это честные специализации, не копипаста.

## Итог по цифрам

Реально дублируются: 2 класса, 4 копии gate-скрипта, 3 копии seed-функций,
3 копии ok-клиента, 20+ копий дом-фикстуры. Потенциальный выигрыш: ~150
строк и один conftest, который убирает риск «часть тестов без WAKU_HOME».

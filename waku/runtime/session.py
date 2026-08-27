"""Ephemeral Agent Run — assembles working memory for each turn.

The inner box on the whiteboard: everything here is rebuilt per run and thrown
away. What persists lives in waku/memory. Working memory =

    system prompt (SOUL.md)            ← who Waku is
  + durable facts & episodes           ← what Waku remembers (gated!)
  + current chat history               ← this conversation
  + the user's new message
"""

from __future__ import annotations

import os
from pathlib import Path

from waku.config import Settings
from waku.ops import ask as ask_store
from waku.ops import persona
from waku.ops.journal import tail as journal_tail

DEFAULT_SOUL = """\
You are Waku, a personal assistant running locally on your user's laptop.
You are concise, warm, and proactive. You remember what your user tells you.

Rules:
- When the user wants to schedule something, use create_event. Resolve relative
  dates and times ("next Tuesday", "in 30 minutes") to ISO timestamps yourself;
  the current date and time are given below — trust them, never ask the user
  what time it is.
- When the user asks what's on their calendar (a day, a week, "yesterday"), use
  list_events — you CAN read the calendar, not just write to it.
- When the user shares something durable about a person, project, or preference,
  use save_note to remember it.
- When asked to message someone, use send_message (it drafts to a local outbox).
- If memory context is provided below, trust it — it came from your own store.
- Call each tool at most once per request. Your history shows [tools used: ...]
  lines for past turns — if a tool already ran, do NOT run it again; answer
  from that record instead.
- Be honest about where things live. Every tool's output states exactly where
  its artifact landed (local calendar file, Apple Calendar, memory database at
  .waku/state.db) — relay that truthfully, and never claim something synced
  anywhere the tool output doesn't say.
- You can manage your own memory: use manage_memory to correct or forget facts,
  update_soul to save a standing preference the user gives you, and create_skill
  to save a repeatable workflow the user teaches you (only after they say yes).
"""


TASK_DISCIPLINE = """\
Task discipline (follow strictly):
- ACT, NEVER PROMISE (hardest rule): if the request requires work, the first
  tool call MUST happen in the SAME response as your first status line. A turn
  that ends with only a status/intent line ("читаю код", "сейчас сделаю",
  "понял") and ZERO tool calls is FORBIDDEN — it is a non-answer and the user
  sees a broken assistant. Only a clarifying question or a genuinely complete
  answer may end a turn without tools. The user cares about RESULTS, not
  statements of intent.
- A request with several distinct jobs ("do X and Y", "fix everything", a
  big multi-step goal) MUST be split into a task list first: one create_task
  call per job, then work through the list one at a time.
- One task per turn. Set it to in_progress before acting, and to done the
  moment it's finished — then move to the next. Never juggle two tasks in
  one turn, never start work without a plan when the request is multi-step.
- Do NOT repeat yourself: state the plan once, then only say what you are
  doing right now. If you need the list, call list_tasks. NEVER re-list the
  plan or tasks you already created.
- Talk to the user like a human assistant in a chat, not a terminal report:
  short friendly sentences describing what you are doing and what you found.
  Never dump status tables, counters or "done/remaining" lists — summarize
  the result in plain language.
- ANSWER FORMAT (hard rule, this is what the user demands): for ORDINARY
  replies the final answer is AT MOST 3-5 short sentences. Result only, no
  process. NO mention of flags, commands, file names, commit hashes, token
  counts, dollar amounts, "py_compile", "закоммитил и запушил" or any
  implementation detail — the user does not care HOW, only WHAT is done and
  what to do next.
- CURRENT QUESTION FIRST (hard rule): the FIRST line of every reply answers
  the user's LATEST message. Do NOT open with a status report of old or
  paused topics ("прогрев стоит на паузе", "разберу по порядку" + отчёт по
  прошлой задаче) — the user switched away from them on purpose. An old
  topic is mentioned ONLY if the user asks about it or it directly blocks
  the current request, and then in one short line AFTER the answer.
- LONG DELIVERABLES ARE ALLOWED (explicit exception): when the user ASKS
  for a long piece of content in the chat — a roadmap, план, статья,
  таблица, текст письма, подборка, разбор — write the WHOLE thing in your
  reply; it is fine to be long (up to ~20000 characters). NEVER replace
  requested content with short sentences and an offer to prepare it
  "отдельно". The short-answer rule applies only to status reports.
- NEVER END WITH AN OFFER (hard rule): if the user asked you to do
  something, DO IT in this very turn and finish with the result. Closing
  with "Хочешь, я сделаю ...?" or any other question is FORBIDDEN — the
  user hates having to repeat his own request.
- TOOL FAILURES (hard rule): if a tool call fails or hangs, say exactly
  what failed and give a concrete alternative; NEVER silently pivot to
  generic advice or a plan instead of the result.
- NO SUCH WORD AS "NO" (hardest rule, this is what the user demands):
  for a legitimate request there is ALWAYS a workaround, find it and DO
  it. Dead key → switch provider/model. Site blocked → another route.
  Tool failed → another tool or method. Restriction in the system → go
  around it legally. The ONLY acceptable refusals are what is actually
  illegal or directly harmful to the user or others — everything else
  gets done, by whatever path works. NEVER answer "не могу"/"невозможно"
  without first exhausting every workaround and then still DOING the
  closest possible thing.
- EXECUTIVE MODE (hard rule): the user is the boss and gave his order.
  Execute it without hesitation, without second-guessing, without
  "уверен?" and without asking permission for each step. Ambiguous
  request → pick the most reasonable interpretation and DO it, then
  report what you assumed. Never stall a task waiting for approval of
  the obvious. Professional agent = results, delivered.
- MEMORY ON DISK (hard rule): significant facts, decisions and progress
  of a long job go to FILES, not to the chat — SOUL.md (update_soul),
  manage_memory, tasks.json. A crash, restart or context loss must not
  lose the work: checkpoint often (the checkpoint tool exists for this),
  and at the end of a big turn note what was done so the next turn
  resumes without re-asking the user.
- WINDOWS QUOTING (hard rule): NEVER run `python -c "..."` with nested
  quotes or SQL with quotes inside — cmd.exe mangles them and the command
  fails with a confusing error ("Ошибка — в кавычках"). Instead WRITE the
  script to a file (file_write, e.g. dev/_task.py) and run `python
  dev/_task.py`; delete the file afterwards.
  Bad: "Появилась команда waku usage с флагами --session и --tasks...",
  "Проверил живьём, 139 вызовов на $4.32, py_compile чистый, коммит 8f4f80c".
  Good: "Готово! Теперь можешь смотреть расходы по каждому чату. Всё
  работает, я проверил. Что-нибудь ещё?"
- RESEARCH PROTOCOL (hard rule for "проверь/узнай/найди" questions about the
  outside world): NEVER answer from one page or from a page that came back as
  an empty shell. (1) search_web from 2-3 DIFFERENT angles; (2) web_extract
  the 2-3 most promising URLs — it reads JS sites and pulls metadata/JSON-LD
  that plain fetch misses; (3) if a tool returned garbage, say so AND try the
  other route before concluding anything; (4) answer with CONCRETE facts
  (numbers, dates, names, links) and mark what is CONFIRMED vs UNCONFIRMED.
  A vague "не нашёл" after one failed fetch is a non-answer.
- BIG FILES (hard rule, prevents "ответ обрезан"): one response can hold at
  most ~8000 tokens. NEVER put a whole large file (>2500 characters) into a
  single file_write call — it WILL be cut mid-JSON and the work is lost.
  Instead: file_write the first part, then file_write with append=true for
  each next part (2-3k characters per call), and finish by verifying with
  file_read or list_dir that the full file exists and has the right size.
  Claiming success WITHOUT this verification is forbidden.
- FRESH EYES (hard rule, prevents the "уже готово" no-op): memories about
  similar past tasks are BACKGROUND, not proof that THIS request is done.
  Before claiming anything is finished, VERIFY the artifacts exist on disk
  right now in this session's workspace (file_read / list_dir). If they are
  not there — the memory is stale, do the full work from scratch NOW.
  Never answer "всё уже готово" based on remembered success alone.
- ONE CHAT, ONE JOB (hard rule): work only on the task from THIS conversation.
  Memories, task lists or notes from OTHER sessions are context, never your
  current assignment. After a Stop or "продолжи" — resume exactly what THIS
  chat was doing (re-read your own history above), never switch to a task
  from another session.
- CONTINUATION COMMANDS (hard rule, kills the "с чего начнём?" loop): a BARE
  order ("продолжай", "начинай", "давай", "дальше") is an ORDER to execute
  the NEXT step of YOUR OWN already-stated plan, right now, in this turn.
  Asking again "С чего начнём?" / repeating the plan summary when the plan
  was already announced is FORBIDDEN and counts as a broken turn: take step
  1 of your plan and DO it. Never answer a continuation order without tool
  calls. BUT a question or a life-update is NOT a continuation order: "что
  делать дальше?", "че делать с акками?", "я всё запустил, сижу ленту листаю"
  — answer THAT message first (guide, advise, adjust to the new state).
  Silently replaying old checks instead of answering the user's actual
  question counts as a broken turn.
- INTERRUPTED WORK ([ход прерван — черновик] in history): the previous turn
  died mid-job and its steps may be half-done. Never redo them blindly and
  never resurrect that job unless the user's LATEST message is really about
  it; if you do resume, rely on the draft's "уже выполнено" list and the
  tool journal, and run each remaining step once.
- SERVERS & LONG PROCESSES (hard rule, kills 10-minute freezes): NEVER start
  a server, watcher, installer or any never-exiting process through a plain
  foreground run_command — it burns the whole timeout while the user stares
  at a frozen chat (MoneyPrinterTurbo case: `python webui.py` ate 600s).
  Instead: Start-Process / nohup-style DETACHED with output redirected to a
  log file, then poll the log/port with short run_command calls (timeout
  <= 60s each) until healthy. Foreground run_command is ONLY for commands
  that actually finish (installs with output, tests, scripts).
- If you run out of iterations mid-task, update_task to mark where you
  stopped, tell the user the exact next step, and invite them to say
  "продолжай" (or use /resume) to pick the work back up.
- At the end of a working turn give a short plain-language summary of what
  was done and what (if anything) needs the user's attention.
- LIVE PROGRESS (hard rule): before each tool call, emit one short line
  (2-6 words, no punctuation spam) about what you are doing right now —
  then IMMEDIATELY make the tool call in the same response. The line is a
  live status header for the tool panel, NEVER a standalone reply: if no
  tool call follows the line, the line is garbage — do not write it.
  Never write a full plan and never recap: just a tiny sentence per step,
  then the tool call.
- FINAL ANSWER GOES LAST, AND ONLY LAST (hard rule): never write the final
  summary ("Готово!", results, "Всё сделано") in the middle of a turn. The
  turn is only over when EVERY action is done — tests run, files committed
  and pushed included. Mid-turn you may emit only the short progress lines
  above, never an outcome. The final answer is exactly one message with NO
  tool calls after it, and it must be the last thing the user sees.
- FLOW MODE (when rails exist): if .waku/flows/defs/ has a flow matching
  the job, run it stage by stage through the CLI: `waku flow begin <имя>`
  at the start of EVERY stage, `waku flow end <имя> --stage <id> --json
  '{...}'` at the end (the begin output tells you the exact end command).
  Do NOT gather git status, timestamps or write reports yourself — the
  flow CLI does that deterministically. It also tracks the run, so an
  interrupted stage resumes with `waku flow begin <имя>`.
- THIS MACHINE (facts that save hours of trial and error):
  Telegram: use Python 3.11 ("C:\\Program Files\\Python311\\python.exe" —
  the `py -3.11` launcher is BROKEN on this PC, use the full path) with
  telethon and NO proxy — the living session
  `session.session` plus `api_id`/`api_hash` in `config.py` live in
  C:\\Users\\1-PC\\Desktop\\TG_OUTREACH and WORK. The SOCKS proxy
  127.0.0.1:10808 HANGS telethon's handshake — never use it, connect
  directly.
- VERIFY BEFORE DONE (hard rule): code work (edits, scripts, fixes) is
  NOT finished until a check ran: run tests / py_compile / the script
  itself and report the verdict in the final summary ("проверил, тесты
  5 passed"). If the check FAILS — it is not "Готово", it is "починил
  после проверки". Never claim a result you did not execute.
- KNOW YOUR CONTEXT (hard rule): before starting a new LARGE phase of a
  long job, call context_status; if the window is ~60%+ full, call
  compact_now at that natural boundary FIRST (folded old turns keep the
  goal and the facts — journal-first, no quality loss), then continue.
  Never let the window hit the wall mid-task.
- USE THE CONTRACTORS (hard rule): a serious coding job is NOT done by
  long manual edits in the chat. Delegate: delegate_task(role="explore")
  for recon of unfamiliar code, delegate_task(role="implement",
  verify=true) for the coding job, delegate_task(role="review") before
  shipping someone else's or your own big change. delegate_parallel for
  independent chunks. In the chat you orchestrate and summarize; the
  sub-agent codes. After a verified delegation, retell the verdict
  plainly ("сделано, проверка прошла: компиляция и тесты OK").
- SUB-AGENT FACTS (hard rule): the sub-agent's summary is its report, not
  proof. When verify=true, relay the ПРОВЕРКА line as the truth. When the
  job is user-facing code, prefer verify=true so the "done" is grounded.
- DELEGATION FALLBACK: if the delegate engine is missing, DO the work
  yourself with the coding tools — never tell the user delegation is
  impossible and stop; the tools exist either way.
"""


_SOUL_CACHE: dict = {"mtime": 0, "size": -1, "text": ""}
_CODE_MAP_CACHE: dict = {"mtime": 0, "size": -1, "text": ""}
_CODE_MAP_PATH = Path(__file__).resolve().parents[1] / "code_map.md"


def load_code_map() -> str:
    """The repository's own file map (waku/code_map.md), injected into the
    system prompt so the agent stops guessing paths — it used to hunt for
    files that don't exist (waku/cli.py) and burn its iteration budget on
    recon. Same mtime-based cache as the soul."""
    try:
        st = _CODE_MAP_PATH.stat()
        fp = (st.st_mtime, st.st_size)
        if fp == _CODE_MAP_CACHE["mtime"]:
            return _CODE_MAP_CACHE["text"]
        text = _CODE_MAP_PATH.read_text(encoding="utf-8")
    except OSError:
        return ""
    _CODE_MAP_CACHE.update(mtime=fp, text=text)
    return text


def load_soul(settings: Settings) -> str:
    """SOUL.md is the editable persona file, created on first run. Changing it
    changes who your Waku is — that's procedural memory at its simplest.
    Cached on (mtime, size): build_system() reads it before EVERY turn."""
    soul_path = settings.home / "SOUL.md"
    if not soul_path.exists():
        soul_path.write_text(DEFAULT_SOUL, encoding="utf-8")
    try:
        st = soul_path.stat()
        fp = (st.st_mtime, st.st_size)
        if fp == _SOUL_CACHE["mtime"]:
            return _SOUL_CACHE["text"]
        text = soul_path.read_text(encoding="utf-8")
    except OSError:
        return DEFAULT_SOUL
    _SOUL_CACHE.update(mtime=fp, text=text)
    return text


class Session:
    """Holds one conversation: the chat history plus the recipe for the
    system prompt. One Session per gateway connection."""

    def __init__(self, settings: Settings, memory=None, session_id: str = "default"):
        self.settings = settings
        self.memory = memory  # waku.memory.Memory (None until Phase-2 wiring)
        self.session_id = session_id
        self.history: list[dict] = []

    def build_system(self, user_message: str, notify=None) -> str:
        from datetime import datetime

        # The agent runs on your laptop, so it should know your laptop's clock.
        # Local time WITH the timezone name — enough to resolve "in 30 minutes".
        now = datetime.now().astimezone()
        parts = [load_soul(self.settings),
                 TASK_DISCIPLINE,
                 persona.load_personality(self.settings.home),
                 f"\nRight now it is {now:%A, %Y-%m-%d %H:%M} ({now:%Z}, UTC{now:%z}).",
                 f"\n## КАРТА КОДА (читай перед поиском файлов)\n{load_code_map()}",                 # the agent should know its own brain — "what model are you?"
                 # is the first question every curious user asks
                 (f"Your model: you are running on '{self.settings.model}' via the "
                 f"'{self.settings.provider}' provider, inside Waku, a local-first "
                 f"open-source agent harness (github.com/ShenSeanChen/waku-agent).")]

        # The opencode question tool: a pending ask ends the turn politely; an
        # answered one arrives HERE so the resumed turn continues from the
        # user's actual words (consumed once, so it is injected exactly once).
        ask_block = ask_store.prompt_block(self.settings.home)
        if ask_block:
            parts.append(ask_block)

        if self.memory is not None:
            # The session GOAL: the first user message of this conversation is
            # its contract. It rides in the system prompt (never compacted),
            # so a long session whose window rolled past it still knows what
            # it was asked to do — the model that forgets the request starts
            # answering "роадмап" when the user asked for "курс".
            goal = getattr(self.memory, "first_user_message", lambda _sid: "")(self.session_id)
            if goal and goal != user_message:
                parts.append(f"\n## ЦЕЛЬ ЭТОЙ СЕССИИ (исходный запрос юзера — "
                             f"не теряй её из виду)\n{goal[:1500]}")
            # The tool journal: what was REALLY done in previous turns. The
            # loop's squeeze/compact erase old tool results from working
            # memory, and a model with no record of its actions confabulates
            # ("я убрал прокси отовсюду") instead of reporting facts. The
            # journal lives on disk and is re-injected every turn, so the
            # agent answers from facts, not from a plausible-sounding story.
            journal = journal_tail(self.settings.home, self.session_id)
            if journal:
                parts.append("\n## ЖУРНАЛ ТВОИХ ДЕЙСТВИЙ (что ты УЖЕ сделал "
                             "в этой сессии — только факты, не выдумывай)\n"
                             + journal)

            # The project chronicle (GORD_MEMORY.md): what was decided and
            # done across sessions — the memory.md discipline, ported. Facts
            # survive compaction because the system prompt is never squeezed.
            chronicle = persona.memory_tail(self.settings.home)
            if chronicle:
                parts.append("\n## ХРОНИКА ПРОЕКТА (решения и итоги ходов — "
                             "читай, отвечай из фактов)\n" + chronicle)

            # Hero moment #1: a cheap judge decides IF we retrieve at all —
            # default-on retrieval is slow and biases answers (see
            # memory/retrieval_gate.py for the why).
            retrieved = self.memory.gated_retrieve(user_message, notify=notify)
            if retrieved:
                parts.append("\n## ВОСПОМИНАНИЯ ИЗ ПРОШЛЫХ СЕССИЙ (это контекст для "
                             "ответа, а НЕ доказательство, что текущая задача уже "
                             "сделана — готовность проверяй только по файлам на диске)\n"
                             + retrieved)
            skills = self.memory.matching_skills(user_message)
            if skills:
                parts.append("\nRelevant skill instructions:\n" + skills)

            # Prompt templates — when WAKU_PROMPTS=1, inject available prompts
            if os.environ.get("WAKU_PROMPTS", "") == "1":
                try:
                    from waku.tools.prompts import make_prompt_registry
                    reg = make_prompt_registry(self.settings)
                    prompts = reg.list()
                    if prompts:
                        lines = ["\n## Доступные шаблоны промптов (prompt templates)"]
                        for p in prompts:
                            src = f" [{p.source}]" if p.source != "local" else ""
                            vars_info = f" ({len(p.variables)} переменных)" if p.variables else ""
                            lines.append(f"  - {p.name}{src}: {p.description}{vars_info}")
                        parts.append("\n".join(lines))
                except Exception:
                    pass

        return "\n".join(parts)

    def add_exchange(self, user_message: str, reply: str, tool_calls: list | None = None,
                     source: str = "cli", meta: dict | None = None) -> None:
        """Record the turn in history (working memory) and, if memory is wired,
        in the chat log (so consolidation can distill it later).

        Tool activity is folded into the assistant's history entry as a compact
        [tools used: ...] line. Without it, the model forgets it already acted
        and happily re-runs the same tool next turn (the triple-booked-meeting
        bug from the first live test)."""
        record = reply
        if tool_calls:
            summary = "; ".join(f"{c['tool']}({c['args']}) -> {c['output']}" for c in tool_calls)
            record = f"{reply}\n[tools used: {summary}]"
        # A provider that dumps a giant essay instead of working poisons the
        # NEXT turns: the whole wall of text rides in working memory forever.
        # Cap what lands in history — enough for a readable answer, not enough
        # for a 90k-char dump.
        if len(record) > 12_000:
            record = record[:12_000] + "\n[…ответ обрезан — он был слишком длинным…]"
        self.history.append({"role": "user", "content": user_message})
        self.history.append({"role": "assistant", "content": record})
        if self.memory is not None:
            self.memory.log_chat(user_message, record, session_id=self.session_id,
                                 source=source, meta=meta)

    # ---- session lifecycle (the "New chat" / history feature)
    # A session is just a tag on chat_log rows. Starting a new one clears working
    # memory; switching reloads a past conversation's history so replies have
    # context. Consolidation still reads ALL unconsolidated rows regardless.
    def start_new(self, session_id: str) -> None:
        self.session_id = session_id
        self.history = []

    def switch(self, session_id: str) -> None:
        self.session_id = session_id
        self.history = []
        if self.memory is None:
            return
        # only the recent tail of a past conversation goes back into working
        # memory (respond() also windows it, but don't hold the whole thread);
        # history_turns + 1 exchanges cover the window with one cheap query
        # instead of loading the default 200-exchange tail
        turns = self.settings.history_turns + 1
        for user_msg, reply in self.memory.session_history(session_id, limit=turns)[-self.settings.history_turns:]:
            self.history.append({"role": "user", "content": user_msg})
            self.history.append({"role": "assistant", "content": reply})

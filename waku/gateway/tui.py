"""TUI app — the GORD cockpit, styled after opencode: one window, everything.

A Textual app (dark opencode skin):
  Chat    — talk to GORD, markdown streaming, tool cards, slash commands;
            LEFT panel lists past sessions from state.db — click to reopen
  Agents  — every registered agent (router · HermesOps · ...) live: UP/DOWN,
            pid, log tail; Start/Stop buttons; auto-refreshes every 3s
  Ops     — launch the long jobs (SELFIMPROVE dry/apply/deep, goal, resume)
            as hidden subprocesses; their stdout streams into the pane, so
            the cockpit never freezes

Run:  waku tui   (needs the [tui] extra:  uv sync --extra tui)
"""

from __future__ import annotations

import subprocess
import threading
import time
from datetime import datetime

from rich.spinner import Spinner
from rich.text import Text
from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import (
    Button, Footer, Header, Input, Label, ListItem, ListView, Markdown,
    Static, TabbedContent, TabPane,
)

from waku.app import Waku
from waku.db import connect

TITLE = "GORD"


class StopTurn(BaseException):
    """Raised from the turn observer when the user hits ESC. Derives from
    BaseException on purpose: the loop's generic `except Exception` (stream
    fallback path) must NOT swallow it, or stopping would silently degrade
    into a full non-streaming call and the stop would be ignored."""

COMMANDS = """
**Команды**
`/память` — снимок state.db (факты, эпизоды, ожидающая консолидация)
`/продолжи` — продолжить прерванную долгую задачу из чекпойнта
`/чекпойнт` — где живёт состояние долгих задач
`/агенты` — кто запущен (router · HermesOps · ...), старт/стоп
`/новый` — начать новый чат (старый останется в списке сессий)
`/помощь` — этот экран
`/выход` — выйти (память остаётся в state.db)

**Горячие клавиши** — `esc` остановить генерацию, `ctrl+p` очистить экран чата, `tab` переключить вкладки, `ctrl+c` выход
"""

# opencode skin: near-black graphite, indigo-violet accent, zinc text.
DARK_CSS = """
Screen {
    background: #0b0b10;
}
#header {
    background: #0f0f16;
    color: #e4e4e7;
    height: 1;
}
#header HeaderTitle {
    color: #a78bfa;
    text-style: bold;
}
#statusbar {
    height: 1;
    background: #0f0f16;
    color: #8b8b98;
}
#statusbar Label {
    padding: 0 1;
}
#tabs {
    border: none;
    background: #0b0b10;
}
#tabs TabPane {
    border: none;
    background: #0b0b10;
    padding: 0 1;
}
TabbedContent > .tab-pane {
    background: #0b0b10;
}
TabbedContent > .tab-label {
    color: #8b8b98;
    padding: 0 3 0 0;
}
TabbedContent > .tab-label.--active {
    color: #a78bfa;
    text-style: bold;
}
/* ----- chat: session list on the left, thread on the right ----- */
#chat-row {
    height: 1fr;
}
#session-side {
    width: 34;
    border-right: solid #1c1c24;
    background: #0d0d13;
    height: 1fr;
}
#session-title {
    height: 3;
    padding: 1 1 0 1;
    color: #6f6f7d;
    text-style: bold;
}
#session-side Button {
    width: 100%;
    margin: 0 1 1 1;
}
#session-list {
    height: 1fr;
    background: #0d0d13;
}
#session-list ListItem {
    padding: 1 1;
    border-top: solid #16161e;
}
#session-list ListItem:first-of-type {
    border-top: none;
}
#session-list ListItem.--highlight {
    background: #23232e;
}
#session-list ListItem.current {
    background: #191925;
}
#session-list ListItem.current Label {
    color: #a78bfa;
}
#session-list .sec-name {
    color: #d4d4de;
}
#session-list .sec-time {
    color: #5f5f6b;
}
#chat-col {
    height: 1fr;
}
#chat {
    height: 1fr;
    padding: 1 3 0 3;
}
#chat Markdown {
    margin: 0 0 2 0;
}
CodeBlock {
    margin: 1 0;
}
#promptrow {
    height: 3;
    background: #0d0d13;
    padding: 0 3;
    border-top: solid #17171f;
}
#promptrow:focus-within {
    background: #0f0f16;
}
/* prompt row: inline "working" spinner, no CLI prefix */
#work-ind {
    display: none;
    height: 3;
    padding: 1 1 0 1;
    color: #a78bfa;
}
#work-ind.visible {
    display: block;
}
#work-spin {
    width: 3;
    border: none;
    background: transparent;
    color: #a78bfa;
}
#work-text {
    width: 13;
    border: none;
    background: transparent;
    color: #a78bfa;
}
#message {
    border: none;
    background: transparent;
    color: #e4e4e7;
    height: 3;
}
#message:focus {
    border: none;
}
#message .placeholder {
    color: #5f5f6b;
}
/* ----- Agents pane ----- */
#agents-pane {
    height: 1fr;
    padding: 1 2;
}
#agt-status {
    height: 1fr;
    border: solid #1c1c24;
    background: #0d0d13;
    padding: 0 1;
}
#agt-controls {
    height: 3;
    padding: 1 0 0 0;
}
#agt-controls Input {
    margin-right: 1;
}
#agt-controls Button {
    margin-right: 1;
    height: 3;
}
/* ----- Ops pane ----- */
#ops-pane {
    height: 1fr;
    padding: 1 2;
}
#ops-buttons, #ops-buttons-2 {
    height: auto;
    padding: 0 0 1 0;
}
#ops-buttons Button, #ops-buttons-2 Button {
    margin-right: 1;
}
#goal-row Input {
    margin-right: 1;
}
#ops-out {
    height: 1fr;
    border: solid #1c1c24;
    background: #0d0d13;
    padding: 0 1;
}
Button {
    background: #1c1c24;
    color: #e4e4e7;
    border: none;
}
Button:hover {
    background: #2a2a35;
}
Button.violet {
    background: #7c6cf6;
    color: #ffffff;
}
Button.success {
    background: #16a34a;
    color: #ffffff;
}
Button.error {
    background: #dc2626;
    color: #ffffff;
}
Footer {
    background: #0f0f16;
    color: #8b8b98;
}
"""


class GordTUI(App):
    """Everything in one window: chat, agents, ops — a gateway, not a rewrite."""

    CSS = DARK_CSS
    BINDINGS = [
        ("ctrl+p", "clear_chat", "Очистить чат"),
        ("escape", "stop_turn", "Остановить"),
    ]

    def __init__(self, waku: Waku) -> None:
        super().__init__()
        self.waku = waku
        self._lock = threading.Lock()      # one turn at a time, cross-thread conn
        self._buffer: list[str] = []       # markdown history, rendered as one doc
        self._turn_running = False
        self._stop = threading.Event()     # ESC pressed -> stop current turn
        self._stream_thread: threading.Thread | None = None
        self._spinner: Spinner | None = None
        self._spinner_timer: object | None = None
        self._procs: list[subprocess.Popen] = []
        self._sessions_loaded = False

    # ------------------------------------------------------------- compose

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True, id="header")
        yield Label(f"Сессия: {self._session_label()}", id="statusbar")
        with TabbedContent(initial="tab-chat", id="tabs"):
            with TabPane("Чат", id="tab-chat"):
                yield from self._compose_chat()
            with TabPane("Агенты", id="tab-agents"):
                yield from self._compose_agents()
            with TabPane("Операции", id="tab-ops"):
                yield from self._compose_ops()
        yield Footer()

    def _session_label(self) -> str:
        sid = self.waku.session.session_id
        return sid if sid else "default"

    def _compose_chat(self):
        with Horizontal(id="chat-row"):
            with Vertical(id="session-side"):
                yield Label("СЕССИИ", id="session-title")
                yield Button("+ Новый чат", id="sec-new", variant="primary")
                yield ListView(id="session-list")
            with Vertical(id="chat-col"):
                with VerticalScroll(id="chat"):
                    yield Markdown("")
                with Horizontal(id="promptrow"):
                    with Horizontal(id="work-ind"):
                        yield Static("", id="work-spin")
                        yield Static("работаю…", id="work-text")
                    yield Input(placeholder="Спроси что угодно…", id="message")

    def _compose_agents(self):
        with Vertical(id="agents-pane"):
            yield Static("загружаю агентов…", id="agt-status")
            with Horizontal(id="agt-controls"):
                yield Input(placeholder="имя агента (router, hermesops, …)", id="agt-name")
                yield Button("Запустить", id="agt-start", variant="success")
                yield Button("Остановить", id="agt-stop", variant="error")
                yield Button("Обновить", id="agt-refresh")

    def _compose_ops(self):
        with Vertical(id="ops-pane"):
            with Horizontal(id="ops-buttons"):
                yield Button("Пробный прогон", id="sop-dry")
                yield Button("Применить правки", id="sop-apply", variant="primary")
                yield Button("Глубокий прогон", id="sop-deep", variant="primary")
            with Horizontal(id="goal-row"):
                yield Input(placeholder="цель, напр.: разработать план модуля X", id="goal-input")
                yield Button("Поставить цель", id="sop-goal", variant="primary")
            with Horizontal(id="ops-buttons-2"):
                yield Button("Продолжить с чекпойнта", id="sop-resume", variant="primary")
                yield Button("Список сессий", id="sop-sessions")
            yield Static("", id="ops-out")

    def on_mount(self) -> None:
        self.query_one("#message").focus()
        self.set_interval(3.0, self._refresh_agents)
        self._load_session_list()
        history = self.waku.memory.session_history(self.waku.session.session_id)
        if history:
            for user_msg, reply in history[-24:]:
                self._buffer.append(f"**ты** {user_msg}")
                self._buffer.append(f"**GORD** {reply}")
            self.query_one(Markdown).update("\n\n".join(self._buffer))
        else:
            self._append("Привет! Я GORD — спроси что угодно, или `/помощь`.")

    # ------------------------------------------------------- UI plumbing

    def _append(self, text: str) -> None:
        """Append a markdown block and re-render the chat pane."""
        self._buffer.append(text)
        self.query_one(Markdown).update("\n\n".join(self._buffer))
        self.query_one(VerticalScroll).scroll_end(animate=False)

    def _replace_last(self, text: str) -> None:
        if self._buffer:
            self._buffer[-1] = text
        self.query_one(Markdown).update("\n\n".join(self._buffer))
        self.query_one(VerticalScroll).scroll_end(animate=False)

    def _busy(self, busy: bool) -> None:
        box = self.query_one("#message")
        box.disabled = busy
        ind = self.query_one("#work-ind", Horizontal)
        if busy:
            box.placeholder = "GORD думает… (ESC — остановить)"
            spirit: Spinner = Spinner("dots8Bit")
            self._spinner = spirit
            self.query_one("#work-spin", Static).update(spirit)
            ind.add_class("visible")
            if self._spinner_timer is None:
                self._spinner_timer = self.set_interval(1 / 10, self._tick_spinner)
        else:
            box.placeholder = "Спроси что угодно…"
            self._stop.clear()
            ind.remove_class("visible")
            if self._spinner_timer is not None:
                self._spinner_timer.stop()
                self._spinner_timer = None
            self._spinner = None
            self.query_one("#statusbar").update(
                Text(f"Сессия: {self._session_label()}")
            )

    def _tick_spinner(self) -> None:
        """Repaint the work indicator so the Rich spinner animates."""
        if not self._turn_running or self._spinner is None:
            return
        try:
            ind = self.query_one("#work-spin", Static)
            ind.update(self._spinner)
        except Exception:  # BLE001 — a repaint hiccup must never crash the TUI
            pass

    def action_stop_turn(self) -> None:
        """ESC: ask the worker thread to stop generating; the reply is left
        as-is (partial text is NOT committed to history)."""
        if self._turn_running:
            self._stop.set()

    def _render_tool(self, ev: dict) -> str:
        args = ", ".join(f"{k}={str(v)[:40]}" for k, v in (ev.get("args") or {}).items())
        output = str(ev.get("output") or "")
        preview = output[:500].replace("\n", " ")[:500]
        return f"> **инструмент · {ev.get('tool')}**  \n`({args})`  \n```\n{preview}\n```"

    # ------------------------------------------------ session list (left)

    def _session_rows(self) -> list[tuple[str, str, int]]:
        """(session_id, last message time, message count), newest first."""
        try:
            rows = self.waku.conn.execute(
                "SELECT session_id, MAX(created_at) AS last, COUNT(*) AS n "
                "FROM chat_log GROUP BY session_id ORDER BY last DESC LIMIT 40"
            ).fetchall()
            return [(r["session_id"], r["last"] or "", r["n"]) for r in rows]
        except Exception:  # BLE001: a read hiccup must never kill the cockpit
            return []

    def _load_session_list(self) -> None:
        lst = self.query_one("#session-list", ListView)
        if lst is None:
            return
        lst.clear()
        current = self.waku.session.session_id
        items = []
        for sid, last, count in self._session_rows():
            when = self._fmt_when(last) if last else "недавно"
            items.append(ListItem(
                Label(f"{sid}\n{when} · {count} сообщ.")
            ))
            if sid == current:
                items[-1].classes = "current"
        # opencode-like: newest first, current one highlighted
        for item in items:
            lst.append(item)
        try:
            if items:
                lst.index = len(items) - 1
        except Exception:  # BLE001
            pass
        self._sessions_loaded = True

    @staticmethod
    def _fmt_when(ts: str) -> str:
        """state.db timestamps look like '2026-08-13 14:32:05'."""
        try:
            dt = datetime.strptime(ts[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return "?"
        today = datetime.now().date()
        if dt.date() == today:
            return dt.strftime("сегодня %H:%M")
        if (today - dt.date()).days == 1:
            return dt.strftime("вчера %H:%M")
        return dt.strftime("%d.%m %H:%M")

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        if not self._sessions_loaded or event.item is None:
            return
        idx = event.list_view.index or 0
        rows = self._session_rows()
        if idx >= len(rows):
            return
        sid = rows[idx][0]
        if sid == self.waku.session.session_id:
            return
        self._switch_session(sid)

    def _switch_session(self, sid: str) -> None:
        """Reopen a past conversation: reload its history into working memory
        and paint the thread on screen (the session-list click target)."""
        try:
            with self._lock:
                self.waku.session.switch(sid)
        except Exception as exc:  # BLE001
            self._append(f"> *ошибка переключения сессии · {exc}*")
            return
        self._buffer = []
        md = self.query_one(Markdown)
        try:
            for user_msg, reply in self.waku.memory.session_history(sid)[-24:]:
                self._buffer.append(f"**ты** {user_msg}")
                self._buffer.append(f"**GORD** {reply}")
        except Exception:  # BLE001
            pass
        md.update("\n\n".join(self._buffer))
        self._append(f"> *сессия `{sid}`*")
        self.query_one("#statusbar").update(Text(f"Сессия: {self._session_label()}"))
        self._load_session_list()

    # --------------------------------------------------------- chat events

    def on_input_submitted(self, event: Input.Submitted) -> None:
        user = event.value.strip()
        event.input.value = ""
        if not user or self._turn_running:
            return

        if user in ("/quit", "/exit", "/выход"):
            self.exit()
            return
        if user in ("/help", "/помощь"):
            self._append(COMMANDS)
            return
        if user in ("/new", "/новый"):
            self._new_session()
            return
        if user in ("/memory", "/память"):
            from waku.gateway.cli import _memory_snapshot

            self._append(f"```\n{_memory_snapshot(self.waku.conn)}\n```")
            return
        if user in ("/checkpoint", "/чекпойнт"):
            self._append("> `checkpoint` — инструмент агента для долгих задач; "
                         "состояние живёт в `.waku/longrun.json`")
            return
        if user in ("/resume", "/продолжи"):
            from waku.ops import longrun

            state = longrun.load(self.waku.settings.home)
            if not state:
                self._append("> чекпойнт не найден — поставь цель во вкладке "
                             "Операции (или `waku goal \"...\"`)")
                return
            user = ("Продолжи прерванную долгосрочную задачу из чекпойнта:\n"
                    + longrun.render(state)
                    + "\n\nОбнови план через checkpoint, затем продолжай работать.")
        if user in ("/agents", "/агенты"):
            self._append(self._render_agents())
            return
        parts = user.split(maxsplit=1)
        if parts[0] in ("/start", "/stop") and len(parts) == 2:
            self._agent_control(parts[0][1:], parts[1])
            return

        self._append(f"**ты** {user}")
        self._busy(True)
        self._stream_thread = threading.Thread(
            target=self._run_turn, args=(user,), daemon=True
        )
        self._stream_thread.start()

    def _run_turn(self, user: str) -> None:
        reply_parts: list[str] = []

        def observer(kind: str, ev: dict) -> None:
            if self._stop.is_set():          # ESC pressed mid-turn
                raise StopTurn()
            if kind == "text":
                reply_parts.append(ev.get("delta", ""))
                self.call_from_thread(
                    self._replace_last, "**GORD** " + "".join(reply_parts)
                )
            elif kind == "tool":
                self.call_from_thread(self._append, self._render_tool(ev))
            elif kind == "gate":
                self.call_from_thread(
                    self._append,
                    f"> *память · {ev.get('decision')} — {ev.get('reason', '')}*",
                )
            elif kind == "consolidation":
                self.call_from_thread(
                    self._append,
                    f"> *память · консолидировано фактов: {ev.get('new_facts')}*",
                )
            elif kind == "stream_fallback":
                self.call_from_thread(
                    self._append, f"> *фолбэк стрима · {ev.get('error', '')}*"
                )

        try:
            with self._lock:
                result = self.waku.respond(user, observer=observer, source="tui", stream=True)
        except StopTurn:
            self.call_from_thread(
                self._append,
                f"> *остановлено — генерация отменена, частичный ответ не сохранён*",
            )
        except Exception as exc:  # BLE001: surface as text, don't kill the TUI
            self.call_from_thread(self._append, f"> *ошибка · {exc}*")
        else:
            if not reply_parts:
                self.call_from_thread(self._append, f"**GORD** {result.reply}")
        finally:
            time.sleep(0.05)  # let the last frame paint
            self.call_from_thread(self._busy, False)
            self.call_from_thread(self._load_session_list)
            self.call_from_thread(self.query_one, "#message").focus()

    def _new_session(self) -> None:
        sid = datetime.now().strftime("tui-%Y%m%d-%H%M%S")
        with self._lock:
            self.waku.session.start_new(sid)
        self._buffer = []
        self.query_one(Markdown).update("")
        self._append(f"> *новая сессия `{sid}`*")
        self.query_one("#statusbar").update(Text(f"Сессия: {self._session_label()}"))
        self._load_session_list()

    def action_clear_chat(self) -> None:
        self._buffer.clear()
        self.query_one(Markdown).update("")

    # ------------------------------------------------------- agents pane

    def _render_agents(self) -> str:
        from waku.ops import aggregators

        settings = self.waku.settings
        data = aggregators._load(settings)
        if not data:
            return "> нет зарегистрированных агентов — добавь в `.waku/aggregators.json`"
        lines = []
        for name, entry in data.items():
            status = aggregators._probe_lite(settings, name, entry)
            mark = {"UP": "+", "DOWN": "-", "not started": "·"}.get(status,
                   status if status.startswith("DOWN") else "?")
            pid = ""
            pid_file = aggregators._pid_file(settings, name)
            if pid_file.exists():
                pid = f" (pid {pid_file.read_text().strip()})"
            lines.append(f"**{name}** · `{mark} {status}`{pid} — {entry.get('name', '')}")
            if entry.get("type") != "http":
                lines.append(f"  `{entry.get('command', '')}`")
        return ("**Агенты на этом ПК** (обновляется каждые 3с)\n" + "\n".join(lines)
                + "\n\n`/start <имя>` · `/stop <имя>` — или кнопки ниже")

    def _refresh_agents(self) -> None:
        el = self.query_one("#agt-status", Static)
        if el is None:
            return
        body = self._render_agents().replace("\n\n", "\n")
        try:
            el.update(body)
        except Exception:
            pass

    def _agent_control(self, action: str, name: str) -> None:
        from contextlib import redirect_stdout
        from io import StringIO

        from waku.ops import aggregators

        settings = self.waku.settings
        data = aggregators._load(settings)
        if name not in data:
            self._append(f"> `{name}` — нет в реестре агентов (смотри Agents tab)")
            return
        buf = StringIO()
        with redirect_stdout(buf):
            if action == "start":
                aggregators._start(settings, name, data[name])
            else:
                aggregators._stop(settings, name)
        self._append(f"> **{action} {name}** · {buf.getvalue().strip()}")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id or ""
        if bid == "sec-new":
            self._new_session()
        elif bid in ("agt-start", "agt-stop"):
            name = (self.query_one("#agt-name", Input).value or "").strip()
            self._agent_control("start" if bid == "agt-start" else "stop", name)
        elif bid == "agt-refresh":
            self._refresh_agents()
        elif bid in ("sop-dry", "sop-apply", "sop-deep", "sop-goal", "sop-resume", "sop-sessions"):
            self._launch_op(bid)

    # ------------------------------------------------------------ ops pane

    def _launch_op(self, bid: str) -> None:
        """Run a long job as a hidden subprocess and stream its stdout into
        the Ops pane — the cockpit stays live while SELFIMPROVE works."""
        home = str(self.waku.settings.home)
        if bid == "sop-dry":
            args = ["selfimprove"]
        elif bid == "sop-apply":
            args = ["selfimprove", "--apply"]
        elif bid == "sop-deep":
            args = ["selfimprove", "--apply", "--deep"]
        elif bid == "sop-goal":
            goal = (self.query_one("#goal-input", Input).value or "").strip()
            if not goal:
                return
            args = ["goal", goal]
        elif bid == "sop-resume":
            args = ["resume"]
        else:
            args = ["sessions", "list", "--after", "2026-08-01"]
        out = self.query_one("#ops-out", Static)
        if out:
            out.update(f"$ waku {' '.join(args)}\n…")
        try:
            proc = subprocess.Popen(
                ["uv", "run", "waku", *args],
                cwd=home.parent, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            self._procs.append(proc)
        except Exception as exc:  # BLE001
            if out:
                out.update(str(exc))
            return
        threading.Thread(target=self._stream_proc, args=(proc,), daemon=True).start()

    def _stream_proc(self, proc: subprocess.Popen) -> None:
        lines: list[str] = []
        try:
            for line in proc.stdout:
                lines.append(line.rstrip("\n"))
                if len(lines) > 200:
                    lines.pop(0)
                self.call_from_thread(self._show_op, lines)
        except Exception:
            pass
        finally:
            proc.wait()
            self.call_from_thread(self._show_op_done, lines, proc.returncode)

    def _show_op(self, lines: list[str]) -> None:
        el = self.query_one("#ops-out", Static)
        if el:
            el.update("\n".join(lines[-60:]))

    def _show_op_done(self, lines: list[str], code: int) -> None:
        el = self.query_one("#ops-out", Static)
        if el:
            el.update("\n".join(lines[-60:]) + f"\n[exit {code}]")

    def on_unmount(self) -> None:
        for proc in self._procs:
            if proc.poll() is None:
                try:
                    proc.terminate()
                except Exception:
                    pass


def main() -> None:
    # Cross-thread pattern (same as the dashboard): the chat runs in a worker
    # thread, so the connection must allow it and a lock serialises turns.
    settings = __import__("waku.config", fromlist=["load_settings"]).load_settings()
    settings.ensure_home()
    conn = connect(settings.home, check_same_thread=False)
    waku = Waku(settings=settings, conn=conn)
    waku.session.session_id = "default"
    GordTUI(waku).run()


if __name__ == "__main__":
    main()

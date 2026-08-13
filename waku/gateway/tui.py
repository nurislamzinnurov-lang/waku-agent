"""TUI app — everything in ONE window: chat, agents, ops. No browser.

A Textual app (dark Hermes-style skin):
  Chat    — talk to GORD, markdown streaming, tool cards, slash commands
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

from rich.text import Text
from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, Footer, Header, Input, Label, Markdown, Static, TabbedContent, TabPane

from waku.app import Waku

TITLE = "GORD — terminal cockpit"

COMMANDS = """
**Slash commands**
`/memory` — snapshot of state.db (facts, episodes, pending consolidation)
`/resume` — continue the interrupted long-run task from its checkpoint
`/checkpoint` — where long-run state lives
`/agents` — who is running (router · HermesOps · ...), with start/stop
`/help` — this screen
`/quit` — exit (memory stays in state.db)

**Hotkeys** — `ctrl+c` quit, `ctrl+p` clear the chat screen
"""

# Hermes-style dark skin: graphite panels, violet primary, cyan accents.
DARK_CSS = """
Screen {
    background: #0d1117;
}
#statusbar {
    height: 1;
    background: #161b22;
    color: #8b949e;
}
#statusbar Label {
    padding: 0 1;
}
#tabs {
    border: none;
    background: #0d1117;
}
#tabs TabPane {
    border: round #30363d;
    background: #0d1117;
    padding: 0 1;
}
TabbedContent > .tab-pane {
    border: round #30363d;
    background: #0d1117;
}
TabbedContent > .tab-label {
    color: #8b949e;
}
TabbedContent > .tab-label.--active {
    color: #a371f7;
}
#chat {
    height: 1fr;
    padding: 0 1;
}
#chat Markdown {
    margin: 0 0 1 0;
}
CodeBlock {
    margin: 1 0;
}
#promptrow {
    height: 3;
    background: #161b22;
    padding: 0 1;
}
#promptrow .prompt-label {
    padding: 1 1 0 0;
    color: #a371f7;
}
#message {
    border: none;
    background: #0d1117;
    color: #c9d1d9;
    height: 3;
}
#message:focus {
    border: none;
}
/* ----- Agents / Ops panes ----- */
#agents-pane {
    height: 1fr;
    padding: 0 2;
}
#agt-status {
    height: 1fr;
    border: round #30363d;
    background: #0b0d12;
    padding: 0 1;
}
#agt-controls {
    height: 3;
    padding: 0;
}
#agt-controls Input {
    margin-right: 1;
}
#agt-controls Button {
    margin-right: 1;
    height: 3;
}
#ops-pane {
    height: 1fr;
    padding: 0 2;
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
    border: round #30363d;
    background: #0b0d12;
    padding: 0 1;
}
Button {
    background: #21262d;
    color: #c9d1d9;
}
Button:hover {
    background: #30363d;
}
Button.violet {
    background: #a371f7;
    color: #0d1117;
}
"""


class GordTUI(App):
    """Everything in one window: chat, agents, ops — a gateway, not a rewrite."""

    CSS = DARK_CSS
    BINDINGS = [("ctrl+p", "clear_chat", "Clear chat")]

    def __init__(self, waku: Waku) -> None:
        super().__init__()
        self.waku = waku
        self._buffer: list[str] = []      # markdown history, rendered as one doc
        self._turn_running = False
        self._stream_thread: threading.Thread | None = None
        self._procs: list[subprocess.Popen] = []

    # ------------------------------------------------------------- compose

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        yield Label(
            f"model {self.waku.settings.model} · {self.waku.settings.provider} · "
            f"home {self.waku.settings.home.resolve()}",
            id="statusbar",
        )
        with TabbedContent(initial="tab-chat", id="tabs"):
            with TabPane("Chat", id="tab-chat"):
                yield from self._compose_chat()
            with TabPane("Agents", id="tab-agents"):
                yield from self._compose_agents()
            with TabPane("Ops", id="tab-ops"):
                yield from self._compose_ops()
        yield Footer()

    def _compose_chat(self):
        with VerticalScroll(id="chat"):
            yield Markdown("Welcome. Ask anything — or `/help` for commands.")
        with Horizontal(id="promptrow"):
            yield Label("gord ›", classes="prompt-label")
            yield Input(placeholder="Message GORD (enter to send)", id="message")

    def _compose_agents(self):
        with Vertical(id="agents-pane"):
            yield Static("loading agents…", id="agt-status")
            with Horizontal(id="agt-controls"):
                yield Input(placeholder="agent name (router, hermesops, …)", id="agt-name")
                yield Button("Start", id="agt-start", variant="success")
                yield Button("Stop", id="agt-stop", variant="error")
                yield Button("Refresh", id="agt-refresh")

    def _compose_ops(self):
        with Vertical(id="ops-pane"):
            with Horizontal(id="ops-buttons"):
                yield Button("SELFIMPROVE dry run", id="sop-dry")
                yield Button("SELFIMPROVE --apply", id="sop-apply", variant="primary")
                yield Button("SELFIMPROVE --deep", id="sop-deep", variant="primary")
            with Horizontal(id="goal-row"):
                yield Input(placeholder="goal, e.g.: разработать план модуля X", id="goal-input")
                yield Button("Set goal", id="sop-goal", variant="primary")
            with Horizontal(id="ops-buttons-2"):
                yield Button("Resume checkpoint", id="sop-resume", variant="primary")
                yield Button("Sessions list", id="sop-sessions")
            yield Static("", id="ops-out")

    def on_mount(self) -> None:
        self.query_one("#message").focus()
        self.set_interval(3.0, self._refresh_agents)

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
        box.placeholder = "GORD is thinking…" if busy else "Message GORD (enter to send)"
        self.query_one("#statusbar").update(
            Text.assemble(("⏺ working", "bold violet")) if busy
            else Text(f"model {self.waku.settings.model} · {self.waku.settings.provider} · "
                      f"home {self.waku.settings.home.resolve()}")
        )

    def _render_tool(self, ev: dict) -> str:
        args = ", ".join(f"{k}={str(v)[:40]}" for k, v in (ev.get("args") or {}).items())
        output = str(ev.get("output") or "")
        preview = output[:500].replace("\n", " ")[:500]
        return f"> **tool · {ev.get('tool')}**  \n`({args})`  \n```\n{preview}\n```"

    # --------------------------------------------------------- chat events

    def on_input_submitted(self, event: Input.Submitted) -> None:
        user = event.value.strip()
        event.input.value = ""
        if not user or self._turn_running:
            return

        if user in ("/quit", "/exit"):
            self.exit()
            return
        if user == "/help":
            self._append(COMMANDS)
            return
        if user == "/memory":
            from waku.gateway.cli import _memory_snapshot

            self._append(f"```\n{_memory_snapshot(self.waku.conn)}\n```")
            return
        if user == "/checkpoint":
            self._append("> `checkpoint` is a tool the agent can use in long tasks; "
                         "state lives in `.waku/longrun.json`")
            return
        if user == "/resume":
            from waku.ops import longrun

            state = longrun.load(self.waku.settings.home)
            if not state:
                self._append("> no checkpoint found — set a goal with the Ops tab "
                             "(or `waku goal \"...\"`)")
                return
            user = ("Продолжи прерванную долгосрочную задачу из чекпойнта:\n"
                    + longrun.render(state)
                    + "\n\nОбнови план через checkpoint, затем продолжай работать.")
        if user == "/agents":
            self._append(self._render_agents())
            return
        parts = user.split(maxsplit=1)
        if parts[0] in ("/start", "/stop") and len(parts) == 2:
            self._agent_control(parts[0][1:], parts[1])
            return

        self._append(f"**you ›** {user}")
        self._busy(True)
        self._stream_thread = threading.Thread(
            target=self._run_turn, args=(user,), daemon=True
        )
        self._stream_thread.start()

    def _run_turn(self, user: str) -> None:
        reply_parts: list[str] = []

        def observer(kind: str, ev: dict) -> None:
            if kind == "text":
                reply_parts.append(ev.get("delta", ""))
                self.call_from_thread(
                    self._replace_last, "**gord ›** " + "".join(reply_parts)
                )
            elif kind == "tool":
                self.call_from_thread(self._append, self._render_tool(ev))
            elif kind == "gate":
                self.call_from_thread(
                    self._append,
                    f"> *gate · {ev.get('decision')} — {ev.get('reason', '')}*",
                )
            elif kind == "consolidation":
                self.call_from_thread(
                    self._append,
                    f"> *memory · consolidated {ev.get('new_facts')} fact(s)*",
                )
            elif kind == "stream_fallback":
                self.call_from_thread(
                    self._append, f"> *stream fallback · {ev.get('error', '')}*"
                )

        try:
            result = self.waku.respond(user, observer=observer, source="tui", stream=True)
        except Exception as exc:  # BLE001: surface as text, don't kill the TUI
            self.call_from_thread(self._append, f"> *error · {exc}*")
        else:
            if not reply_parts:
                self.call_from_thread(self._append, f"**gord ›** {result.reply}")
        finally:
            time.sleep(0.05)  # let the last frame paint
            self.call_from_thread(self._busy, False)
            self.call_from_thread(self.query_one, "#message").focus()

    def action_clear_chat(self) -> None:
        self._buffer.clear()
        self.query_one(Markdown).update("")

    # ------------------------------------------------------- agents pane

    def _render_agents(self) -> str:
        from waku.ops import aggregators

        settings = self.waku.settings
        data = aggregators._load(settings)
        if not data:
            return "> no agents registered — add them to `.waku/aggregators.json`"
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
        return "**Agents on this machine** (auto-refreshes every 3s)\n" + "\n".join(lines) + "\n\n`/start <name>` · `/stop <name>` or the buttons below"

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
        if bid in ("agt-start", "agt-stop"):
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
    waku = Waku()
    waku.session.session_id = "terminal"
    GordTUI(waku).run()


if __name__ == "__main__":
    main()
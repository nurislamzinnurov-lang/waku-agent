"""TUI gateway — a Hermes-style terminal cockpit for GORD.

Textual app: dark theme, a status header (model / provider / home), a
markdown chat pane that streams tokens live, collapsible tool cards, and a
footer with the hotkeys. Same /memory · /resume · /checkpoint commands as the
plain CLI gateway — the loop behind it is identical.

Run:  waku tui   (needs the [tui] extra:  uv sync --extra tui)
"""

from __future__ import annotations

import threading
import time

from rich.text import Text
from textual.app import App, ComposeResult
from textual.containers import Horizontal, VerticalScroll
from textual.widgets import Footer, Header, Input, Label, Markdown

from waku.app import Waku

TITLE = "GORD — terminal cockpit"

COMMANDS = """
**Slash commands**
`/memory` — snapshot of state.db (facts, episodes, pending consolidation)
`/resume` — continue the interrupted long-run task from its checkpoint
`/checkpoint` — where long-run state lives
`/help` — this screen
`/quit` — exit (memory stays in state.db)

**Hotkeys** — `ctrl+c` quit, `ctrl+p` clear this screen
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
#chat {
    border: round #30363d;
    background: #0d1117;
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
"""


class GordTUI(App):
    """A gateway, not a rewrite: same Waku.respond() the CLI uses."""

    CSS = DARK_CSS

    def __init__(self, waku: Waku) -> None:
        super().__init__()
        self.waku = waku
        self._buffer: list[str] = []      # markdown history, rendered as one doc
        self._turn_running = False
        self._stream_thread: threading.Thread | None = None

    # ------------------------------------------------------------- compose

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        yield Label(
            f"model {self.waku.settings.model} · {self.waku.settings.provider} · "
            f"home {self.waku.settings.home.resolve()}",
            id="statusbar",
        )
        with VerticalScroll(id="chat"):
            yield Markdown("Welcome. Ask anything — or `/help` for commands.")
        with Horizontal(id="promptrow"):
            yield Label("gord ›", classes="prompt-label")
            yield Input(placeholder="Message GORD (enter to send)", id="message")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#message").focus()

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

    # ------------------------------------------------------------ events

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
                self._append("> no checkpoint found — set a goal with `waku goal \"...\"`")
                return
            user = ("Продолжи прерванную долгосрочную задачу из чекпойнта:\n"
                    + longrun.render(state)
                    + "\n\nОбнови план через checkpoint, затем продолжай работать.")

        self._append(f"**you ›** {user}")
        self._busy(True)
        self._stream_thread = threading.Thread(
            target=self._run_turn, args=(user,), daemon=True
        )
        self._stream_thread.start()

    def _run_turn(self, user: str) -> None:
        """Run the turn in a worker thread so the UI stays alive; observer
        events are marshalled back to the Textual thread via call_from_thread."""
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

    def action_clear(self) -> None:
        self._buffer.clear()
        self.query_one(Markdown).update("")

    def on_key(self, event) -> None:
        if event.key == "ctrl+p":
            self.action_clear()
            event.stop()


def main() -> None:
    waku = Waku()
    waku.session.session_id = "terminal"
    GordTUI(waku).run()


if __name__ == "__main__":
    main()

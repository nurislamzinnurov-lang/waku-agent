"""CLI gateway — the zero-setup way to talk to your Waku.

The Gateway Interface box: a gateway only moves text in and out; everything
interesting happens in the loop. The Telegram gateway is the same ~60 lines
with polling instead of input().
"""

from __future__ import annotations

import sqlite3

from rich.console import Console
from rich.panel import Panel
from rich.text import Text

from waku.app import Waku

console = Console()


def _memory_snapshot(conn: sqlite3.Connection) -> str:
    """Render a bounded, read-only view of Waku's local memory."""
    fact_count = conn.execute("SELECT COUNT(*) FROM facts").fetchone()[0]
    facts = conn.execute("SELECT subject, content FROM facts ORDER BY id DESC LIMIT 8").fetchall()
    episode_count = conn.execute("SELECT COUNT(*) FROM episodes").fetchone()[0]
    episodes = conn.execute(
        "SELECT happened_at, summary FROM episodes ORDER BY happened_at DESC, id DESC LIMIT 5"
    ).fetchall()
    pending = conn.execute("SELECT COUNT(*) FROM chat_log WHERE consolidated = 0").fetchone()[0]

    lines = [f"Semantic facts ({fact_count})"]
    lines.extend(f"- [{row['subject']}] {row['content']}" for row in facts)
    if not facts:
        lines.append("- none yet")

    lines.extend(["", f"Recent episodes ({episode_count})"])
    lines.extend(f"- {row['happened_at']} - {row['summary']}" for row in episodes)
    if not episodes:
        lines.append("- none yet")

    lines.extend(["", f"Unconsolidated chat messages: {pending}"])
    return "\n".join(lines)


def _observer(kind: str, event: dict) -> None:
    """Show the loop's internals live — the video's 'transparent harness' beat."""
    if kind == "tool":
        console.print(f"  [dim]tool · {event['tool']}({event['args']}) → {event['output'][:80]}[/dim]")
    elif kind == "gate":
        console.print(f"  [dim]gate · {event['decision']} — {event.get('reason','')}[/dim]")
    elif kind == "consolidation":
        console.print(f"  [dim]memory · consolidated {event['new_facts']} fact(s) from recent chats[/dim]")


def main() -> None:
    waku = Waku()
    waku.session.session_id = "terminal"   # its own conversation thread in the inbox
    console.print(Panel.fit(
        "[bold]Waku[/bold] — local, yours, transparent.\n"
        f"home: {waku.settings.home.resolve()}   model: {waku.settings.model}\n"
        "Commands: /memory · /quit",
        border_style="cyan",
    ))
    while True:
        try:
            user_message = console.input("[bold cyan]you ›[/bold cyan] ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not user_message:
            continue
        if user_message in ("/quit", "/exit"):
            break
        if user_message == "/memory":
            console.print(
                Panel(
                    Text(_memory_snapshot(waku.conn)),
                    title="Memory snapshot",
                    border_style="cyan",
                )
            )
            continue
        if user_message == "/resume":
            from waku.ops import longrun

            state = longrun.load(waku.settings.home)
            if not state:
                console.print("[dim]чекпойнт не найден — поставь цель: waku goal \"...\"[/dim]")
                continue
            user_message = ("Продолжи прерванную долгосрочную задачу из чекпойнта:\n"
                            + longrun.render(state)
                            + "\n\nОбнови план через checkpoint, затем продолжай работать.")
        if user_message == "/checkpoint":
            console.print("[dim]тулза checkpoint доступна агенту в долгих задачах; "
                          "состояние: .waku/longrun.json[/dim]")
            continue
        # ask_user: if the model left a pending question, answer it FIRST so
        # the next turn continues from the user's words (see waku/ops/ask.py).
        from waku.ops import ask as ask_store
        pending = ask_store.load(waku.settings.home)
        if pending and pending.get("status") == "pending":
            console.print(f"[bold yellow]GORD спрашивает ›[/bold yellow] "
                          f"{pending.get('question', '')}")
            for i, opt in enumerate(pending.get("options") or [], 1):
                console.print(f"  [dim]{i}.[/dim] {opt}")
            try:
                answer = console.input("[bold yellow]твой ответ ›[/bold yellow] ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            ask_store.answer(waku.settings.home, pending["id"], answer)
        result = waku.respond(user_message, observer=_observer, source="cli")
        console.print(f"[bold green]waku ›[/bold green] {result.reply}\n")
    console.print("[dim]bye — your memory stays in state.db[/dim]")


if __name__ == "__main__":
    main()

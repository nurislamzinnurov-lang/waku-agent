"""The agent's tools. Flagship-task tools (calendar/notes/messages), memory
self-management (manage_memory/update_soul/create_skill), and opt-in adapters:
Apple ecosystem (WAKU_APPLE_TOOLS=1) and MCP servers (.waku/mcp.json)."""

from __future__ import annotations

import sqlite3

from waku.config import Settings
from waku.tools import ask, calendar, memory_admin, messages, notes, search, tasks
from waku.tools.registry import ToolRegistry


def build_registry(conn: sqlite3.Connection, settings: Settings, memory=None) -> ToolRegistry:
    registry = ToolRegistry()
    registry.register(
        calendar.make_tool(
            conn,
            settings.home,
            apple_calendar=settings.apple_calendar,
            google_calendar=settings.google_calendar,
            google_calendar_id=settings.google_calendar_id,
        )
    )
    # Read side: "what's on my calendar?" — one tool across every connected
    # source (Google when signed in, plus waku's own), so the model never has
    # to guess which calendar the user meant.
    registry.register(calendar.make_list_tool(conn, settings.home))
    registry.register(notes.make_tool(conn))
    registry.register(messages.make_tool(settings.home))
    # Web search — pairs with create_event for the multi-tool loop demo
    # ("find the World Cup games left and add them to my calendar").
    registry.register(search.make_tool())

    # Web reading — clean text + metadata + JSON-LD from any URL, with a
    # JS-rendering fallback (r.jina.ai) and YouTube numbers. Always on:
    # reading pages is a core conversation capability like search itself.
    from waku.tools import webread

    registry.register(webread.make_tool())

    # Task plan — GORD breaks long requests into a checklist instead of one
    # giant answer, then marks steps off as it goes.
    for t in tasks.make_tools(settings.home):
        registry.register(t)

    # ask_user — the model asks instead of guessing (opencode's question tool).
    # Always on: it is part of plain conversation, not a gated capability.
    registry.register(ask.make_tool(settings.home))

    # Context awareness (Codex's get_context_remaining + /compact): the model
    # can see how full its window is and fold old turns at task boundaries.
    # Always on — they are plain conversation affordances, not gated powers.
    from waku.tools import context as context_tools

    registry.register(context_tools.make_context_status_tool())
    registry.register(context_tools.make_compact_tool())

    # Memory self-management — the agent can correct/forget memory, learn rules,
    # and author its own skills (feels like a personal agent, not a black box).
    if memory is not None:
        registry.register(memory_admin.make_manage_memory_tool(memory))
        registry.register(memory_admin.make_update_soul_tool(settings))
        registry.register(memory_admin.make_create_skill_tool(settings, memory))

    # Experimental tools — off by default; opt in with WAKU_EXPERIMENTAL=1.
    # delegate_task (sub-agents via pi) is live; terminal/browser/cron are
    # still skeletons that report "coming soon".
    #
    # Trust settings.experimental ALONE. load_settings() already defaults it from
    # WAKU_EXPERIMENTAL, so re-checking the env here would let the global switch
    # override an explicit False — and the arena passes experimental=False for
    # every non-coding race. Once the dashboard could write WAKU_EXPERIMENTAL=1,
    # that OR silently forced delegate_task into races that never asked for it.
    if getattr(settings, "experimental", False):
        from waku.tools import experimental

        for t in experimental.make_tools(settings):
            registry.register(t)

    # Coding tools — file/command/web access (WAKU_CODING=1). The agent's hands
    # on its own shell; required for `waku selfimprove`. Opt-in everywhere else.
    # checkpoint (long-run memory) rides with them: the filesystem home is the
    # natural place for the longrun.json state it writes.
    if getattr(settings, "coding", False):
        from waku.tools import coding

        for t in coding.make_tools(home=settings.home):
            registry.register(t)

    # Apple ecosystem readers/writers (opt-in; first use triggers macOS prompts).
    if settings.apple_tools:
        from waku.tools import apple

        for t in apple.make_tools():
            registry.register(t)

    # MCP servers (opt-in via .waku/mcp.json).
    mcp_bridge = None
    mcp_config = settings.home / "mcp.json"
    if mcp_config.exists():
        try:
            from waku.tools.mcp_client import MCPBridge

            bridge = MCPBridge(mcp_config)
            for t in bridge.start():
                registry.register(t)
            registry.mcp_bridge = bridge  # so Waku.close() can stop the servers
            mcp_bridge = bridge
        except ImportError:
            print("mcp.json found but the 'mcp' package is missing — pip install 'waku-agent[mcp]'")

    # Prompt templates (opt-in via WAKU_PROMPTS=1).
    from waku.tools import prompts as prompts_tools

    for t in prompts_tools.make_tools(settings, bridge=mcp_bridge):
        registry.register(t)

    return registry

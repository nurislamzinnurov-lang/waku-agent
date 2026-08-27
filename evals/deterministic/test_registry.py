"""Registry integrity — every registered tool must be a Tool instance.

Regression guard for the 2026-08 boot crash: MCPBridge.start() returned plain
dicts, and ToolRegistry.register() then did `tool.name` on a dict -> AttributeError
at `waku gui` startup. These tests must stay green so a self-edit can never ship
a broken launch.
"""

from __future__ import annotations

from pathlib import Path


def test_boot_registry_all_tools_are_tool(tmp_path):
    from waku.config import Settings
    from waku.db import connect
    from waku.tools import build_registry
    from waku.tools.registry import Tool

    home = tmp_path / ".waku"
    home.mkdir()
    settings = Settings(home=home)
    conn = connect(home)

    reg = build_registry(conn, settings, memory=None)
    assert reg._tools, "no tools registered — registry is empty"

    for name, tool in reg._tools.items():
        assert isinstance(tool, Tool), (
            f"tool '{name}' is not a Tool instance: {type(tool).__name__}. "
            "A tool factory returned the wrong type."
        )


def test_register_rejects_non_tool_with_actionable_error():
    from waku.tools.registry import Tool, ToolRegistry

    reg = ToolRegistry()
    try:
        reg.register({"name": "oops", "fn": lambda: ""})  # type: ignore[arg-type]
    except TypeError as exc:
        assert "Tool instance" in str(exc)
    else:
        raise AssertionError("register() accepted a dict instead of a Tool")


def test_mcp_bridge_yields_tool_objects():
    from waku.tools.mcp_client import MCPBridge
    from waku.tools.registry import Tool

    # Bypass __init__ (no asyncio loop / thread) — we only test the converter.
    bridge = MCPBridge.__new__(MCPBridge)
    meta = {"name": "read", "description": "read a file",
            "inputSchema": {"type": "object", "properties": {}}}
    tool = bridge._make_tool("fs", meta)

    assert isinstance(tool, Tool)
    assert tool.name == "fs_read"
    assert tool.fn is not None

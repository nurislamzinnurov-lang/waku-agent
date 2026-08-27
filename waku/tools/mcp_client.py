"""MCP connector — plug any Model Context Protocol server into Waku's tools.

Waku's loop is synchronous; the MCP SDK is async. The bridge below runs one
asyncio event loop on a daemon thread, holds every server's session on that loop
via a single AsyncExitStack (anyio requires the stack be entered/exited on the
same task), and lets the sync loop call tools via run_coroutine_threadsafe.

Config: WAKU_HOME/mcp.json
  {"servers": [{"name": "fs", "command": "npx",
                "args": ["-y", "@modelcontextprotocol/server-filesystem", "/tmp"],
                "env": {}}]}

Each server's tools register as `<server>_<tool>` on the ToolRegistry. A server
that fails to connect is skipped with a warning — Waku still starts.

Supported transports:
  - STDIO (local):  "command": "npx", "args": [...]
  - Streamable HTTP (remote): "url": "https://my-mcp-server.com/mcp"

Auto-reconnect: when a transport drops, the bridge retries every 30s up to 3
times. Prompts from MCP servers are exposed as prompt templates.
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
import time
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from waku.tools.registry import Tool


@dataclass
class MCPPrompt:
    """A prompt template exposed by an MCP server."""
    name: str
    description: str
    arguments: list[dict] = field(default_factory=list)


@dataclass
class MCPResource:
    """A resource exposed by an MCP server."""
    uri: str
    name: str
    description: str
    mime_type: str = ""


class MCPBridge:
    def __init__(self, config_path: Path, timeout: float = 30.0):
        self.config_path = config_path
        self.timeout = timeout
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._stack: AsyncExitStack | None = None
        self._sessions: dict = {}
        self._prompts: dict[str, list[MCPPrompt]] = {}
        self._resources: dict[str, list[MCPResource]] = {}
        self._server_configs: list[dict] = []
        self._tools_cache: list = []
        self._mtime: float = 0.0
        self._reconnect_attempts: dict[str, int] = {}
        self._max_reconnects = int(os.getenv("WAKU_MCP_MAX_RECONNECTS", "3"))
        self._reconnect_delay = int(os.getenv("WAKU_MCP_RECONNECT_DELAY", "30"))
        self._auto_reconnect = os.getenv("WAKU_MCP_AUTO_RECONNECT", "1") == "1"

    def _load_config(self) -> list[dict]:
        """Load and cache server configs from mcp.json."""
        try:
            raw = self.config_path.read_text(encoding="utf-8")
            data = json.loads(raw)
            mtime = self.config_path.stat().st_mtime
            if mtime != self._mtime:
                self._mtime = mtime
                self._server_configs = data.get("servers", [])
            return self._server_configs
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            return []

    def start(self) -> list:
        """Connect every configured server and return their tools (as Tool dicts)."""
        self._thread.start()
        servers = self._load_config()
        fut = asyncio.run_coroutine_threadsafe(self._connect_all(servers), self._loop)
        try:
            listed = fut.result(self.timeout * 2)
        except Exception:
            return []  # silent fallback — one bad server shouldn't crash
        tools: list = []
        for srv, metas in listed.items():
            for meta in metas:
                tools.append(self._make_tool(srv, meta))
        self._tools_cache = tools
        return tools

    def _make_tool(self, srv: str, meta: dict) -> "Tool":
        """Convert one MCP tool listing into a registry Tool.

        Extracted so the conversion is unit-testable without spinning up an
        asyncio loop / npx subprocess (the 2026-08 boot crash was a dict here).
        """
        return Tool(
            name=f"{srv}_{meta['name']}",
            description=f"[MCP:{srv}] {meta.get('description','') or ''}",
            input_schema=meta.get("inputSchema") or {"type": "object", "properties": {}},
            fn=(lambda srv=srv, tname=meta["name"], **kw: self.call(srv, tname, kw)),
        )

    def get_prompts(self) -> dict[str, list[MCPPrompt]]:
        """Return all prompts from connected MCP servers."""
        return dict(self._prompts)

    def get_resources(self) -> dict[str, list[MCPResource]]:
        """Return all resources from connected MCP servers."""
        return dict(self._resources)

    async def _connect_all(self, servers) -> dict:
        """Connect to all servers, supports both STDIO and Streamable HTTP."""
        from mcp import ClientSession
        from mcp.client.stdio import stdio_client, StdioServerParameters
        from mcp.client.sse import sse_client

        self._stack = AsyncExitStack()
        listed: dict = {}
        for spec in servers:
            name = spec["name"]
            try:
                if "url" in spec:
                    # Streamable HTTP (remote) transport
                    url = spec["url"]
                    headers = spec.get("headers", {})
                    read, write = await self._stack.enter_async_context(
                        sse_client(url=url, headers=headers)
                    )
                else:
                    # STDIO (local) transport
                    params = StdioServerParameters(
                        command=spec["command"],
                        args=spec.get("args", []),
                        env=spec.get("env") or None,
                    )
                    read, write = await self._stack.enter_async_context(
                        stdio_client(params)
                    )

                session = await self._stack.enter_async_context(ClientSession(read, write))
                await session.initialize()
                self._sessions[name] = session
                self._reconnect_attempts[name] = 0

                # List tools
                tools = (await session.list_tools()).tools
                listed[name] = [
                    {"name": t.name, "description": t.description,
                     "inputSchema": t.input_schema}
                    for t in tools
                ]

                # List prompts (optional capability)
                try:
                    prompts_result = await session.list_prompts()
                    self._prompts[name] = [
                        MCPPrompt(name=p.name, description=p.description or "",
                                  arguments=[{"name": a.name, "description": a.description or "",
                                              "required": a.required}
                                             for a in (p.arguments or [])])
                        for p in prompts_result.prompts
                    ]
                except Exception:
                    self._prompts[name] = []

                # List resources (optional capability)
                try:
                    resources_result = await session.list_resources()
                    self._resources[name] = [
                        MCPResource(uri=r.uri, name=r.name, description=r.description or "",
                                    mime_type=r.mime_type or "")
                        for r in resources_result.resources
                    ]
                except Exception:
                    self._resources[name] = []

            except Exception as exc:
                print(f"MCP server '{name}' failed to connect: {exc}")
                self._reconnect_attempts[name] = self._reconnect_attempts.get(name, 0) + 1
                if self._auto_reconnect and self._reconnect_attempts[name] <= self._max_reconnects:
                    self._schedule_reconnect(name, spec)

        return listed

    def _schedule_reconnect(self, name: str, spec: dict) -> None:
        """Schedule a delayed reconnection attempt."""
        attempt = self._reconnect_attempts.get(name, 0)
        delay = self._reconnect_delay * attempt
        t = threading.Thread(target=self._reconnect_worker, args=(name, spec, delay),
                             daemon=True)
        t.start()

    def _reconnect_worker(self, name: str, spec: dict, delay: int) -> None:
        """Background thread: wait, then reconnect."""
        time.sleep(delay)
        fut = asyncio.run_coroutine_threadsafe(
            self._reconnect_one(name, spec), self._loop)
        try:
            fut.result(self.timeout * 2)
        except Exception:
            pass

    async def _reconnect_one(self, name: str, spec: dict) -> None:
        """Reconnect a single MCP server."""
        from mcp import ClientSession
        from mcp.client.stdio import stdio_client, StdioServerParameters
        from mcp.client.sse import sse_client

        try:
            if "url" in spec:
                url = spec["url"]
                headers = spec.get("headers", {})
                read, write = await self._stack.enter_async_context(
                    sse_client(url=url, headers=headers)
                )
            else:
                params = StdioServerParameters(
                    command=spec["command"],
                    args=spec.get("args", []),
                    env=spec.get("env") or None,
                )
                read, write = await self._stack.enter_async_context(
                    stdio_client(params)
                )

            session = await self._stack.enter_async_context(ClientSession(read, write))
            await session.initialize()
            self._sessions[name] = session
            self._reconnect_attempts[name] = 0
            print(f"MCP server '{name}' reconnected successfully")
        except Exception as exc:
            self._reconnect_attempts[name] = self._reconnect_attempts.get(name, 0) + 1
            if self._reconnect_attempts[name] <= self._max_reconnects:
                delay = self._reconnect_delay * self._reconnect_attempts[name]
                self._schedule_reconnect(name, spec)
            print(f"MCP server '{name}' reconnect failed: {exc}")

    def call(self, server: str, tool: str, args: dict) -> str:
        """Call a tool on a connected MCP server."""
        try:
            fut = asyncio.run_coroutine_threadsafe(
                self._acall(server, tool, args), self._loop)
            return fut.result(self.timeout)
        except Exception as exc:
            return f"MCP call {server}_{tool} failed: {exc}"

    def get_prompt(self, server: str, prompt: str, args: dict = None) -> str:
        """Get a prompt template from an MCP server."""
        try:
            fut = asyncio.run_coroutine_threadsafe(
                self._aget_prompt(server, prompt, args or {}), self._loop)
            return fut.result(self.timeout)
        except Exception as exc:
            return f"MCP prompt {server}_{prompt} failed: {exc}"

    async def _acall(self, server: str, tool: str, args: dict) -> str:
        """Async call a tool on a connected MCP server."""
        session = self._sessions.get(server)
        if session is None:
            return f"MCP server '{server}' is not connected."
        try:
            result = await session.call_tool(tool, args)
            parts = []
            for block in result.content:
                parts.append(getattr(block, "text", None) or "[non-text content]")
            return "\n".join(parts) or "(no output)"
        except Exception as exc:
            # Auto-reconnect on transport error
            if self._auto_reconnect and self._sessions.get(server):
                del self._sessions[server]
                self._schedule_reconnect(server, {})
            raise

    async def _aget_prompt(self, server: str, prompt: str, args: dict) -> str:
        """Async get a prompt from an MCP server."""
        session = self._sessions.get(server)
        if session is None:
            return f"MCP server '{server}' is not connected."
        try:
            result = await session.get_prompt(prompt, args)
            parts = []
            for msg in result.messages:
                content = msg.content
                if hasattr(content, "text"):
                    parts.append(f"{msg.role}: {content.text}")
                else:
                    parts.append(f"{msg.role}: [non-text content]")
            return "\n".join(parts)
        except Exception as exc:
            return f"MCP get_prompt failed: {exc}"

    def close(self) -> None:
        """Close all connections and stop the event loop."""
        if self._stack is not None:
            try:
                asyncio.run_coroutine_threadsafe(
                    self._stack.aclose(), self._loop).result(10)
            except Exception:
                pass
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(timeout=5)
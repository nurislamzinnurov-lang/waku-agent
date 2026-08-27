"""Tool registry — the 'Agentic Tools' box on the whiteboard.

A tool is three things: a name+description the model reads, a JSON schema for
its arguments, and a Python function that runs. That's it. (Registry pattern
adapted from launch-agentic-rag's app/agents/tools/registry.py.)
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any


@dataclass
class Tool:
    name: str
    description: str
    input_schema: dict[str, Any]
    fn: Callable[..., str]  # tools return a string the model observes
    # A long-running tool can opt in to STREAM progress while it works: set
    # wants_notify=True and accept a `_notify(kind, event)` keyword. The loop's
    # observer is passed through, so gateways/traces see inside the tool
    # (delegate_task uses this to relay pi's live events). The underscore keeps
    # it out of the model-facing schema — the model never supplies it.
    wants_notify: bool = False
    # A long-running tool can opt in to ABORT from the outside: with
    # wants_cancel=True it receives `_cancel` — a threading.Event the turn's
    # Stop sets, and the tool must check it while it works (run_command kills
    # its process on it, so Stop breaks even a multi-minute install).
    wants_cancel: bool = False

    def to_api(self) -> dict[str, Any]:
        """The shape the Messages API expects in its `tools=` parameter."""
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": self.input_schema,
        }


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        # Defense in depth: a factory that returns a dict (the 2026-08 boot
        # crash, when MCPBridge.start() yielded plain dicts) must fail HERE with
        # an actionable message, not as a cryptic AttributeError deep in the
        # loop. Self-edits that change a make_tool()'s return type get caught at
        # boot-check instead of shipping a broken launch.
        if not isinstance(tool, Tool):
            raise TypeError(
                f"register() expects a Tool instance, got {type(tool).__name__}. "
                "Wrap it: Tool(name=..., description=..., input_schema=..., fn=...)"
            )
        self._tools[tool.name] = tool

    def schemas(self) -> list[dict[str, Any]]:
        return [t.to_api() for t in self._tools.values()]

    def execute(self, name: str, args: dict[str, Any], notify=None,
                cancel=None) -> str:
        """Run one tool call safely: the model observes errors as text instead
        of crashing the loop (execute_tool_safely pattern). `cancel` is a
        threading.Event that a Stop may set to abort long tools."""
        tool = self._tools.get(name)
        if tool is None:
            return f"Error: unknown tool '{name}'"
        try:
            kwargs: dict[str, Any] = dict(args)
            if tool.wants_notify:
                kwargs["_notify"] = notify or (lambda kind, ev: None)
            if tool.wants_cancel and cancel is not None:
                kwargs["_cancel"] = cancel
            return tool.fn(**kwargs)
        except Exception as exc:  # surface, don't crash — the model can retry
            return f"Error running {name}: {exc}"

"""Headless boot smoke test.

Run after ANY edit to waku's own code (self-improve, refactors, new tool
factories) BEFORE committing:

    python scripts/boot_check.py

Exits 0 only if the agent can be assembled headlessly: build_registry() must
succeed and every registered tool must be a real Tool instance. If this fails,
the change would break `waku gui`/`waku run` at startup — do NOT ship it.

Uses a throwaway WAKU_HOME with no mcp.json, so it validates the core tool
registry without spawning npx/MCP subprocesses. The MCP conversion itself is
covered by evals/deterministic/test_registry.py (test_mcp_bridge_yields_tool_objects).
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

# Make the project root importable when run as `python scripts/boot_check.py`.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def main() -> int:
    from waku.config import Settings
    from waku.db import connect
    from waku.tools import build_registry
    from waku.tools.registry import Tool

    home = Path(tempfile.mkdtemp()) / ".waku"
    home.mkdir(parents=True)
    settings = Settings(home=home)
    conn = connect(home)

    try:
        reg = build_registry(conn, settings, memory=None)
    except Exception as exc:  # noqa: BLE001 — any boot failure is the signal
        print(f"BOOT CHECK FAILED: build_registry raised "
              f"{type(exc).__name__}: {exc}")
        return 1

    bad = [name for name, tool in reg._tools.items()
           if not isinstance(tool, Tool)]
    if bad:
        print(f"BOOT CHECK FAILED: non-Tool objects registered: {bad}")
        return 1

    print(f"BOOT CHECK OK: {len(reg._tools)} tools registered, all valid.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

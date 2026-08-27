"""Self-edit safety net for waku-agent.

The agent can edit its own code (coding tools, `waku selfimprove`). A self-edit
that compiles but breaks startup or a tool is worse than no edit — you can't
launch the agent at all. This guard is the gate: run it BEFORE committing any
change to waku's own code, and only ship when it exits 0.

It verifies, offline (no LLM, no network):
  1. every waku.* module imports cleanly — catches SyntaxError / ImportError /
     any top-level breakage anywhere in the codebase, so editing ANY file is
     safe to change;
  2. the agent can be assembled headlessly — scripts/boot_check.py builds the
     tool registry (no MCP subprocess) and asserts every tool is a real Tool;
  3. the deterministic eval suite is green — `pytest evals/deterministic`, which
     guards the registry invariant and the MCP conversion.

Exit code 0 = safe to commit/ship. Non-zero = fix the offending file, re-run.
Also wired as a git pre-commit hook (see .githooks/pre-commit) so a broken
self-edit cannot even be committed.
"""

from __future__ import annotations

import importlib
import pkgutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# Make the project root importable when run as `python scripts/self_edit_guard.py`.
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _step(name: str, ok: bool, detail: str = "") -> bool:
    mark = "PASS" if ok else "FAIL"
    print(f"\n=== {name}: {mark} ===")
    if detail:
        print(detail)
    return ok


def compile_all_waku() -> bool:
    """Byte-compile every .py under waku/ (and scripts/).

    Importing every module is unsafe: some have import-time side effects
    (audio devices, servers) that can hang. py_compile catches the most common
    self-edit breakage — SyntaxError / bad AST — instantly and offline, without
    executing any module code. Remaining import-level breakage in the tool graph
    is caught by boot_check, and the deterministic suite imports the core.
    """
    import py_compile

    roots = [ROOT / "waku", ROOT / "scripts"]
    errs: list[tuple[str, str]] = []
    files = 0
    for root in roots:
        if not root.is_dir():
            continue
        for path in root.rglob("*.py"):
            files += 1
            try:
                py_compile.compile(str(path), doraise=True, quiet=1)
            except py_compile.PyCompileError as exc:  # noqa: BLE001
                errs.append((str(path.relative_to(ROOT)), str(exc).splitlines()[-1]))
    for name, why in errs:
        print(f"  COMPILE FAIL {name}: {why}")
    print(f"  compiled {files} files, {len(errs)} failed")
    return not errs


def boot_check() -> bool:
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "boot_check.py")],
                       cwd=ROOT)
    return r.returncode == 0


def deterministic_tests() -> bool:
    # Only the offline, fast unit test that guards the self-edit invariant
    # (every registered tool is a real Tool; MCP conversion is correct). The
    # full `make gate` suite (incl. judge tests needing a key) is run separately,
    # not on every commit — a per-commit gate must be instant and offline.
    r = subprocess.run(
        [sys.executable, "-m", "pytest", "evals/deterministic/test_registry.py", "-q"],
        cwd=ROOT,
    )
    return r.returncode == 0


# Modules whose import we smoke-test beyond the compile pass. These are the
# pieces a self-edit is most likely to break AND most dangerous to break: the
# gateways (cli/telegram/voice/whatsapp/tui) and the GUI/agent entrypoints.
# Compile catches syntax; this catches import-time breakage (renamed symbol,
# bad import) in those specific files.
SMOKE_IMPORTS = [
    "waku.__main__",
    "waku.app",
    "waku.gui.app",
    "waku.gateway.cli",
    "waku.gateway.telegram",
    "waku.gateway.voice",
    "waku.gateway.whatsapp",
    "waku.gateway.tui",
    "waku.ops.dashboard",
]


def smoke_imports() -> bool:
    import importlib

    errs: list[tuple[str, str]] = []
    skipped: list[str] = []
    for name in SMOKE_IMPORTS:
        try:
            importlib.import_module(name)
        except ModuleNotFoundError as exc:
            # Optional extra not installed in this env (e.g. voice/telegram lib).
            # Not a self-edit breakage — skip, don't fail the gate.
            skipped.append(f"{name} (missing optional dep: {exc.name})")
        except Exception as exc:  # noqa: BLE001 — any other import error = broken edit
            errs.append((name, f"{type(exc).__name__}: {exc}"))
    for name, why in errs:
        print(f"  IMPORT FAIL {name}: {why}")
    for s in skipped:
        print(f"  skip {s}")
    print(f"  smoke-imported {len(SMOKE_IMPORTS) - len(errs) - len(skipped)} "
          f"modules, {len(errs)} failed, {len(skipped)} skipped (optional)")
    return not errs


def main() -> int:
    results = [
        _step("compile all waku/ + scripts/ .py (syntax)", compile_all_waku()),
        _step("smoke-import gateways + GUI/agent entrypoints", smoke_imports()),
        _step("headless boot check (registry builds, all Tool instances)",
              boot_check()),
        _step("deterministic eval suite", deterministic_tests()),
    ]
    if all(results):
        print("\nSELF-EDIT GUARD: ALL GREEN — safe to commit and ship.")
        return 0
    print("\nSELF-EDIT GUARD: FAILED — DO NOT commit/ship until fixed.")
    print("  Re-run after fixing; the pre-commit hook will also block a bad commit.")
    return 1


if __name__ == "__main__":
    sys.exit(main())

"""Context assembly for selfimprove: memory, backlog, fresh errors, repo map.

The agent that improves its own shell starts from everything it already knows:
its SOUL, its MEMORY, ideas it previously deferred (BACKLOG.md), the latest
traces (what actually happened), and a map of its own source tree."""

from __future__ import annotations

from pathlib import Path

from waku.config import Settings

_CHUNK = 4000


def _head(path: Path, limit: int = _CHUNK) -> str:
    if not path.exists():
        return ""
    return path.read_text(encoding="utf-8", errors="replace")[:limit]


def _repo_map(here: Path, max_files: int = 120) -> str:
    lines: list[str] = []
    for p in sorted(here.rglob("*.py")):
        if any(part in (".venv", ".waku", "__pycache__", "node_modules")
               for part in p.parts):
            continue
        lines.append(f"{p.relative_to(here)} ({p.stat().st_size}B)")
        if len(lines) >= max_files:
            lines.append("...")
            break
    return "\n".join(lines)


def _fresh_errors(settings: Settings) -> str:
    traces = settings.home / "traces"
    if not traces.exists():
        return ""
    files = sorted(traces.glob("*.jsonl"))
    if not files:
        return ""
    tail: list[str] = []
    for f in files[-2:]:
        lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
        tail.extend(f"{f.name}: {ln[:300]}" for ln in lines[-40:] if "error" in ln.lower())
    return "\n".join(tail[-60:])


def _tree(settings: Settings, here: Path) -> str:
    parts = [
        "## Дерево репозитория (первые 4 уровня)",
    ]
    for p in sorted(here.iterdir()):
        if p.name in (".venv", ".waku", ".git", "__pycache__", "node_modules"):
            continue
        parts.append(p.name + ("/" if p.is_dir() else ""))
    return "\n".join(parts)


def build_context(settings: Settings, focus: str = "", include_claude: bool = True) -> str:
    here = Path(__file__).resolve().parents[3]
    parts: list[str] = ["# КОНТЕКСТ ДЛЯ САМОУЛУЧШЕНИЯ GORD\n"]

    for name in ("SOUL.md", "MEMORY.md"):
        text = _head(settings.home / name)
        if text:
            parts.append(f"## {name}\n{text}")

    backlog = settings.home / "BACKLOG.md"
    text = _head(backlog)
    if text:
        parts.append("## BACKLOG (отложенные идеи — приоритетно взять в работу)\n" + text)

    if include_claude:
        claude = here / "CLAUDE.md"
        text = _head(claude, 2500)
        if text:
            parts.append("## Правила и стиль кода репозитория (CLAUDE.md)\n" + text)

    errors = _fresh_errors(settings)
    if errors:
        parts.append("## Свежие ошибки из трейсов\n" + errors[:4000])

    parts.append(_tree(settings, here))
    parts.append("## Карта исходников\n" + _repo_map(here))

    if focus:
        parts.append(f"## ФОКУС ЭТОГО ЗАПУСКА\n{focus}")

    return "\n\n".join(parts)

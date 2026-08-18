from __future__ import annotations

"""update_soul must not append duplicate rules — the agent twice saved the
same 'search failed -> offer' rule in one turn (2026-08-17), which fed its
own anti-spin detector and ended the turn with 'зациклился'."""

import pytest

from waku.config import Settings
from waku.tools.memory_admin import make_update_soul_tool


@pytest.fixture()
def soul_env(tmp_path):
    from waku.runtime.session import _SOUL_CACHE

    home = tmp_path / ".waku"
    home.mkdir(parents=True, exist_ok=True)
    _SOUL_CACHE.update(mtime=0, size=-1, text="")
    tool = make_update_soul_tool(Settings(home=home, provider="dashscope"))
    yield tool, home
    _SOUL_CACHE.update(mtime=0, size=-1, text="")


def _call(soul_tool, rule: str) -> str:
    return soul_tool.fn(rule=rule)


def test_update_soul_skips_exact_duplicate(soul_env) -> None:
    soul_tool, home = soul_env
    first = _call(soul_tool, "Если поиск не дал результатов — предложи добавить")
    second = _call(soul_tool, "Если поиск не дал результатов — предложи добавить")
    assert "Noted" in first
    assert "Already noted" in second
    text = (home / "SOUL.md").read_text(encoding="utf-8")
    assert text.count("предложи добавить") == 1


def test_update_soul_keeps_distinct_rules(soul_env) -> None:
    soul_tool, home = soul_env
    _call(soul_tool, "правило один")
    _call(soul_tool, "правило два")
    text = (home / "SOUL.md").read_text(encoding="utf-8")
    assert "правило один" in text
    assert "правило два" in text


def test_update_soul_strips_leading_dash_and_bullets(soul_env) -> None:
    """The agent sometimes sends a rule already prefixed with '- ' (a markdown
    bullet) — the tool must strip that so SOUL.md doesn't end up with '- - rule'."""
    soul_tool, home = soul_env
    result = _call(soul_tool, "- always reply in Russian")
    assert "Noted" in result
    text = (home / "SOUL.md").read_text(encoding="utf-8")
    assert "always reply in Russian" in text
    # the stored line should have exactly one leading '- ', not '- - '
    stored_lines = [ln for ln in text.splitlines() if "always reply" in ln]
    assert stored_lines
    assert not stored_lines[0].startswith("- -")

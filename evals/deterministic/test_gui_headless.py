from __future__ import annotations

"""GAUNTLET/user report 2026-08-24: closing (or losing) the GORD window while
a heavy turn ran killed the whole backend via os._exit(0) — work died mid-task.
Fix: headless grace — on window close with busy turns, the backend finishes
the turns first. These tests pin the busy-count helper that drives the new
shutdown decision."""

import pytest

from waku.gui import app as gui_app
from waku.gui import server


@pytest.fixture()
def busy_map():
    saved = dict(server._BUSY)
    server._BUSY.clear()
    yield server._BUSY
    server._BUSY.clear()
    server._BUSY.update(saved)


def test_busy_turns_counts_only_true(busy_map) -> None:
    server._BUSY["a"] = True
    server._BUSY["b"] = False
    assert gui_app._busy_turns() == 1
    server._BUSY["c"] = True
    assert gui_app._busy_turns() == 2


def test_busy_turns_empty_is_zero(busy_map) -> None:
    assert gui_app._busy_turns() == 0


def test_headless_grace_constant_is_sane() -> None:
    # long enough for heavy gauntlet-style turns, short enough to not ghost
    assert 60 <= gui_app.HEADLESS_GRACE_S <= 4 * 3600

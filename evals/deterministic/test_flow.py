"""OFFLINE regression: rail flows (waku flow) — the dd-flow-style
deterministic stage CLI that the agent drives by calling begin/end.

Checks: flow lifecycle (new → begin → end → next stage), JSON payload
validation with HELPFUL errors (the whole point: the CLI validates, the
agent doesn't burn tokens guessing), report files (.md + .html dashboard
artifact), resume after an interrupted stage, and the anti-cheat of
closing the wrong stage. All run in a temp WAKU_HOME, no network.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

import waku.ops.flow as flow


@pytest.fixture(autouse=True)
def tmp_home(tmp_path, monkeypatch):
    """The flow CLI is cwd+WAKU_HOME driven: point both into a temp dir so
    runs/defs/reports land there and the real .waku is never touched."""
    monkeypatch.setenv("WAKU_HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    yield tmp_path


def _run(tmp_path: Path, *args: str) -> str:
    """Drive the CLI exactly as the agent would (run_command)."""
    import subprocess
    import sys

    r = subprocess.run(
        [sys.executable, "-m", "waku", "flow", *args],
        cwd=tmp_path, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=30, check=False,
        env={**os.environ, "WAKU_HOME": str(tmp_path),
             "PYTHONPATH": str(Path(__file__).resolve().parents[2])},
    )
    return r.stdout


def test_full_lifecycle(tmp_path):
    out = _run(tmp_path, "new", "unblock", "--stages", "разведка,действия,проверка")
    assert "создан" in out
    assert (tmp_path / "flows" / "defs" / "unblock.json").exists()

    out = _run(tmp_path, "begin", "unblock")
    assert "RUN #1" in out and "РАЗВЕДКА" in out or "разведка" in out.lower()
    assert "end unblock" in out  # begin tells the agent the exact end command
    assert "git" in out.lower() or "не git-репозиторий" in out

    run = json.loads((tmp_path / "flows" / "runs" / "1-unblock.json").read_text(encoding="utf-8"))
    assert run["stages"][0]["status"] == "in_progress"
    assert run["log"][0]["what"] == "begin разведка"

    out = _run(tmp_path, "end", "unblock", "--stage", "разведка", "--json",
               '{"summary":"собрали факты","done":"DNS подтверждён","issues":"","next":"действия"}')
    assert "Следующая стадия" in out and "действия" in out.lower()
    md = (tmp_path / "flows" / "reports" / "1-разведка.md")
    html = (tmp_path / "flows" / "reports" / "1-разведка.html")
    assert md.exists() and html.exists()
    assert "собрали факты" in md.read_text(encoding="utf-8")
    assert "собрали факты" in html.read_text(encoding="utf-8")

    run = json.loads((tmp_path / "flows" / "runs" / "1-unblock.json").read_text(encoding="utf-8"))
    assert run["stages"][0]["status"] == "done"
    assert run["stages"][1]["status"] == "todo"


def test_begin_picks_up_the_next_stage_after_end(tmp_path):
    _run(tmp_path, "new", "f", "--stages", "а,б")
    _run(tmp_path, "begin", "f")
    _run(tmp_path, "end", "f", "--stage", "а", "--json",
         '{"summary":"s","done":"d","issues":"","next":"n"}')
    out = _run(tmp_path, "begin", "f")
    assert "RUN #1" in out
    assert "2/2: б" in out            # next stage, not the closed one
    assert "[а] s" in out             # context: what the previous stage did


def test_bad_json_is_a_helpful_error(tmp_path):
    _run(tmp_path, "new", "f", "--stages", "а,б")
    _run(tmp_path, "begin", "f")
    out = _run(tmp_path, "end", "f", "--stage", "а", "--json", "not-json{{")
    assert "JSON не распарсился" in out
    out = _run(tmp_path, "end", "f", "--stage", "а", "--json", '{"summary":"x"}')
    assert "не хватает" in out and "done" in out


def test_closing_the_wrong_stage_is_rejected(tmp_path):
    _run(tmp_path, "new", "f", "--stages", "а,б")
    _run(tmp_path, "begin", "f")
    out = _run(tmp_path, "end", "f", "--stage", "б", "--json",
               '{"summary":"s","done":"d","issues":"","next":""}')
    assert "а" in out and "завершать надо стадию" in out


def test_resume_after_interrupt(tmp_path):
    _run(tmp_path, "new", "f", "--stages", "а,б,в")
    _run(tmp_path, "begin", "f")
    _run(tmp_path, "end", "f", "--stage", "а", "--json",
         '{"summary":"первая","done":"d","issues":"","next":""}')
    out = _run(tmp_path, "resume")
    assert "RUN #1" in out and "[x] а" in out and "в" in out.lower() or "продолжить" in out.lower()


def test_unknown_flow_and_no_runs_are_visible_errors(tmp_path):
    out = _run(tmp_path, "begin", "nope")
    assert "не найден" in out
    out = _run(tmp_path, "new", "f", "--stages", "одна")
    assert "минимум две" in out
    _run(tmp_path, "new", "f", "--stages", "а,б")
    out = _run(tmp_path, "end", "f", "--stage", "а", "--json", "{}")
    assert "нет активного run" in out
    out = _run(tmp_path, "resume")
    assert "ни одного run" in out
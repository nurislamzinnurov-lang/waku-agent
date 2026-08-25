from __future__ import annotations

"""User case 26.08 00:39: the stream died mid-answer ("Connection error",
flaky RU network) and the plain non-stream fallback hung the chat mute for
minutes. Two stacked causes pinned here:
1. the plain fallback reused the 120s streaming timeout — a LONG deliverable
   (up to ~20000 chars per TASK_DISCIPLINE) can NEVER finish in 120s, so the
   fallback timed out, retried, timed out again: the user stared at silence;
2. the openai SDK silently retried dead connections twice internally
   (3x120s per attempt) with zero observer events — invisible dead air."""

import re
from pathlib import Path

AGENT_SRC = Path("waku/loop/agent.py").read_text(encoding="utf-8")
MODELS_SRC = Path("waku/loop/models.py").read_text(encoding="utf-8")


def test_plain_fallback_has_its_own_generous_timeout() -> None:
    assert "WAKU_LLM_PLAIN_TIMEOUT" in AGENT_SRC, (
        "plain fallback must use a separate, larger timeout env")
    assert "timeout=_plain_timeout" in AGENT_SRC


def test_openai_client_does_not_silently_retry() -> None:
    assert "openai.OpenAI(" in MODELS_SRC
    # silent SDK retries disabled by default; our loop retries VISIBLY
    assert 'max_retries=int(os.getenv("WAKU_OPENAI_RETRIES", "0"))' in MODELS_SRC

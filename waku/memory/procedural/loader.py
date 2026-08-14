"""Procedural memory — SKILL.md files: how to act, loaded only when relevant.

Official Anthropic Agent Skills format: YAML frontmatter with `name` and
`description` (the description doubles as the trigger — no custom `triggers:`
field, which launch-agent-skills used before the spec settled).

Progressive disclosure, the part that matters:
  1. frontmatter of every skill is always scanned (cheap)
  2. a skill's BODY is loaded into the prompt only when it matches the message
  3. files a skill references are only read if the model asks
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Skill:
    name: str
    description: str
    body: str
    path: Path


def _parse_text(text: str, path: Path) -> Skill | None:
    """Validate SKILL.md content (used by the loader AND the create_skill tool)."""
    match = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.DOTALL)
    if not match:
        return None
    front, body = match.groups()
    fields = {
        k.strip(): v.strip().strip("'\"")
        for k, _, v in (line.partition(":") for line in front.splitlines() if ":" in line)
    }
    if "name" not in fields or "description" not in fields:
        return None
    return Skill(fields["name"], fields["description"], body.strip(), path)


def _parse(path: Path) -> Skill | None:
    return _parse_text(path.read_text(encoding="utf-8"), path)


# one compiled pattern for the whole loader, not per match() call
_WORD_RE = re.compile(r"[a-z0-9а-яё]{3,}", re.IGNORECASE | re.UNICODE)


class SkillLoader:
    """Scans skill directories: the repo's skills/ (built-in + community) and
    WAKU_HOME/skills (installed or agent-authored). Re-scans automatically
    when any SKILL.md changes, so a skill created mid-session is live next turn."""

    # A full re-scan (rglob + stat of every SKILL.md) is DISK I/O on the hot
    # path: build_system() calls match() before EVERY turn. rglob must not
    # run per turn — the signature check is rate-limited to once per 2s, so
    # a skill saved mid-session is still picked up within seconds.
    _RESCAN_TTL = 2.0

    def __init__(self, dirs: list[Path]):
        self.dirs = dirs
        self.skills: list[Skill] = []
        self._sig: tuple = ()
        self._last_scan = 0.0
        self.refresh()

    def _scan_sig(self) -> tuple:
        sig = []
        for d in self.dirs:
            if d.is_dir():
                for f in sorted(d.rglob("SKILL.md")):
                    sig.append((str(f), f.stat().st_mtime))
        return tuple(sig)

    def refresh(self) -> None:
        self.skills = []
        for d in self.dirs:
            if not d.is_dir():
                continue
            for f in sorted(d.rglob("SKILL.md")):
                skill = _parse(f)
                if skill:
                    self.skills.append(skill)
        self._sig = self._scan_sig()
        self._last_scan = time.monotonic()

    def match(self, message: str, max_skills: int = 2) -> list[Skill]:
        """Transparent trigger: keyword overlap between the message and each
        skill's name+description. No embeddings, no magic — you can compute
        the score in your head. Both latin and cyrillic words count."""
        now = time.monotonic()
        if now - self._last_scan >= self._RESCAN_TTL:
            if self._scan_sig() != self._sig:   # a skill was added/edited — reload
                self.refresh()
            else:
                self._last_scan = now
        word = _WORD_RE
        msg_words = set(word.findall(message.lower()))
        scored = []
        for skill in self.skills:
            skill_words = set(word.findall((skill.name + " " + skill.description).lower()))
            overlap = len(msg_words & skill_words)
            if overlap >= 2:
                scored.append((overlap, skill))
        scored.sort(key=lambda pair: -pair[0])
        return [skill for _, skill in scored[:max_skills]]

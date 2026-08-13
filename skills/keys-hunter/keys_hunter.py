"""keys-hunter — fetch API keys shared in public Telegram channels.

Reads each channel's public web feed (https://t.me/s/<channel>), scans post
texts for API-key-like tokens, dedupes and appends them to
<waku-home>/.waku/keys.json (and a sidecar keys_hunter.json for channel
state). Pure stdlib — no accounts, no bots, no MTProto.

Usage (from anywhere — the script locates the repo root by pyproject.toml):
    python skills/keys-hunter/keys_hunter.py fetch [channel...] [--deep N]
    python skills/keys-hunter/keys_hunter.py status
    python skills/keys-hunter/keys_hunter.py channels

`fetch` without channels uses the saved channel list. `--deep N` walks N
pages of history per channel (1 page ~= 20 posts). New findings since the
last run are printed first; everything is persisted to keys.json.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import sys
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path

DEFAULT_CHANNELS = ["hyperllm", "grassfoundationn"]

# (provider, prefix) — specificity wins: prefixes are tried longest-first,
# so sk-or-v1- is claimed by openrouter before the generic sk- scan.
PREFIXES: list[tuple[str, str]] = [
    ("openrouter", "sk-or-v1-"),
    ("anthropic", "sk-ant-"),
    ("github-app", "github_pat_"),
    ("github-app", "gho_"),
    ("github", "ghp_"),
    ("huggingface", "hf_"),
    ("perplexity", "pplx-"),
    ("slack-user", "xoxp-"),
    ("slack", "xoxb-"),
    ("nvidia", "nvapi-"),
    ("grok", "xai-"),
    ("google", "AIza"),
    ("together", "tgp_"),
    ("aws", "AKIA"),
    ("openai", "sk-"),          # DashScope / DeepSeek / many OpenAI-compatible
]

TOKEN_LEN = 16          # a bare token must be at least this long to count
MIN_FRESH_LEN = 24      # "key": "..." values must be at least this long
NAME = "keys-hunter"
BOT_DESC = "keys-hunter: parse API keys from public Telegram channels (t.me/s feeds), store to .waku/keys.json"


def _repo_root(start: Path) -> Path:
    for p in [start, *start.parents]:
        if (p / "pyproject.toml").is_file():
            return p
    return start


def _load_settings(root: Path) -> Path:
    """Waku home is where .waku/ lives next to the repo, falling back to
    ~/.waku — mirrors waku.config.load_settings() without importing waku."""
    try:
        from waku.config import load_settings  # type: ignore[import-not-found]

        return Path(load_settings().home)
    except Exception:  # BLE001: repo not importable from this cwd — fall back
        cands = [root / ".waku", Path.home() / ".waku"]
        for c in cands:
            if c.is_dir():
                return c
        home = cands[0]
        home.mkdir(parents=True, exist_ok=True)
        return home


@dataclass
class Post:
    channel: str
    post_id: int
    url: str
    ts: str
    text: str


class FeedPrivate(Exception):
    """Raised when t.me/s/<channel> serves the 'Contact @...' page, i.e. the
    channel is private or has no public feed."""


class Feed:
    """Minimal t.me/s/ reader — GET, follow redirects, extract posts."""

    def __init__(self, timeout: float = 20.0):
        self.timeout = timeout

    def fetch(self, channel: str, before: int | None = None) -> str:
        url = f"https://t.me/s/{channel}"
        if before is not None:
            url += f"?before={before}"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            return resp.read().decode("utf-8", errors="replace")

    def posts(self, channel: str, pages: int = 1) -> list[Post]:
        out: list[Post] = []
        before: int | None = None
        for _ in range(max(1, pages)):
            html_text = self.fetch(channel, before)
            if f"Telegram: Contact @{channel}" in html_text:
                raise FeedPrivate(channel)
            found = self._parse(channel, html_text)
            if not found:
                break
            out.extend(found)
            before = min(p.post_id for p in found)
            if pages == 1:
                break
            time.sleep(0.6)          # be polite to the feed
        return out

    @staticmethod
    def _parse(channel: str, html_text: str) -> list[Post]:
        posts: list[Post] = []
        # Each message card is self-contained; take them one at a time.
        for card in re.findall(
            r'<div class="tgme_widget_message[^>]*data-post="([^"]+)"(.*?)(?=<div class="tgme_widget_message|</div>\s*</div>\s*</div>\s*<script)', html_text, re.DOTALL
        ):
            data_post, body = card
            if "/" not in data_post:
                continue
            _chan, _, pid = data_post.partition("/")
            if not pid.isdigit():
                continue
            m = re.search(r'<time datetime="([^"]+)"', body)
            ts = m.group(1) if m else ""
            m = re.search(
                r'<div class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>', body, re.DOTALL
            )
            text = html.unescape(re.sub(r"<[^>]+>", " ", m.group(1))) if m else ""
            text = re.sub(r"\s+", " ", text).strip()
            posts.append(Post(_chan, int(pid), f"https://t.me/{data_post}", ts, text))
        return posts


def _extract(prefix: str, text: str) -> list[str]:
    """Find tokens starting with a known provider prefix."""
    # token = prefix followed by 20+ [A-Za-z0-9_-] chars, bordered by non-token chars
    pat = re.compile(rf"(?<![A-Za-z0-9_-])({re.escape(prefix)}[A-Za-z0-9_-]{{20,}})")
    found = set()
    for m in pat.finditer(text):
        token = m.group(1)
        # trim trailing separator chars that sometimes stick to the token
        token = token.rstrip("_-")
        if len(token) >= TOKEN_LEN:
            found.add(token)
    return sorted(found)


def _scan_post(text: str) -> list[dict]:
    """Return [{"provider", "token"}] found in one post's text."""
    hits = []
    prefixes = sorted(PREFIXES, key=lambda pair: -len(pair[1]))
    for provider, prefix in prefixes:
        for token in _extract(prefix, text):
            if any(h["token"] == token for h in hits):   # claimed already
                continue
            hits.append({"provider": provider, "token": token})
    # generic "key": "<long value>" without a known prefix
    for m in re.finditer(
        r'["\'](?:apikey|api_key|token|key)["\']\s*[:=]\s*["\']([A-Za-z0-9_\-\.]{24,})["\']',
        text, re.IGNORECASE,
    ):
        val = m.group(1)
        if not any(h["token"] == val for h in hits):
            hits.append({"provider": "generic", "token": val})
    return hits


class Store:
    def __init__(self, home: Path):
        self.home = home
        self.keys_path = home / "keys.json"
        self.cfg_path = home / "keys_hunter.json"
        self._keys = self._read(self.keys_path)
        self._cfg = self._read(self.cfg_path)

    @staticmethod
    def _read(path: Path) -> dict:
        if path.is_file():
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                return {}
        return {}

    def channels(self) -> list[str]:
        return self._cfg.get("channels") or list(DEFAULT_CHANNELS)

    def add_channel(self, channel: str) -> None:
        chans = self.channels()
        if channel not in chans:
            chans.append(channel)
        self._cfg["channels"] = chans
        self._save(self.cfg_path, self._cfg)

    def known_hashes(self) -> set[str]:
        return {h for h in self._keys.get("seen", [])}

    def new_hits(self, channel: str, post: Post, hits: list[dict]) -> list[dict]:
        new = []
        for h in hits:
            digest = hashlib.sha256(h["token"].encode()).hexdigest()
            if digest in self.known_hashes():
                continue
            new.append({
                "provider": h["provider"],
                "token": h["token"],
                "channel": channel,
                "url": post.url,
                "ts": post.ts,
                "first_seen": time.strftime("%Y-%m-%d %H:%M"),
            })
        return new

    def commit(self, new: list[dict]) -> None:
        if not new:
            return
        found = self._keys.setdefault("found", [])
        found.extend(new)
        self._keys["seen"] = sorted(
            {h for h in self.known_hashes()} | {
                hashlib.sha256(n["token"].encode()).hexdigest() for n in new
            }
        )
        self._save(self.keys_path, self._keys)
        self._save(self.cfg_path, self._cfg)

    @staticmethod
    def _save(path: Path, data: dict) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def cmd_fetch(args, store: Store) -> int:
    channels = args.channels or store.channels()
    feed = Feed()
    total_new = 0
    for chan in channels:
        chan = chan.lstrip("@")
        if not re.fullmatch(r"[A-Za-z0-9_]{3,32}", chan):
            print(f"[skip] bad channel name: {chan}")
            continue
        try:
            posts = feed.posts(chan, pages=args.deep)
        except FeedPrivate:
            print(f"[fail] {chan}: private or no public feed (t.me/s shows 'Contact')")
            continue
        except Exception as exc:  # BLE001: feed unreachable — report, keep going
            print(f"[fail] {chan}: {exc}")
            continue
        for post in posts:
            hits = _scan_post(post.text)
            if not hits:
                continue
            new = store.new_hits(chan, post, hits)
            for item in new:
                print(f"[new] {item['provider']} {item['token'][:22]}… @{chan} {post.url}")
            total_new += len(new)
            store.commit(new)
        print(f"[ok] {chan}: {len(posts)} posts scanned")
    print(f"\n{total_new} new key(s) saved to {store.keys_path}")
    return 0


def cmd_status(store: Store) -> int:
    found = store._keys.get("found", [])
    print(f"keys.json: {len(found)} key(s) in store")
    by_provider: dict[str, int] = {}
    for item in found:
        by_provider[item["provider"]] = by_provider.get(item["provider"], 0) + 1
    for provider, count in sorted(by_provider.items()):
        print(f"  {provider}: {count}")
    print(f"tracked channels: {', '.join('@' + c for c in store.channels())}")
    return 0


def cmd_channels(args, store: Store) -> int:
    for chan in store.channels():
        print(f"@{chan}")
    if args.add:
        for chan in args.add:
            store.add_channel(chan.lstrip("@"))
            print(f"added @{chan.lstrip('@')} — now in the list")
    return 0


def main(argv: list[str] | None = None) -> int:
    root = _repo_root(Path(__file__).resolve().parent)
    home = _load_settings(root)
    parser = argparse.ArgumentParser(prog="keys-hunter", description=BOT_DESC)
    sub = parser.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch", help="scan channels and store new keys")
    f.add_argument("channels", nargs="*", help="channel usernames; default: saved list")
    f.add_argument("--deep", type=int, default=1, help="history pages per channel")
    s = sub.add_parser("status", help="summary of keys.json")
    c = sub.add_parser("channels", help="list / add tracked channels")
    c.add_argument("add", nargs="*", help="@channel to add")
    args = parser.parse_args(argv)
    store = Store(home)
    if args.cmd == "fetch":
        return cmd_fetch(args, store)
    if args.cmd == "status":
        return cmd_status(store)
    if args.cmd == "channels":
        return cmd_channels(args, store)
    parser.error(f"unknown command: {args.cmd}")
    return 2


if __name__ == "__main__":
    sys.exit(main())

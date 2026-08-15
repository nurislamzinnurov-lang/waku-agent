#!/usr/bin/env python3
"""web-keys — hunt free API keys on websites and GitHub.

Companion to keys_hunter.py: same store (.waku/keys.json), same key
patterns (_scan_post), same liveness probes (check/promote). Where
keys-hunter reads Telegram feeds, this one reads arbitrary web pages,
GitHub repos (README + small text files) and public gists.

Source kinds:
  page   — any URL: fetch, strip HTML, scan text
  repos  — GitHub repo search (query), scan READMEs + small root files
  gists  — latest public gists via GitHub API, scan every file

Usage:
    python web_keys.py fetch [name...]          # scan saved sources (or named)
    python web_keys.py add page  <name> <url>   # track a web page
    python web_keys.py add repos <name> <query> # GitHub repo search query
    python web_keys.py add gists <name>         # latest public gists
    python web_keys.py discover                 # auto-find sources (GitHub)
    python web_keys.py sources                  # list tracked sources
    python web_keys.py status                   # keys.json summary
    python web_keys.py check [--base URL]       # ping found keys (delegates)

Note: unauthenticated GitHub API allows ~60 requests/hour — keep limits
small. Everything found lands in the shared keys.json with source/url.
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import keys_hunter as kh  # noqa: E402

CFG_NAME = "keys_web.json"
UA = {"User-Agent": "Mozilla/5.0 (compatible; web-keys/1.0)"}
API = "https://api.github.com"

DEFAULT_SOURCES = [
    {"name": "free-keys-repos", "kind": "repos", "query": "free api keys", "limit": 5},
    {"name": "free-openai-repos", "kind": "repos", "query": "free openai api key", "limit": 5},
    {"name": "public-gists", "kind": "gists", "limit": 20},
]

# Queries used by `discover` to find key-dropping repos automatically.
DISCOVER_QUERIES = [
    "free api keys",
    "free llm api keys",
    "free openai api key",
    "free groq api key",
    "free deepseek api key",
    "free anthropic api key",
    "awesome free llm apis",
    "free ai api keys",
    "llm free credits",
    "api key free tier list",
]
RELEVANT_RE = re.compile(r"(?i)(free|trial|key|llm|\bapi\b|credit|awesome|promo)")


def http_get(url: str, timeout: float = 25.0, accept: str | None = None) -> str:
    headers = dict(UA)
    if accept:
        headers["Accept"] = accept
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def html_to_text(page: str) -> str:
    page = re.sub(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", page)
    page = re.sub(r"(?s)<!--.*?-->", " ", page)
    page = re.sub(r"(?s)<[^>]+>", " ", page)
    return html.unescape(re.sub(r"\s+", " ", page))


def scan_text(store: kh.Store, src_name: str, url: str, text: str) -> int:
    hits = kh._scan_post(text)
    if not hits:
        return 0
    post = kh.Post(src_name, 0, url, "", "")
    new = store.new_hits(src_name, post, hits)
    for item in new:
        print(f"[new] {item['provider']} {item['token'][:22]}… <- {src_name} {url}")
    if new:
        store.commit(new)
    return len(new)


def _looks_html(raw: str) -> bool:
    return bool(re.match(r"\s*(?:<!doctype|<html|<\?xml)", raw, re.IGNORECASE))


def fetch_page(store: kh.Store, src: dict) -> int:
    raw = http_get(src["url"])
    text = html_to_text(raw) if _looks_html(raw) else raw
    return scan_text(store, src["name"], src["url"], text)


def fetch_repos(store: kh.Store, src: dict) -> int:
    q = urllib.parse.quote(src.get("query", "free api keys"))
    limit = int(src.get("limit", 5))
    body = http_get(
        f"{API}/search/repositories?q={q}&per_page={limit}&sort=updated",
        accept="application/vnd.github+json")
    total = 0
    for item in json.loads(body).get("items", []):
        full = item["full_name"]
        branch = item.get("default_branch") or "HEAD"
        repo_url = f"https://github.com/{full}"
        # 1) README
        for path in ("README.md", "readme.md", "Readme.md"):
            try:
                txt = http_get(f"https://raw.githubusercontent.com/{full}/{branch}/{path}")
            except Exception:
                continue
            total += scan_text(store, src["name"], repo_url, txt)
            break
        # 2) small text-ish files at repo root
        try:
            listing = json.loads(http_get(f"{API}/repos/{full}/contents/",
                                          accept="application/vnd.github+json"))
        except Exception:
            listing = []
        picked = 0
        for f in listing if isinstance(listing, list) else []:
            if f.get("type") != "file" or f.get("size", 10**9) > 200_000:
                continue
            if not re.search(r"\.(md|txt|json|env|ya?ml|toml|example|cfg|ini)$",
                             f.get("name", ""), re.IGNORECASE):
                continue
            raw_url = f.get("download_url") or f.get("raw_url")
            if not raw_url:
                continue
            try:
                txt = http_get(raw_url)
            except Exception:
                continue
            total += scan_text(store, src["name"], f.get("html_url", repo_url), txt)
            picked += 1
            if picked >= 8:
                break
        time.sleep(0.4)  # be polite to the rate limit
    return total


def fetch_gists(store: kh.Store, src: dict) -> int:
    limit = int(src.get("limit", 20))
    body = http_get(f"{API}/gists/public?per_page={limit}",
                    accept="application/vnd.github+json")
    total = 0
    for g in json.loads(body):
        for _fname, finfo in (g.get("files") or {}).items():
            raw = finfo.get("raw_url")
            if not raw or finfo.get("size", 0) > 300_000:
                continue
            try:
                txt = http_get(raw)
            except Exception:
                continue
            total += scan_text(store, src["name"],
                               finfo.get("html_url") or g.get("html_url", ""), txt)
    return total


FETCHERS = {"page": fetch_page, "repos": fetch_repos, "gists": fetch_gists}


def load_cfg(home: Path) -> dict:
    p = home / CFG_NAME
    if p.is_file():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    cfg = {"sources": list(DEFAULT_SOURCES)}
    save_cfg(home, cfg)
    return cfg


def save_cfg(home: Path, cfg: dict) -> None:
    (home / CFG_NAME).write_text(
        json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def cmd_fetch(args, store: kh.Store, cfg: dict, home: Path) -> int:
    names = set(args.names) if args.names else None
    total_new = 0
    for src in cfg.get("sources", []):
        if names and src["name"] not in names:
            continue
        fetcher = FETCHERS.get(src.get("kind", ""))
        if not fetcher:
            print(f"[skip] {src.get('name')}: unknown kind {src.get('kind')!r}")
            continue
        try:
            n = fetcher(store, src)
        except Exception as exc:  # BLE001: source unreachable — keep going
            print(f"[fail] {src['name']}: {type(exc).__name__}: {exc}")
            continue
        print(f"[ok] {src['name']}: +{n} new key(s)")
        total_new += n
    print(f"\n{total_new} new key(s) saved to {store.keys_path}")
    return 0


def cmd_add(args, store: kh.Store, cfg: dict, home: Path) -> int:
    src: dict = {"name": args.name, "kind": args.kind}
    if args.kind == "page":
        if not args.target:
            print("page source needs a URL: add page <name> <url>")
            return 2
        src["url"] = args.target
    elif args.kind == "repos":
        if not args.target:
            print("repos source needs a search query: add repos <name> <query>")
            return 2
        src["query"] = args.target
        src["limit"] = args.limit
    elif args.kind == "gists":
        src["limit"] = args.limit
    sources = cfg.setdefault("sources", [])
    if any(s["name"] == args.name for s in sources):
        print(f"source '{args.name}' already exists")
        return 1
    sources.append(src)
    save_cfg(home, cfg)
    print(f"added source '{args.name}' ({args.kind}) — {len(sources)} total")
    return 0


def cmd_discover(args, store: kh.Store, cfg: dict, home: Path) -> int:
    """Auto-find key-dropping sources via GitHub repo search.

    For each candidate repo, track its README as a `page` source (cheap:
    one request per fetch). Dedupes against everything already tracked.
    """
    sources = cfg.setdefault("sources", [])
    known_urls = {s.get("url") for s in sources}
    known_repos = {s.get("repo") for s in sources if s.get("repo")}
    known_names = {s.get("name") for s in sources}
    added = 0
    for q in DISCOVER_QUERIES:
        url = (f"{API}/search/repositories?q={urllib.parse.quote(q)}"
               f"&per_page={args.max_per_query}&sort=updated")
        try:
            body = http_get(url, accept="application/vnd.github+json")
        except Exception as exc:  # BLE001: rate limit / network — keep going
            print(f"[fail] query {q!r}: {type(exc).__name__}: {exc}")
            continue
        for item in json.loads(body).get("items", []):
            if len(sources) >= args.max_sources:
                print(f"[cap] reached {args.max_sources} sources, stopping")
                save_cfg(home, cfg) if added and not args.dry_run else None
                return 0
            full = item["full_name"]
            if full in known_repos:
                continue
            haystack = f"{item.get('name', '')} {item.get('description') or ''}"
            if not RELEVANT_RE.search(haystack):
                continue
            branch = item.get("default_branch") or "main"
            readme = f"https://raw.githubusercontent.com/{full}/{branch}/README.md"
            if readme in known_urls:
                known_repos.add(full)
                continue
            name = f"auto-{full.replace('/', '-')}"[:48]
            if name in known_names:
                known_repos.add(full)
                continue
            src = {"name": name, "kind": "page", "url": readme,
                   "repo": full, "auto": True}
            if args.dry_run:
                print(f"[dry] would add {name} <- {full}")
            else:
                sources.append(src)
                print(f"[add] {name} <- {full}")
            known_urls.add(readme)
            known_repos.add(full)
            known_names.add(name)
            added += 1
        time.sleep(0.5)  # stay under the anonymous rate limit
    if added and not args.dry_run:
        save_cfg(home, cfg)
    suffix = " (dry-run)" if args.dry_run else ""
    print(f"\n{added} new source(s){suffix}; {len(sources)} total tracked")
    return 0


def cmd_sources(cfg: dict) -> int:
    for src in cfg.get("sources", []):
        detail = src.get("url") or src.get("query") or f"limit={src.get('limit')}"
        flag = " [auto]" if src.get("auto") else ""
        print(f"{src['name']:40} {src['kind']:6} {detail}{flag}")
    return 0


def cmd_status(store: kh.Store, cfg: dict) -> int:
    rc = kh.cmd_status(store)
    print(f"web sources: {', '.join(s['name'] for s in cfg.get('sources', []))}")
    return rc


def cmd_check(args, store: kh.Store) -> int:
    return kh.cmd_check(args, store)


def main(argv: list[str] | None = None) -> int:
    root = kh._repo_root(Path(__file__).resolve().parent)
    home = kh._load_settings(root)
    parser = argparse.ArgumentParser(
        prog="web-keys",
        description="hunt free API keys on websites and GitHub")
    sub = parser.add_subparsers(dest="cmd", required=True)

    f = sub.add_parser("fetch", help="scan tracked sources")
    f.add_argument("names", nargs="*", help="source names; default: all")

    a = sub.add_parser("add", help="add a source")
    a.add_argument("kind", choices=["page", "repos", "gists"])
    a.add_argument("name")
    a.add_argument("target", nargs="?", default=None,
                   help="URL for page, search query for repos")
    a.add_argument("--limit", type=int, default=5, help="items per fetch")

    d = sub.add_parser("discover", help="auto-find key-dropping sources on GitHub")
    d.add_argument("--max-per-query", type=int, default=5,
                   help="repos per search query (default 5)")
    d.add_argument("--max-sources", type=int, default=40,
                   help="stop adding past this many total sources (default 40)")
    d.add_argument("--dry-run", action="store_true",
                   help="show what would be added without saving")

    sub.add_parser("sources", help="list tracked sources")
    sub.add_parser("status", help="keys.json summary + sources")

    ck = sub.add_parser("check", help="ping stored keys (delegates to keys-hunter)")
    ck.add_argument("--base", default=None)
    ck.add_argument("--timeout", type=float, default=12.0)

    args = parser.parse_args(argv)
    store = kh.Store(home)
    cfg = load_cfg(home)
    if args.cmd == "fetch":
        return cmd_fetch(args, store, cfg, home)
    if args.cmd == "add":
        return cmd_add(args, store, cfg, home)
    if args.cmd == "discover":
        return cmd_discover(args, store, cfg, home)
    if args.cmd == "sources":
        return cmd_sources(cfg)
    if args.cmd == "status":
        return cmd_status(store, cfg)
    if args.cmd == "check":
        return cmd_check(args, store)
    parser.error(f"unknown command: {args.cmd}")
    return 2


if __name__ == "__main__":
    sys.exit(main())

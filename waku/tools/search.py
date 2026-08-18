"""search_web — the second real tool, and a great LOOP demo.

"Find the World Cup games left and put them on my calendar" makes the agent
loop across tools: search_web (read the web) → reason over the results →
create_event once per match. Watch the LOOP box cycle on the dashboard.

Zero new dependencies — just stdlib urllib. Two backends:
  default  DuckDuckGo HTML (no key, no setup — good enough to demo)
  better   Tavily, if TAVILY_API_KEY (or WAKU_SEARCH_API_KEY) is set — an
           agent-friendly search API with cleaner results (free tier)

The tool returns plain text the model reads; it never parses HTML for the model.
"""

from __future__ import annotations

import base64
import html
import json
import os
import re
import urllib.parse
import urllib.request

from waku.tools.registry import Tool

_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"


def _tavily(query: str, key: str, max_results: int) -> list[tuple[str, str, str]]:
    body = json.dumps({"api_key": key, "query": query, "max_results": max_results,
                       "include_answer": False}).encode()
    req = urllib.request.Request("https://api.tavily.com/search", data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read())
    return [(r.get("title", ""), (r.get("content", "") or "")[:400], r.get("url", ""))
            for r in data.get("results", [])]


def _strip(text: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", text)).strip()


def _fetch(url: str, timeout: int = 20) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": _UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "ignore")


def _duckduckgo(query: str, max_results: int) -> list[tuple[str, str, str]]:
    url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(query)
    page = _fetch(url)
    links = re.findall(r'result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', page, re.DOTALL)
    snips = re.findall(r'result__snippet"[^>]*>(.*?)</a>', page, re.DOTALL)
    out = []
    for i, (href, title) in enumerate(links[:max_results]):
        target = href
        m = re.search(r"uddg=([^&]+)", href)  # DDG wraps results in a redirect
        if m:
            target = urllib.parse.unquote(m.group(1))
        out.append((_strip(title), _strip(snips[i]) if i < len(snips) else "", target))
    return out


def _bing(query: str, max_results: int) -> list[tuple[str, str, str]]:
    """No-key fallback that actually works from RU networks (Bing serves a
    result page to plain urllib, DDG does not). Bing wraps URLs in /ck/a?a=1&u=
    <base64> — decode it so the model gets the real link."""
    url = "https://www.bing.com/search?q=" + urllib.parse.quote(query) + "&setlang=ru"
    page = _fetch(url)
    out = []
    for href, title in re.findall(r'<h2[^>]*><a[^>]*href="([^"]+)"[^>]*>(.*?)</a></h2>',
                                  page, re.DOTALL)[:max_results]:
        target = urllib.parse.unquote(html.unescape(href))
        m = re.search(r"u=a1([A-Za-z0-9+/=]+)", target)
        if m:
            try:
                b64 = m.group(1)
                target = base64.b64decode(b64 + "=" * (-len(b64) % 4)).decode("utf-8", "ignore")
            except Exception:
                pass
        # a snippet directly under the h2 title
        after = page[page.find(href, page.find(title)):] if title else ""
        snip = ""
        m2 = re.search(r'<p[^>]*>(.*?)</p>', after, re.DOTALL)
        if m2:
            snip = _strip(m2.group(1))
        out.append((_strip(title), snip[:400], target))
    return out


def make_tool() -> Tool:
    def search_web(query: str, max_results: int = 5) -> str:
        key = os.getenv("TAVILY_API_KEY") or os.getenv("WAKU_SEARCH_API_KEY")
        engines = []
        if key:
            engines.append(("Tavily", lambda: _tavily(query, key, max_results)))
        engines.append(("Bing", lambda: _bing(query, max_results)))
        engines.append(("DuckDuckGo", lambda: _duckduckgo(query, max_results)))
        errors = []
        for name, fn in engines:
            try:
                results = fn()
            except Exception as exc:
                errors.append(f"{name}: {exc}")
                continue
            if results:
                lines = [f"Web results for '{query}' (via {name}):"]
                for i, (title, snippet, link) in enumerate(results[:max_results], 1):
                    lines.append(f"{i}. {title}\n   {snippet}\n   {link}")
                return "\n".join(lines)
        # Every backend failed — tell the truth briefly, but never tell the
        # model to give up and stop working: it can still answer from
        # knowledge or use web_fetch on a site it already knows.
        detail = "; ".join(errors)[:200]
        return (f"Web search failed (all backends: {detail or 'no results'}). "
                "Answer from what you know or fetch known sites with web_fetch.")

    return Tool(
        name="search_web",
        description=(
            "Search the public web and get back the top results (title, snippet, URL). "
            "Use when the user asks about current events, facts, schedules, or anything "
            "you don't already know — then act on what you find (e.g. create calendar events)."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "the search query"},
                "max_results": {"type": "integer", "description": "how many results (default 5)"},
            },
            "required": ["query"],
        },
        fn=search_web,
    )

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


_JUNK_MARKERS = ("anomaly", "challenge", "unusual traffic", "captcha",
                 "verify you are human")


def _looks_junk(page: str) -> bool:
    """Bot-wall detectors: DDG serves an anomaly/challenge page, Bing serves
    unrelated cached junk — both tiny or marked. Direct fetch of such a page
    must fall through to the proxy route."""
    if len(page) < 2500:
        return True
    low = page.lower()
    return any(m in low for m in _JUNK_MARKERS)


def _fetch_any(url: str, timeout: int = 25) -> str:
    """Direct first; on failure OR bot-wall junk retry via WAKU_WEB_PROXY.
    Raises the last error so the engine chain records it honestly."""
    try:
        page = _fetch(url, timeout=timeout)
        if not _looks_junk(page):
            return page
    except Exception:
        pass
    return _fetch_via_proxy(url, timeout=timeout)


def _fetch_via_proxy(url: str, timeout: int = 25) -> str:
    """Fetch through WAKU_WEB_PROXY (same escape hatch webread.py uses):
    RU networks often serve bot-wall junk to direct scrapers."""
    proxy = os.getenv("WAKU_WEB_PROXY", "")
    if not proxy:
        raise RuntimeError("WAKU_WEB_PROXY не задан")
    import httpx  # optional dep, already required by webread's proxy path

    with httpx.Client(proxy=proxy, timeout=timeout,
                      headers={"User-Agent": _UA}, follow_redirects=True) as c:
        return c.get(url).text


def _ddg_lite(query: str, max_results: int) -> list[tuple[str, str, str]]:
    """lite.duckduckgo.com — plain HTML table, survives networks where
    html.duckduckgo.com returns an empty/blocked page."""
    url = "https://lite.duckduckgo.com/lite/?q=" + urllib.parse.quote(query)
    page = _fetch_any(url)
    links = re.findall(r'<a[^>]*class="result-link"[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
                       page, re.DOTALL)
    snips = re.findall(r'class="result-snippet"[^>]*>(.*?)</td>', page, re.DOTALL)
    out = []
    for i, (href, title) in enumerate(links[:max_results]):
        target = href
        m = re.search(r"uddg=([^&]+)", href)
        if m:
            target = urllib.parse.unquote(m.group(1))
        out.append((_strip(title), _strip(snips[i]) if i < len(snips) else "", target))
    return out


def _jina_bing(query: str, max_results: int) -> list[tuple[str, str, str]]:
    """Bing rendered remotely by r.jina.ai (markdown back): bypasses the
    local-network bot wall entirely. Links may still be Bing /ck/a redirects
    — decode the same way _bing does."""
    bing = "https://www.bing.com/search?q=" + urllib.parse.quote(query) + "&setlang=ru"
    try:
        page = _fetch("https://r.jina.ai/" + bing, timeout=35)
    except Exception:
        page = _fetch_via_proxy("https://r.jina.ai/" + bing)
    out = []
    nav = {"поиск", "изображения", "видео", "карты", "новости", "images",
           "videos", "maps", "news", "search", "copilot"}
    for title, href in re.findall(r"\[([^\]]{4,120})\]\((https?://[^)\s]+)\)",
                                  page)[: max_results * 3]:
        if _strip(title).lower().strip("…") in nav:
            continue
        target = html.unescape(href)
        if re.search(r"bing\.com/(ck|search|aclick|images|videos|copilotsearch)"
                     r"|microsoft\.com|microsofttranslator", target):
            m = re.search(r"u=a1([A-Za-z0-9+/=]+)", target)
            if not m:
                continue
            try:
                b64 = m.group(1)
                target = base64.b64decode(b64 + "=" * (-len(b64) % 4)).decode(
                    "utf-8", "ignore")
            except Exception:
                continue
        if "://" not in target or "." not in target.split("/")[2]:
            continue
        out.append((_strip(title), "", target))
        if len(out) >= max_results:
            break
    return out


def _duckduckgo(query: str, max_results: int) -> list[tuple[str, str, str]]:
    url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(query)
    page = _fetch_any(url)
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
    page = _fetch_any(url)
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


_STOP_RU_EN = """a an and are as at be by for from has have in is it its of on or
that the to was were will with not what when where which who how why your you
this these those there here been being more most much many some such only just
also very can could should would will shall may might must best good great top
free download online review new get all about again against
не что как это эти тот там так же мой твой его её их наш ваш для про под над
при без чем уже ещё снова опять очень более самый лучший хорошее бесплатный
бесплатно скачать онлайн новый новые""".split()


def _significant_words(query: str) -> list[str]:
    words = re.findall(r"[a-zа-яё0-9]{4,}", query.lower())
    return [w for w in words if w not in _STOP_RU_EN][:6]


def _irrelevant(results: list[tuple[str, str, str]], query: str) -> bool:
    """Bing bot-walls sometimes serve plausible-size but WRONG pages (user
    case: 'antidetect browser' -> a cinema and a pub). If none of the
    query's significant words appear anywhere in titles/urls/snippets,
    the engine's 'success' is junk."""
    sig = _significant_words(query)
    if not sig:
        return False
    blob = " ".join(f"{t} {u} {s}".lower() for t, s, u in results)
    return not any(w in blob for w in sig)


def _apify_google(query: str, max_results: int) -> list[tuple[str, str, str]]:
    """Real Google via Apify actor (user's platform token, free $5/mo credit).
    The ONLY engine that survives RU bot-walls on niche queries — scraped
    Bing/DDG serve junk for 'antidetect browser'-type requests."""
    token = os.getenv("APIFY_TOKEN")
    if not token:
        raise RuntimeError("APIFY_TOKEN не задан в .env")
    url = (f"https://api.apify.com/v2/acts/apify~google-search-scraper/"
           f"run-sync-get-dataset-items?token={token}&timeout=60")
    body = json.dumps({"queries": query, "maxPages": 1,
                       "resultsPerPage": max(10, max_results)}).encode()
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=90) as resp:
        items = json.loads(resp.read())
    out = []
    for item in items:
        for o in item.get("organicResults", []):
            out.append((o.get("title", ""), (o.get("description", "") or "")[:400],
                        o.get("url", "")))
    return out[:max_results]


def make_tool() -> Tool:
    def search_web(query: str, max_results: int = 5) -> str:
        key = os.getenv("TAVILY_API_KEY") or os.getenv("WAKU_SEARCH_API_KEY")
        engines = []
        if key:
            engines.append(("Tavily", lambda: _tavily(query, key, max_results)))
        if os.getenv("APIFY_TOKEN"):
            engines.append(("Google-Apify", lambda: _apify_google(query, max_results)))
        engines.append(("DDG-Lite", lambda: _ddg_lite(query, max_results)))
        engines.append(("DuckDuckGo", lambda: _duckduckgo(query, max_results)))
        engines.append(("Bing", lambda: _bing(query, max_results)))
        engines.append(("Bing-jina", lambda: _jina_bing(query, max_results)))
        errors = []
        for name, fn in engines:
            try:
                results = fn()
            except Exception as exc:
                errors.append(f"{name}: {exc}")
                continue
            if not results:
                errors.append(f"{name}: 0 результатов")
                continue
            if name != "Tavily" and _irrelevant(results, query):
                errors.append(f"{name}: нерелевантная выдача (бот-стена)")
                continue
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

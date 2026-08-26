"""web_extract — read a web page the way an agent needs it: clean text,
metadata, structured data. The upgrade over raw web_fetch (which returned the
HTML shell with nav junk): 

1. Direct fetch -> readability-style extraction (stdlib HTMLParser): scripts,
   styles, nav/footer junk dropped, block text kept.
2. Metadata + JSON-LD pulled out explicitly (title, og:*, schema.org blocks) —
   many SPAs carry their data ONLY there (the 2026-08-23 syomaboss case: the
   YouTube HTML shell had zero visible text but full channel metadata).
3. YouTube special-case: subscriber/video counts and external links are
   scraped straight from ytInitialData.
4. Jina Reader fallback (r.jina.ai/<url>): when direct text is too short —
   typical for JS-rendered sites — the page is re-fetched through a reader
   that executes JS. No key needed.

Optional egress proxy: WAKU_WEB_PROXY (e.g. socks5://127.0.0.1:10808).
"""

from __future__ import annotations

import json
import os
import re
from html.parser import HTMLParser

from waku.tools.registry import Tool

_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")

_SKIP_TAGS = {"script", "style", "noscript", "svg", "iframe", "form",
              "nav", "footer", "aside", "template", "head"}
_BLOCK_TAGS = {"p", "div", "section", "article", "li", "tr", "h1", "h2", "h3",
               "h4", "h5", "h6", "br", "table", "ul", "ol", "blockquote",
               "header", "main"}


def _http_get(url: str, timeout: int = 25, headers: dict | None = None):
    """httpx GET honoring WAKU_WEB_PROXY; returns response.text."""
    import httpx

    proxy = os.getenv("WAKU_WEB_PROXY", "").strip() or None
    with httpx.Client(timeout=timeout, follow_redirects=True,
                      proxy=proxy or None, verify=True) as client:
        r = client.get(url, headers={"User-Agent": _UA, **(headers or {})})
        r.raise_for_status()
        return r.text


class _TextExtractor(HTMLParser):
    """Keep only visible content text; newlines between blocks."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag, attrs):
        if tag in _SKIP_TAGS:
            self._skip_depth += 1
        elif tag in _BLOCK_TAGS and not self._skip_depth:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in _SKIP_TAGS and self._skip_depth:
            self._skip_depth -= 1
        elif tag in _BLOCK_TAGS and not self._skip_depth:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip_depth and data.strip():
            self.parts.append(data.strip() + " ")

    def text(self) -> str:
        raw = "".join(self.parts)
        lines = [re.sub(r"\s+", " ", ln).strip() for ln in raw.splitlines()]
        seen_prev_blank = False
        out = []
        for ln in lines:
            if not ln:
                if seen_prev_blank:
                    continue
                seen_prev_blank = True
            else:
                seen_prev_blank = False
            out.append(ln)
        return "\n".join(out).strip()


def _metas(html_text: str) -> dict:
    """<title>, meta description and og:/twitter: tags — the parts of a page
    that almost never disappear, even on JS-only shells."""
    meta: dict = {}
    m = re.search(r"<title[^>]*>(.*?)</title>", html_text, re.DOTALL | re.I)
    if m:
        meta["title"] = re.sub(r"\s+", " ", m.group(1)).strip()
    props = {
        "description": r'''<meta[^>]+name=["']description["'][^>]+content=["'](.*?)["']''',
        "og:title": r'''<meta[^>]+property=["']og:title["'][^>]+content=["'](.*?)["']''',
        "og:description": r'''<meta[^>]+property=["']og:description["'][^>]+content=["'](.*?)["']''',
        "og:image": r'''<meta[^>]+property=["']og:image["'][^>]+content=["'](.*?)["']''',
    }
    import html as _html
    for key, pat in props.items():
        m2 = re.search(pat, html_text, re.DOTALL | re.I)
        if m2 and m2.group(1).strip():
            val = _html.unescape(re.sub(r"\s+", " ", m2.group(1)).strip())
            meta.setdefault(key, val)
    return meta


def _jsonld(html_text: str, limit: int = 1500) -> str:
    blocks = re.findall(
        r'''<script[^>]+type=["']application/ld\+json["'][^>]*>([\s\S]*?)</script>''',
        html_text, re.I)
    out = []
    for b in blocks[:4]:
        try:
            out.append(json.dumps(json.loads(b.strip()), ensure_ascii=False)[:limit])
        except Exception:
            continue
    return "\n---\n".join(out)


_YT_PATTERNS = {
    # label -> pattern over ytInitialData / ytInitialPlayerResponse JSON blobs.
    # [\s\S]{0,300} because the value often sits behind an "accessibility"
    # object with its own closing braces ([^}] would stop too early).
    "subscribers": r'''"subscriberCountText"[\s\S]{0,300}?"(?:simpleText|content|text)"\s*:\s*"([^"]+)"''',
    "videos": r'''"videoCountText"[\s\S]{0,300}?"(?:simpleText|content|text)"\s*:\s*"([^"]+)"''',
}


def _youtube_extras(html_text: str) -> dict:
    """Concrete numbers from the ytInitialData blob (invisible as text)."""
    info: dict = {}
    for key, pat in _YT_PATTERNS.items():
        m = re.search(pat, html_text)
        if m:
            info[key] = m.group(1)
    # external links shown on the channel (About -> links): Tg/IG/etc.
    links = []
    for m in re.finditer(
            r'''"channelExternalLinkViewModel":\s*{[\s\S]{0,400}?"link"\s*:\s*'''
            r'''{"content"\s*:\s*"(https?://[^"]+)"}''', html_text):
        t = re.search(r'''"title"\s*:\s*{"content"\s*:\s*"([^"]+)"''', m.group(0))
        links.append((t.group(1) if t else "link") + " -> " + m.group(1))
        if len(links) >= 6:
            break
    if links:
        info["external_links"] = links
    return info


def readable(html_text: str, url: str = "", max_chars: int = 12000,
             want_meta: bool = True) -> str:
    """Full-page report: metadata + JSON-LD + visible text (+YouTube numbers).
    This is what the model reads instead of the raw HTML dump."""
    sections: list[str] = []
    if want_meta:
        meta = _metas(html_text)
        if meta:
            sections.append("[META] " + json.dumps(meta, ensure_ascii=False))
        if "youtube.com" in url or "youtu.be" in url:
            yt = _youtube_extras(html_text)
            if yt:
                sections.append("[YOUTUBE] " + json.dumps(yt, ensure_ascii=False))
        ld = _jsonld(html_text)
        if ld:
            sections.append("[JSON-LD] " + ld[:2000])
    parser = _TextExtractor()
    try:
        parser.feed(html_text)
        parser.close()
        body = parser.text()
    except Exception:
        body = ""
    if body:
        sections.append("[TEXT]\n" + body)
    report = "\n\n".join(sections).strip()
    if len(report) > max_chars:
        report = report[:max_chars] + "…"
    return report


_JINA_PREFIX = "https://r.jina.ai/"


def _apify_crawl(url: str, max_chars: int) -> str:
    """LAST fallback: a real browser IN APIFY'S CLOUD renders the page
    (user's platform token, free $5/mo credit). Fetches from Apify's infra,
    so RU geo-blocks, bot-walls and JS-only shells don't matter — and the
    laptop stays idle (26.08: no local VPN while warming accounts)."""
    import urllib.request

    token = os.getenv("APIFY_TOKEN")
    if not token:
        raise RuntimeError("APIFY_TOKEN не задан в .env")
    api = (f"https://api.apify.com/v2/acts/apify~website-content-crawler/"
           f"run-sync-get-dataset-items?token={token}&timeout=120")
    body = json.dumps({"startUrls": [{"url": url}],
                       "maxCrawlPages": 1, "maxRequestRetries": 1,
                       "crawlerType": "playwright:firefox"}).encode()
    req = urllib.request.Request(api, data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as resp:
        items = json.loads(resp.read())
    for item in items:
        text = (item.get("text") or item.get("markdown") or "").strip()
        if len(text) > 200:
            meta = json.dumps(item.get("metadata", {}), ensure_ascii=False)
            head = (f"[SOURCE] {url} (via Apify cloud browser)\n"
                    f"[META] {meta}\n\n")
            return head + text[:max_chars] + ("…" if len(text) > max_chars else "")
    raise RuntimeError("crawler вернул пустой текст")


def extract(url: str, max_chars: int = 12000, mode: str = "auto") -> str:
    """Direct readable extraction; falls back to the Jina reader when the page
    is a JS shell (too little text). Returns the model-ready report."""
    url = (url or "").strip()
    if not url.startswith(("http://", "https://")):
        return "web_extract: нужен полный URL (http…/https…)"
    try:
        page = _http_get(url)
    except Exception as exc:
        direct_err = f"{type(exc).__name__}: {exc}"
        page = ""
    else:
        direct_err = ""

    report = readable(page, url=url, max_chars=max_chars) if page else ""
    text_len = len(report.split("[TEXT]", 1)[-1]) if "[TEXT]" in report else 0

    if mode in ("auto", "jina") and (not page or text_len < 400):
        try:
            rendered = _http_get(_JINA_PREFIX + url, timeout=40,
                                 headers={"Accept": "text/plain"})
            if rendered and len(rendered.strip()) > len(report):
                head = f"[SOURCE] {url} (via JS-rendered reader)\n\n"
                body = rendered.strip()[:max_chars]
                return head + body + ("…" if len(rendered.strip()) > max_chars else "")
        except Exception:
            pass
        # Jina failed or gave less than we already have: last resort — a
        # cloud browser on Apify (server-side, no local VPN, no laptop load).
        try:
            return _apify_crawl(url, max_chars)
        except Exception as exc:
            if not report:
                return (f"web_extract не смог прочитать {url}\n"
                        f"прямая загрузка: {direct_err}\n"
                        f"JS-reader + Apify-cloud: {type(exc).__name__}: {exc}")
    if not report:
        return (f"web_extract: страница пустая ({direct_err or 'нет текста'}). "
                "Попробуй другую страницу или поиск.")
    return f"[SOURCE] {url}\n\n{report}"


def make_tool() -> Tool:
    def web_extract(url: str, max_chars: int = 12000, mode: str = "auto") -> str:
        return extract(url, max_chars=int(max_chars or 12000), mode=mode)

    return Tool(
        name="web_extract",
        description=(
            "Read a web page CLEANLY: extracts metadata (title/og), JSON-LD "
            "structured data, visible text, and concrete numbers from "
            "JavaScript sites (YouTube subscribers/links included). Use this "
            "INSTEAD OF web_fetch for pages that look empty or JS-heavy, and "
            "whenever you need facts about a specific URL. mode='jina' forces "
            "a JS-rendering reader pass; 'auto' (default) uses it only when "
            "the direct page looks empty."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "full http(s) URL"},
                "max_chars": {"type": "integer",
                              "description": "report cap (default 12000)"},
                "mode": {"type": "string",
                         "enum": ["auto", "jina", "direct"],
                         "description": "auto = JS-reader fallback when empty"},
            },
            "required": ["url"],
        },
        fn=web_extract,
    )

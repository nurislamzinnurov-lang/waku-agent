"""Offline regression tests for waku/tools/search.py.

Covers error paths the live search can hit:
  1. Engine chain fallback — first engine crashes, next one still returns results.
  2. Bing `u=a1<base64>` link decoding into real URLs.
  3. All engines fail / empty — returns a helpful text message, never raises.
  4. Engine returns empty list (not crash) — chain continues to next engine.
  5. Tavily timeout (first engine when key is set) — Bing picks up the chain.

No network: _fetch is monkeypatched to serve canned HTML or raise.
"""

from __future__ import annotations

import base64
import urllib.error

import pytest

from waku.tools import search as mod


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

class FakeFetch:
    """Callable that maps URL substrings to canned responses (or exceptions)."""

    def __init__(self, mapping: dict):
        self.mapping = mapping
        self.calls: list[str] = []

    def __call__(self, url: str, timeout: int = 20) -> str:
        self.calls.append(url)
        for needle, value in self.mapping.items():
            if needle in url:
                if isinstance(value, Exception):
                    raise value
                return value
        raise urllib.error.URLError("no mapping for " + url)


# ---------------------------------------------------------------------------
# 1) Engine chain: first engine fails, second still returns results
# ---------------------------------------------------------------------------

def test_engine_fallback_first_fails(monkeypatch):
    """Bing raises (timeout/blocked), DDG returns a result -> search still works."""
    err = urllib.error.URLError("timeout")
    ddg_html = (
        '<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com">Example</a>'
        '<a class="result__snippet">Best example site ever</a>'
    )
    monkeypatch.setattr(mod, "_fetch", FakeFetch({
        "bing.com": err,               # Bing crashes
        "duckduckgo.com": ddg_html,    # DDG works
    }))
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    monkeypatch.delenv("WAKU_SEARCH_API_KEY", raising=False)

    tool = mod.make_tool()
    text = tool.fn(query="test query", max_results=5)

    assert "DuckDuckGo" in text
    assert "example.com" in text
    assert "Example" in text


# ---------------------------------------------------------------------------
# 2) Bing `u=a1<base64>` link decoding
# ---------------------------------------------------------------------------

def test_bing_url_decode(monkeypatch):
    """Bing wraps real URLs as /ck/a?...&u=a1<base64>.  The tool must decode
    them so the model gets the actual link, not a Bing redirect."""
    real_url = "https://real-article.example.com/path?x=1"
    encoded = base64.b64encode(real_url.encode()).decode().rstrip("=")

    bing_html = (
        f'<h2><a href="/ck/a?a=1&u=a1{encoded}&nt=1">Real Article</a></h2>'
        f'<p class="b_paractl">This is a snippet about the article.</p>'
    )
    monkeypatch.setattr(mod, "_fetch", FakeFetch({"bing.com": bing_html}))

    results = mod._bing("anything", 5)
    assert len(results) == 1
    title, snippet, link = results[0]
    assert title == "Real Article"
    assert link == real_url, f"expected decoded URL, got {link}"


def test_bing_url_already_plain(monkeypatch):
    """Non-wrapped URLs pass through unchanged."""
    bing_html = (
        '<h2><a href="https://plain.example.com/page">Plain</a></h2>'
        '<p>Plain snippet text here.</p>'
    )
    monkeypatch.setattr(mod, "_fetch", FakeFetch({"bing.com": bing_html}))

    results = mod._bing("q", 5)
    assert len(results) == 1
    assert results[0][2] == "https://plain.example.com/page"


# ---------------------------------------------------------------------------
# 3) All engines fail -> graceful text, not an exception
# ---------------------------------------------------------------------------

def test_all_engines_fail_returns_text(monkeypatch):
    """Every backend crashes (network down / all blocked) -> the tool returns
    a human-readable message, never raises."""
    err = urllib.error.URLError("network is down")
    monkeypatch.setattr(mod, "_fetch", FakeFetch({"http": err}))
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    monkeypatch.delenv("WAKU_SEARCH_API_KEY", raising=False)

    tool = mod.make_tool()
    result = tool.fn(query="anything", max_results=3)

    assert isinstance(result, str)
    assert "failed" in result.lower() or "web search" in result.lower()
    assert "network is down" in result or "all backends" in result.lower()


def test_all_engines_empty_returns_text(monkeypatch):
    """Engines respond but find nothing (garbage HTML) -> same graceful text."""
    monkeypatch.setattr(mod, "_fetch", FakeFetch({
        "bing.com": "<html><body>nothing useful here</body></html>",
        "duckduckgo.com": "<html><body>also nothing</body></html>",
    }))
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    monkeypatch.delenv("WAKU_SEARCH_API_KEY", raising=False)

    tool = mod.make_tool()
    result = tool.fn(query="zzzz", max_results=3)

    assert isinstance(result, str)
    assert "web_fetch" in result or "failed" in result.lower()


# ---------------------------------------------------------------------------
# 4) Engine returns empty list (not crash) — chain continues to next engine
# ---------------------------------------------------------------------------

def test_engine_empty_results_fallback(monkeypatch):
    """Bing returns valid HTML but zero parseable results (regex finds nothing).
    This is NOT a crash — _bing returns [] — so search_web must continue
    to DDG and return its results, not report 'all empty'."""
    # Bing page loads fine but has no <h2><a> result blocks at all
    bing_html = "<html><head></head><body><div>No results found for your query.</div></body></html>"
    ddg_html = (
        '<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Ffound.example.com">Found</a>'
        '<a class="result__snippet">This is the result snippet.</a>'
    )
    monkeypatch.setattr(mod, "_fetch", FakeFetch({
        "bing.com": bing_html,        # valid page, but _bing returns []
        "duckduckgo.com": ddg_html,   # DDG returns a result
    }))
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    monkeypatch.delenv("WAKU_SEARCH_API_KEY", raising=False)

    tool = mod.make_tool()
    text = tool.fn(query="rare query", max_results=5)

    assert "DuckDuckGo" in text
    assert "found.example.com" in text
    assert "Found" in text


# ---------------------------------------------------------------------------
# 5) Tavily timeout (first engine when key is set) — Bing picks up
# ---------------------------------------------------------------------------

def test_tavily_timeout_bing_succeeds(monkeypatch):
    """Tavily is the first engine when its key is set. If it times out,
    the chain must continue to Bing and return Bing's results."""
    real_url = "https://bing-result.example.com/page"
    encoded = base64.b64encode(real_url.encode()).decode().rstrip("=")
    bing_html = (
        f'<h2><a href="/ck/a?a=1&u=a1{encoded}">Bing Result</a></h2>'
        f'<p>Snippet from Bing.</p>'
    )

    # Tavily calls urllib.request.urlopen directly (not _fetch),
    # so monkeypatch the module-level _tavily to simulate timeout.
    def _tavily_timeout(*args, **kwargs):
        raise urllib.error.URLError("timed out")

    monkeypatch.setattr(mod, "_tavily", _tavily_timeout)
    monkeypatch.setattr(mod, "_fetch", FakeFetch({"bing.com": bing_html}))
    monkeypatch.setenv("TAVILY_API_KEY", "fake-key-for-test")

    tool = mod.make_tool()
    text = tool.fn(query="test", max_results=5)

    assert "Bing" in text
    assert "bing-result.example.com" in text
    assert "Bing Result" in text

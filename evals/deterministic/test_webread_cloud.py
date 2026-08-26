from __future__ import annotations

"""User case 26.08: GORD must read (almost) any site WITHOUT the local VPN
(Happ) — the laptop is busy warming accounts and must stay idle. Chain:
direct fetch -> Jina reader -> Apify Website Content Crawler (server-side
browser on the user's Apify token, free $5/mo credit). Pins:
1. the cloud crawler is wired as the last web_extract fallback;
2. it uses the same run-sync Apify endpoint as the search engine;
3. mode='direct' must NOT trigger cloud/jina passes."""

import re
from pathlib import Path

SRC = Path("waku/tools/webread.py").read_text(encoding="utf-8")


def test_cloud_crawler_is_last_fallback() -> None:
    assert "_apify_crawl" in SRC
    # wired inside extract(), after the jina pass
    m = re.search(r"def extract\(.*", SRC, re.S)
    assert m and "_apify_crawl(url" in m.group(0)


def test_cloud_crawler_uses_apify_run_sync() -> None:
    assert "apify~website-content-crawler" in SRC
    assert "run-sync-get-dataset-items" in SRC
    assert "APIFY_TOKEN" in SRC


def test_direct_mode_skips_remote_rendering() -> None:
    m = re.search(r'if mode in \("auto", "jina"\).*?return _apify_crawl', SRC, re.S)
    assert m, "cloud pass must live under the auto/jina gate, not 'direct'"

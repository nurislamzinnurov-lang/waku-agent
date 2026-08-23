---
name: web-research
description: How to verify facts about websites, YouTube channels, companies, people online. Use when the user asks проверить, узнать, найти, research, проверить канал, что за сайт, отзывы, кто владелец.
---

## Instructions

1. NEVER answer from one source. search_web with 2-3 DIFFERENT query angles (short queries, 1-4 words).
2. For every promising URL use web_extract (NOT web_fetch): it pulls metadata,
   JSON-LD and JS-rendered content. web_fetch is a legacy fallback.
3. YouTube channel? web_extract on the channel URL gives: description,
   JSON-LD profile (name, alternateName), subscribers/videos if published,
   external links (Telegram/Instagram). Empty shell -> retry mode="jina".
4. Cross-check numbers across >=2 sources before stating them.
5. Answer format: CONFIRMED facts with sources, then UNCONFIRMED (single
   source or contradiction), then what you could NOT verify. Concrete
   numbers/dates/links only - no vibes.

## Edge cases

- Page returned garbage or "пустая оболочка": say so explicitly, then try
  web_extract mode="jina" (JS-rendering reader) before concluding anything.
- Site blocked/timeouts: WAKU_WEB_PROXY is configured - the fetch goes
  through it automatically; try a different page of the same site.
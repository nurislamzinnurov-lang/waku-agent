---
name: keys-hunter
description: Parse API keys from public Telegram channels. Use for "ключи", "апи ключи", "api key", "apikey", "токены", "парс", "спарси", "парсер ключей", "каналы с ключами", "найди ключи", "проверь ключи", "обнови ключи", "что нового в каналах", "free api", "keys", "api keys", "scrape keys", "scan channels".
---

## keys-hunter: find API keys shared in public Telegram channels

A self-contained script lives next to this file: `keys_hunter.py` (pure
stdlib — no accounts, no bots). It reads each channel's public web feed
(`https://t.me/s/<channel>`), scans post text for key patterns, dedupes,
and appends findings to `<home>/.waku/keys.json`. `home` = the waku home
directory (where `.waku/` lives), resolved automatically.

## How to use

Run the script from anywhere — it locates the repo root by `pyproject.toml`:

```
python skills/keys-hunter/keys_hunter.py fetch            # saved channels, latest posts
python skills/keys-hunter/keys_hunter.py fetch --deep 3   # 3 history pages per channel
python skills/keys-hunter/keys_hunter.py fetch @somenew    # scan one channel now
python skills/keys-hunter/keys_hunter.py channels @hyperllm   # add a channel to track
python skills/keys-hunter/keys_hunter.py status           # summary of keys.json
```

New findings print as `[new] <provider> <token…> @channel <url>`. Everything
is persisted, so a second run only reports what's genuinely new.

## What to tell the user

- Summarize: how many new keys, which channels, which providers, totals from
  `status`. Keep it short — a table or a few lines, not a dump.
- Context the user agreed to: keys from public channels are public but may be
  burned or rate-limited; they're for experiments and the router pool, NOT
  for production. Say that only if the user is about to build on them.
- If the network fails for a channel (`[fail] ...`), say the feed was
  unreachable and suggest retrying later (or via VPN) — don't claim a scan.

## Maintenance

- Add providers to the `PREFIXES` list (provider, prefix) and generic
  `"key": "..."` patterns in `_scan_post`. Tokens must be ≥16 chars.
- Channel list lives in `<home>/.waku/keys_hunter.json`; `keys.json` holds
  the findings (`found` list + `seen` dedup hashes).

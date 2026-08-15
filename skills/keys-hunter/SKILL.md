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
python skills/keys-hunter/keys_hunter.py check            # ping stored keys, stamp alive/checked_at
python skills/keys-hunter/keys_hunter.py check --base https://api.deepseek.com/v1   # test generic sk- tokens against a custom OpenAI-compatible host
python skills/keys-hunter/keys_hunter.py promote          # feed alive keys into .waku/router.json pools
python skills/keys-hunter/keys_hunter.py status           # summary of keys.json
```

New findings print as `[new] <provider> <token…> @channel <url>`. Everything
is persisted, so a second run only reports what's genuinely new.

## Live check and the router pool

`check` stamps each stored key with `alive: true/false/null`, `checked_at`
and `error` in keys.json. Probes are cheap GETs (openrouter /auth/key,
anthropic /v1/models, google ?key=, github /user, huggingface /whoami…) —
except **nvidia**, which needs a chat call because its /v1/models answers
200 even for junk keys; NVIDIA is under load (timeouts / 529) and its single
key is rate-limited, so nvidia probes may come back "unknown" — retry later.

Tokens without a native endpoint (`sk-` generic, "generic") stay `unknown`
until you give `--base <url>` (e.g. deepseek, groq, bigmodel…). An alive
key checked with `--base` remembers its `base` in keys.json.

`promote` moves keys with `alive: true` into `.waku/router.json` pools —
only where the mapping is unambiguous (openrouter→openrouter, nvidia→nvidia).
Everything else is skipped with a note. It never touches existing keys,
never overwrites the file; router.json only exists after `waku router` has
run once.

## What to tell the user

- Summarize: how many new keys, which channels, which providers, how many
  alive, from `status`. Keep it short — a table or a few lines, not a dump.
- Context the user agreed to: keys from public channels are public but may be
  burned or rate-limited; they're for experiments and the router pool, NOT
  for production. Say that only if the user is about to build on them.
- If the network fails for a channel (`[fail] ...`), say the feed was
  unreachable and suggest retrying later (or via VPN) — don't claim a scan.

## Maintenance

- Add providers to the `PREFIXES` list (provider, prefix) and generic
  `"key": "..."` patterns in `_scan_post`. Tokens must be ≥16 chars.
- Add probe endpoints to the `PING` table (method, url, header-or-None,
  query-or-Not) and `PROMOTE_MAP` for router.json mapping.
- Channel list lives in `<home>/.waku/keys_hunter.json`; `keys.json` holds
  the findings (`found` list + `seen` dedup hashes).


## web-keys: the same hunt, but on websites and GitHub

Companion script `web_keys.py` (same folder, same store/patterns/probes).
Use when the user wants keys from sites/gists/repos instead of Telegram,
or says "все сайты", "парсер сайтов", "free keys on github".

```
python skills/keys-hunter/web_keys.py fetch                 # all tracked sources
python skills/keys-hunter/web_keys.py fetch <name>          # one source only
python skills/keys-hunter/web_keys.py add page  <name> <url>       # any web page
python skills/keys-hunter/web_keys.py add repos <name> <query>     # GitHub repo search
python skills/keys-hunter/web_keys.py add gists <name>             # latest public gists
python skills/keys-hunter/web_keys.py sources               # list sources
python skills/keys-hunter/web_keys.py status                # shared keys.json summary
```

Source kinds: `page` (fetch URL, strip HTML, scan text), `repos` (GitHub
search query → READMEs + small root text files), `gists` (latest public
gists via GitHub API). Config in `<home>/.waku/keys_web.json`.

Limits: unauthenticated GitHub API ≈ 60 req/h — keep per-source limits
small (default 5). Long full-fetch runs may exceed shell timeouts; fetch
one source per command. Same disclaimer as channels: public keys may be
burned — experiments/router pool only, never production.


## discover: auto-find sources without the user

`python skills/keys-hunter/web_keys.py discover` searches GitHub itself
(10 canned queries: free api keys, free llm/groq/deepseek/anthropic keys,
awesome lists…) and adds every relevant repo's README as a `page` source,
marked `auto: true`. No user input needed.

```
python skills/keys-hunter/web_keys.py discover                    # real run, defaults
python skills/keys-hunter/web_keys.py discover --dry-run          # preview only
python skills/keys-hunter/web_keys.py discover --max-per-query 5  # wider net
python skills/keys-hunter/web_keys.py discover --max-sources 40   # cap total
```

Rate limits to remember:
- search API: 10 queries/min unauthenticated — a full discover run can
  403 halfway through; check `https://api.github.com/rate_limit` and wait
  for `search.reset` before retrying (usually ~1 minute).
- core API: 60 req/h — fetch after a big discover may hit 403; fetch one
  source at a time if needed.
- discover dedupes by repo + URL, so re-running it is safe and cheap.

Typical workflow: `discover` → `fetch` → `check` → `status`. A 404 on a
README (repo renamed / non-main branch) means the source is dead — drop it
from keys_web.json. Same key disclaimer as everywhere: experiments only.

# GORD window: reliability + design + UX overhaul — design spec (2026-08-14)

Status: approved by user ("делай все что надо и даже больше"). Owner: GORD GUI.

User pain (all four categories seen in practice):
- errors at startup (window does not appear, silent failures),
- window freezes during work,
- sessions do not start / hang,
- closing the window leaves processes behind.

Outcome: the window must always open, always close, and turns must never
hang silently. Plus: nicer to look at, nicer to work with.

## Package 1 — Reliability (server.py, app.py)

1. **Silence watchdog per turn.** `_run_turn` starts a daemon thread that
   force-stops the turn after `WAKU_GUI_SILENCE_TIMEOUT` (default 240s) with
   no event from the model (text/tool/gate/consolidation). Busy is reset by
   the existing finally; the UI shows a clear "ответ молчал N мин —
   принудительно остановлено" event instead of an eternal typing indicator.
2. **/api/health** — GET: uptime, db `SELECT 1`, busy map size, session count,
   provider/model, key set. Used by the new "Проверить здоровье" UI button.
3. **Startup diagnostics in app.py.** Wrap the `import webview` so a missing
   gui extra produces a clear message in the console AND gui.log
   ("запусти: uv sync --extra gui") instead of a silent ImportError.
   Rotate gui.log: >1MB at boot -> gui.log.1 (keep one backup).
4. **DB-retry surfaced.** sqlite connect already retries 5x; on final failure
   boot aborts with a readable log line instead of a traceback in a dead window.
5. **Smoke regression tests**: new `evals/deterministic/test_gui_backend.py` —
   SSE ring push/snapshot behavior, /api/health payload, `_sessions_payload`
   shape, `_history_rows` limit, watchdog fires when no events flow.
   No network, no real window: pure function-level tests against server.py.

## Package 2 — Design (style.css, app.js, index.html)

1. Design tokens: expand `:root` (radius-md, shadow, focus ring, accent
   gradient, muted text contrast bump), `btn-accent` becomes a real accent
   fill (peach, dark text) so the primary action stands out.
2. Messages: author badge (G/В square avatar) next to who, softer msg cards,
   left border on the current session in the sidebar, msg fade-in animation
   (respects `prefers-reduced-motion`).
3. Code blocks: render with a "Копировать" button (delegated handler,
   navigator.clipboard with textarea fallback).
4. Tabs: inline SVG icons (no external assets, no emoji) + larger hit area.
5. Empty states and pane headers unified; watermark kept; scrollbars already ok.

## Package 3 — Architecture (minimal-risk split)

Extract the SSE ring buffer + push into `waku/gui/sse.py` (self-contained,
no server imports, unit-testable). server.py imports `push` from it.
Everything else stays in server.py this round — the file is sectioned and
readable; a full split is a separate milestone, not this one.

## Package 4 — UX

1. Search: debounce 250ms on input + Enter (no click needed).
2. Keyboard shortcuts: Ctrl+K -> focus search (and switch to it),
   Ctrl+1..9 -> tabs, Ctrl+L -> focus chat input (disabled while busy? no —
   send is guarded by busy).
3. Home: "Продолжить последнюю" already exists; add hint chips row when
   the key is missing ("настрой ключ → Настройки").
4. Settings: "Проверить здоровье" button wired to /api/health, shows
   uptime/db/ok in a chip.

## Acceptance

- `make lint` and `make eval` (deterministic) pass.
- Window boots on 127.0.0.1:<port>, /api/state 200.
- No new dependencies.
- Commits: one per package, pushed to gord main (this repo, not upstream).

## Files touched

waku/gui/server.py, waku/gui/app.py, waku/gui/sse.py (new),
waku/gui/static/index.html, waku/gui/static/style.css, waku/gui/static/app.js,
evals/deterministic/test_gui_backend.py (new).

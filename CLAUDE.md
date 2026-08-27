# waku-agent — working conventions

**Waku** — a local-first personal assistant demonstrating the four pillars behind every
serious agent: Harness, Loop, Memory, and Eval/LLM-Ops. It began as a teaching repo you
could read in an afternoon, and it's now growing toward a full open-source assistant (the
next Hermes / OpenClaw). The bar for every change: **clear, honest code a newcomer can
follow** — each pillar legible on its own. The project will get bigger; it must never get
muddier. New scope is welcome when it stays self-contained, tested, and readable; complexity
for its own sake is not.

## Architecture map (file ↔ diagram box)

- `waku/gateway/` — cli, voice (wake word), telegram. Gateways only move text.
- `waku/runtime/session.py` — working memory assembly (SOUL.md + memory + history)
- `waku/loop/agent.py` — THE loop; `loop/models.py` — pluggable providers, 2 wire formats
- `waku/tools/` — create_event / save_note / send_message (flagship task only)
- `waku/memory/` — semantic (FTS5) / episodic / procedural (SKILL.md) +
  `retrieval_gate.py` (hero 1) + `consolidation.py` (every N exchanges)
- `waku/ops/` — tracing (JSONL + OTel), dashboard (localhost:7777), release_gate,
  `compare_history.py` (the Compare arena's own JSONL scoreboard — never state.db)
- `evals/deterministic/` (0/1, pytest) vs `evals/judge/` (DeepEval, scored) — never mix
- Runtime state lives in `.waku/` (state.db, calendar.ics, outbox/, traces/) — gitignored

## Rules

- **Be concise.** Sean wants short replies: lead with the answer, cut preamble and
  recap. A few lines beats a wall of text. Expand only when he asks for detail.
- **Never wipe runtime data without asking first, every time.** `scripts/demo_seed.py`
  and anything else that clears `.waku` (memory, calendar, chat log, traces, or the
  `usage.jsonl` spend ledger) must be proposed and explicitly approved by the user
  *immediately before each run*. Permission never carries over from a previous run.
  The script backs up first, but restoring is a hassle — ask, wait for a clear yes,
  then run. It refuses to do anything without the `--yes` flag for this reason.
- **Version control — commit AND ship every milestone, same turn.** The moment a change
  works (tests pass / verified live), commit it with a detailed message (subject = what,
  body = WHY + what it survived) and get it onto GitHub before moving on. Never end a
  turn or session with working changes left uncommitted — the repo must always be traceable
  from GitHub, and uncommitted work has been lost to branch switches before. Use the `/ship`
  skill. If several milestones land in one session, commit each as its own logical commit.
- **`main` is protected — `git push origin main` is REJECTED, for everyone.** Since
  2026-07-26 a commit only lands once `skills-and-evals` is green, and `enforce_admins`
  is on, so the rule binds Sean and Claude identically. Ship via
  `git checkout -b <topic>` → `gh pr create --fill` → `gh pr checks --watch` (~30s) →
  `gh pr merge --squash --delete-branch`. `GH006: Protected branch update failed` is the
  guard working; never route around it. Merging a COMMUNITY PR still needs Sean's
  explicit per-PR yes (see `.claude/skills/review-pr/SKILL.md`).
- **Gate before push**: `make gate` (deterministic must pass; judge runs with a key).
  When a live bug is found, fix it AND add a regression case to `evals/deterministic/`.
- **No emojis** in any UI surface (dashboard, CLI output, README prose).
- **No new dependencies without discussion** — the core is stdlib + anthropic/openai.
  Optional features go behind extras (`[voice]`, `[telegram]`, ...).
- **Footprint ladder — where new capability goes.** Every registered tool ships in
  every prompt, so the core stays narrow and capability lives at the edges. In order:
  extend existing code → a skill (`SKILL.md`, no Python) → a CLI + README →
  a tool behind an extra → a gateway (one file, text in/out only) →
  **a new core tool, last resort**. Full version, with the "declined even when
  well-built" list, in `CONTRIBUTING.md`.
- **Scope**: scheduling is the flagship teaching task, but the project is growing toward a
  full assistant. New capabilities (providers, tools, gateways, integrations) are welcome
  when they're self-contained, tested, and keep the core legible. Reject only complexity
  that muddies how the system works or bloats the default path — prefer opt-in extras.
- Providers are framed neutrally in docs (Anthropic, OpenAI, Gemini, DeepSeek, Kimi, GLM,
  OpenRouter) — no ranking, no "open-source vs closed" framing.

## Commands

`make run` · `make voice` · `make dashboard` (7777) · `make trace` (6006) ·
`make eval` · `make gate` · `make lint` · tests live under `evals/`, not `tests/`

## Self-edit guardrail — a change must never break `waku`'s own launch

Waku can edit its own code (`waku selfimprove`, coding tools, any refactor under
`waku/`). A self-edit that compiles but breaks startup is worse than no edit: the
user can't launch the agent at all. The 2026-08 boot crash was exactly this —
`MCPBridge.start()` returned plain dicts, `ToolRegistry.register()` then did
`tool.name` on a dict, and `waku gui` died at import with a cryptic AttributeError.

**Hard rule: before committing ANY change to waku's own code, the self-edit guard
must pass. Never ship a change that fails it.**

    python scripts/self_edit_guard.py

This runs OFFLINE and fast (~1s) and is the gate for safe self-editing — it lets
the agent change absolutely any file without risk of a broken launch:

1. **compile all `waku/` + `scripts/` .py** — catches SyntaxError / bad AST in any
   module (importing every module is avoided on purpose: some have import-time
   side effects that hang, e.g. audio devices / servers).
2. **smoke-import gateways + GUI/agent entrypoints** — imports `waku.__main__`,
   `waku.app`, `waku.gui.app`, and every gateway (`cli`, `telegram`, `voice`,
   `whatsapp`, `tui`) plus `waku.ops.dashboard`. Catches import-time breakage
   (renamed symbol, bad import) in exactly the files a self-edit most often
   breaks and that are most dangerous to break. Optional extras not installed in
   this env (e.g. `textual` for the TUI) are skipped, not failed.
2. **headless boot check** (`scripts/boot_check.py`) — builds the tool registry
   (throwaway WAKU_HOME, no MCP subprocess) and asserts every tool is a real
   `Tool` instance. Exit 0 = launchable.
3. **`evals/deterministic/test_registry.py`** — guards the registry invariant, the
   MCP conversion (`_make_tool`), and `register()` rejecting non-Tool objects.

A **git pre-commit hook** (`.githooks/pre-commit`, enabled via
`git config core.hooksPath .githooks`) runs this guard automatically, so a broken
self-edit cannot even be committed. To bypass it is forbidden — fix the file.

- If the guard fails: fix the offending file, do NOT paper over the check. A
  `Tool` is `Tool(name=, description=, input_schema=, fn=)`.
- MCP tools are assembled in `MCPBridge._make_tool()` — keep that as the ONLY place
  a dict becomes a Tool, so the conversion stays unit-testable without npx.
- The full `make gate` suite (incl. judge tests needing a key) is run separately,
  NOT on every commit — the per-commit gate stays instant and offline.

## GORD window (Windows) — recovery commands (2026-08-14)

The "stuck GORD never restarts" bug was fixed and VERIFIED live. Root cause:
`uv run waku gui` spawns a chain `uv.exe → .venv python → uv-cached python`,
every link's cmdline contains "waku gui", so single-instance detection kept
blocking the process's own parents. Now only *foreign old heads* block
(older than STALE_AGE_S=20s), and --force/--kill tear down whole trees.

- `gord.bat`           → start (blocks politely if another instance runs)
- `gord.bat force`     → kill all stuck GORD trees, start fresh
- `gord.bat kill`      → kill all GORD trees, do not start
- `gord.bat status`    → list running GORD processes
- menu item [12] in gord-menu.bat wraps the same three commands

Failure evidence lives in `.waku/gui.log` (boot lines, scans, kills) and
`.waku/gord.pid`. sqlite connect() retries 5x with backoff after force-kills
(WAL journal enabled; busy_timeout=10000). Do NOT taskkill python.exe blindly
— it also kills the user's router/scheduler; use the commands above.

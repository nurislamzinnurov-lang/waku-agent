"""usage — the spend ledger in the terminal.

  waku usage               totals: calls, tokens, est cost + per-chat and per-provider
  waku usage --session S   one chat only (session id from the ledger)
  waku usage --tasks       also print the current task plan (tasks.json, same as list_tasks)

Numbers come from the permanent ledger .waku/usage.jsonl; cost is re-derived at
read time via pricing.price_for, so old rows reprice themselves. Rows written
before the session tag carry the bucket "(legacy)".
"""

from __future__ import annotations

import argparse
import json

from waku.config import load_settings
from waku.ops.pricing import price_for, usage_summary


def _cost(r: dict) -> float:
    pin, pout = price_for(r.get("provider", ""), r.get("model", ""))
    return r.get("in", 0) / 1e6 * pin + r.get("out", 0) / 1e6 * pout


def _session_rows(home, session: str) -> list[dict]:
    path = home / "usage.jsonl"
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            continue
        if (r.get("session") or "(legacy)") == session:
            rows.append(r)
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(prog="waku usage", description=__doc__)
    parser.add_argument("--session", help="show only this chat (session id)")
    parser.add_argument("--tasks", action="store_true",
                        help="also print the task plan from tasks.json")
    args = parser.parse_args()

    settings = load_settings()
    home = settings.home

    if args.session:
        rows = _session_rows(home, args.session)
        if not rows:
            print(f"в леджере нет записей для чата '{args.session}'")
        else:
            tin = sum(r.get("in", 0) for r in rows)
            tout = sum(r.get("out", 0) for r in rows)
            cost = sum(_cost(r) for r in rows)
            print(f"чат '{args.session}': {len(rows)} вызовов, "
                  f"{tin:,} in / {tout:,} out, ~${cost:.4f} (est)")
    else:
        s = usage_summary(home)
        print(f"Всего: {s['calls']} вызовов, {s['total_in']:,} in / "
              f"{s['total_out']:,} out, ~${s['total_cost']:.4f} (est)")
        if s["by_chat"]:
            print("\nПо чатам:")
            for c in s["by_chat"]:
                print(f"  {c['chat']}: {c['calls']} выз., "
                      f"{c['in']:,} in / {c['out']:,} out, ~${c['cost']:.4f}")
        if s["by_provider"]:
            print("\nПо провайдерам:")
            for p in s["by_provider"]:
                print(f"  {p['provider']}: {p['calls']} выз., ~${p['cost']:.4f}")

    if args.tasks:
        from waku.tools.tasks import _load, _present
        print("\nЗадачи (tasks.json):")
        print(_present(_load(home)))


if __name__ == "__main__":
    main()

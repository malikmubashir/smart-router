#!/usr/bin/env python3
"""
ollama-bridge-review.py

Weekly performance review for the ollama-bridge MCP routing.
Reads ~/.claude/logs/ollama-bridge.log (JSONL, one call per line)
and prints a compact summary: calls per tool, per model, duration
percentiles, and a rough token-cost avoided estimate.

Usage:
    ./ollama-bridge-review.py                # last 7 days (default)
    ./ollama-bridge-review.py --days 14      # last 14 days
    ./ollama-bridge-review.py --since 2026-04-15
"""
from __future__ import annotations
import argparse
import json
import os
import statistics
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

DEFAULT_LOG = Path.home() / ".claude" / "logs" / "ollama-bridge.log"

# Rough token pricing (USD / 1M tokens). Sonnet as the "would have gone there
# otherwise" baseline. Adjust if your mix is different.
SONNET_IN  = 3.00
SONNET_OUT = 15.00
CHARS_PER_TOKEN = 4  # OpenAI-ish heuristic


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--log", default=str(DEFAULT_LOG), help="Path to log file")
    p.add_argument("--days", type=int, default=7, help="Look back N days (default 7)")
    p.add_argument("--since", help="ISO date, overrides --days")
    return p.parse_args()


def load_entries(path: Path, since: datetime) -> list[dict]:
    if not path.exists():
        print(f"No log file at {path} — has the bridge been used yet?", file=sys.stderr)
        return []
    entries: list[dict] = []
    with path.open() as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                continue
            try:
                ts = datetime.fromisoformat(e["ts"].replace("Z", "+00:00"))
            except (KeyError, ValueError):
                continue
            if ts >= since:
                e["_ts"] = ts
                entries.append(e)
    return entries


def pct(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    k = max(0, min(len(s) - 1, int(round(q * (len(s) - 1)))))
    return s[k]


def fmt_usd(x: float) -> str:
    return f"${x:.2f}" if x >= 0.01 else f"${x:.4f}"


def main() -> int:
    args = parse_args()
    if args.since:
        since = datetime.fromisoformat(args.since).replace(tzinfo=timezone.utc)
    else:
        since = datetime.now(timezone.utc) - timedelta(days=args.days)

    entries = load_entries(Path(args.log), since)
    if not entries:
        print(f"No ollama-bridge calls since {since.isoformat()}.")
        print("Either the bridge hasn't been used, or Claude Code wasn't restarted")
        print("after installing v2. Restart Claude Code and try a test prompt like")
        print("  'summarize this: <paste any paragraph>'")
        return 0

    total = len(entries)
    ok = sum(1 for e in entries if e.get("status") == "ok")
    failed = total - ok

    by_tool = Counter(e["tool"] for e in entries)
    by_model = Counter(e["model"] for e in entries)

    durations_by_tool: dict[str, list[float]] = defaultdict(list)
    for e in entries:
        durations_by_tool[e["tool"]].append(e.get("duration_ms", 0))

    total_in_chars  = sum(e.get("input_chars", 0) for e in entries)
    total_out_chars = sum(e.get("output_chars", 0) for e in entries)
    total_in_tok    = total_in_chars  / CHARS_PER_TOKEN
    total_out_tok   = total_out_chars / CHARS_PER_TOKEN

    hypothetical_cost = (
        total_in_tok  / 1_000_000 * SONNET_IN
        + total_out_tok / 1_000_000 * SONNET_OUT
    )

    first_ts = min(e["_ts"] for e in entries)
    last_ts  = max(e["_ts"] for e in entries)
    span_days = max(1, (last_ts - first_ts).days + 1)

    print("=" * 72)
    print(f"ollama-bridge performance review")
    print(f"Window:    {since.date()} -> now  ({span_days} day span of activity)")
    print(f"Log file:  {args.log}")
    print("=" * 72)
    print(f"Total calls:  {total}  (ok: {ok}, failed: {failed})")
    print(f"Calls/day:    {total / span_days:.1f}")
    print()
    print("Calls per tool")
    print("-" * 40)
    for tool, n in by_tool.most_common():
        ds = durations_by_tool[tool]
        print(f"  {tool:24} {n:5}   "
              f"p50={pct(ds, 0.5)/1000:5.2f}s  "
              f"p95={pct(ds, 0.95)/1000:5.2f}s")
    print()
    print("Calls per model")
    print("-" * 40)
    for model, n in by_model.most_common():
        print(f"  {model:24} {n:5}")
    print()
    print("Volume and savings")
    print("-" * 40)
    print(f"  Input chars:   {total_in_chars:>10,}  (~{total_in_tok:,.0f} tokens)")
    print(f"  Output chars:  {total_out_chars:>10,}  (~{total_out_tok:,.0f} tokens)")
    print(f"  Avoided cost if all had gone to Sonnet: {fmt_usd(hypothetical_cost)}")
    print()
    if failed:
        print(f"WARNING: {failed} failed calls. Check recent entries for 'error' fields.")
    print("=" * 72)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

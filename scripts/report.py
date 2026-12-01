"""Aggregate recorded calls into the POC latency and cost benchmark.

Reads the database when DATABASE_URL is set, otherwise runs/calls.jsonl.

  uv run scripts/report.py            # writes runs/report.md and prints it
  uv run scripts/report.py --twilio   # adds Twilio's actual billed $/min
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

from _env import ROOT

from poc import store

RUNS = ROOT / "runs"


def pct(values: list[float], p: float) -> float | None:
    if not values:
        return None
    s = sorted(values)
    k = (len(s) - 1) * p / 100
    lo, hi = int(k), min(int(k) + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def fmt(v: float | None) -> str:
    return "–" if v is None else f"{v:,.0f} ms"


def group(c: dict[str, Any]) -> str:
    """Voices differ in latency and cost, so they are never averaged together."""
    return f"{c['direction']} ({c.get('settings', {}).get('voice', 'OpenAI marin')})"


def latency_section(calls: list[dict[str, Any]]) -> list[str]:
    out = ["## Turn latency (caller stops speaking → agent starts speaking)", "",
           "| Calls | Turns | p50 | p95 | mean | p50 ≤ 800 ms | p95 ≤ 1,500 ms |",
           "|---|---|---|---|---|---|---|"]
    groups: dict[str, list[float]] = defaultdict(list)
    for c in calls:
        for t in c["turns"]:
            v = t["e2e_sdk_ms"] or t["e2e_state_ms"]  # SDK figure, state events as fallback
            if v:
                groups[group(c)].append(v)
    for direction, vals in sorted(groups.items()):
        p50, p95 = pct(vals, 50), pct(vals, 95)
        out.append(f"| {direction} | {len(vals)} | {fmt(p50)} | {fmt(p95)} | {fmt(statistics.fmean(vals))} "
                   f"| {'✅' if p50 <= 800 else '❌'} | {'✅' if p95 <= 1500 else '❌'} |")
    return out + ["", "_Measured at the agent. The caller also hears PSTN + SIP transport "
                      "(typically 100–300 ms round trip). "
                      "Only inbound and outbound are phone calls; web and console are previews._", ""]


def cost_section(calls: list[dict[str, Any]]) -> list[str]:
    out = ["## Cost per minute (estimated from usage × pricing.yaml)", "",
           "| Type | Calls | Minutes | AI $/min | Telephony $/min | Total $/min |",
           "|---|---|---|---|---|---|"]
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for c in calls:
        if c["cost"]["minutes"] > 0:
            groups[group(c)].append(c)
    for direction, cs in sorted(groups.items()):
        mins = sum(c["cost"]["minutes"] for c in cs)
        ai = sum(c["cost"]["ai_usd"] for c in cs) / mins
        tel = sum(c["cost"]["telephony_usd"] for c in cs) / mins
        out.append(f"| {direction} | {len(cs)} | {mins:.1f} | ${ai:.4f} | ${tel:.4f} | ${ai + tel:.4f} |")

    total_mins = sum(c["cost"]["minutes"] for c in calls)
    items: dict[str, float] = defaultdict(float)
    for c in calls:
        for line in c["cost"]["lines"]:
            items[line["item"]] += line["usd"]
    if total_mins > 0:
        out += ["", "Breakdown, all calls:", "", "| Item | $/min |", "|---|---|"]
        out += [f"| {item} | ${usd / total_mins:.4f} |" for item, usd in sorted(items.items())]

    unpriced = sorted({u for c in calls for u in c["cost"].get("unpriced", [])})
    if unpriced:
        out += ["", f"⚠️ No price in pricing.yaml for: {', '.join(unpriced)}"]
    return out + ["", "_Unit prices in pricing.yaml are list-price estimates; verify before quoting._", ""]


def outcomes_section(calls: list[dict[str, Any]]) -> list[str]:
    counts = {d: sum(c["direction"] == d for c in calls) for d in sorted({c["direction"] for c in calls})}
    failed = sum("dial_error" in c["events"] for c in calls)
    return ["## Calls", "",
            f"- {len(calls)} calls: {', '.join(f'{n} {d}' for d, n in counts.items())} "
            f"({failed} outbound dial failures)", ""]


def twilio_section(calls: list[dict[str, Any]]) -> list[str]:
    from twilio.rest import Client

    sid, token = os.getenv("TWILIO_ACCOUNT_SID"), os.getenv("TWILIO_AUTH_TOKEN")
    if not (sid and token):
        return ["## Twilio billed cost", "", "Skipped: TWILIO_ACCOUNT_SID / TWILIO_AUTH_TOKEN not set.", ""]
    trunk = os.getenv("TWILIO_TRUNK_SID")
    since = datetime.fromtimestamp(min(c["started_at"] for c in calls), tz=timezone.utc)
    records = [r for r in Client(sid, token).calls.list(start_time_after=since)
               if not trunk or getattr(r, "trunk_sid", None) == trunk]
    priced = [r for r in records if r.price is not None]
    secs = sum(int(r.duration or 0) for r in priced)
    usd = sum(abs(float(r.price)) for r in priced)
    out = ["## Twilio billed cost (actual)", "",
           f"- Call legs since {since:%Y-%m-%d %H:%M} UTC: {len(records)} ({len(priced)} priced so far)",
           f"- Billed minutes: {secs / 60:.1f}, billed: ${usd:.4f}"]
    if secs:
        out.append(f"- **Actual Twilio $/min: ${usd / (secs / 60):.4f}**")
    return out + ["", "_Twilio can take a few minutes to post prices after a call ends._", ""]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--twilio", action="store_true", help="fetch billed prices from Twilio")
    args = ap.parse_args()

    path = RUNS / "calls.jsonl"
    if store.database_url():
        calls = store.load()
    elif path.exists():
        calls = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    else:
        calls = []
    if not calls:
        raise SystemExit("No recorded calls yet. Make some calls first.")
    RUNS.mkdir(exist_ok=True)

    lines = [f"# Voice POC benchmark ({calls[-1].get('model', '')}), {datetime.now():%Y-%m-%d %H:%M}", ""]
    lines += latency_section(calls) + cost_section(calls) + outcomes_section(calls)
    if args.twilio:
        lines += twilio_section(calls)

    report = "\n".join(lines)
    (RUNS / "report.md").write_text(report, encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")  # Windows consoles default to cp1252
    print(report)
    print(f"\nSaved to {RUNS / 'report.md'}")


if __name__ == "__main__":
    main()

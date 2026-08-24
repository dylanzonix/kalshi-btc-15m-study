#!/usr/bin/env python
"""How often does the market-SUMMARY object actually change?  Uses only the race
log (zero new API calls).  volume_fp is monotone, so its step times are exactly
the refresh times of Kalshi's application-level cache (the one advertised by the
x-kalshi-cache-hits header and invisible to CloudFront)."""
import collections
import glob
import json
import statistics

OUT = "/home/user/quant/data/kb_feedrace"
rsf = sorted(glob.glob(OUT + "/rest_*.jsonl"))[-1]
series = collections.defaultdict(list)          # (kind,ticker) -> (t1, vol, bid, ask, age)
for line in open(rsf):
    r = json.loads(line)
    if r["status"] != 200 or r["kind"] not in ("market_single", "markets_list"):
        continue
    b = r["body"] or {}
    tk = r["ticker"]
    m = b.get("market") if r["kind"] == "market_single" else next(
        (x for x in b.get("markets", []) if x["ticker"] == tk), None)
    if not m:
        continue
    try:
        series[(r["kind"], tk)].append(
            (r["t1"], float(m["volume_fp"]), m.get("yes_bid_dollars"),
             m.get("yes_ask_dollars"), r["h"].get("Age")))
    except Exception:
        pass

print("=== step times of volume_fp in the market-summary object ===")
for (kind, tk), v in sorted(series.items()):
    v.sort()
    if len(v) < 30:
        continue
    steps = [v[i][0] for i in range(1, len(v)) if v[i][1] != v[i - 1][1]]
    if len(steps) < 5:
        continue
    gaps = [b - a for a, b in zip(steps, steps[1:])]
    gaps = [g for g in gaps if g > 0.6]         # merge duplicate detections
    poll = statistics.median([v[i][0] - v[i - 1][0] for i in range(1, len(v))])
    phase = [s % 15 for s in steps]
    gs = sorted(gaps)
    print("  %-14s %-26s polls=%-5d poll_dt=%.2fs  steps=%-4d gap med=%.1fs p10=%.1f p90=%.1f"
          % (kind, tk[-12:], len(v), poll, len(steps),
             statistics.median(gs), gs[int(.1 * len(gs))], gs[int(.9 * len(gs))]))
    hist = collections.Counter(int(p) for p in phase)
    print("      step phase within a 15 s wall-clock block: %s"
          % sorted(hist.items(), key=lambda x: -x[1])[:6])

print("\n=== how long a given quote pair persists in the summary vs in the book ===")
for (kind, tk), v in sorted(series.items()):
    v.sort()
    if len(v) < 30:
        continue
    runs, cur = [], 1
    for i in range(1, len(v)):
        if (v[i][2], v[i][3]) == (v[i - 1][2], v[i - 1][3]):
            cur += 1
        else:
            runs.append(cur * (v[i][0] - v[i - 1][0]))
            cur = 1
    if runs:
        runs.sort()
        print("  %-14s %-26s n_runs=%-4d median hold=%.1fs p90=%.1fs"
              % (kind, tk[-12:], len(runs), statistics.median(runs), runs[int(.9 * len(runs))]))

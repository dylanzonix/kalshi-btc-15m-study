#!/usr/bin/env python
"""Is there resting liquidity whose refresh cadence matches the ~10 s summary cache
(i.e. quoters driven by the stale /markets object) rather than the 1 s heartbeat?

Two views, both from orderbook_delta only (zero API calls):
  (a) the size distribution of deltas — round sizes identify algorithmic quoters;
  (b) for each price level, the gaps between consecutive updates at that level.
"""
import collections
import glob
import json
import statistics

OUT = "/home/user/quant/data/kb_feedrace"
wsf = sorted(glob.glob(OUT + "/ws_*.jsonl"))[-1]

sizes = collections.Counter()
lvl_last = {}
gaps = collections.defaultdict(list)
n = 0
for line in open(wsf):
    try:
        r = json.loads(line)
    except Exception:
        continue
    if "m" not in r:
        continue
    m = r["m"]
    if m.get("type") != "orderbook_delta":
        continue
    msg = m["msg"]
    ts = msg.get("ts_ms")
    if not ts:
        continue
    n += 1
    d = abs(float(msg["delta_fp"]))
    sizes[round(d, 2)] += 1
    key = (msg["market_ticker"], msg["side"], msg["price_dollars"])
    if key in lvl_last:
        g = (ts - lvl_last[key]) / 1000.0
        if 0 < g < 120:
            gaps["all"].append(g)
            if d >= 500:
                gaps["big"].append(g)
    lvl_last[key] = ts

print("orderbook_delta count:", n)
print("\n=== most common absolute delta sizes (contracts) ===")
tot = sum(sizes.values())
for s, c in sizes.most_common(18):
    print("  %12.2f  %7d  %5.2f%%" % (s, c, 100.0 * c / tot))
rnd = sum(c for s, c in sizes.items() if abs(s - round(s)) < 1e-9 and s >= 100 and round(s) % 100 == 0)
print("  share of deltas that are an exact multiple of 100 contracts: %.1f%%" % (100.0 * rnd / tot))

print("\n=== gaps between consecutive updates AT THE SAME PRICE LEVEL (s) ===")
for lab in ("all", "big"):
    v = sorted(gaps[lab])
    if not v:
        continue
    print("  %-4s n=%-8d p10=%.2f med=%.2f p90=%.2f p99=%.2f"
          % (lab, len(v), v[int(.1 * len(v))], v[len(v) // 2], v[int(.9 * len(v))],
             v[int(.99 * len(v))]))
    h = collections.Counter()
    for g in v:
        h[round(g)] += 1
    e = len(v) / 120.0
    print("      density by whole second (relative to flat), 1..20 s:")
    print("      " + "  ".join("%ds:%.2f" % (s, h[s] / e) for s in range(1, 21) if h[s]))

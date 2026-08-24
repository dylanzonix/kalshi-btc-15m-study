#!/usr/bin/env python
"""Edge/PoP analysis: within each SIMULTANEOUS round, do different CloudFront
PoPs serve different snapshots of the same URL, and by how much?"""
import collections
import json
import statistics

OUT = "/home/user/quant/data/kb_feedrace"
rows = [json.loads(l) for l in open(OUT + "/edge.jsonl")]
rows = [r for r in rows if "t_fire" in r and "err" not in r and r.get("status") == 200]
print("parallel-round rows:", len(rows))

by = collections.defaultdict(list)
for r in rows:
    by[(r["t_fire"], r["kind"])].append(r)

print("\n=== /markets?tickers=  (CloudFront-cached, max-age=15) ===")
print("round | distinct snapshots served at the same instant | vol spread (contracts) | Age range | PoPs")
spreads, ndist, agerange = [], [], []
for (tf, kind), rs in sorted(by.items()):
    if kind != "markets_list":
        continue
    vols = {}
    for r in rs:
        if not r.get("top"):
            continue
        vols[r["cc"]] = float(r["top"][2])
    if not vols:
        continue
    ages = [int(r["h"]["Age"]) for r in rs if r["h"].get("Age") is not None]
    sp = max(vols.values()) - min(vols.values())
    nd = len(set(vols.values()))
    spreads.append(sp); ndist.append(nd)
    if ages:
        agerange.append(max(ages) - min(ages))
    pops = collections.Counter(r["h"].get("X-Amz-Cf-Pop") for r in rs)
    print("  %s | %d of %d regions | %10.0f | %s | %d PoPs"
          % (str(int(tf))[-4:], nd, len(vols), sp,
             ("%d-%d" % (min(ages), max(ages))) if ages else "-", len(pops)))
if spreads:
    print("\n  distinct snapshots per round: med=%.0f max=%d  (1 = every edge agreed)"
          % (statistics.median(ndist), max(ndist)))
    print("  volume spread across edges  : med=%.0f max=%.0f contracts"
          % (statistics.median(spreads), max(spreads)))
    print("  Age spread across edges     : med=%.0f max=%.0f s"
          % (statistics.median(agerange), max(agerange)) if agerange else "")

print("\n=== /markets/{t}/orderbook  (never cached) ===")
lat = collections.defaultdict(list)
for r in rows:
    if r["kind"] != "orderbook":
        continue
    lat[r["cc"]].append((r["t1"] - r["t0"]) * 1000)
for cc, v in sorted(lat.items(), key=lambda x: statistics.median(x[1])):
    v = sorted(v)
    print("  %-7s n=%-3d med_rtt=%6.0f ms  min=%6.0f" % (cc, len(v), statistics.median(v), v[0]))
pops = collections.Counter(r["h"].get("X-Amz-Cf-Pop") for r in rows if r["kind"] == "orderbook")
print("  PoPs seen:", dict(pops))
cachehit = collections.Counter(r["h"].get("X-Cache") for r in rows if r["kind"] == "orderbook")
print("  X-Cache  :", dict(cachehit))

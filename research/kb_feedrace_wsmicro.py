#!/usr/bin/env python
"""Intra-websocket asymmetry + a search for REST-poller cadence in the tape.

(1) ticker channel vs orderbook_delta channel: when the best bid/ask changes,
    which channel tells you first, and by how much?
(2) Do exchange-side event timestamps cluster on round sub-second boundaries?
    A population of REST pollers re-quoting on a fixed cadence would leave a
    periodic fingerprint in orderbook_delta ts_ms.
"""
import bisect
import collections
import glob
import json
import math
import statistics

OUT = "/home/user/quant/data/kb_feedrace"
wsf = sorted(glob.glob(OUT + "/ws_*.jsonl"))[-1]
print("ws:", wsf)

books = {}
best_hist = collections.defaultdict(list)      # ticker -> (ts_ms, recv_t, bid, ask)
tick_hist = collections.defaultdict(list)
delta_ts = collections.defaultdict(list)
trade_ts = collections.defaultdict(list)
lat_delta, lat_ticker, lat_trade = [], [], []


def px(s):
    return int(round(float(s) * 10000))


def sz(s):
    return int(round(float(s) * 100))


for line in open(wsf):
    try:
        r = json.loads(line)
    except Exception:
        continue
    if "m" not in r:
        continue
    t, m = r["t"], r["m"]
    ty, msg = m.get("type"), m.get("msg", {})
    if ty == "orderbook_snapshot":
        tk = msg["market_ticker"]
        b = {"yes": {}, "no": {}}
        for side in ("yes", "no"):
            for p, s in (msg.get(side + "_dollars_fp") or []):
                if sz(s):
                    b[side][px(p)] = sz(s)
        books[tk] = b
    elif ty == "orderbook_delta":
        tk = msg["market_ticker"]
        if tk not in books:
            continue
        b = books[tk]
        side, p, d = msg["side"], px(msg["price_dollars"]), sz(msg["delta_fp"])
        nv = b[side].get(p, 0) + d
        if nv <= 0:
            b[side].pop(p, None)
        else:
            b[side][p] = nv
        ts = msg.get("ts_ms")
        if ts:
            delta_ts[tk].append(ts)
            lat_delta.append((t * 1000) - ts)
        bid = max(b["yes"]) if b["yes"] else None
        ask = (10000 - max(b["no"])) if b["no"] else None
        h = best_hist[tk]
        if not h or (h[-1][2], h[-1][3]) != (bid, ask):
            h.append((ts, t, bid, ask))
    elif ty == "ticker":
        tk = msg.get("market_ticker")
        ts = msg.get("ts_ms")
        if ts:
            lat_ticker.append((t * 1000) - ts)
        tick_hist[tk].append((ts, t,
                              px(msg["yes_bid_dollars"]) if msg.get("yes_bid_dollars") else None,
                              px(msg["yes_ask_dollars"]) if msg.get("yes_ask_dollars") else None))
    elif ty == "trade":
        ts = msg.get("ts_ms")
        if ts:
            lat_trade.append((t * 1000) - ts)
            trade_ts[msg["market_ticker"]].append(ts)


def d(v, lab):
    v = sorted(v)
    if not v:
        print("  %-38s n=0" % lab); return
    print("  %-38s n=%-6d p10=%6.0f med=%6.0f mean=%7.1f p90=%6.0f p99=%7.0f"
          % (lab, len(v), v[int(.1 * len(v))], v[len(v) // 2], statistics.mean(v),
             v[int(.9 * len(v))], v[int(.99 * len(v))]))


print("\n=== 1. wire latency by channel (local_recv - exchange ts_ms, ms) ===")
print("    (a constant clock offset is common to all three, so compare them to each other)")
d(lat_delta, "orderbook_delta")
d(lat_ticker, "ticker")
d(lat_trade, "trade")

print("\n=== 2. ticker channel vs orderbook_delta for the SAME best-quote change ===")
lags = []
for tk, th in tick_hist.items():
    bh = best_hist.get(tk) or []
    if not bh:
        continue
    bts = [x[0] for x in bh if x[0]]
    brc = {x[0]: x[1] for x in bh if x[0]}
    for (ts, t, bid, ask) in th:
        # find the delta-derived state with the same (bid, ask) nearest in time
        cand = [x for x in bh if x[0] and (x[2], x[3]) == (bid, ask) and abs(x[0] - ts) < 5000]
        if not cand:
            continue
        c = min(cand, key=lambda x: abs(x[0] - ts))
        lags.append((t - c[1]) * 1000)
d(lags, "ticker recv - delta recv (ms)")
if lags:
    print("    ticker later than delta in %.1f%% of matched quote changes"
          % (100.0 * sum(1 for x in lags if x > 0) / len(lags)))

print("\n=== 3. periodicity of exchange event timestamps (REST-poller fingerprint) ===")
print("    chi-square uniformity of ts_ms mod P over 20 bins; big chi2 = clustering")
for name, tsmap in (("orderbook_delta", delta_ts), ("trade", trade_ts)):
    allts = [x for v in tsmap.values() for x in v]
    if len(allts) < 500:
        continue
    print("  %s  n=%d" % (name, len(allts)))
    for P in (1000, 2000, 5000, 10000, 15000, 60000):
        B = 20
        c = [0] * B
        for x in allts:
            c[int((x % P) * B // P)] += 1
        e = len(allts) / B
        chi2 = sum((x - e) ** 2 / e for x in c)
        # normalised: chi2/df, df=B-1
        peak = max(c) / e
        print("    mod %6d ms : chi2/df = %8.1f   peak/mean = %.3f" % (P, chi2 / (B - 1), peak))

print("\n=== 3b. periodicity with a VALID null (inter-arrival shuffle keeps burstiness) ===")
import random
random.seed(7)
for name, tsmap in (("orderbook_delta", delta_ts), ("trade", trade_ts)):
    allts = sorted(x for v in tsmap.values() for x in v)
    if len(allts) < 500:
        continue
    gaps = [b - a for a, b in zip(allts, allts[1:])]
    for P in (1000, 15000, 60000):
        B = 20

        def stat(seq):
            c = [0] * B
            for x in seq:
                c[int((x % P) * B // P)] += 1
            e = len(seq) / B
            return max(c) / e
        obs = stat(allts)
        sur = []
        for _ in range(200):
            g = gaps[:]
            random.shuffle(g)
            t = allts[0] + random.random() * P
            s = [t]
            for x in g:
                t += x
                s.append(t)
            sur.append(stat(s))
        sur.sort()
        pval = sum(1 for x in sur if x >= obs) / len(sur)
        print("  %-16s mod %6d ms : obs peak/mean=%.3f  null med=%.3f p95=%.3f  p=%.3f"
              % (name, P, obs, sur[100], sur[190], pval))

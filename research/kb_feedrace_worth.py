#!/usr/bin/env python
"""What is a 28 ms lead worth?  A lead only pays if the top of book changes inside it.
Measure, from the reconstructed WS book: the inter-arrival time of best-bid/best-ask
changes, and the probability that a randomly placed window of length L contains one."""
import bisect
import collections
import glob
import json
import statistics

OUT = "/home/user/quant/data/kb_feedrace"
wsf = sorted(glob.glob(OUT + "/ws_*.jsonl"))[-1]


def px(s):
    return int(round(float(s) * 10000))


def sz(s):
    return int(round(float(s) * 100))


books = {}
chg = collections.defaultdict(list)          # ticker -> ts_ms of top-of-book changes
last = {}
for line in open(wsf):
    try:
        r = json.loads(line)
    except Exception:
        continue
    if "m" not in r:
        continue
    m = r["m"]
    msg = m.get("msg", {})
    if m.get("type") == "orderbook_snapshot":
        b = {"yes": {}, "no": {}}
        for side in ("yes", "no"):
            for p, s in (msg.get(side + "_dollars_fp") or []):
                if sz(s):
                    b[side][px(p)] = sz(s)
        books[msg["market_ticker"]] = b
        last[msg["market_ticker"]] = None
    elif m.get("type") == "orderbook_delta":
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
        top = (max(b["yes"]) if b["yes"] else None,
               max(b["no"]) if b["no"] else None)
        if top != last.get(tk) and msg.get("ts_ms"):
            last[tk] = top
            chg[tk].append(msg["ts_ms"])

print("=== how often does the TOP OF BOOK actually move? ===")
allg = []
for tk in sorted(chg):
    v = chg[tk]
    if len(v) < 500:
        continue
    g = [b - a for a, b in zip(v, v[1:]) if b > a]
    allg += g
    g.sort()
    span = (v[-1] - v[0]) / 1000.0
    print("  %-26s changes=%-7d span=%.0fs rate=%.1f/s  gap med=%dms p10=%dms p90=%dms"
          % (tk[-12:], len(v), span, len(v) / span, g[len(g) // 2],
             g[int(.1 * len(g))], g[int(.9 * len(g))]))
allg.sort()
print("\n  pooled n=%d gaps: p10=%dms med=%dms mean=%.0fms p90=%dms"
      % (len(allg), allg[int(.1 * len(allg))], allg[len(allg) // 2],
         statistics.mean(allg), allg[int(.9 * len(allg))]))

print("\n=== P(top of book moves inside a window of length L) ===")
print("  (renewal estimate: E[#changes in L] = L * rate; P(>=1) from the empirical gaps)")
for tk in sorted(chg):
    v = chg[tk]
    if len(v) < 500:
        continue
    span = (v[-1] - v[0]) / 1000.0
    rate = len(v) / span
    out = []
    for L in (28, 55, 100, 250, 1000):
        # exact: fraction of the timeline covered by "a change occurs within L ms ahead"
        hit = sum(1 for a, b in zip(v, v[1:]) if (b - a) <= L)
        out.append("L=%4dms P=%.3f" % (L, hit / max(1, len(v) - 1)))
    print("  %-26s rate=%.1f/s  %s" % (tk[-12:], rate, "  ".join(out)))

print("\n=== and how big is the move when it happens? ===")
# distribution of |change in best yes bid| in cents at each top-of-book change
books = {}
last = {}
mv = []
for line in open(wsf):
    try:
        r = json.loads(line)
    except Exception:
        continue
    if "m" not in r:
        continue
    m = r["m"]
    msg = m.get("msg", {})
    if m.get("type") == "orderbook_snapshot":
        b = {"yes": {}, "no": {}}
        for side in ("yes", "no"):
            for p, s in (msg.get(side + "_dollars_fp") or []):
                if sz(s):
                    b[side][px(p)] = sz(s)
        books[msg["market_ticker"]] = b
        last[msg["market_ticker"]] = None
    elif m.get("type") == "orderbook_delta":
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
        bid = max(b["yes"]) if b["yes"] else None
        if bid is not None and last.get(tk) is not None and bid != last[tk]:
            mv.append(abs(bid - last[tk]) / 100.0)
        if bid is not None:
            last[tk] = bid
mv.sort()
if mv:
    print("  |change in best yes bid| when it moves: n=%d med=%.2fc mean=%.2fc p90=%.2fc p99=%.2fc"
          % (len(mv), mv[len(mv) // 2], statistics.mean(mv), mv[int(.9 * len(mv))],
             mv[int(.99 * len(mv))]))
    print("  share of moves that are >= 1 cent: %.1f%%"
          % (100.0 * sum(1 for x in mv if x >= 1) / len(mv)))

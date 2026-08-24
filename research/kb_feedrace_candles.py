#!/usr/bin/env python
"""Do the /candlesticks yes_bid / yes_ask OHLC series come from the LIVE book or
from the ~15 s-refreshed market summary?  Every KXBTC15M study in this repo that
used candle spreads depends on the answer.

Method: for a market whose whole life is inside our websocket capture, rebuild
the book from orderbook_delta and compute, for each minute, the true
open/high/low/close of the best yes bid and best yes ask.  Compare to the
candlestick endpoint's own yes_bid/yes_ask OHLC for the same minute.
"""
import bisect
import collections
import glob
import json
import statistics
import sys

sys.path.insert(0, "/home/user/quant/research")
import kb_feedrace as k                                          # noqa: E402

OUT = k.OUT
tk = sys.argv[1] if len(sys.argv) > 1 else None


def px(s):
    return int(round(float(s) * 10000))


def sz(s):
    return int(round(float(s) * 100))


wsf = sorted(glob.glob(OUT + "/ws_*.jsonl"))[-1]
books, hist = {}, collections.defaultdict(list)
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
        b = {"yes": {}, "no": {}}
        for side in ("yes", "no"):
            for p, s in (msg.get(side + "_dollars_fp") or []):
                if sz(s):
                    b[side][px(p)] = sz(s)
        books[msg["market_ticker"]] = b
        hist[msg["market_ticker"]].append((msg.get("ts_ms") or int(t * 1000),
                                           max(b["yes"]) if b["yes"] else None,
                                           (10000 - max(b["no"])) if b["no"] else None))
    elif ty == "orderbook_delta":
        mt = msg["market_ticker"]
        if mt not in books:
            continue
        b = books[mt]
        side, p, d = msg["side"], px(msg["price_dollars"]), sz(msg["delta_fp"])
        nv = b[side].get(p, 0) + d
        if nv <= 0:
            b[side].pop(p, None)
        else:
            b[side][p] = nv
        hist[mt].append((msg.get("ts_ms") or int(t * 1000),
                         max(b["yes"]) if b["yes"] else None,
                         (10000 - max(b["no"])) if b["no"] else None))

if tk is None:
    tk = max(hist, key=lambda x: len(hist[x]))
print("market:", tk, "book updates:", len(hist[tk]))
h = hist[tk]
t0, t1 = h[0][0] // 1000, h[-1][0] // 1000
print("ws covers %d..%d (%d s)" % (t0, t1, t1 - t0))

r = k.rest_get("/series/KXBTC15M/markets/%s/candlesticks" % tk,
               {"start_ts": t0 - 120, "end_ts": t1 + 120, "period_interval": 1})
print("candles status", r["status"], "headers", json.dumps(r["headers"]))
cs = (r["body"] or {}).get("candlesticks", [])
print("candles:", len(cs))
if cs:
    print("sample candle:", json.dumps(cs[len(cs) // 2])[:600])

by_min = collections.defaultdict(list)
for (ts, bid, ask) in h:
    by_min[ts // 60000].append((ts, bid, ask))

rows = []
for c in cs:
    mn = c["end_period_ts"] // 60
    seg = by_min.get(mn - 1) or by_min.get(mn)
    if not seg:
        continue
    bids = [x[1] for x in seg if x[1] is not None]
    asks = [x[2] for x in seg if x[2] is not None]
    if not bids or not asks:
        continue
    yb = c.get("yes_bid") or {}
    ya = c.get("yes_ask") or {}

    def g(d, kk):
        v = d.get(kk + "_dollars")
        return px(v) if v is not None else (d.get(kk) * 100 if d.get(kk) is not None else None)
    rows.append({
        "min": mn,
        "true_bid_close": bids[-1], "cs_bid_close": g(yb, "close"),
        "true_bid_high": max(bids), "cs_bid_high": g(yb, "high"),
        "true_bid_low": min(bids), "cs_bid_low": g(yb, "low"),
        "true_ask_close": asks[-1], "cs_ask_close": g(ya, "close"),
    })

print("\nminute-by-minute: true book (from orderbook_delta) vs candlestick fields, cents")
print(" min  | true bid c/h/l | cand bid c/h/l | dclose")
dc = []
for x in rows:
    if x["cs_bid_close"] is None:
        continue
    d = (x["cs_bid_close"] - x["true_bid_close"]) / 100.0
    dc.append(abs(d))
    print("  %5d | %5.1f %5.1f %5.1f | %5.1f %5.1f %5.1f | %+5.1f"
          % (x["min"] % 100000, x["true_bid_close"] / 100, x["true_bid_high"] / 100,
             x["true_bid_low"] / 100,
             x["cs_bid_close"] / 100,
             (x["cs_bid_high"] or 0) / 100, (x["cs_bid_low"] or 0) / 100, d))
if dc:
    dc.sort()
    print("\n|candle yes_bid close - true book bid at minute end|, cents:")
    print("  n=%d med=%.2f mean=%.2f p90=%.2f max=%.2f  frac>=1c=%.0f%%"
          % (len(dc), statistics.median(dc), statistics.mean(dc),
             dc[int(.9 * len(dc))], dc[-1], 100.0 * sum(1 for x in dc if x >= 1) / len(dc)))
    hi = [x for x in rows if x["cs_bid_high"] is not None]
    envelope = sum(1 for x in hi if x["cs_bid_high"] <= x["true_bid_high"]
                   and x["cs_bid_low"] >= x["true_bid_low"])
    print("  candle [low,high] inside the true book's [low,high]: %d/%d minutes"
          % (envelope, len(hi)))

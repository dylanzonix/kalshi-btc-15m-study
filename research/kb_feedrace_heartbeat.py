#!/usr/bin/env python
"""Is the 1 s heartbeat a PRICE event or just size churn?  For each 50 ms phase bin of
the wall-clock second, measure (a) update intensity, (b) total absolute displacement of
the best yes bid, (c) mean |displacement| per update.  A tradeable window needs (b)."""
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


B, P = 20, 1000
books, last = {}, {}
cnt = [0] * B          # deltas per bin
disp = [0.0] * B       # summed |change in best yes bid| (cents) per bin
nmv = [0] * B          # number of best-bid changes per bin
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
        ts = msg.get("ts_ms")
        if tk not in books or not ts:
            continue
        b = books[tk]
        side, p, d = msg["side"], px(msg["price_dollars"]), sz(msg["delta_fp"])
        nv = b[side].get(p, 0) + d
        if nv <= 0:
            b[side].pop(p, None)
        else:
            b[side][p] = nv
        i = int((ts % P) * B // P)
        cnt[i] += 1
        bid = max(b["yes"]) if b["yes"] else None
        if bid is not None and last.get(tk) is not None and bid != last[tk]:
            disp[i] += abs(bid - last[tk]) / 100.0
            nmv[i] += 1
        if bid is not None:
            last[tk] = bid

ec, ed, en = sum(cnt) / B, sum(disp) / B, sum(nmv) / B
print("phase within the wall-clock second: update intensity vs PRICE displacement")
print("  bin     ms      updates  upd/mean   bid-moves  mv/mean   |disp| c  disp/mean  c/move")
for i in range(B):
    print("  %2d  %4d-%4d  %9d   %6.3f   %9d   %6.3f   %8.1f   %6.3f   %.3f"
          % (i, i * 50, (i + 1) * 50, cnt[i], cnt[i] / ec, nmv[i], nmv[i] / en,
             disp[i], disp[i] / ed, disp[i] / max(1, nmv[i])))
head = sum(disp[:2]) / (2 * ed)
print("\n  first 100 ms of the second: %.1f%% of average update intensity, "
      "%.1f%% of average PRICE displacement" % (100 * sum(cnt[:2]) / (2 * ec), 100 * head))

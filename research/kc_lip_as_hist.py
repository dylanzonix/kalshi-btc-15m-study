#!/usr/bin/env python
"""kc-lip — adverse-selection on the HISTORICAL commodity sample (candles+trades).

Strategy (mirrors findings/kalshi-flb-maker.md honesty): at the market's first
traded minute, rest my_size as a YES bid at the opening yes_bid and my_size as a
NO bid at the opening no_bid (== opening yes_ask). Hold to settlement, mark out.

Fill model per print (taker hitting a resting bid, taker_book_side=='bid'):
  * taker_side=='no'  -> a sale into the YES bid ladder at yes_price yq:
       yq <  my_yes_p : swept through -> fill remaining my_size in full
       yq == my_yes_p : pro-rata behind displayed depth D: += sz*my/(my+D)
  * taker_side=='yes' -> a sale into the NO bid ladder at no_price nq (symmetric).
Maker fee 0. pnl_c = fillY*(100*res - my_yes_p) + fillN*(100*(1-res) - my_no_p).

D (queue ahead) taken per series from live-recorded top-of-book median.
Reports fill-PnL distribution — the adverse-selection cost of resting the LIP
quote — with market-clustered mean and split-half.
"""
import glob
import json
import sys
from collections import defaultdict

Q = "/home/user/quant"
# per-series median top-of-book depth from live books (kc_lip_sim chars)
D_SERIES = {"KXGOLD15M": 160, "KXSILVER15M": 280, "KXWTI15M": 200}


def load_hist():
    recs = []
    for f in sorted(glob.glob(Q + "/data/lip-books/hist/*.json")):
        try:
            recs.append(json.load(open(f)))
        except Exception:
            pass
    return recs


def opening_bbo(candles):
    """First candle with a two-sided quote -> (yes_bid_c, yes_ask_c)."""
    for c in candles:
        yb = c.get("yes_bid", {})
        ya = c.get("yes_ask", {})
        try:
            b = int(round(float(yb["open_dollars"]) * 100))
            a = int(round(float(ya["open_dollars"]) * 100))
        except Exception:
            continue
        if 0 < b < a < 100:
            return b, a
    return None, None


def _close_epoch(rec):
    import datetime as dt
    return dt.datetime.fromisoformat(rec["close_time"].replace("Z", "+00:00")).timestamp()


def sim_market(rec, my_size, tick, cancel_s=0):
    res = 1 if rec["result"] == "yes" else 0
    b, a = opening_bbo(rec.get("candles", []))
    if b is None:
        return None
    my_yes_p = b - tick               # my YES bid
    my_no_p = (100 - a) - tick        # my NO bid (== offer yes at a+tick)
    if my_yes_p <= 0 or my_no_p <= 0:
        return None
    D = D_SERIES.get(rec["series"], 200)
    close_ep = _close_epoch(rec)
    import datetime as dt
    fy = fn = 0.0
    for t in rec.get("trades", []):
        if t.get("taker_book_side") != "bid":
            continue
        if cancel_s:
            try:
                tep = dt.datetime.fromisoformat(
                    t["created_time"].replace("Z", "+00:00")).timestamp()
                if close_ep - tep < cancel_s:      # inside cancel window -> not resting
                    continue
            except Exception:
                pass
        try:
            yq = int(round(float(t["yes_price_dollars"]) * 100))
            nq = int(round(float(t["no_price_dollars"]) * 100))
            sz = float(t["count_fp"])
        except Exception:
            continue
        if t.get("taker_side") == "no":          # sale into YES bids
            if yq < my_yes_p and fy < my_size:
                fy = my_size
            elif yq == my_yes_p and fy < my_size:
                fy = min(my_size, fy + sz * my_size / (my_size + D))
        elif t.get("taker_side") == "yes":       # sale into NO bids
            if nq < my_no_p and fn < my_size:
                fn = my_size
            elif nq == my_no_p and fn < my_size:
                fn = min(my_size, fn + sz * my_size / (my_size + D))
    pnl_c = fy * (100 * res - my_yes_p) + fn * (100 * (1 - res) - my_no_p)
    return {"series": rec["series"], "ticker": rec["ticker"],
            "close": rec["close_time"], "res": res,
            "pnl_c": pnl_c, "fy": fy, "fn": fn, "my_yes_p": my_yes_p,
            "my_no_p": my_no_p}


def main():
    my_size = float(sys.argv[1]) if len(sys.argv) > 1 else 300.0
    tick = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    cancel_s = int(sys.argv[3]) if len(sys.argv) > 3 else 0
    recs = load_hist()
    rows = [r for r in (sim_market(x, my_size, tick, cancel_s) for x in recs) if r]
    print("=== HIST adverse-selection: my_size=%.0f tick=%d cancel=%ds, n=%d markets ===" %
          (my_size, tick, cancel_s, len(rows)))
    import statistics as st
    by = defaultdict(list)
    for r in rows:
        by[r["series"]].append(r)
    allpnl = []
    for s, rs in sorted(by.items()):
        pnl = [r["pnl_c"] / 100.0 for r in rs]        # $ per market
        fills = [r["fy"] + r["fn"] for r in rs]
        winfrac = sum(1 for r in rs if r["pnl_c"] > 0) / len(rs)
        allpnl += pnl
        # per-contract: pnl_c / contracts filled
        totc = sum(fills)
        totpnl_c = sum(r["pnl_c"] for r in rs)
        perct = totpnl_c / totc if totc else 0
        print("\n%-12s n=%d  fillPnL/mkt: mean=$%.2f med=$%.2f std=$%.1f  "
              "avg contracts filled/mkt=%.0f  P&L/contract=%.3fc  win%%=%.0f" %
              (s, len(rs), st.mean(pnl), st.median(pnl), st.pstdev(pnl),
               st.mean(fills), perct, 100 * winfrac))
        # worst markets
        rs_sorted = sorted(rs, key=lambda r: r["pnl_c"])
        for r in rs_sorted[:2]:
            print("     worst: %s res=%d fy=%.0f fn=%.0f pnl=$%.2f (yesbid=%d nobid=%d)"
                  % (r["ticker"][-8:], r["res"], r["fy"], r["fn"],
                     r["pnl_c"] / 100, r["my_yes_p"], r["my_no_p"]))
    import math
    n = len(allpnl)
    mean = st.mean(allpnl)
    se = st.pstdev(allpnl) / math.sqrt(n)
    frac_loss = sum(1 for x in allpnl if x < 0) / n
    print("\nPOOLED fillPnL/market: mean=$%.3f median=$%.3f std=$%.1f "
          "t=%.2f frac_losing=%.0f%% n=%d" %
          (mean, st.median(allpnl), st.pstdev(allpnl), mean / se,
           100 * frac_loss, n))
    perct_all = sum(r["pnl_c"] for r in rows) / sum(r["fy"] + r["fn"] for r in rows)
    print("POOLED P&L per contract: %.3fc  (LIP pays ~%.2fc/ct at 300lots capturing 30%% of $20)"
          % (perct_all, 0.30 * 20 * 100 / 300))
    # split-half by time
    rows.sort(key=lambda r: r["close"])
    h = len(rows) // 2
    h1 = [r["pnl_c"] / 100 for r in rows[:h]]
    h2 = [r["pnl_c"] / 100 for r in rows[h:]]
    print("split-half: H1 mean=$%.3f (n=%d)  H2 mean=$%.3f (n=%d)" %
          (st.mean(h1), len(h1), st.mean(h2), len(h2)))


if __name__ == "__main__":
    main()

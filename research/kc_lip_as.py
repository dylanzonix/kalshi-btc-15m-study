#!/usr/bin/env python
"""kc-lip — adverse-selection + NET economics of the LIP quoter (findings/kc-lip).

Combines the LIP payout (kc_lip_sim) with an HONEST fill/adverse-selection sim on
the recorded commodity tape+book, and nets them.

Strategy simulated: rest my_size on EACH side (a YES bid and a NO bid) at
(best_bid - tick) cents, from the first observed book snapshot, held to close.
This is the quote that earns the LIP score. We measure what it costs.

Fill model (same honesty as findings/kalshi-flb-maker.md):
  * My YES bid at price p (cents). A tape print with taker SELLING yes
    (taker_book_side == 'bid') at yes_price q:
      - q < p  : the book traded THROUGH my level -> I fill in FULL (my order was
                 more aggressive than the print; the sweep takes me out).
      - q == p : I share the level pro-rata behind the displayed depth D at p:
                 fill = print_size * my_size/(my_size + D), capped at my_size.
  * Symmetric for my NO bid (taker selling no == buying yes at high yes price).
  * Each contract filled on YES bid at p: pnl_cents = 100*result_yes - p.
    Each on NO bid at pn (no-price): pnl_cents = 100*(1-result_yes) - pn.
  * Maker fee = 0 (verified). Mark to settlement (result from the API).

NET per market = LIP_payout($) + fill_pnl($) . (carry/hedge handled in writeup.)

Usage: kc_lip_as.py [my_size] [tick]
"""
import glob
import json
import sys
import time
import zlib
from collections import defaultdict

sys.path.insert(0, "research")
from kc_lip_sim import read_gz_tolerant, load_books, group_by_market, simulate_market

Q = "/home/user/quant"


def load_tape(pattern):
    """Return dict ticker -> list of prints (dicts) time-sorted."""
    tp = defaultdict(list)
    for f in sorted(glob.glob(pattern)):
        for r in read_gz_tolerant(f):
            tk = r.get("ticker")
            for t in r.get("d", []):
                tp[tk].append(t)
    for tk in tp:
        tp[tk].sort(key=lambda x: x.get("created_time", ""))
        # dedupe by trade_id
        seen = set()
        uniq = []
        for t in tp[tk]:
            i = t.get("trade_id")
            if i not in seen:
                seen.add(i)
                uniq.append(t)
        tp[tk] = uniq
    return tp


def result_map():
    """ticker -> result_yes(1/0) from settled markets API."""
    sys.path.insert(0, "research")
    from kalshi_client import KalshiClient
    c = KalshiClient()
    out = {}
    for s in ["KXGOLD15M", "KXWTI15M", "KXSILVER15M"]:
        try:
            r = c.get("/markets", {"series_ticker": s, "status": "settled",
                                   "limit": 500})
        except Exception:
            continue
        for m in r.get("markets", []):
            res = m.get("result")
            if res in ("yes", "no"):
                out[m["ticker"]] = 1 if res == "yes" else 0
        time.sleep(0.4)
    return out


def best_bid(ladder):
    return max((p for p, _ in ladder), default=None)


def depth_at(ladder, price):
    return sum(s for p, s in ladder if p == price)


def sim_fills(open_yes, open_no, prints, my_size, tick, result_yes):
    """Returns (pnl_cents, filled_yes, filled_no)."""
    by = best_bid(open_yes)
    bn = best_bid(open_no)
    if by is None or bn is None:
        return (0.0, 0.0, 0.0)
    my_yes_p = by - tick
    my_no_p = bn - tick
    d_yes = depth_at(open_yes, my_yes_p)   # displayed depth ahead at my level
    d_no = depth_at(open_no, my_no_p)
    fill_yes = 0.0
    fill_no = 0.0
    for t in prints:
        try:
            yq = int(round(float(t["yes_price_dollars"]) * 100))
            nq = int(round(float(t["no_price_dollars"]) * 100))
            sz = float(t["count_fp"])
        except Exception:
            continue
        book_side = t.get("taker_book_side")   # side of book that was hit
        # taker sold YES -> hit a YES bid at yq
        if book_side == "bid" and t.get("taker_side") == "no":
            # this is a sale into the yes bid ladder at price yq
            if yq < my_yes_p and fill_yes < my_size:
                fill_yes = my_size                      # swept through
            elif yq == my_yes_p and fill_yes < my_size:
                share = sz * my_size / (my_size + d_yes)
                fill_yes = min(my_size, fill_yes + share)
        # taker sold NO -> hit a NO bid at nq (== taker bought yes)
        if book_side == "bid" and t.get("taker_side") == "yes":
            if nq < my_no_p and fill_no < my_size:
                fill_no = my_size
            elif nq == my_no_p and fill_no < my_size:
                share = sz * my_size / (my_size + d_no)
                fill_no = min(my_size, fill_no + share)
    pnl = fill_yes * (100 * result_yes - my_yes_p) + \
          fill_no * (100 * (1 - result_yes) - my_no_p)
    return (pnl, fill_yes, fill_no)


def main():
    my_size = float(sys.argv[1]) if len(sys.argv) > 1 else 300.0
    tick = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    books = load_books(Q + "/data/lip-books/*/book_*.jsonl.gz")
    mkts = group_by_market(books)
    tape = load_tape(Q + "/data/lip-books/*/trades_*.jsonl.gz")
    # book first-snapshot per market for placement
    first_book = {}
    for t, series, ticker, close_ts, yl, nl in books:
        if ticker not in first_book:
            first_book[ticker] = (yl, nl)
    res = result_map()

    print("=== NET LIP economics: my_size=%.0f tick=%d ===" % (my_size, tick))
    print("markets with settlement known:", sum(1 for tk in first_book if tk in res))
    rows = []
    for (series, ticker), snaps in sorted(mkts.items()):
        if ticker not in res:
            continue
        if len(snaps) < 3:
            continue
        pay = simulate_market(snaps, my_size, tick)
        payout = pay["payout"] if pay else 0.0
        oy, on = first_book.get(ticker, ([], []))
        prints = tape.get(ticker, [])
        pnl_c, fy, fn = sim_fills(oy, on, prints, my_size, tick, res[ticker])
        pnl_usd = pnl_c / 100.0
        net = payout + pnl_usd
        rows.append((series, ticker, payout, pnl_usd, net, fy, fn, res[ticker]))
    if not rows:
        print("no settled markets recorded yet")
        return
    print("\n%-12s %-9s %7s %8s %8s %7s %7s res" %
          ("series", "ticker", "LIP$", "fillPnL$", "net$", "fillY", "fillN"))
    for series, ticker, pay, pnl, net, fy, fn, ry in rows:
        print("%-12s %-9s %7.2f %8.2f %8.2f %7.0f %7.0f %d" %
              (series, ticker[-8:], pay, pnl, net, fy, fn, ry))
    import statistics as st
    for lbl, idx in [("LIP payout", 2), ("fill PnL", 3), ("NET", 4)]:
        vals = [r[idx] for r in rows]
        print("%-12s: mean=$%.3f median=$%.3f sum=$%.2f (n=%d)" %
              (lbl, st.mean(vals), st.median(vals), sum(vals), len(vals)))


if __name__ == "__main__":
    main()

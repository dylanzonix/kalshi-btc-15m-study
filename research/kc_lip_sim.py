#!/usr/bin/env python
"""kc-lip — Liquidity Incentive Program payout simulator (findings/kc-lip).

Simulates the LIP payout EXACTLY as filed (Kalshi help-center + CFTC 2025-09-08)
against RECORDED order books from data/lip-books/ (commodity 15M) and, as a
structural analogue, KXBTC15M books.

VERIFIED MECHANICS (help.kalshi.com/en/articles/13823851; CFTC filing):
  * Snapshot once per second, random instant in the second.
  * Per side, Reference Price = walking DOWN from best bid, first level where
    cumulative resting size reaches ONE FIFTH of Target Size (target/5).
  * A side qualifies only if its total resting size >= Target Size; else no
    order on that side scores this snapshot.
  * raw score(order) = size * DF^(ticks below Reference)  (>=ref -> DF^0 = 1).
  * Normalize within a side: your_share_side = sum(your raw)/sum(all raw).
  * snapshot score q = share_yes_side + share_no_side  (in [0,2]).
  * Payout = (Sigma_s your q_s / Sigma_s total Q_s) * Reward * (nonexcl/total),
    rounded down to the cent, min $1 to be paid.
    total Q_s = number of qualifying sides that snapshot (1 or 2).
  NOTE for our binary up/down market: a "bid on NO" == an "ask on YES". The
  book's `yes_dollars` ladder is YES bids; `no_dollars` ladder is NO bids
  (== YES asks). Both are bid ladders in LIP terms, one per side.

We do NOT get to see other LPs minus ourselves — the recorded book already
INCLUDES all resting LPs (the DLP/retail). So "add my order" = we join an
already-competitive book, which is the honest, conservative accounting: our
share is dituted by whoever is already there.

Usage:
  kc_lip_sim.py chars                 # book-depth characterization
  kc_lip_sim.py payout [my_size] [tick]  # payout sim, my order at tick below best
"""
import glob
import json
import sys
import zlib
from collections import defaultdict

Q = "/home/user/quant"
TARGET = 300.0
DF = 0.50            # discount_factor_bps 5000
REWARD = 20.0        # $ per 15-min market (period_reward 200000 centicents)
TICK = 0.01          # 1c; commodity 15M are tapered but treat penny grid for scoring


def read_gz_tolerant(path):
    data = open(path, "rb").read()
    out = b""
    try:
        out = zlib.decompressobj(47).decompress(data)
    except Exception:
        pass
    recs = []
    for ln in out.decode("utf-8", "ignore").splitlines():
        ln = ln.strip()
        if ln:
            try:
                recs.append(json.loads(ln))
            except ValueError:
                pass
    return recs


def load_books(pattern):
    """Return list of (t_ms, series, ticker, close_ts, yes_ladder, no_ladder)
    where each ladder = list of (price_cents:int, size:float) sorted by price."""
    out = []
    for f in sorted(glob.glob(pattern)):
        for r in read_gz_tolerant(f):
            d = r.get("d", {})
            ob = d.get("orderbook_fp") or d.get("orderbook") or d
            yl = ob.get("yes_dollars") or ob.get("yes") or []
            nl = ob.get("no_dollars") or ob.get("no") or []
            def conv(lad):
                out2 = []
                for px, sz in lad:
                    try:
                        out2.append((int(round(float(px) * 100)), float(sz)))
                    except Exception:
                        pass
                out2.sort()
                return out2
            out.append((r.get("t"), r.get("series"), r.get("ticker"),
                        r.get("close_ts"), conv(yl), conv(nl)))
    return out


def side_reference_and_scores(ladder, target, df, extra=None):
    """ladder: [(price_c, size)] ascending. Best bid = highest price.
    extra: optional (price_c, size) MY order added to the side.
    Returns (qualifies, total_raw, my_raw). Reference = walking down from best
    bid, first level where cumulative size >= target/5."""
    book = defaultdict(float)
    for p, s in ladder:
        book[p] += s
    if extra is not None:
        book[extra[0]] += extra[1]
    if not book:
        return (False, 0.0, 0.0)
    prices = sorted(book.keys(), reverse=True)   # best bid first (highest)
    total_size = sum(book.values())
    if total_size < target:
        return (False, 0.0, 0.0)
    # reference: walk down until cumulative >= target/5
    need = target / 5.0
    cum = 0.0
    ref = prices[0]
    for p in prices:
        cum += book[p]
        if cum >= need:
            ref = p
            break
    # raw scores: orders at price >= ref get DF^0=1; below ref DF^(ticks below)
    total_raw = 0.0
    my_raw = 0.0
    for p in prices:
        ticks_below = max(0, (ref - p))   # price in cents, 1c ticks
        mult = df ** ticks_below
        total_raw += book[p] * mult
        if extra is not None and p == extra[0]:
            my_raw += extra[1] * mult
    return (True, total_raw, my_raw)


def simulate_market(snaps, my_size, my_tick, target=TARGET, df=DF, reward=REWARD):
    """snaps: list of (yes_ladder, no_ladder) for ONE market, in time order.
    my order: my_size resting at (best_bid - my_tick) on EACH side.
    Returns dict with payout and diagnostics."""
    n_total = len(snaps)
    if n_total == 0:
        return None
    sum_my_q = 0.0
    sum_tot_Q = 0.0
    n_nonexcl = 0
    n_yes_qual = n_no_qual = 0
    my_present_snaps = 0
    for yl, nl in snaps:
        q_my = 0.0
        Q_tot = 0.0
        side_qual = False
        for ladder in (yl, nl):
            if ladder:
                best = max(p for p, _ in ladder)
            else:
                # no existing book; my order sets the best bid
                best = None
            if best is None:
                # place my order at a nominal price; without a book we still can
                # rest, but reference walk needs a price. Use 50c placeholder.
                my_px = 50 - my_tick
            else:
                my_px = best - my_tick
            qual, tot_raw, my_raw = side_reference_and_scores(
                ladder, target, df, extra=(my_px, my_size))
            if qual:
                side_qual = True
                Q_tot += 1.0
                if tot_raw > 0:
                    q_my += my_raw / tot_raw
        if side_qual:
            n_nonexcl += 1
            sum_my_q += q_my
            sum_tot_Q += Q_tot
            if q_my > 0:
                my_present_snaps += 1
    if sum_tot_Q <= 0:
        return {"payout": 0.0, "n_total": n_total, "n_nonexcl": n_nonexcl,
                "my_share": 0.0}
    my_time_score = sum_my_q / sum_tot_Q
    payout = my_time_score * reward * (n_nonexcl / n_total)
    payout = int(payout * 100) / 100.0    # round down to cent
    return {"payout": payout, "n_total": n_total, "n_nonexcl": n_nonexcl,
            "my_share": my_time_score, "avg_my_q": sum_my_q / max(1, n_nonexcl),
            "frac_nonexcl": n_nonexcl / n_total}


def group_by_market(books):
    g = defaultdict(list)
    for t, series, ticker, close_ts, yl, nl in books:
        g[(series, ticker)].append((t, yl, nl))
    out = {}
    for k, v in g.items():
        v.sort(key=lambda x: x[0])
        out[k] = [(yl, nl) for _, yl, nl in v]
    return out


def cmd_chars():
    books = load_books(Q + "/data/lip-books/*/book_*.jsonl.gz")
    print("total book snapshots:", len(books))
    by_series = defaultdict(list)
    for t, series, ticker, close_ts, yl, nl in books:
        ys = sum(s for _, s in yl)
        ns = sum(s for _, s in nl)
        by_series[series].append((len(yl), ys, len(nl), ns))
    import statistics as st
    for s, rows in sorted(by_series.items()):
        yss = [r[1] for r in rows]
        nss = [r[3] for r in rows]
        yq = sum(1 for r in rows if r[1] >= TARGET) / len(rows)
        nq = sum(1 for r in rows if r[3] >= TARGET) / len(rows)
        bothq = sum(1 for r in rows if r[1] >= TARGET and r[3] >= TARGET) / len(rows)
        print("\n%-12s snaps=%d" % (s, len(rows)))
        print("  YES-side size: med=%.0f mean=%.0f  >=300 in %.0f%% of snaps"
              % (st.median(yss), st.mean(yss), 100 * yq))
        print("  NO-side  size: med=%.0f mean=%.0f  >=300 in %.0f%% of snaps"
              % (st.median(nss), st.mean(nss), 100 * nq))
        print("  BOTH sides >=300 (snapshot fully qualifies): %.0f%%" % (100 * bothq))


def cmd_payout(my_size, my_tick):
    for pat, label in [(Q + "/data/lip-books/*/book_*.jsonl.gz", "COMMODITY")]:
        books = load_books(pat)
        mkts = group_by_market(books)
        print("\n=== %s: my_size=%.0f tick=%d ===" % (label, my_size, my_tick))
        print("markets:", len(mkts))
        tot_payout = 0.0
        rows = []
        for (series, ticker), snaps in sorted(mkts.items()):
            if len(snaps) < 5:
                continue
            r = simulate_market(snaps, my_size, my_tick)
            if r:
                rows.append((series, ticker, r))
                tot_payout += r["payout"]
        for series, ticker, r in rows:
            print("  %-12s %s payout=$%.2f share=%.3f nonexcl=%.0f%% snaps=%d"
                  % (series, ticker[-8:], r["payout"], r["my_share"],
                     100 * r.get("frac_nonexcl", 0), r["n_total"]))
        if rows:
            print("  mean payout/market: $%.3f  (n=%d)" %
                  (tot_payout / len(rows), len(rows)))


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "chars"
    if cmd == "chars":
        cmd_chars()
    elif cmd == "payout":
        ms = float(sys.argv[2]) if len(sys.argv) > 2 else 300.0
        tk = int(sys.argv[3]) if len(sys.argv) > 3 else 0
        cmd_payout(ms, tk)

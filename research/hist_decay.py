"""Extend the flagship's decay curve over the full 257-day history.

findings/DECAY-VERIFIED.md established, on the 70-day live corpus, that the
11-17c maker edge ran ~+2c/ct for eight weeks then went to zero/negative, with
volatility ruled out as the cause. That leaves the decisive question open: did
the edge exist at all before mid-June, and does its size track how liquid the
market was?

This computes the same statistic on the historical tapes (Dec-2025 onward).
Historical field names differ from live: yes_price_dollars / no_price_dollars
are dollar strings, count_fp is a fixed-point string.
"""
import datetime
import glob
import gzip
import json
import os
import sys
from collections import defaultdict

ROOT = os.path.join(os.path.dirname(__file__), "..")
HIST = os.path.join(ROOT, "data", "kalshi_corpus", "hist")
TAPE = os.path.join(HIST, "trades")

LO, HI = 11.0, 17.0          # the flagship band, in cents
TAU_LO, TAU_HI = 240, 900    # seconds to close


def load_markets():
    out = {}
    with open(os.path.join(HIST, "hist_markets.jsonl")) as f:
        for ln in f:
            try:
                m = json.loads(ln)
            except Exception:
                continue
            r = m.get("result")
            ct = m.get("close_time")
            if r not in ("yes", "no") or not ct:
                continue
            dt = datetime.datetime.strptime(ct, "%Y-%m-%dT%H:%M:%SZ").replace(
                tzinfo=datetime.timezone.utc)
            out[m["ticker"]] = {
                "close": dt.timestamp(),
                "yes": r == "yes",
                "vol": float(m.get("volume") or 0),
                "day": dt.date(),
            }
    return out


def main():
    mk = load_markets()
    files = sorted(glob.glob(os.path.join(TAPE, "*.jsonl.gz")))
    print(f"markets with outcomes: {len(mk)}   tapes on disk: {len(files)}", file=sys.stderr)

    per_market = []      # (day, vol, contracts, pnl_cents, taker_wins)
    skipped = 0
    for i, fp in enumerate(files):
        t = os.path.basename(fp)[:-len(".jsonl.gz")]
        m = mk.get(t)
        if not m:
            skipped += 1
            continue
        n = pnl = wins = 0.0
        try:
            with gzip.open(fp, "rt") as f:
                for ln in f:
                    try:
                        x = json.loads(ln)
                    except Exception:
                        continue
                    side = x.get("taker_side")
                    px_s = x.get("yes_price_dollars") if side == "yes" else x.get("no_price_dollars")
                    if px_s is None:
                        continue
                    px = float(px_s) * 100.0            # cents
                    if px < LO or px > HI:
                        continue
                    ct_s = x.get("created_time")
                    if not ct_s:
                        continue
                    try:
                        ts = datetime.datetime.strptime(
                            ct_s[:19], "%Y-%m-%dT%H:%M:%S").replace(
                            tzinfo=datetime.timezone.utc).timestamp()
                    except Exception:
                        continue
                    tau = m["close"] - ts
                    if tau < TAU_LO or tau > TAU_HI:
                        continue
                    c = float(x.get("count_fp") or 0)
                    if c <= 0:
                        continue
                    taker_won = (m["yes"] if side == "yes" else (not m["yes"]))
                    n += c
                    pnl += c * (px - 100.0 * (1.0 if taker_won else 0.0))
                    wins += c if taker_won else 0.0
        except Exception:
            continue
        if n > 0:
            per_market.append((m["day"], m["vol"], n, pnl, wins))
        if (i + 1) % 3000 == 0:
            print(f"  processed {i+1}/{len(files)}", file=sys.stderr)

    print(f"markets with band activity: {len(per_market)}  (no-outcome tapes skipped: {skipped})",
          file=sys.stderr)

    # weekly aggregation
    wk = defaultdict(lambda: [0, 0.0, 0.0, 0.0])   # mkts, contracts, pnl, wins
    for day, vol, n, pnl, wins in per_market:
        k = day - datetime.timedelta(days=day.weekday())
        a = wk[k]
        a[0] += 1
        a[1] += n
        a[2] += pnl
        a[3] += wins
    print("\n{:<12} {:>6} {:>14} {:>12} {:>10}".format(
        "week", "mkts", "contracts", "maker_c/ct", "buyer_win%"))
    for k in sorted(wk):
        m_, n_, p_, w_ = wk[k]
        print("{:<12} {:>6d} {:>14,.0f} {:>12.3f} {:>10.2f}".format(
            str(k), m_, n_, p_ / n_, 100.0 * w_ / n_))

    # monthly, and by market-volume quintile (is the edge bigger when the market was thin?)
    mo = defaultdict(lambda: [0, 0.0, 0.0, 0.0])
    for day, vol, n, pnl, wins in per_market:
        k = f"{day.year}-{day.month:02d}"
        a = mo[k]
        a[0] += 1; a[1] += n; a[2] += pnl; a[3] += wins
    print("\n{:<10} {:>6} {:>14} {:>12} {:>10}".format("month", "mkts", "contracts", "maker_c/ct", "buyer_win%"))
    for k in sorted(mo):
        m_, n_, p_, w_ = mo[k]
        print("{:<10} {:>6d} {:>14,.0f} {:>12.3f} {:>10.2f}".format(k, m_, n_, p_ / n_, 100.0 * w_ / n_))

    vols = sorted(v for _, v, _, _, _ in per_market if v > 0)
    if vols:
        qs = [vols[int(len(vols) * f)] for f in (0.2, 0.4, 0.6, 0.8)]
        buck = defaultdict(lambda: [0, 0.0, 0.0])
        for day, vol, n, pnl, wins in per_market:
            b = sum(1 for q in qs if vol > q)
            a = buck[b]
            a[0] += 1; a[1] += n; a[2] += pnl
        print("\nby market-volume quintile (0 = thinnest):")
        print("{:<4} {:>6} {:>14} {:>12}".format("q", "mkts", "contracts", "maker_c/ct"))
        for b in sorted(buck):
            m_, n_, p_ = buck[b]
            print("{:<4} {:>6d} {:>14,.0f} {:>12.3f}".format(b, m_, n_, p_ / n_))
        print("quintile volume cuts:", [f"{q:,.0f}" for q in qs])


if __name__ == "__main__":
    main()

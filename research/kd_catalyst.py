"""kd-catalyst: extend the KXBTC15M FLB maker-edge decay curve back to series
inception (2025-12-10) using the historical trade tapes, to test whether the
edge's death lines up with DLP arrival and volume growth.

Pre-June period from data/kalshi_corpus/hist/trades/*.jsonl.gz (this study reads,
does not pull). Live period (>=2026-06-16) handled separately via trades.parquet
in the driver. READ-ONLY. Owns only kd_* files.
"""
import gzip
import json
import os
import sys
import time
from datetime import datetime, timezone
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HIST = os.path.join(ROOT, "data", "kalshi_corpus", "hist")
TAPE = os.path.join(HIST, "trades")
MKTS = os.path.join(HIST, "hist_markets.jsonl")
OUT = os.path.join(ROOT, "reports")

CUTOFF = datetime(2026, 6, 16, tzinfo=timezone.utc)  # live parquet takes over here
BAND_LO, BAND_HI = 11.0, 17.0
TAU_LO, TAU_HI = 240.0, 900.0


def parse_ts(s):
    # e.g. 2026-06-22T02:29:59.967427Z
    return datetime.strptime(s[:26].ljust(26, "0") if "." in s else s[:19],
                             "%Y-%m-%dT%H:%M:%S.%f" if "." in s else "%Y-%m-%dT%H:%M:%S"
                             ).replace(tzinfo=timezone.utc)


def load_markets():
    """ticker -> (result, close_epoch, close_dt)"""
    out = {}
    for line in open(MKTS):
        try:
            m = json.loads(line)
        except Exception:
            continue
        res = m.get("result")
        ct = m.get("close_time")
        if res not in ("yes", "no") or not ct:
            continue
        cdt = datetime.strptime(ct[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
        out[m["ticker"]] = (res, cdt.timestamp(), cdt)
    return out


def week_start(dt):
    # ISO-ish Monday-start week to match duckdb date_trunc('week') (Monday)
    monday = dt - __import__("datetime").timedelta(days=dt.weekday())
    return monday.strftime("%Y-%m-%d")


def main():
    mk = load_markets()
    print(f"markets with result: {len(mk)}", flush=True)
    # accumulators
    wk = defaultdict(lambda: [0.0, 0.0, 0.0, set()])  # wk -> [sum_c, sum_pnl_c, sum_won_c, mkt_set]
    permkt = {}  # ticker -> [sum_c, sum_pnl_c, contracts_total(all prints)]
    vol_wk = defaultdict(lambda: [0.0, 0])  # wk -> [total_contracts_all, n_markets_seen]

    files = os.listdir(TAPE)
    n = 0
    t0 = time.time()
    seen_mkt_vol = set()
    for fn in files:
        if not fn.endswith(".jsonl.gz"):
            continue
        tk = fn[:-9]
        info = mk.get(tk)
        if info is None:
            continue
        res, close_ep, cdt = info
        if cdt >= CUTOFF:
            continue  # live parquet covers this
        n += 1
        if n % 1000 == 0:
            print(f"  {n} files  {time.time()-t0:.0f}s", flush=True)
        w = week_start(cdt)
        total_c = 0.0
        acc = wk[w]
        try:
            with gzip.open(os.path.join(TAPE, fn), "rt") as f:
                for line in f:
                    try:
                        tr = json.loads(line)
                    except Exception:
                        continue
                    c = float(tr["count_fp"])
                    total_c += c
                    ts = tr["created_time"]
                    # sec_to_close
                    try:
                        tep = parse_ts(ts).timestamp()
                    except Exception:
                        continue
                    tau = close_ep - tep
                    if tau < TAU_LO or tau > TAU_HI:
                        continue
                    tside = tr.get("taker_side")
                    if tside == "yes":
                        sp = float(tr["yes_price_dollars"]) * 100.0
                        won = 1 if res == "yes" else 0
                    elif tside == "no":
                        sp = float(tr["no_price_dollars"]) * 100.0
                        won = 1 if res == "no" else 0
                    else:
                        continue
                    if sp < BAND_LO or sp > BAND_HI:
                        continue
                    pnl = sp - 100.0 * won
                    acc[0] += c
                    acc[1] += c * pnl
                    acc[2] += c * won
                    acc[3].add(tk)
                    pm = permkt.get(tk)
                    if pm is None:
                        permkt[tk] = [c, c * pnl]
                    else:
                        pm[0] += c
                        pm[1] += c * pnl
        except Exception as e:
            print(f"  ERR {fn}: {e}", flush=True)
            continue
        vw = vol_wk[w]
        vw[0] += total_c
        vw[1] += 1

    # write weekly
    rows = []
    for w in sorted(wk):
        sc, sp, sw, ms = wk[w]
        if sc == 0:
            continue
        maker = sp / sc
        bw = sw / sc * 100
        vv = vol_wk[w]
        meanvol = vv[0] / vv[1] if vv[1] else 0
        rows.append((w, len(ms), sc, maker, bw, vv[1], meanvol))
    import csv
    with open(os.path.join(OUT, "kd_catalyst_weekly_hist.csv"), "w", newline="") as f:
        wr = csv.writer(f)
        wr.writerow(["week", "band_markets", "band_contracts", "maker_cpc",
                     "buyer_win_pct", "total_markets", "mean_vol_per_market"])
        for r in rows:
            wr.writerow([r[0], r[1], f"{r[2]:.1f}", f"{r[3]:.4f}", f"{r[4]:.3f}",
                         r[5], f"{r[6]:.1f}"])
    # per-market for clustering
    with open(os.path.join(OUT, "kd_catalyst_permkt_hist.csv"), "w", newline="") as f:
        wr = csv.writer(f)
        wr.writerow(["ticker", "close_time", "band_contracts", "band_pnl_c"])
        for tk, (c, p) in permkt.items():
            wr.writerow([tk, mk[tk][2].isoformat(), f"{c:.1f}", f"{p:.2f}"])
    print("\nWEEK        bmkts  bcontracts    maker    buyerwin  tmkts  meanvol")
    for r in rows:
        print(f"{r[0]}  {r[1]:5d}  {r[2]:12.0f}  {r[3]:+.3f}c  {r[4]:6.2f}%  {r[5]:4d}  {r[6]:10.0f}")


if __name__ == "__main__":
    main()

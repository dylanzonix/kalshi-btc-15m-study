#!/usr/bin/env python
"""kc_brti_payoff — how much of k-basis's proxy error does the exact BRTI feed remove?

Method
------
`findings/k-basis.md` established that a settled KXBTC15M market publishes
`expiration_value` (the official BRTI 60-second mean at its close) and
`floor_strike` (the same quantity 15 minutes earlier), and that the best
available *proxy* for the underlying path -- Bybit's USDT perp 60s average,
de-biased -- carries sigma_d = 0.74 bps of differenced error and mis-calls
2.16 % of settlements.

The `/cfbenchmarks/history/values` endpoint (see kc-brti-recorder.md) serves the
BRTI print series itself.  This script:

  1. VALIDATION -- recomputes the settlement average from raw BRTI prints and
     checks it against the exchange's published `expiration_value`.  If the
     reconstruction is exact, the feed IS the settlement quantity and its
     proxy error is identically zero (not "small").
  2. PAYOFF -- restates k-basis's error table with the BRTI row filled in, and
     recomputes the ATM label-noise figure that the corpus inherits.

Read-only: signed GETs through research/kalshi_client.KalshiClient.
Requests are spaced >= 0.35 s and hour-blocks are cached on disk, so a re-run
costs no API calls.

Usage:
  kc_brti_payoff.py validate [n_hours]
  kc_brti_payoff.py payoff
"""
import gzip
import json
import math
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

Q = "/home/user/quant"
CACHE = Q + "/data/brti/hist_cache"
BASIS = Q + "/data/kalshi_corpus/basis.parquet"
REPORT = Q + "/reports/kc_brti_payoff.csv"
SPACING = 0.35


# ------------------------------------------------------------ history fetch
def hist_hour(iid, hour_epoch, client, spacing=SPACING):
    """1-second BRTI prints for the UTC hour starting at hour_epoch.

    Returns {epoch_second: float}. Cached on disk; the API is hit once per
    (index, hour) ever.
    """
    os.makedirs(CACHE, exist_ok=True)
    cp = os.path.join(CACHE, "%s_%d.json.gz" % (iid, hour_epoch))
    if os.path.exists(cp):
        with gzip.open(cp, "rt") as f:
            return {int(k): v for k, v in json.load(f).items()}
    ts = time.strftime("%Y-%m-%dT%H:00:00.000Z", time.gmtime(hour_epoch))
    r = client.get("/cfbenchmarks/history/values",
                   {"id": iid, "timespan": "HOUR", "timestamp": ts}, timeout=60)
    time.sleep(spacing)
    out = {}
    for p in r.get("data", {}).get("payload", []) or []:
        tms = int(p["time"])
        if tms % 1000 == 0:                       # 200 ms feed -> 1 s marks
            out[tms // 1000] = float(p["value"])
    with gzip.open(cp, "wt") as f:
        json.dump(out, f)
    return out


class HistCache:
    def __init__(self, client, iid="BRTI"):
        self.c, self.iid, self.mem = client, iid, {}
        self.calls = 0

    def prints(self, lo, hi):
        """All 1s prints with lo <= sec < hi (epoch seconds)."""
        out = {}
        h = (lo // 3600) * 3600
        while h < hi:
            if h not in self.mem:
                pre = os.path.exists(os.path.join(CACHE, "%s_%d.json.gz"
                                                  % (self.iid, h)))
                self.mem[h] = hist_hour(self.iid, h, self.c)
                if not pre:
                    self.calls += 1
            for s, v in self.mem[h].items():
                if lo <= s < hi:
                    out[s] = v
            h += 3600
        return out


# --------------------------------------------------------------- validation
def cmd_validate(argv):
    import duckdb
    from kalshi_client import KalshiClient
    n_hours = int(argv[0]) if argv else 24

    df = duckdb.sql("""
        SELECT ticker, close_time, official_settle, official_strike,
               official_move_bps, result,
               bybit_perp__avg60_ff__settle  AS by_settle,
               bybit_perp__avg60_ff__strike  AS by_strike,
               bybit_perp__avg60_ff__dbasis_bps AS by_dbasis
        FROM read_parquet('%s')
        WHERE official_settle IS NOT NULL AND by_settle IS NOT NULL
        ORDER BY close_time
    """ % BASIS).df()
    # close_time is datetime64[us, America/New_York]; a raw .astype("int64")
    # therefore yields MICROseconds, not nanoseconds.  Divide by a Timedelta so
    # the result is correct whatever unit the parquet happens to carry.
    import pandas as pd
    df["close_s"] = ((pd.to_datetime(df["close_time"], utc=True)
                      - pd.Timestamp("1970-01-01", tz="UTC"))
                     // pd.Timedelta("1s")).astype("int64")
    # spread the sampled hours evenly over the whole corpus
    hours = sorted(set(df["close_s"] // 3600))
    step = max(1, len(hours) // n_hours)
    pick = set(hours[::step][:n_hours])
    sub = df[(df["close_s"] // 3600).isin(pick)].copy()
    print("corpus markets=%d  sampling %d hours -> %d markets  (%s .. %s)"
          % (len(df), len(pick), len(sub),
             time.strftime("%Y-%m-%d %H:%M", time.gmtime(sub["close_s"].min())),
             time.strftime("%Y-%m-%d %H:%M", time.gmtime(sub["close_s"].max()))))

    hc = HistCache(KalshiClient())
    rows = []
    # [C-60,C) is the rules_primary reading; (C-60,C] is what the WS
    # last_60s_windowed_average_15min field actually accumulates.
    convs = {"[C-60,C)": (-60, 0), "(C-60,C]": (-59, 1), "[C-61,C-1)": (-61, -1)}
    for _, r in sub.iterrows():
        c = int(r["close_s"])
        try:
            # only the settlement minute is needed; keep the API footprint to
            # one hour-block per market (two at an hour boundary).
            pr = hc.prints(c - 61, c + 1)
        except Exception as e:                     # noqa: BLE001
            print("  fetch fail %s: %r" % (r["ticker"], e))
            continue
        rec = dict(ticker=r["ticker"], close_s=c, official=r["official_settle"],
                   strike=r["official_strike"], by_settle=r["by_settle"],
                   move_bps=r["official_move_bps"], result=r["result"])
        for name, (a, b) in convs.items():
            w = [pr[s] for s in range(c + a, c + b) if s in pr]
            rec["n_" + name] = len(w)
            rec["avg_" + name] = sum(w) / len(w) if w else float("nan")
        rows.append(rec)

    import pandas as pd
    R = pd.DataFrame(rows)
    if R.empty:
        print("no rows"); return
    print("\nAPI hour-blocks fetched this run: %d" % hc.calls)
    print("\n--- which averaging convention reproduces expiration_value? ---")
    best = None
    for name in convs:
        d = (R["avg_" + name] - R["official"]).abs()
        ok = (d < 0.005).sum()
        med_n = R["n_" + name].median()
        print("  %-12s n_prints median=%.0f  exact(<$0.005)=%d/%d  median|err|=$%.4f  max=$%.4f"
              % (name, med_n, ok, len(R), d.median(), d.max()))
        if best is None or ok > best[1]:
            best = (name, ok)
    name = best[0]
    R["brti_err"] = R["avg_" + name] - R["official"]
    R["brti_err_bps"] = 1e4 * R["brti_err"] / R["official"]
    R["by_err_bps"] = 1e4 * (R["by_settle"] - R["official"]) / R["official"]
    print("\n--- settlement-level error vs the exchange's published value (n=%d) ---" % len(R))
    print("  BRTI reconstruction  : median=%+.6f bps  std=%.6f bps  max|.|=%.6f bps"
          % (R["brti_err_bps"].median(), R["brti_err_bps"].std(),
             R["brti_err_bps"].abs().max()))
    print("  Bybit avg60 proxy    : median=%+.4f bps  std=%.4f bps  max|.|=%.4f bps"
          % (R["by_err_bps"].median(), R["by_err_bps"].std(),
             R["by_err_bps"].abs().max()))
    os.makedirs(os.path.dirname(REPORT), exist_ok=True)
    R.to_csv(REPORT, index=False)
    print("\nwrote %s (%d rows)" % (REPORT, len(R)))
    return R


# ------------------------------------------------------------------ payoff
def cmd_payoff(_argv):
    """k-basis's error table with the BRTI row filled in."""
    sig_move = 19.60          # bps, sigma of the official 15-minute move (k-basis)
    rows = [("any 1-minute close / last-trade proxy", 3.29),
            ("published strike + Bybit avg60, no de-bias", 2.82),
            ("Binance 1m intra-minute average", 1.39),
            ("ratio-of-proxies, Bybit avg60 (k-basis best)", 0.74),
            ("EXACT BRTI feed (this study)", 0.00)]
    print("%-46s %8s %8s %8s %8s" % ("construction", "err_bps",
                                     "ATM t=10", "t=5", "t=2"))
    out = []
    for name, eps in rows:
        cells = []
        for tau in (10, 5, 2):
            s = sig_move * math.sqrt(tau / 15.0)
            # dProb/dMoneyness at the money = phi(0)/s
            pp = 100.0 * eps / s * (1.0 / math.sqrt(2 * math.pi))
            cells.append(pp)
        print("%-46s %8.2f %7.1fpp %7.1fpp %7.1fpp" % (name, eps, *cells))
        out.append((name, eps) + tuple(cells))
    print("\nLabel noise (k-basis n=6,332): Bybit avg60 mis-calls 2.16 %% of settlements")
    print("                               (137/6,332; 100 %% of them within 2 bps of strike)")
    print("EXACT BRTI: the reconstruction IS expiration_value, so mis-calls = 0/n by identity.")
    return out


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "validate"
    {"validate": cmd_validate, "payoff": cmd_payoff}[cmd](sys.argv[2:])

#!/usr/bin/env python
"""
kb-xsec : cross-sectional / portfolio structure across SIMULTANEOUSLY-LIVE Kalshi BTC markets.

Owned by the `kb-xsec` study.  Read-only over other studies' data
(data/kalshi_corpus/*, data/recorder2/*, data/kalshi-fine/*).  No API calls in
`build`/`analyze` (a separate opt-in subcommand exists for the alt-coin pull).

Stages
------
  build_curves   union the ladder candle parts (packed + raw), rebuild the per-minute
                 strike curve for every COMPLETE KXBTCD event  -> scratch/curves.parquet
  build_join     join the KXBTC15M top-of-hour markets to the same-print ladder curve
                 -> scratch/xs15.parquet
  fit            fit a single risk-neutral CDF per (event, minute) to the two-sided
                 ladder quotes; per-strike deviations -> scratch/fitdev.parquet
  depth          measure resting depth on both instruments from the live book recorders

All prices are CENTS.  All timestamps epoch seconds UTC.
"""
import os, sys, glob, json, gzip, math
import numpy as np
import pandas as pd

ROOT = "/home/user/quant"
CORP = f"{ROOT}/data/kalshi_corpus"
SCRATCH = os.environ.get("KB_SCRATCH",
    "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad/kb_xsec")
os.makedirs(SCRATCH, exist_ok=True)

BAND_USD = 1500.0          # the k-ladders pre-registered candle band
GRID_MIN = 62              # minutes of curve grid before close (matches k-ladders)


# ---------------------------------------------------------------- fee model
def taker_fee_c(price_c):
    """Kalshi taker fee, cents per contract, for a contract bought at price_c cents.
    fee = 0.07 * C * P * (1-P) dollars = 7*P*(1-P) cents; ceil() is per ORDER, so at
    size it amortises -- we use the un-ceiled per-contract rate and note the <=1c/order
    ceiling separately."""
    p = np.asarray(price_c, dtype=float) / 100.0
    return 7.0 * p * (1.0 - p)


# ---------------------------------------------------------------- stage 1
def load_ladder_candles():
    """Union of every KXBTCD candle row on disk: the packed parquet plus the raw parts
    the (still running) k-ladders downloader has flushed.  Read-only."""
    frames = []
    cols = ["ticker", "event_id", "series", "strike", "end_ts",
            "yes_bid_c", "yes_ask_c", "px_c", "volume", "open_interest"]
    p = f"{CORP}/ladders_candles.parquet"
    if os.path.exists(p):
        frames.append(pd.read_parquet(p, columns=cols))
    for f in sorted(glob.glob(f"{CORP}/_raw_ladders/candles/part_*.parquet")):
        try:
            frames.append(pd.read_parquet(f, columns=cols))
        except Exception as e:
            print(f"  skip {os.path.basename(f)}: {e}", file=sys.stderr)
    d = pd.concat(frames, ignore_index=True)
    d = d[d.series == "KXBTCD"]
    d = d.drop_duplicates(subset=["ticker", "end_ts"], keep="last")
    return d


def complete_events(cand, lm):
    """An event is COMPLETE when every ticker in the pre-registered band has candles."""
    d = lm[lm.series == "KXBTCD"].copy()
    d["in_band"] = (d.volume > 0) | (np.abs(d.strike - d.event_settle) <= BAND_USD)
    band = d[d.in_band]
    have = cand.groupby("event_id")["ticker"].nunique()
    want = band.groupby("event_id")["ticker"].nunique()
    j = pd.concat([want.rename("want"), have.rename("have")], axis=1).fillna(0)
    ok = j[(j.have >= j.want) & (j.want > 0)]
    return set(ok.index), j


def build_curves():
    lm = pd.read_parquet(f"{CORP}/ladders_markets.parquet")
    cand = load_ladder_candles()
    print(f"ladder candle rows (deduped): {len(cand):,}  tickers {cand.ticker.nunique():,}")
    done, cov = complete_events(cand, lm)
    print(f"complete KXBTCD events: {len(done):,} / {lm[lm.series=='KXBTCD'].event_id.nunique():,}")

    ev = (lm[(lm.series == "KXBTCD") & (lm.event_id.isin(done))]
          .groupby("event_id")
          .agg(close_ts=("close_ts", "max"), settle=("event_settle", "first")))
    cand = cand[cand.event_id.isin(done)].copy()
    cand = cand.merge(ev, left_on="event_id", right_index=True, how="inner")

    # per-minute forward-fill onto the close-anchored grid, never backwards
    tk = (cand.groupby("ticker")
              .agg(event_id=("event_id", "first"), strike=("strike", "first"),
                   close_ts=("close_ts", "first"), settle=("settle", "first"))
              .reset_index())
    ngrid = GRID_MIN + 1
    left = pd.DataFrame({
        "ticker": np.repeat(tk.ticker.values, ngrid),
        "event_id": np.repeat(tk.event_id.values, ngrid),
        "strike": np.repeat(tk.strike.values, ngrid),
        "close_ts": np.repeat(tk.close_ts.values, ngrid),
        "settle": np.repeat(tk.settle.values, ngrid),
        "minute_ts": (np.repeat(tk.close_ts.values, ngrid)
                      - 60 * np.tile(np.arange(GRID_MIN, -1, -1, dtype=np.int64), len(tk))),
    })
    left = left.sort_values("minute_ts", kind="mergesort").reset_index(drop=True)
    gg = (cand[["ticker", "end_ts", "yes_bid_c", "yes_ask_c", "px_c", "volume",
                "open_interest"]]
          .sort_values("end_ts", kind="mergesort").reset_index(drop=True))
    c = pd.merge_asof(left, gg, left_on="minute_ts", right_on="end_ts", by="ticker",
                      direction="backward", allow_exact_matches=True)
    c = c[c.end_ts.notna()].copy()
    c["stale_s"] = c.minute_ts - c.end_ts.astype("int64")
    c["tte_s"] = c.close_ts - c.minute_ts
    c["two_sided"] = (c.yes_bid_c > 0) & (c.yes_ask_c < 100)
    c["mid_c"] = (c.yes_bid_c + c.yes_ask_c) / 2.0
    n2 = c.groupby(["event_id", "minute_ts"])["two_sided"].transform("sum")
    c["curve_n_two_sided"] = n2
    c["curve_n"] = c.groupby(["event_id", "minute_ts"])["strike"].transform("size")
    # band-sufficiency flags, recomputed here (same definition as k-ladders)
    lo = c.loc[c.groupby(["event_id", "minute_ts"])["strike"].idxmin()]
    hi = c.loc[c.groupby(["event_id", "minute_ts"])["strike"].idxmax()]
    flags = pd.DataFrame({
        "event_id": lo.event_id.values, "minute_ts": lo.minute_ts.values,
        "edge_pinned_lo": (lo.yes_bid_c.values >= 99),
        "edge_pinned_hi": (hi.yes_ask_c.values <= 1)})
    c = c.merge(flags, on=["event_id", "minute_ts"], how="left")
    c.to_parquet(f"{SCRATCH}/curves.parquet", index=False)
    cov.to_csv(f"{SCRATCH}/event_coverage.csv")
    print(f"curves.parquet: {len(c):,} rows, {c.event_id.nunique():,} events, "
          f"{c.groupby(['event_id','minute_ts']).ngroups:,} curves")
    return c


# ---------------------------------------------------------------- stage 2
def build_join():
    """KXBTC15M markets closing at the top of an hour settle on the SAME BRTI print as
    that hour's KXBTCD ladder.  Join their 1-minute quotes to the ladder curve at the
    identical instant."""
    c = pd.read_parquet(f"{SCRATCH}/curves.parquet")
    mk = pd.read_parquet(f"{CORP}/markets.parquet",
                         columns=["ticker", "close_ts", "open_ts", "strike_filled",
                                  "expiration_value_filled", "result", "volume", "source"])
    mk = mk[(mk.close_ts % 3600 == 0) & (mk.source == "api_full")].copy()
    ck = pd.read_parquet(f"{CORP}/candles.parquet",
                         columns=["ticker", "end_period_ts", "min_to_close",
                                  "yes_bid_close", "yes_ask_close", "price_close", "volume"])
    ck = ck.rename(columns={"end_period_ts": "minute_ts", "volume": "vol15"})
    q = mk.merge(ck, on="ticker", how="inner")
    q = q[(q.min_to_close >= 0) & (q.min_to_close <= 14)]
    q["close_hour_ts"] = q.close_ts

    # ladder curve rows for the same hour + same minute
    lad = c[c.tte_s <= 900].copy()
    lad = lad.rename(columns={"close_ts": "close_hour_ts"})
    key = ["close_hour_ts", "minute_ts"]
    q = q.merge(lad[key].drop_duplicates(), on=key, how="inner")
    print(f"matched 15m market-minutes: {len(q):,}  markets {q.ticker.nunique():,}")

    rows = []
    ladg = {k: v for k, v in lad.groupby(key, sort=False)}
    for (ch, mt), g15 in q.groupby(key, sort=False):
        L = ladg.get((ch, mt))
        if L is None:
            continue
        L = L.sort_values("strike")
        for r in g15.itertuples():
            S = r.strike_filled
            if not np.isfinite(S):
                continue
            below = L[L.strike < S]
            atabove = L[L.strike >= S]
            rec = dict(ticker=r.ticker, close_ts=ch, minute_ts=mt,
                       min_to_close=r.min_to_close, S=S,
                       settle=float(L.settle.iloc[0]),
                       res15=1 if r.result == "yes" else 0,
                       bid15=r.yes_bid_close, ask15=r.yes_ask_close,
                       vol15=r.vol15, mktvol=r.volume,
                       curve_n_two_sided=int(L.curve_n_two_sided.iloc[0]),
                       edge_lo=bool(L.edge_pinned_lo.iloc[0]),
                       edge_hi=bool(L.edge_pinned_hi.iloc[0]))
            if len(below):
                b = below.iloc[-1]
                rec.update(k_lo=b.strike, lo_bid=b.yes_bid_c, lo_ask=b.yes_ask_c,
                           lo_stale=b.stale_s, lo_vol=b.volume)
            if len(atabove):
                a = atabove.iloc[0]
                rec.update(k_hi=a.strike, hi_bid=a.yes_bid_c, hi_ask=a.yes_ask_c,
                           hi_stale=a.stale_s, hi_vol=a.volume)
            rows.append(rec)
    x = pd.DataFrame(rows)
    x.to_parquet(f"{SCRATCH}/xs15.parquet", index=False)
    print(f"xs15.parquet: {len(x):,} rows, {x.ticker.nunique():,} 15m markets")
    return x


# ---------------------------------------------------------------- stage 3
def _fit_curve(K, p, kind="lognormal"):
    """Fit z=Phi^-1(p) as a function of x=log(K).  Returns (predict_fn, npar) or None."""
    from scipy.stats import norm
    p = np.clip(p, 1e-4, 1 - 1e-4)
    z = norm.ppf(p)
    x = np.log(K)
    n = len(K)
    deg = 1 if (kind == "lognormal" or n < 5) else 2
    if n < deg + 2:                       # need at least one degree of freedom
        return None, 0
    try:
        co = np.polyfit(x, z, deg)
    except Exception:
        return None, 0
    return (lambda kk: norm.cdf(np.polyval(co, np.log(kk)))), deg + 1


def fit_dev():
    """Per (event, minute): fit ONE risk-neutral CDF to all two-sided ladder quotes,
    record each strike's deviation from the joint fit."""
    from scipy.stats import norm
    c = pd.read_parquet(f"{SCRATCH}/curves.parquet")
    c = c[c.two_sided & c.edge_pinned_lo & c.edge_pinned_hi]
    out = []
    for (eid, mt), g in c.groupby(["event_id", "minute_ts"], sort=False):
        g = g.sort_values("strike")
        if len(g) < 5:
            continue
        K = g.strike.values; p = g.mid_c.values / 100.0
        for kind in ("lognormal", "quad"):
            f, npar = _fit_curve(K, p, kind)
            if f is None:
                continue
            pf = f(K)
            # leave-one-out: refit without strike i so the deviation is not self-fitted
            loo = np.full(len(K), np.nan)
            for i in range(len(K)):
                m = np.ones(len(K), bool); m[i] = False
                fi, _ = _fit_curve(K[m], p[m], kind)
                if fi is not None:
                    loo[i] = fi(K[i])
            out.append(pd.DataFrame({
                "event_id": eid, "minute_ts": mt, "close_ts": g.close_ts.values,
                "tte_s": g.tte_s.values, "settle": g.settle.values,
                "strike": K, "mid_c": g.mid_c.values,
                "bid_c": g.yes_bid_c.values, "ask_c": g.yes_ask_c.values,
                "stale_s": g.stale_s.values, "volume": g.volume.values,
                "n_ts": len(K), "kind": kind,
                "fit_c": pf * 100.0, "fit_loo_c": loo * 100.0}))
    d = pd.concat(out, ignore_index=True)
    d["dev_c"] = d.mid_c - d.fit_loo_c
    d["outcome"] = (d.settle > d.strike).astype(int)
    d.to_parquet(f"{SCRATCH}/fitdev.parquet", index=False)
    print(f"fitdev.parquet: {len(d):,} rows "
          f"({d[d.kind=='lognormal'].groupby(['event_id','minute_ts']).ngroups:,} curves)")
    return d


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "all"
    if cmd in ("build_curves", "all"):
        build_curves()
    if cmd in ("build_join", "all"):
        build_join()
    if cmd in ("fit", "all"):
        fit_dev()

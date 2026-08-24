#!/usr/bin/env python
"""Migration/delist funding-event study.

Scans multi-venue funding histories for the "COTI signature": |funding|
annualized > 100%/yr sustained for ~1-6 weeks, then normalizing (migration
resolved) or the contract terminating (delist). Outputs a candidate event
catalog for attribution + hedge economics.

Usage:
  migration_events.py scan      -> scratchpad candidates_raw.csv (per venue-run)
  migration_events.py merge     -> merged per-coin events, printed
Data: Binance archive data/raw/monthly/fundingRate (Sep25-Jul26),
      MEXC/Gate caches in scratchpad vfs_cache (through Aug 23 26),
      HL via API on demand (separate helper).
"""
import glob
import io
import json
import os
import sys
import zipfile

import numpy as np
import pandas as pd

SCRATCH = "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad"
VFS = f"{SCRATCH}/vfs_cache"
BN = "/home/user/quant/data/raw/monthly/fundingRate"
OUT = f"{SCRATCH}/mig"
os.makedirs(OUT, exist_ok=True)

THRESH = 1.0     # 100%/yr on 7d-smoothed |annualized funding|
CALM = 0.50      # pre/post calm threshold
MIN_D, MAX_D = 4, 70


def norm_coin(sym):
    s = sym.replace("_USDT", "").replace("USDT", "").replace("_USD", "")
    for p in ("1000000", "100000", "10000", "1000", "1M", "k"):
        if s.startswith(p) and len(s) > len(p):
            s = s[len(p):]
            break
    return s


def load_binance(sym):
    rows = []
    for f in sorted(glob.glob(f"{BN}/{sym}/*.zip")):
        z = zipfile.ZipFile(f)
        df = pd.read_csv(io.BytesIO(z.read(z.namelist()[0])))
        if "calc_time" not in df.columns:  # headerless variant
            df.columns = ["calc_time", "funding_interval_hours", "last_funding_rate"]
        rows.append(df)
    if not rows:
        return None
    df = pd.concat(rows)
    df["t"] = pd.to_datetime(df["calc_time"], unit="ms")
    df["rate"] = pd.to_numeric(df["last_funding_rate"], errors="coerce")
    return df[["t", "rate"]].dropna().sort_values("t")


def load_mexc(path):
    d = json.load(open(path))
    h = d.get("hist") or []
    if not h:
        return None
    df = pd.DataFrame(h)
    df["t"] = pd.to_datetime(df["settleTime"], unit="ms")
    df["rate"] = pd.to_numeric(df["fundingRate"], errors="coerce")
    return df[["t", "rate"]].dropna().sort_values("t")


def load_gate(path):
    d = json.load(open(path))
    h = d.get("hist") or []
    if not h:
        return None
    df = pd.DataFrame(h)
    df["t"] = pd.to_datetime(df["t"], unit="s")
    df["rate"] = pd.to_numeric(df["r"], errors="coerce")
    return df[["t", "rate"]].dropna().sort_values("t")


def daily_ann(df):
    """Daily funding sum (fraction/day) and annualized, from raw settlement rows."""
    d = df.set_index("t")["rate"].resample("1D").sum()
    return d * 365.0


def find_runs(ann, series_start, series_end):
    """Contiguous runs of 7d-smoothed |ann| > THRESH. Returns list of dicts."""
    sm = ann.rolling(7, min_periods=3).mean().abs()
    hot = sm > THRESH
    runs, cur = [], None
    gap = 0
    for day, h in hot.items():
        if h:
            if cur is None:
                cur = [day, day]
            else:
                cur[1] = day
            gap = 0
        elif cur is not None:
            gap += 1
            if gap > 2:
                runs.append(tuple(cur))
                cur, gap = None, 0
    if cur is not None:
        runs.append(tuple(cur))

    out = []
    for s, e in runs:
        ndays = (e - s).days + 1
        if not (MIN_D <= ndays <= MAX_D):
            continue
        pre = ann[(ann.index < s) & (ann.index >= s - pd.Timedelta(days=21))]
        post = ann[(ann.index > e) & (ann.index <= e + pd.Timedelta(days=14))]
        pre_calm = bool(pre.abs().mean() < CALM) if len(pre) >= 5 else None
        if len(post) >= 5:
            resolution = "normalized" if post.abs().mean() < CALM else "still_hot"
        elif (series_end - e).days <= 7:
            resolution = "terminated"
        else:
            resolution = "data_end"
        win = ann[(ann.index >= s) & (ann.index <= e)] / 365.0  # back to per-day fractions
        cum = win.sum()
        peak = ann[(ann.index >= s) & (ann.index <= e)].abs().max()
        out.append(dict(start=s.date(), end=e.date(), days=ndays,
                        cum_funding_pct=round(100 * cum, 2),
                        peak_ann_pct=round(100 * peak, 0),
                        pre_calm=pre_calm, resolution=resolution,
                        series_start=series_start.date(), series_end=series_end.date()))
    return out


def scan():
    recs = []
    # Binance
    syms = sorted(os.listdir(BN))
    for i, sym in enumerate(syms):
        df = load_binance(sym)
        if df is None or len(df) < 20:
            continue
        ann = daily_ann(df)
        for r in find_runs(ann, df["t"].min(), df["t"].max()):
            recs.append(dict(venue="binance", symbol=sym, coin=norm_coin(sym), **r))
        if i % 100 == 0:
            print(f"binance {i}/{len(syms)}", flush=True)
    # MEXC / Gate
    for venue, loader in (("mexc", load_mexc), ("gate", load_gate)):
        files = sorted(glob.glob(f"{VFS}/{venue}/*.json"))
        for i, f in enumerate(files):
            sym = os.path.basename(f)[:-5]
            try:
                df = loader(f)
            except Exception:
                continue
            if df is None or len(df) < 20:
                continue
            ann = daily_ann(df)
            for r in find_runs(ann, df["t"].min(), df["t"].max()):
                recs.append(dict(venue=venue, symbol=sym, coin=norm_coin(sym), **r))
            if i % 150 == 0:
                print(f"{venue} {i}/{len(files)}", flush=True)
    out = pd.DataFrame(recs)
    out.to_csv(f"{OUT}/candidates_raw.csv", index=False)
    print(f"\n{len(out)} venue-runs -> {OUT}/candidates_raw.csv")
    print(out["venue"].value_counts())


def merge():
    df = pd.read_csv(f"{OUT}/candidates_raw.csv", parse_dates=["start", "end"])
    # cluster venue-runs of the same coin overlapping in time (within 10d)
    events = []
    for coin, g in df.groupby("coin"):
        g = g.sort_values("start")
        cluster = []
        for _, r in g.iterrows():
            if cluster and (r["start"] - max(c["end"] for c in cluster)).days > 10:
                events.append((coin, cluster))
                cluster = []
            cluster.append(r)
        if cluster:
            events.append((coin, cluster))
    rows = []
    for coin, cl in events:
        venues = sorted({c["venue"] for c in cl})
        rows.append(dict(
            coin=coin, venues="+".join(venues), n_venues=len(venues),
            start=min(c["start"] for c in cl).date(),
            end=max(c["end"] for c in cl).date(),
            max_days=max(c["days"] for c in cl),
            worst_cum_pct=max((c["cum_funding_pct"] for c in cl), key=abs),
            peak_ann_pct=max((c["peak_ann_pct"] for c in cl), key=abs),
            resolutions="+".join(sorted({c["resolution"] for c in cl})),
        ))
    ev = pd.DataFrame(rows).sort_values("worst_cum_pct", key=lambda s: s.abs(),
                                        ascending=False)
    ev.to_csv(f"{OUT}/events_merged.csv", index=False)
    pd.set_option("display.width", 200)
    print(ev.head(60).to_string(index=False))
    print(f"\n{len(ev)} merged events -> {OUT}/events_merged.csv")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "scan"
    if cmd == "scan":
        scan()
    elif cmd == "merge":
        merge()

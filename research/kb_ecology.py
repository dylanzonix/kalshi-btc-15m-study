#!/usr/bin/env python
"""kb_ecology — who is on the other side of KXBTC15M / KXBTCD?

Study `kb-ecology` (campaign angle B4: counterparty identification, MM
withdrawal patterns, DMM obligations).

Owns ONLY: research/kb_ecology.py, findings/kb-ecology.md, reports/kb_ecology.csv

Stages (each a subcommand):
  books      parse data/kalshi-fine/*/book_*.jsonl.gz -> scratch parquet (long)
  fingerprint  MM fingerprints from the full-depth books
  presence   spread / one-sidedness / calibration by hour-of-day, DOW  (corpus)
  flow       order-flow -> quote-drift (inventory) test                (corpus)
  conditional  does the maker longshot edge depend on MM presence?     (corpus)

Read-only w.r.t. every other study's files. No Kalshi API calls except the two
already made by hand (documented in the findings file).
"""
from __future__ import annotations

import glob
import gzip
import json
import os
import sys
from collections import Counter, defaultdict

import numpy as np
import pandas as pd

QUANT = "/home/user/quant"
SCRATCH = "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad"
FINE = f"{QUANT}/data/kalshi-fine"
CORPUS = f"{QUANT}/data/kalshi_corpus"
REPORT = f"{QUANT}/reports/kb_ecology.csv"

BOOK_PARQ = f"{SCRATCH}/kb_books.parquet"
SNAP_PARQ = f"{SCRATCH}/kb_snaps.parquet"

_rows = []


def emit(section: str, **kw):
    _rows.append(dict(section=section, **kw))


JSONL = f"{SCRATCH}/kb_ecology_rows.jsonl"


def flush(mode="a"):
    """Rows are heterogeneous across sections, so stage them as JSONL and let
    `report` materialise one CSV with the union of all columns."""
    if not _rows:
        return
    with open(JSONL, "a") as fh:
        for r in _rows:
            fh.write(json.dumps({k: (None if (isinstance(v, float) and np.isnan(v)) else v)
                                 for k, v in r.items()}, default=str) + "\n")
    print(f"[report] +{len(_rows)} rows -> {JSONL}")
    _rows.clear()


def stage_report():
    rows = [json.loads(l) for l in open(JSONL) if l.strip()]
    df = pd.DataFrame(rows)
    cols = ["section"] + [c for c in df.columns if c != "section"]
    df[cols].to_csv(REPORT, index=False)
    print(f"{len(df)} rows, {len(cols)} columns -> {REPORT}")
    print(df.section.value_counts().to_string())


# ----------------------------------------------------------------- stage: books
def stage_books():
    """Flatten every full-depth book snapshot into two parquets.

    kb_books.parquet : one row per (snapshot, side, price level)
    kb_snaps.parquet : one row per snapshot (top-of-book summary)
    """
    files = sorted(glob.glob(f"{FINE}/*/book_*.jsonl.gz"))
    print(f"{len(files)} book files")
    lv_t, lv_tk, lv_side, lv_px, lv_sz = [], [], [], [], []
    sn = []
    snap_id = 0
    for fn in files:
        try:
            with gzip.open(fn, "rt") as fh:
                lines = fh.readlines()
        except EOFError:
            # the currently-open file of a live recorder: take the readable prefix
            buf = b""
            with open(fn, "rb") as raw:
                d = gzip.GzipFile(fileobj=raw)
                try:
                    while True:
                        c = d.read(1 << 20)
                        if not c:
                            break
                        buf += c
                except EOFError:
                    pass
            lines = buf.decode("utf-8", "ignore").split("\n")
            print(f"  [partial] {os.path.basename(fn)}: {len(lines)} lines recovered")
        if True:
            for line in lines:
                line = line.strip()
                if not line:
                    continue
                try:
                    o = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if o.get("kind") != "ob":
                    continue
                ob = o["d"].get("orderbook_fp") or {}
                yes = ob.get("yes_dollars") or []
                no = ob.get("no_dollars") or []
                if not yes and not no:
                    continue
                t = o["t"]
                tk = o["ticker"]
                for side, lst in (("yes", yes), ("no", no)):
                    for p, s in lst:
                        lv_t.append(t)
                        lv_tk.append(tk)
                        lv_side.append(side)
                        lv_px.append(round(float(p) * 100, 1))
                        lv_sz.append(float(s))
                yb = max((float(p) for p, _ in yes), default=np.nan) * 100
                nb = max((float(p) for p, _ in no), default=np.nan) * 100
                ybs = next((float(s) for p, s in yes if abs(float(p) * 100 - yb) < 1e-6), np.nan)
                nbs = next((float(s) for p, s in no if abs(float(p) * 100 - nb) < 1e-6), np.nan)
                sn.append((snap_id, t, tk, yb, ybs, nb, nbs, len(yes), len(no),
                           sum(float(s) for _, s in yes), sum(float(s) for _, s in no)))
                snap_id += 1
    lv = pd.DataFrame(dict(t=np.array(lv_t, dtype="int64"), ticker=lv_tk,
                           side=lv_side, px_c=np.array(lv_px, dtype="float32"),
                           size=np.array(lv_sz, dtype="float64")))
    lv["ticker"] = lv["ticker"].astype("category")
    lv["side"] = lv["side"].astype("category")
    lv.to_parquet(BOOK_PARQ, index=False)
    s = pd.DataFrame(sn, columns=["snap", "t", "ticker", "yes_bid_c", "yes_bid_sz",
                                  "no_bid_c", "no_bid_sz", "n_yes_lv", "n_no_lv",
                                  "tot_yes", "tot_no"])
    s["yes_ask_c"] = 100 - s["no_bid_c"]
    s["spread_c"] = s["yes_ask_c"] - s["yes_bid_c"]
    s["mid_c"] = (s["yes_ask_c"] + s["yes_bid_c"]) / 2
    s.to_parquet(SNAP_PARQ, index=False)
    print(f"levels {len(lv):,}  snapshots {len(s):,}  tickers {s.ticker.nunique()}")
    print(f"span {pd.to_datetime(s.t.min(), unit='ms', utc=True)} .. "
          f"{pd.to_datetime(s.t.max(), unit='ms', utc=True)}")


# ------------------------------------------------------------ stage: fingerprint
def stage_fingerprint():
    lv = pd.read_parquet(BOOK_PARQ)
    sn = pd.read_parquet(SNAP_PARQ)
    mk = pd.read_parquet(f"{CORPUS}/markets.parquet",
                         columns=["ticker", "close_ts", "result", "strike",
                                  "expiration_value"])
    sn = sn.merge(mk, on="ticker", how="left")
    sn["ttc_s"] = sn["close_ts"] - sn["t"] / 1000.0
    lv = lv.merge(sn[["t", "ticker", "yes_bid_c", "yes_ask_c", "mid_c", "ttc_s"]],
                  on=["t", "ticker"], how="left")

    print(f"== levels {len(lv):,}  snaps {len(sn):,}")
    emit("meta", metric="n_snapshots", value=len(sn))
    emit("meta", metric="n_levels", value=len(lv))
    emit("meta", metric="n_markets", value=sn.ticker.nunique())
    emit("meta", metric="span_start_utc",
         value=str(pd.to_datetime(sn.t.min(), unit="ms", utc=True)))
    emit("meta", metric="span_end_utc",
         value=str(pd.to_datetime(sn.t.max(), unit="ms", utc=True)))
    med_gap = np.median(np.diff(np.sort(sn.t.unique()))) / 1000.0
    emit("meta", metric="median_snapshot_gap_s", value=float(med_gap))

    # --- A. size quantization -------------------------------------------------
    sz = lv["size"].values
    for m in (1, 10, 100, 250, 500, 1000, 2000):
        share = float(np.mean(np.isclose(np.mod(sz, m), 0, atol=1e-6)))
        emit("quantization", modulus=m, share_of_levels=share)
        print(f"  size % {m:>5} == 0 : {share:6.2%}")
    top = Counter(np.round(sz, 2)).most_common(25)
    for v, c in top:
        emit("top_sizes", size=float(v), n_levels=int(c),
             share=float(c) / len(sz))
    print("  most common exact level sizes:", top[:12])

    # --- B. flat-ladder runs (one agent quoting a uniform ladder) --------------
    runs = []
    for (t, tk, side), g in lv.groupby(["t", "ticker", "side"], observed=True, sort=False):
        g = g.sort_values("px_c")
        s = g["size"].values
        p = g["px_c"].values
        i = 0
        while i < len(s):
            j = i
            while j + 1 < len(s) and abs(s[j + 1] - s[i]) < 1e-6:
                j += 1
            if j - i + 1 >= 3 and s[i] >= 200:
                runs.append((t, tk, side, float(s[i]), j - i + 1,
                             float(p[i]), float(p[j])))
            i = j + 1
    rd = pd.DataFrame(runs, columns=["t", "ticker", "side", "size", "n_levels",
                                     "px_lo", "px_hi"])
    print(f"  flat runs (>=3 consecutive identical sizes, size>=200): {len(rd):,}")
    emit("flat_runs", metric="n_runs", value=len(rd))
    emit("flat_runs", metric="snapshots_with_a_run",
         value=int(rd.groupby(["t", "ticker"]).ngroups))
    emit("flat_runs", metric="share_of_snapshot_sides_with_run",
         value=float(rd.groupby(["t", "ticker", "side"]).ngroups) / (2 * len(sn)))
    if len(rd):
        for v, c in Counter(rd["size"].round(0)).most_common(12):
            emit("flat_run_sizes", size=float(v), n_runs=int(c),
                 mean_levels=float(rd.loc[rd["size"].round(0) == v, "n_levels"].mean()),
                 mean_px_lo=float(rd.loc[rd["size"].round(0) == v, "px_lo"].mean()),
                 mean_px_hi=float(rd.loc[rd["size"].round(0) == v, "px_hi"].mean()))
        print(rd.groupby(rd["size"].round(0)).agg(
            n=("n_levels", "size"), lv=("n_levels", "mean"),
            lo=("px_lo", "mean"), hi=("px_hi", "mean")).sort_values("n", ascending=False).head(10))

    # --- C. synchronous multi-level deltas (one agent moving a block) ---------
    lv = lv.sort_values(["ticker", "side", "px_c", "t"])
    lv["d"] = lv.groupby(["ticker", "side", "px_c"], observed=True)["size"].diff()
    ch = lv[(lv["d"].abs() > 1e-6)]
    print(f"  level-changes: {len(ch):,} of {len(lv):,} ({len(ch)/len(lv):.2%})")
    emit("churn", metric="level_change_rate", value=float(len(ch)) / len(lv))
    # per (snapshot, side): how many levels moved by the SAME signed amount
    syn = (ch.groupby(["t", "ticker", "side", ch["d"].round(2)], observed=True)
             .size().rename("k").reset_index())
    for k in (2, 3, 5, 10):
        n = int((syn["k"] >= k).sum())
        emit("synchrony", k_levels=k, n_events=n)
    big = syn[syn["k"] >= 3]
    print(f"  synchronous blocks (same delta at >=3 levels in one snapshot): {len(big):,}")
    if len(big):
        for v, c in Counter(big["d"].round(0)).most_common(12):
            emit("synchrony_deltas", delta=float(v), n_events=int(c))
        print("  common block deltas:", Counter(big['d'].round(0)).most_common(8))

    # --- C2. individual ORDER sizes, from level deltas -------------------------
    # a level's size is piecewise constant; each change is one (or few) order
    # events.  the delta distribution is the closest thing to per-order data.
    dd = ch["d"].abs().round(2)
    for v, c in Counter(dd[dd >= 1]).most_common(30):
        emit("delta_sizes", abs_delta=float(v), n=int(c),
             share=float(c) / max(1, (dd >= 1).sum()))
    print("  most common |level deltas| (~individual order sizes):",
          Counter(dd[dd >= 1]).most_common(12))
    for m_ in (100, 250, 500, 1000):
        emit("delta_quantization", modulus=m_,
             share=float(np.mean(np.isclose(np.mod(dd[dd >= 1], m_), 0, atol=1e-6))))

    # --- D. two-sided symmetry -------------------------------------------------
    # size at yes price p  vs  size at no price 100-p  (same implied yes level)
    # NOTE the two ladders are disjoint in implied-yes space (an uncrossed book),
    # so match by DISTANCE from the touch instead: yes bid k ticks below the best
    # yes bid vs the implied yes ask k ticks above the best yes ask.
    lv["px_dc"] = np.round(lv["px_c"].astype("float64") * 10).astype("int32")
    lv["best_dc"] = np.where(lv.side == "yes",
                             np.round(lv["yes_bid_c"] * 10),
                             np.round((100 - lv["yes_ask_c"]) * 10))
    lv["ticks_in"] = (lv["best_dc"] - lv["px_dc"]).astype("float64")
    y = (lv[(lv.side == "yes") & (lv.ticks_in >= 0)]
         [["t", "ticker", "ticks_in", "size"]].rename(columns={"size": "sz_y"}))
    n = (lv[(lv.side == "no") & (lv.ticks_in >= 0)]
         [["t", "ticker", "ticks_in", "size"]].rename(columns={"size": "sz_n"}))
    m = y.merge(n, on=["t", "ticker", "ticks_in"], how="inner")
    exact = float(np.mean(np.isclose(m.sz_y, m.sz_n, rtol=1e-9, atol=1e-6)))
    emit("symmetry", metric="exact_size_match_share_all", value=exact, n=len(m))
    print(f"  size(yes bid k ticks in) == size(no bid k ticks in) exactly: "
          f"{exact:.2%}  (n={len(m):,})")
    for lo, hi in ((0, 1), (1, 3), (3, 6), (6, 11), (11, 26), (26, 200)):
        g = m[(m.ticks_in >= lo) & (m.ticks_in < hi)]
        if len(g) > 100:
            emit("symmetry", metric=f"ticks_in_{lo}_{hi}",
                 value=float(np.mean(np.isclose(g.sz_y, g.sz_n, rtol=1e-9, atol=1e-6))),
                 n=len(g), corr=float(np.corrcoef(np.log1p(g.sz_y), np.log1p(g.sz_n))[0, 1]),
                 med_y=float(g.sz_y.median()), med_n=float(g.sz_n.median()))

    # --- E. cumulative depth profile & the LIP 'target size' knee --------------
    # cumulative size walking down from the touch, per side per snapshot
    lv2 = lv.copy()
    lv2["rank_from_touch"] = np.nan
    prof = []
    for side in ("yes", "no"):
        g = lv2[lv2.side == side]
        g = g.sort_values(["t", "ticker", "px_c"], ascending=[True, True, False])
        g["r"] = g.groupby(["t", "ticker"], observed=True).cumcount()
        g["cum"] = g.groupby(["t", "ticker"], observed=True)["size"].cumsum()
        for r in range(0, 12):
            s = g[g.r == r]
            if len(s) < 50:
                continue
            prof.append(dict(section="depth_profile", side=side, level_from_touch=r,
                             n=len(s), med_size=float(s["size"].median()),
                             mean_size=float(s["size"].mean()),
                             med_cum=float(s["cum"].median())))
    for p in prof:
        _rows.append(p)
    print(pd.DataFrame(prof).pivot_table(index="level_from_touch", columns="side",
                                         values=["med_size", "med_cum"]).head(12))

    # --- E2. depth near the mid (presence proxy that is not level-count driven)
    near = lv[(lv.px_c - lv.mid_c).abs() <= 5]
    dn = (near.groupby(["t", "ticker", "side"], observed=True)["size"].sum()
              .unstack("side").reset_index())
    dn = dn.merge(sn[["t", "ticker", "ttc_s", "spread_c", "mid_c"]], on=["t", "ticker"])
    dn["depth5"] = dn[["yes", "no"]].sum(axis=1)
    dn["utc_hour"] = pd.to_datetime(dn.t, unit="ms", utc=True).dt.hour
    hh = dn.groupby("utc_hour").agg(n=("depth5", "size"), depth5=("depth5", "median"),
                                    spread=("spread_c", "median"))
    print(hh)
    for k, r in hh.iterrows():
        emit("depth_by_hour_fine", utc_hour=int(k), n=int(r.n),
             median_depth_within_5c=float(r.depth5), median_spread_c=float(r.spread))
    dn.to_parquet(f"{SCRATCH}/kb_depth5.parquet", index=False)

    # --- F. presence through the market's life ---------------------------------
    sn["ttc_bucket"] = pd.cut(sn.ttc_s, [-1, 60, 120, 240, 360, 480, 600, 750, 901],
                              labels=["0-1m", "1-2m", "2-4m", "4-6m", "6-8m",
                                      "8-10m", "10-12.5m", "12.5-15m"])
    g = sn.groupby("ttc_bucket", observed=True).agg(
        n=("spread_c", "size"), spread=("spread_c", "median"),
        top_yes=("yes_bid_sz", "median"), top_no=("no_bid_sz", "median"),
        tot_yes=("tot_yes", "median"), tot_no=("tot_no", "median"),
        nlv=("n_yes_lv", "median"))
    print(g)
    for k, r in g.iterrows():
        emit("life_cycle", ttc_bucket=str(k), n=int(r.n), median_spread_c=float(r.spread),
             median_top_yes_sz=float(r.top_yes), median_top_no_sz=float(r.top_no),
             median_total_yes=float(r.tot_yes), median_total_no=float(r.tot_no),
             median_n_levels=float(r.nlv))
    flush()
    return lv, sn


# ------------------------------------------------------------- stage: pnlmap
PNL_SQL_BASE = """
WITH mk AS (
  SELECT ticker, result, close_ts,
         epoch_ms(close_time) AS close_ms
  FROM read_parquet('{corpus}/markets.parquet')
  WHERE source = 'api_full' AND result IN ('yes','no')
),
tr AS (
  SELECT t.ticker, t.ts, t.sec_to_close, t.count AS c,
         t.yes_price_cents AS ypc, t.taker_side,
         m.result,
         -- price the MAKER received, in cents (maker is passive side)
         CASE WHEN t.taker_side='yes' THEN t.yes_price_cents
              ELSE 100 - t.yes_price_cents END AS mk_px,
         -- did the side the maker SOLD win?
         CASE WHEN t.taker_side='yes' THEN (m.result='yes')
              ELSE (m.result='no') END AS mk_sold_won
  FROM read_parquet('{corpus}/trades.parquet') t
  JOIN mk m USING (ticker)
)
"""


def _duck():
    import duckdb
    con = duckdb.connect()
    con.execute("PRAGMA threads=12")
    return con


def stage_pnlmap():
    con = _duck()
    base = PNL_SQL_BASE.format(corpus=CORPUS)

    # 1. headline: the whole ecology's P&L accounting
    q = base + """
    SELECT sum(c) AS contracts,
           sum(c * (mk_px - 100*CASE WHEN mk_sold_won THEN 1 ELSE 0 END))/100.0 AS maker_pnl_usd,
           sum(0.07 * c * (ypc/100.0) * (1 - ypc/100.0)) AS taker_fee_usd,
           count(*) AS prints,
           count(DISTINCT ticker) AS markets
    FROM tr;
    """
    h = con.execute(q).df()
    print(h.T)
    r = h.iloc[0]
    emit("headline", metric="contracts", value=float(r.contracts))
    emit("headline", metric="prints", value=float(r.prints))
    emit("headline", metric="markets", value=float(r.markets))
    emit("headline", metric="maker_gross_pnl_usd", value=float(r.maker_pnl_usd))
    emit("headline", metric="maker_pnl_cents_per_contract",
         value=float(r.maker_pnl_usd) * 100 / float(r.contracts))
    emit("headline", metric="taker_fee_usd_unceiled", value=float(r.taker_fee_usd))
    emit("headline", metric="taker_net_pnl_usd",
         value=-float(r.maker_pnl_usd) - float(r.taker_fee_usd))

    # 2. the surface: maker P&L by price the maker received x time to close
    q = base + """
    SELECT CASE WHEN mk_px < 1 THEN '00-01'
                WHEN mk_px < 3 THEN '01-03'
                WHEN mk_px < 5 THEN '03-05'
                WHEN mk_px < 8 THEN '05-08'
                WHEN mk_px < 11 THEN '08-11'
                WHEN mk_px < 15 THEN '11-15'
                WHEN mk_px < 20 THEN '15-20'
                WHEN mk_px < 30 THEN '20-30'
                WHEN mk_px < 45 THEN '30-45'
                WHEN mk_px < 55 THEN '45-55'
                WHEN mk_px < 70 THEN '55-70'
                WHEN mk_px < 85 THEN '70-85'
                WHEN mk_px < 95 THEN '85-95'
                ELSE '95-100' END AS px_bucket,
           CASE WHEN sec_to_close < 60 THEN '0-1m'
                WHEN sec_to_close < 120 THEN '1-2m'
                WHEN sec_to_close < 240 THEN '2-4m'
                WHEN sec_to_close < 360 THEN '4-6m'
                WHEN sec_to_close < 540 THEN '6-9m'
                WHEN sec_to_close < 720 THEN '9-12m'
                ELSE '12-15m' END AS ttc_bucket,
           sum(c) AS contracts,
           avg(mk_px) AS avg_maker_px,
           sum(c * CASE WHEN mk_sold_won THEN 1 ELSE 0 END)/sum(c) AS fill_win_rate,
           sum(c * (mk_px - 100*CASE WHEN mk_sold_won THEN 1 ELSE 0 END))/sum(c) AS maker_c_per_ct,
           sum(0.07*c*(ypc/100.0)*(1-ypc/100.0))*100/sum(c) AS taker_fee_c_per_ct
    FROM tr GROUP BY 1,2 ORDER BY 1,2;
    """
    s = con.execute(q).df()
    piv = s.pivot(index="px_bucket", columns="ttc_bucket", values="maker_c_per_ct")
    print("\nMAKER c/contract by (price maker received) x (time to close):")
    print(piv.round(2).to_string())
    for _, row in s.iterrows():
        emit("pnl_surface", px_bucket=row.px_bucket, ttc_bucket=row.ttc_bucket,
             contracts=float(row.contracts), avg_maker_px=float(row.avg_maker_px),
             fill_win_rate=float(row.fill_win_rate),
             maker_c_per_ct=float(row.maker_c_per_ct),
             taker_fee_c_per_ct=float(row.taker_fee_c_per_ct))

    # 3. per-market maker P&L -> market-clustered t-stats, and by regime
    q = base + """
    SELECT ticker, sum(c) AS contracts,
           sum(c*(mk_px - 100*CASE WHEN mk_sold_won THEN 1 ELSE 0 END))/100.0 AS maker_usd,
           sum(0.07*c*(ypc/100.0)*(1-ypc/100.0)) AS fee_usd
    FROM tr GROUP BY 1;
    """
    pm = con.execute(q).df()
    mk = pd.read_parquet(f"{CORPUS}/markets.parquet",
                         columns=["ticker", "close_time", "volume", "result"])
    pm = pm.merge(mk, on="ticker")
    pm["utc_hour"] = pm.close_time.dt.hour
    pm["dow"] = pm.close_time.dt.dayofweek
    pm["date"] = pm.close_time.dt.date
    pm["maker_c_per_ct"] = pm.maker_usd * 100 / pm.contracts
    pm.to_parquet(f"{SCRATCH}/kb_pm.parquet", index=False)
    x = pm.maker_c_per_ct.values
    print(f"\nper-market maker c/ct: mean {x.mean():.3f} median {np.median(x):.3f} "
          f"sd {x.std():.3f} n={len(x)} t={x.mean()/(x.std()/np.sqrt(len(x))):.2f}")
    emit("per_market", metric="maker_c_per_ct_mean", value=float(x.mean()),
         n=len(x), t=float(x.mean() / (x.std() / np.sqrt(len(x)))))
    emit("per_market", metric="maker_usd_per_market_mean",
         value=float(pm.maker_usd.mean()), n=len(pm),
         t=float(pm.maker_usd.mean() / (pm.maker_usd.std() / np.sqrt(len(pm)))))
    emit("per_market", metric="taker_fee_usd_per_market_mean",
         value=float(pm.fee_usd.mean()), n=len(pm))
    flush()
    return pm


# -------------------------------------------------------------- stage: regime
PX_CASE = """CASE WHEN mk_px < 1 THEN '00-01' WHEN mk_px < 3 THEN '01-03'
       WHEN mk_px < 5 THEN '03-05' WHEN mk_px < 8 THEN '05-08'
       WHEN mk_px < 11 THEN '08-11' WHEN mk_px < 15 THEN '11-15'
       WHEN mk_px < 20 THEN '15-20' WHEN mk_px < 30 THEN '20-30'
       WHEN mk_px < 45 THEN '30-45' WHEN mk_px < 55 THEN '45-55'
       WHEN mk_px < 70 THEN '55-70' WHEN mk_px < 85 THEN '70-85'
       WHEN mk_px < 95 THEN '85-95' ELSE '95-100' END"""
TTC_CASE = """CASE WHEN sec_to_close < 60 THEN '0-1m' WHEN sec_to_close < 120 THEN '1-2m'
       WHEN sec_to_close < 240 THEN '2-4m' WHEN sec_to_close < 360 THEN '4-6m'
       WHEN sec_to_close < 540 THEN '6-9m' WHEN sec_to_close < 720 THEN '9-12m'
       ELSE '12-15m' END"""

CELL_PARQ = f"{SCRATCH}/kb_cells.parquet"


def stage_cells():
    con = _duck()
    base = PNL_SQL_BASE.format(corpus=CORPUS)
    q = base + f"""
    SELECT ticker, {PX_CASE} AS px_bucket, {TTC_CASE} AS ttc_bucket,
           sum(c) AS contracts,
           sum(c*mk_px) AS px_ct,
           sum(c*CASE WHEN mk_sold_won THEN 1 ELSE 0 END) AS won_ct,
           sum(c*(mk_px - 100*CASE WHEN mk_sold_won THEN 1 ELSE 0 END)) AS pnl_c,
           sum(0.07*c*(ypc/100.0)*(1-ypc/100.0)) AS fee_usd,
           sum(CASE WHEN taker_side='yes' THEN c ELSE 0 END) AS taker_yes_ct
    FROM tr GROUP BY 1,2,3;
    """
    d = con.execute(q).df()
    d.to_parquet(CELL_PARQ, index=False)
    print(f"cells {len(d):,}  markets {d.ticker.nunique()}")


def _clustered(df, val_col="pnl_c", wt_col="contracts", by=None):
    """Per-market mean of (P&L cents / contract) -> equal-weight market t-stat."""
    g = df.groupby("ticker", observed=True)[[val_col, wt_col]].sum()
    g = g[g[wt_col] > 0]
    x = (g[val_col] / g[wt_col]).values
    n = len(x)
    if n < 2:
        return np.nan, np.nan, n
    return float(x.mean()), float(x.mean() / (x.std(ddof=1) / np.sqrt(n))), n


def stage_regime():
    d = pd.read_parquet(CELL_PARQ)
    mk = pd.read_parquet(f"{CORPUS}/markets.parquet",
                         columns=["ticker", "close_time", "volume", "result"])
    d = d.merge(mk, on="ticker")
    d["utc_hour"] = d.close_time.dt.hour
    d["dow"] = d.close_time.dt.dayofweek
    d["date"] = d.close_time.dt.date
    d["half"] = np.where(d.close_time < pd.Timestamp("2026-07-20", tz="UTC"), "H1", "H2")

    # ---- surface with market-clustered t-stats
    print("\n== maker c/ct surface with clustered t (px bucket x ttc bucket)")
    out = []
    for (pb, tb), g in d.groupby(["px_bucket", "ttc_bucket"], observed=True):
        m, t, n = _clustered(g)
        ct = g.contracts.sum()
        agg = g.pnl_c.sum() / ct
        out.append(dict(px_bucket=pb, ttc_bucket=tb, contracts=ct,
                        maker_c_per_ct_agg=agg, maker_c_per_ct_mkt=m,
                        t_clustered=t, n_markets=n,
                        fill_win=g.won_ct.sum() / ct,
                        avg_px=g.px_ct.sum() / ct))
    o = pd.DataFrame(out)
    for _, r in o.iterrows():
        emit("surface_t", **{k: (float(v) if isinstance(v, (int, float, np.floating)) else v)
                             for k, v in r.items()})
    print(o.pivot(index="px_bucket", columns="ttc_bucket",
                  values="t_clustered").round(1).to_string())

    # ---- headline splits
    def blk(name, sub):
        m, t, n = _clustered(sub)
        ct = sub.contracts.sum()
        agg = sub.pnl_c.sum() / ct if ct else np.nan
        fee = sub.fee_usd.sum()
        emit("split", split=name, contracts=float(ct), maker_c_per_ct_agg=float(agg),
             maker_c_per_ct_mkt=m, t_clustered=t, n_markets=n,
             taker_fee_c_per_ct=float(fee * 100 / ct) if ct else np.nan)
        print(f"  {name:<22} ct={ct:12,.0f}  agg={agg:6.3f}c  mkt={m:6.3f}c  "
              f"t={t:6.2f}  n={n:5d}  fee={fee*100/ct:5.3f}c")

    print("\n== maker c/ct by regime (ALL prices, ALL ttc)")
    blk("ALL", d)
    blk("H1 (Jun17-Jul19)", d[d.half == "H1"])
    blk("H2 (Jul20-Aug23)", d[d.half == "H2"])
    for h in range(24):
        blk(f"utc_hour={h:02d}", d[d.utc_hour == h])
    for w, nm in enumerate(["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]):
        blk(f"dow={nm}", d[d.dow == w])
    blk("weekend(Sat/Sun)", d[d.dow >= 5])
    blk("weekday", d[d.dow < 5])
    # US session (13:00-21:00 UTC = 9-17 ET) vs Asia/overnight
    blk("US_hours 13-21Z", d[(d.utc_hour >= 13) & (d.utc_hour < 21)])
    blk("overnight 01-09Z", d[(d.utc_hour >= 1) & (d.utc_hour < 9)])

    # ---- the FLB band specifically, by regime
    fl = d[(d.px_bucket.isin(["11-15", "15-20"])) &
           (d.ttc_bucket.isin(["4-6m", "6-9m", "9-12m", "12-15m"]))]
    print("\n== FLB band (maker sells 11-20c, 4-15m to close) by regime")
    blk("FLB ALL", fl)
    blk("FLB H1", fl[fl.half == "H1"])
    blk("FLB H2", fl[fl.half == "H2"])
    blk("FLB weekend", fl[fl.dow >= 5])
    blk("FLB weekday", fl[fl.dow < 5])
    blk("FLB US 13-21Z", fl[(fl.utc_hour >= 13) & (fl.utc_hour < 21)])
    blk("FLB overnight 01-09Z", fl[(fl.utc_hour >= 1) & (fl.utc_hour < 9)])
    for h in range(24):
        blk(f"FLB utc_hour={h:02d}", fl[fl.utc_hour == h])

    # ---- weekly time series (edge decay?)
    d["week"] = pd.to_datetime(d.close_time).dt.to_period("W").astype(str)
    print("\n== weekly")
    for w, g in d.groupby("week"):
        m, t, n = _clustered(g)
        gf = fl[fl.week == w] if "week" in fl.columns else None
        emit("weekly", week=w, contracts=float(g.contracts.sum()),
             maker_c_per_ct_mkt=m, t_clustered=t, n_markets=n)
        print(f"  {w}  n={n:4d}  maker={m:6.3f}c t={t:5.2f}")
    flush()
    return d


# ---------------------------------------------------------------- stage: flow
MIN_PARQ = f"{SCRATCH}/kb_minutes.parquet"


def stage_minutes():
    """market x minute panel: taker order-flow imbalance + realized mispricing."""
    con = _duck()
    q = f"""
    WITH mk AS (
      SELECT ticker, result FROM read_parquet('{CORPUS}/markets.parquet')
      WHERE source='api_full' AND result IN ('yes','no')
    ),
    t AS (
      SELECT tr.ticker,
             CAST(floor(tr.sec_to_close/60) AS INT) AS tau,
             tr.count AS c, tr.yes_price_cents AS y, tr.taker_side,
             m.result
      FROM read_parquet('{CORPUS}/trades.parquet') tr JOIN mk m USING (ticker)
    )
    SELECT ticker, tau, result,
           sum(c) AS vol,
           sum(CASE WHEN taker_side='yes' THEN c ELSE 0 END) AS yes_ct,
           sum(CASE WHEN taker_side='no'  THEN c ELSE 0 END) AS no_ct,
           sum(c*y)/sum(c) AS wpx,
           sum(CASE WHEN taker_side='yes' THEN c*y ELSE 0 END)
             / nullif(sum(CASE WHEN taker_side='yes' THEN c ELSE 0 END),0) AS wpx_y,
           sum(CASE WHEN taker_side='no'  THEN c*y ELSE 0 END)
             / nullif(sum(CASE WHEN taker_side='no'  THEN c ELSE 0 END),0) AS wpx_n,
           count(*) AS prints
    FROM t GROUP BY 1,2,3;
    """
    d = con.execute(q).df()
    cd = pd.read_parquet(f"{CORPUS}/candles.parquet",
                         columns=["ticker", "min_to_close", "yes_bid_close",
                                  "yes_ask_close", "volume"])
    cd = cd[(cd.min_to_close >= 0) & (cd.min_to_close <= 15)]
    cd["tau"] = cd.min_to_close.astype(int)
    cd["mid"] = (cd.yes_bid_close + cd.yes_ask_close) / 2
    cd["spr"] = cd.yes_ask_close - cd.yes_bid_close
    d = d.merge(cd[["ticker", "tau", "mid", "spr"]], on=["ticker", "tau"], how="left")
    d = d.sort_values(["ticker", "tau"], ascending=[True, False])
    d["ofi_"] = (d.yes_ct - d.no_ct) / d.vol
    g = d.groupby("ticker", observed=True)
    d["ofi_prev"] = g["ofi_"].shift(1)      # the PREVIOUS minute (tau+1)
    d["mid_next"] = g["mid"].shift(-1)     # end of the NEXT minute (tau-1)
    d["wpx_next"] = g["wpx"].shift(-1)
    d["vol_next"] = g["vol"].shift(-1)
    d["wpx_y_next"] = g["wpx_y"].shift(-1)
    d["wpx_n_next"] = g["wpx_n"].shift(-1)
    d["yes_ct_next"] = g["yes_ct"].shift(-1)
    d["no_ct_next"] = g["no_ct"].shift(-1)
    d["ofi"] = d["ofi_"]
    d["win"] = (d.result == "yes").astype(float)
    d["e_next"] = d.wpx_next - 100 * d.win      # realized yes-overpricing next min
    d["e_now"] = d.wpx - 100 * d.win
    # honest per-side maker P&L on the fills you would actually receive next minute
    d["mk_sell_yes_next"] = d.wpx_y_next - 100 * d.win     # hit by yes-takers
    d["mk_sell_no_next"] = 100 * d.win - d.wpx_n_next      # hit by no-takers
    d["drift"] = d.mid_next - d.mid             # quote drift over the next minute
    d.to_parquet(MIN_PARQ, index=False)
    print(f"minutes {len(d):,}  markets {d.ticker.nunique()}")
    print(d[["tau", "vol", "ofi", "mid", "drift", "e_next"]].describe().T)


def _wclus(df, y, w=None, by="ticker"):
    """market-clustered mean and t of y (optionally contract-weighted within market)."""
    df = df.dropna(subset=[y] + ([w] if w else []))
    if w:
        num = df.groupby(by, observed=True).apply(
            lambda g: np.average(g[y], weights=g[w]) if g[w].sum() > 0 else np.nan,
            include_groups=False)
    else:
        num = df.groupby(by, observed=True)[y].mean()
    x = num.dropna().values
    if len(x) < 3:
        return np.nan, np.nan, len(x)
    return float(x.mean()), float(x.mean() / (x.std(ddof=1) / np.sqrt(len(x)))), len(x)


def stage_flow():
    d = pd.read_parquet(MIN_PARQ)
    d = d[(d.tau >= 1) & (d.tau <= 14) & (d.vol > 0) & d.mid.notna()]
    print(f"panel {len(d):,} market-minutes, {d.ticker.nunique()} markets")
    emit("flow_meta", metric="n_market_minutes", value=len(d))
    emit("flow_meta", metric="n_markets", value=int(d.ticker.nunique()))

    # pre-registered grid: OFI quintile x (all, tau band), outcomes = drift, e_next
    d["ofi_q"] = pd.qcut(d.ofi, 5, labels=["Q1 sell", "Q2", "Q3", "Q4", "Q5 buy"])
    d["tau_band"] = pd.cut(d.tau, [0, 2, 4, 9, 14],
                           labels=["1-2m", "3-4m", "5-9m", "10-14m"])
    print("\n== OFI quintile -> next-minute quote drift (c) and realized yes-overpricing (c)")
    for band in ["ALL"] + list(d.tau_band.cat.categories):
        sub = d if band == "ALL" else d[d.tau_band == band]
        for q in d.ofi_q.cat.categories:
            g = sub[sub.ofi_q == q]
            md, td, nd = _wclus(g, "drift")
            me, te, ne = _wclus(g, "e_next", "vol_next")
            emit("ofi_bucket", tau_band=band, ofi_q=str(q), n_obs=len(g),
                 mean_ofi=float(g.ofi.mean()), drift_c=md, t_drift=td, n_mkt=nd,
                 e_next_c=me, t_e_next=te)
            print(f"  {band:<7} {q:<8} n={len(g):6d} ofi={g.ofi.mean():+.3f} "
                  f"drift={md:+.3f}c (t={td:+.1f})  e_next={me:+.3f}c (t={te:+.1f})")

    # continuous: correlation of ofi with drift, and with e_next, per market then pooled
    for col, wt in (("drift", None), ("e_next", "vol_next")):
        sub = d.dropna(subset=[col, "ofi"])
        b = []
        for tk, g in sub.groupby("ticker", observed=True):
            if len(g) > 5 and g.ofi.std() > 1e-9:
                b.append(np.polyfit(g.ofi, g[col], 1)[0])
        b = np.array(b)
        emit("ofi_slope", outcome=col, mean_slope_c_per_unit_ofi=float(b.mean()),
             t=float(b.mean() / (b.std(ddof=1) / np.sqrt(len(b)))), n_markets=len(b))
        print(f"  per-market slope d({col})/d(OFI): {b.mean():+.3f} c "
              f"(t={b.mean()/(b.std(ddof=1)/np.sqrt(len(b))):+.2f}, n={len(b)})")

    # ---- the honest maker version: P&L of the fills you would actually get
    # "lean with the flow": after yes-buying pressure, sell only NO (= buy YES);
    # after no-buying pressure, sell only YES.  Fills = the real prints that hit
    # that side in the next minute.
    print("\n== maker P&L (c/ct) of each side's real fills, by OFI quintile")
    for band in ["ALL"] + list(d.tau_band.cat.categories):
        sub = d if band == "ALL" else d[d.tau_band == band]
        for q in d.ofi_q.cat.categories:
            g = sub[sub.ofi_q == q]
            my, ty, ny = _wclus(g, "mk_sell_yes_next", "yes_ct_next")
            mn, tn, nn = _wclus(g, "mk_sell_no_next", "no_ct_next")
            emit("maker_side_by_ofi", tau_band=band, ofi_q=str(q), n_obs=len(g),
                 sell_yes_c=my, t_sell_yes=ty, sell_no_c=mn, t_sell_no=tn,
                 lean_with_flow_c=(mn if "buy" in str(q) else my))
            print(f"  {band:<7} {q:<8} sellYES={my:+.3f}c (t={ty:+.1f})   "
                  f"sellNO={mn:+.3f}c (t={tn:+.1f})")
    # split-half of the headline lean-with-flow contrast
    mkm = pd.read_parquet(f"{CORPUS}/markets.parquet", columns=["ticker", "close_time"])
    d = d.merge(mkm, on="ticker", how="left")
    d["half"] = np.where(d.close_time < pd.Timestamp("2026-07-20", tz="UTC"), "H1", "H2")
    print("\n== lean-with-flow contrast, split-half and by tau band")
    for h in ["ALL", "H1", "H2"]:
        sub = d if h == "ALL" else d[d.half == h]
        hi = sub[sub.ofi_q == "Q5 buy"]
        lo = sub[sub.ofi_q == "Q1 sell"]
        a, ta, _ = _wclus(hi, "mk_sell_no_next", "no_ct_next")     # with the flow
        b, tb, _ = _wclus(hi, "mk_sell_yes_next", "yes_ct_next")   # against
        c_, tc, _ = _wclus(lo, "mk_sell_yes_next", "yes_ct_next")  # with the flow
        e_, te, _ = _wclus(lo, "mk_sell_no_next", "no_ct_next")    # against
        emit("lean_split", half=h, q5_with_flow_c=a, t=ta, q5_against_c=b, t_against=tb,
             q1_with_flow_c=c_, t_q1=tc, q1_against_c=e_, t_q1_against=te)
        print(f"  {h}: Q5 with-flow(sell NO)={a:+.3f}c t={ta:+.1f} | against(sell YES)={b:+.3f}c t={tb:+.1f}")
        print(f"      Q1 with-flow(sell YES)={c_:+.3f}c t={tc:+.1f} | against(sell NO)={e_:+.3f}c t={te:+.1f}")

    # does the drift REVERSE?  ofi_t -> drift over minute t+1 vs t+2
    d = d.sort_values(["ticker", "tau"], ascending=[True, False])
    d["drift2"] = d.groupby("ticker", observed=True)["drift"].shift(-1)
    for q in d.ofi_q.cat.categories:
        g = d[d.ofi_q == q]
        m1, t1, _ = _wclus(g, "drift")
        m2, t2, _ = _wclus(g, "drift2")
        emit("drift_persistence", ofi_q=str(q), drift_t1=m1, t1=t1,
             drift_t2=m2, t2=t2)
        print(f"  {q:<8} drift(t+1)={m1:+.3f} (t={t1:+.1f})  drift(t+2)={m2:+.3f} (t={t2:+.1f})")
    flush()
    return d


# ------------------------------------------------------------ stage: presence
def stage_presence():
    """Quote-side MM presence over the whole corpus + does it predict pricing?"""
    cd = pd.read_parquet(f"{CORPUS}/candles.parquet",
                         columns=["ticker", "min_to_close", "yes_bid_close",
                                  "yes_ask_close", "volume", "price_close"])
    mk = pd.read_parquet(f"{CORPUS}/markets.parquet",
                         columns=["ticker", "close_time", "result", "volume", "source"])
    mk = mk[mk.source == "api_full"]
    cd = cd.merge(mk[["ticker", "close_time", "result"]], on="ticker")
    cd = cd[(cd.min_to_close >= 0) & (cd.min_to_close <= 14)]
    cd["spr"] = cd.yes_ask_close - cd.yes_bid_close
    cd["mid"] = (cd.yes_ask_close + cd.yes_bid_close) / 2
    cd["one_sided"] = ((cd.yes_bid_close <= 0) | (cd.yes_ask_close >= 100)).astype(float)
    cd["utc_hour"] = cd.close_time.dt.hour
    cd["dow"] = cd.close_time.dt.dayofweek
    cd["mid_band"] = pd.cut(cd.mid, [-1, 10, 25, 40, 60, 75, 90, 101],
                            labels=["<10", "10-25", "25-40", "40-60", "60-75",
                                    "75-90", ">90"])
    print(f"candle rows {len(cd):,}, markets {cd.ticker.nunique()}")

    print("\n== quoted spread (c) by mid band x minutes-to-close  (tick is 0.1c "
          "below 10c / above 90c, 1c in between)")
    p = cd.pivot_table(index="mid_band", columns="min_to_close", values="spr",
                       aggfunc="median", observed=True)
    print(p.round(2).to_string())
    for mb in cd.mid_band.cat.categories:
        for t in range(15):
            g = cd[(cd.mid_band == mb) & (cd.min_to_close == t)]
            if len(g) > 50:
                emit("spread_grid", mid_band=str(mb), min_to_close=t, n=len(g),
                     median_spread_c=float(g.spr.median()),
                     mean_spread_c=float(g.spr.mean()),
                     one_sided_share=float(g.one_sided.mean()))

    # presence by hour / dow, holding the mid band fixed at 40-60 (1c tick zone)
    core = cd[(cd.mid_band == "40-60") & (cd.min_to_close.between(2, 14))]
    print("\n== ATM (mid 40-60c, tau 2-14m) spread & one-sidedness by UTC hour")
    h = core.groupby("utc_hour").agg(n=("spr", "size"), spr=("spr", "mean"),
                                     spr_med=("spr", "median"),
                                     wide=("spr", lambda s: float((s > 1).mean())),
                                     one=("one_sided", "mean"),
                                     vol=("volume", "median"))
    print(h.round(3).to_string())
    for k, r in h.iterrows():
        emit("presence_hour", utc_hour=int(k), n=int(r.n), mean_spread_c=float(r.spr),
             median_spread_c=float(r.spr_med), share_spread_gt_1c=float(r.wide),
             one_sided_share=float(r.one), median_minute_volume=float(r.vol))
    print("\n== same, by day of week")
    w = core.groupby("dow").agg(n=("spr", "size"), spr=("spr", "mean"),
                                wide=("spr", lambda s: float((s > 1).mean())),
                                one=("one_sided", "mean"), vol=("volume", "median"))
    print(w.round(3).to_string())
    for k, r in w.iterrows():
        emit("presence_dow", dow=int(k), n=int(r.n), mean_spread_c=float(r.spr),
             share_spread_gt_1c=float(r.wide), one_sided_share=float(r.one),
             median_minute_volume=float(r.vol))

    # ---- does WIDER quoting (= weaker MM presence) predict a bigger passive edge?
    pm = core.groupby("ticker").agg(mean_spr=("spr", "mean"), n=("spr", "size"),
                                    vol=("volume", "sum"))
    pm = pm[pm.n >= 5]
    pm["wide_share"] = core.assign(w=(core.spr > 1).astype(float)).groupby("ticker")["w"].mean()
    cell = pd.read_parquet(CELL_PARQ)
    tot = cell.groupby("ticker", observed=True)[["contracts", "pnl_c"]].sum()
    tot["maker_c"] = tot.pnl_c / tot.contracts
    j = pm.join(tot[["maker_c", "contracts"]], how="inner").dropna()
    print(f"\n== maker c/ct by MM-presence proxy (n={len(j)})")
    for proxy, asc in (("wide_share", True), ("vol", True)):
        j["_q"] = pd.qcut(j[proxy].rank(method="first"), 5,
                          labels=[f"Q{i}" for i in range(1, 6)])
        print(f"  -- proxy = {proxy} (Q1 = lowest)")
        for q, g in j.groupby("_q", observed=True):
            x = g.maker_c.values
            emit("presence_quintile", proxy=proxy, q=str(q), n_markets=len(g),
                 proxy_mean=float(g[proxy].mean()), maker_c_per_ct=float(x.mean()),
                 t=float(x.mean() / (x.std(ddof=1) / np.sqrt(len(x)))),
                 median_contracts=float(g.contracts.median()))
            print(f"     {q} n={len(g):5d} {proxy}={g[proxy].mean():.4g} "
                  f"maker={x.mean():+.3f}c t={x.mean()/(x.std(ddof=1)/np.sqrt(len(x))):+.2f}")
    flush()
    return cd, j


# ---------------------------------------------------------------- stage: skew
def stage_skew():
    """Value of skewing a two-sided maker ladder with the previous minute's flow."""
    d = pd.read_parquet(MIN_PARQ)
    d = d[(d.tau >= 1) & (d.tau <= 14) & (d.vol > 0)].copy()
    mkm = pd.read_parquet(f"{CORPUS}/markets.parquet", columns=["ticker", "close_time"])
    d = d.merge(mkm, on="ticker", how="left")
    d["half"] = np.where(d.close_time < pd.Timestamp("2026-07-20", tz="UTC"), "H1", "H2")
    d["ofi"] = (d.yes_ct - d.no_ct) / d.vol

    def pnl(sel_yes, sel_no, sub):
        """contract-weighted P&L per market of a policy, then equal-weight markets."""
        num = (np.where(sel_yes, sub.yes_ct_next.fillna(0) * sub.mk_sell_yes_next.fillna(0), 0)
               + np.where(sel_no, sub.no_ct_next.fillna(0) * sub.mk_sell_no_next.fillna(0), 0))
        den = (np.where(sel_yes, sub.yes_ct_next.fillna(0), 0)
               + np.where(sel_no, sub.no_ct_next.fillna(0), 0))
        t = pd.DataFrame({"ticker": sub.ticker.values, "num": num, "den": den})
        g = t.groupby("ticker", observed=True)[["num", "den"]].sum()
        g = g[g.den > 0]
        x = (g.num / g.den).values
        return float(x.mean()), float(x.mean() / (x.std(ddof=1) / np.sqrt(len(x)))), len(x)

    grid = []
    for thr in (0.0, 0.10, 0.20, 0.30, 0.40):
        for half in ("ALL", "H1", "H2"):
            sub = d if half == "ALL" else d[d.half == half]
            up = (sub.ofi > thr).values
            dn = (sub.ofi < -thr).values
            flat = ~up & ~dn
            pol = {
                "both_always": (np.ones(len(sub), bool), np.ones(len(sub), bool)),
                "with_flow_only": (dn | (flat & False), up | (flat & False)),
                "against_flow_only": (up, dn),
                "both_but_drop_pressured": (~up, ~dn),
            }
            for nm, (sy, sn_) in pol.items():
                m, t, n = pnl(sy, sn_, sub)
                grid.append(dict(section="skew_grid", threshold=thr, half=half,
                                 policy=nm, maker_c_per_ct=m, t=t, n_markets=n))
    g = pd.DataFrame(grid)
    for _, r in g.iterrows():
        _rows.append(dict(r))
    print(g.pivot_table(index=["threshold", "policy"], columns="half",
                        values=["maker_c_per_ct", "t"]).round(3).to_string())

    # directional control: "always sell NO" (structurally long BTC) vs the skew
    for half in ("ALL", "H1", "H2"):
        sub = d if half == "ALL" else d[d.half == half]
        for nm, (sy, sn_) in (("always_sell_no", (np.zeros(len(sub), bool), np.ones(len(sub), bool))),
                              ("always_sell_yes", (np.ones(len(sub), bool), np.zeros(len(sub), bool)))):
            m, t, n = pnl(sy, sn_, sub)
            emit("skew_control", half=half, policy=nm, maker_c_per_ct=m, t=t, n_markets=n)
            print(f"  {half:<4} {nm:<16} {m:+.3f}c t={t:+.2f} n={n}")
    flush()
    return d


# --------------------------------------------------------------- stage: flow2
def stage_flow2():
    """De-confounded flow test.

    Raw maker P&L per side is dominated by WHERE the price is, so compare each
    fill against the average maker P&L of fills at the same (price bucket, tau)
    and ask whether last minute's order-flow imbalance adds anything.
    Benchmark is fitted on H1 and applied out-of-sample to H2 as well as
    in-sample for reference.
    """
    d = pd.read_parquet(MIN_PARQ)
    d = d[(d.tau >= 1) & (d.tau <= 14) & (d.vol > 0)].copy()
    mkm = pd.read_parquet(f"{CORPUS}/markets.parquet", columns=["ticker", "close_time"])
    d = d.merge(mkm, on="ticker", how="left")
    d["half"] = np.where(d.close_time < pd.Timestamp("2026-07-20", tz="UTC"), "H1", "H2")
    d["ofi"] = (d.yes_ct - d.no_ct) / d.vol
    d["taub"] = pd.cut(d.tau, [0, 2, 4, 9, 14], labels=["1-2m", "3-4m", "5-9m", "10-14m"])
    edges = [0, 1, 3, 5, 8, 11, 15, 20, 30, 45, 55, 70, 85, 92, 97, 100.001]
    lab = [f"{edges[i]:g}-{edges[i+1]:g}" for i in range(len(edges) - 1)]
    d["pb_y"] = pd.cut(d.wpx_y_next, edges, labels=lab, right=False)
    d["pb_n"] = pd.cut(100 - d.wpx_n_next, edges, labels=lab, right=False)  # NO price

    long = []
    for side, pcol, wcol, pbcol in (("yes", "mk_sell_yes_next", "yes_ct_next", "pb_y"),
                                    ("no", "mk_sell_no_next", "no_ct_next", "pb_n")):
        s = d[["ticker", "half", "taub", "ofi", pcol, wcol, pbcol]].copy()
        s.columns = ["ticker", "half", "taub", "ofi", "pnl", "ct", "pb"]
        s["side"] = side
        long.append(s)
    L = pd.concat(long, ignore_index=True)
    L = L[(L.ct > 0) & L.pnl.notna() & L.pb.notna()]
    print(f"fills panel {len(L):,} (market, minute, side) cells, "
          f"{L.ct.sum()/1e6:.0f}M contracts")

    for fit in ("full", "H1"):
        src = L if fit == "full" else L[L.half == "H1"]
        bench = (src.assign(w=src.ct * src.pnl)
                    .groupby(["side", "pb", "taub"], observed=True)[["w", "ct"]].sum())
        bench["mu"] = bench.w / bench.ct
        L2 = L.join(bench["mu"], on=["side", "pb", "taub"])
        L2["res"] = L2.pnl - L2.mu
        L2["ofi_signed"] = np.where(L2.side == "yes", L2.ofi, -L2.ofi)  # + = your side was aggressed
        L2["q"] = pd.qcut(L2.ofi_signed, 5, labels=["Q1", "Q2", "Q3", "Q4", "Q5"])
        evals = ["ALL"] if fit == "full" else ["H1", "H2"]
        for ev in evals:
            sub = L2 if ev == "ALL" else L2[L2.half == ev]
            print(f"\n== benchmark fit on {fit}, evaluated on {ev}: "
                  f"residual maker c/ct by 'my side was the aggressed side' quintile")
            for q in ["Q1", "Q2", "Q3", "Q4", "Q5"]:
                g = sub[sub.q == q]
                r = g.groupby("ticker", observed=True).apply(
                    lambda x: np.average(x.res, weights=x.ct), include_groups=False)
                m, t, n = r.mean(), r.mean() / (r.std(ddof=1) / np.sqrt(len(r))), len(r)
                emit("flow_resid", fit=fit, eval=ev, q=q, mean_ofi_signed=float(g.ofi_signed.mean()),
                     resid_c_per_ct=float(m), t=float(t), n_markets=int(n),
                     contracts=float(g.ct.sum()))
                print(f"  {q} ofi_signed={g.ofi_signed.mean():+.3f} "
                      f"resid={m:+.4f}c t={t:+.2f} n={n} ct={g.ct.sum()/1e6:.0f}M")
            # continuous slope, clustered
            b = []
            for tk, g in sub.groupby("ticker", observed=True):
                if len(g) > 5 and g.ofi_signed.std() > 1e-9:
                    W = g.ct.values
                    X = g.ofi_signed.values
                    Y = g.res.values
                    xb = np.average(X, weights=W)
                    yb = np.average(Y, weights=W)
                    den = np.sum(W * (X - xb) ** 2)
                    if den > 0:
                        b.append(np.sum(W * (X - xb) * (Y - yb)) / den)
            b = np.array(b)
            tt = b.mean() / (b.std(ddof=1) / np.sqrt(len(b)))
            emit("flow_resid_slope", fit=fit, eval=ev, slope_c_per_unit=float(b.mean()),
                 t=float(tt), n_markets=len(b))
            print(f"  slope d(resid)/d(ofi_signed) = {b.mean():+.3f}c  t={tt:+.2f}  n={len(b)}")
    flush()


# -------------------------------------------------------------- stage: agents
def stage_agents():
    """How many distinct quoting agents can be resolved, and are they ever away?"""
    lv = pd.read_parquet(BOOK_PARQ)
    sn = pd.read_parquet(SNAP_PARQ)
    mk = pd.read_parquet(f"{CORPUS}/markets.parquet", columns=["ticker", "close_ts"])
    sn = sn.merge(mk, on="ticker", how="left")
    sn["ttc_s"] = sn.close_ts - sn.t / 1000.0
    sn["utc_hour"] = pd.to_datetime(sn.t, unit="ms", utc=True).dt.hour
    lv = lv.merge(sn[["t", "ticker", "yes_bid_c", "yes_ask_c", "ttc_s", "utc_hour"]],
                  on=["t", "ticker"], how="left")
    lv["mid"] = (lv.yes_bid_c + lv.yes_ask_c) / 2
    lv["dist"] = np.where(lv.side == "yes", lv.mid - lv.px_c, lv.px_c - (100 - lv.mid))

    # per (snapshot, side): the modal repeated size and how much depth it explains
    rows = []
    for (t, tk, side), g in lv.groupby(["t", "ticker", "side"], observed=True, sort=False):
        s = g["size"].values
        tot = s.sum()
        if len(s) < 5 or tot <= 0:
            continue
        vals, cnts = np.unique(np.round(s, 2), return_counts=True)
        k = int(np.argmax(np.where(vals >= 200, cnts, 0)))
        rows.append((t, tk, side, float(vals[k]), int(cnts[k]), len(s), float(tot),
                     float(vals[k] * cnts[k] / tot), float(g.utc_hour.iloc[0]),
                     float(g.ttc_s.iloc[0])))
    a = pd.DataFrame(rows, columns=["t", "ticker", "side", "modal_size", "modal_n",
                                    "n_levels", "tot", "modal_depth_share",
                                    "utc_hour", "ttc_s"])
    a = a[a.modal_size >= 200]
    print(f"snapshot-sides with a repeated round size >=200: {len(a):,}")
    print(a[["modal_size", "modal_n", "n_levels", "modal_depth_share"]].describe().T.round(2).to_string())
    emit("ladder_agent", metric="median_modal_size", value=float(a.modal_size.median()))
    emit("ladder_agent", metric="median_levels_at_modal_size", value=float(a.modal_n.median()))
    emit("ladder_agent", metric="median_depth_share_of_modal_ladder",
         value=float(a.modal_depth_share.median()))
    emit("ladder_agent", metric="share_snapshot_sides_with_modal_run_ge3",
         value=float((a.modal_n >= 3).mean()))
    top = Counter(a.modal_size).most_common(10)
    for v, c in top:
        emit("ladder_agent_sizes", modal_size=float(v), n=int(c),
             share=float(c) / len(a))
    print("  most common modal ladder sizes:", top)
    h = a.groupby("utc_hour").agg(n=("modal_n", "size"), modal=("modal_size", "median"),
                                  nlv=("modal_n", "median"),
                                  share=("modal_depth_share", "median"))
    print(h.round(3).to_string())
    for k, r in h.iterrows():
        emit("ladder_agent_hour", utc_hour=int(k), n=int(r.n),
             median_modal_size=float(r.modal), median_levels=float(r.nlv),
             median_depth_share=float(r.share))

    # is the book EVER thin?  distribution of depth within 5c of the touch
    dn = pd.read_parquet(f"{SCRATCH}/kb_depth5.parquet")
    q = dn.depth5.quantile([0.01, 0.05, 0.25, 0.5, 0.75, 0.95, 0.99])
    print("\ndepth within 5c of mid (both sides), contracts:")
    print(q.round(0).to_string())
    for k, v in q.items():
        emit("depth_quantiles", quantile=float(k), depth_within_5c=float(v))
    emit("depth_quantiles", quantile=-1.0,
         depth_within_5c=float((dn.depth5 < 2000).mean()), note="share_below_2000ct")

    # withdrawal events: depth drops >50% vs its own trailing median within a market
    dn = dn.sort_values(["ticker", "t"])
    dn["med"] = dn.groupby("ticker")["depth5"].transform(
        lambda s: s.rolling(20, min_periods=5).median().shift(1))
    dn["drop"] = dn.depth5 / dn.med
    ev = dn[(dn["drop"] < 0.5) & dn.med.notna()]
    emit("withdrawal", metric="n_snapshots", value=len(dn))
    emit("withdrawal", metric="n_depth_halvings", value=len(ev))
    emit("withdrawal", metric="rate", value=float(len(ev)) / max(1, len(dn)))
    print(f"\ndepth halvings vs trailing median: {len(ev):,} of {len(dn):,} "
          f"({len(ev)/max(1,len(dn)):.2%})")
    # do they predict a bigger |mid move| over the next 60s?
    dn["mid_fwd"] = dn.groupby("ticker")["mid_c"].shift(-10)   # ~60 s at 6 s cadence
    dn["absmove"] = (dn.mid_fwd - dn.mid_c).abs()
    g1 = dn[(dn["drop"] < 0.5)].absmove.dropna()
    g0 = dn[(dn["drop"] >= 0.5)].absmove.dropna()
    if len(g1) > 30:
        from scipy import stats as st
        tt = st.ttest_ind(g1, g0, equal_var=False)
        emit("withdrawal_predicts", metric="abs_mid_move_60s_after_halving",
             value=float(g1.mean()), n=len(g1), baseline=float(g0.mean()),
             t=float(tt.statistic))
        print(f"  |mid move| next 60s: after halving {g1.mean():.3f}c (n={len(g1)}) "
              f"vs {g0.mean():.3f}c (n={len(g0)}), Welch t={tt.statistic:.2f}")
    flush()


# -------------------------------------------------------------- stage: window
def stage_window():
    """Walk-forward test of a 'when not to trade' hour filter.

    Hours are ranked by passive-side edge on H1 only; the k worst are excluded
    and the rule is scored on H2, which the ranking never saw.
    """
    d = pd.read_parquet(CELL_PARQ)
    mk = pd.read_parquet(f"{CORPUS}/markets.parquet", columns=["ticker", "close_time"])
    d = d.merge(mk, on="ticker")
    d["utc_hour"] = d.close_time.dt.hour
    d["half"] = np.where(d.close_time < pd.Timestamp("2026-07-20", tz="UTC"), "H1", "H2")
    per = (d.groupby(["ticker", "utc_hour", "half"], observed=True)[["contracts", "pnl_c"]]
             .sum().reset_index())
    per["c"] = per.pnl_c / per.contracts
    h1 = per[per.half == "H1"].groupby("utc_hour")["c"].mean().sort_values()
    print("H1 hour ranking (worst first):")
    print(h1.round(3).to_string())
    h2 = per[per.half == "H2"]
    base = h2["c"].values
    print(f"\nH2 baseline (all hours): {base.mean():+.3f}c t="
          f"{base.mean()/(base.std(ddof=1)/np.sqrt(len(base))):+.2f} n={len(base)}")
    emit("window_wf", rule="H2_all_hours", maker_c_per_ct=float(base.mean()),
         t=float(base.mean() / (base.std(ddof=1) / np.sqrt(len(base)))), n_markets=len(base))
    for k in (2, 4, 6, 8, 10, 12):
        drop = set(h1.index[:k])
        keep = h2[~h2.utc_hour.isin(drop)]["c"].values
        dropv = h2[h2.utc_hour.isin(drop)]["c"].values
        emit("window_wf", rule=f"drop_worst_{k}_H1_hours", dropped=str(sorted(drop)),
             maker_c_per_ct=float(keep.mean()),
             t=float(keep.mean() / (keep.std(ddof=1) / np.sqrt(len(keep)))),
             n_markets=len(keep), dropped_c_per_ct=float(dropv.mean()),
             t_dropped=float(dropv.mean() / (dropv.std(ddof=1) / np.sqrt(len(dropv)))),
             n_dropped=len(dropv))
        print(f"  drop worst {k:2d} H1 hours {sorted(drop)}: "
              f"kept {keep.mean():+.3f}c t={keep.mean()/(keep.std(ddof=1)/np.sqrt(len(keep))):+.2f} "
              f"(n={len(keep)}) | dropped {dropv.mean():+.3f}c "
              f"t={dropv.mean()/(dropv.std(ddof=1)/np.sqrt(len(dropv))):+.2f} (n={len(dropv)})")
    # the pre-registered 'dead zone' 09-13Z, both halves
    for half in ("H1", "H2"):
        s = per[per.half == half]
        a = s[s.utc_hour.between(9, 13)]["c"].values
        b = s[~s.utc_hour.between(9, 13)]["c"].values
        emit("dead_zone", half=half, hours="09-13Z", inside_c=float(a.mean()),
             t_inside=float(a.mean() / (a.std(ddof=1) / np.sqrt(len(a)))), n_inside=len(a),
             outside_c=float(b.mean()),
             t_outside=float(b.mean() / (b.std(ddof=1) / np.sqrt(len(b)))), n_outside=len(b))
        print(f"  {half}: 09-13Z {a.mean():+.3f}c (t={a.mean()/(a.std(ddof=1)/np.sqrt(len(a))):+.2f}, n={len(a)}) "
              f"vs rest {b.mean():+.3f}c (t={b.mean()/(b.std(ddof=1)/np.sqrt(len(b))):+.2f}, n={len(b)})")
    flush()


# ---------------------------------------------------------------- stage: boot
BOOT_PARQ = f"{SCRATCH}/kb_boot.parquet"


def stage_bootbuild():
    con = _duck()
    q = f"""
    WITH mk AS (SELECT ticker,result,close_time FROM read_parquet('{CORPUS}/markets.parquet')
                WHERE source='api_full' AND result IN ('yes','no')),
    t AS (SELECT tr.ticker, m.close_time, tr.sec_to_close,
            CASE WHEN tr.taker_side='yes' THEN tr.yes_price_cents
                 ELSE 100-tr.yes_price_cents END AS mk_px,
            CASE WHEN tr.taker_side='yes' THEN (m.result='yes')
                 ELSE (m.result='no') END AS won,
            tr.count c
          FROM read_parquet('{CORPUS}/trades.parquet') tr JOIN mk m USING(ticker))
    SELECT ticker, close_time,
      sum(c) AS ct_all,
      sum(c*(mk_px-100*CASE WHEN won THEN 1 ELSE 0 END)) AS pnl_all,
      sum(CASE WHEN mk_px<50 THEN c ELSE 0 END) AS ct_ch,
      sum(CASE WHEN mk_px<50 THEN c*(mk_px-100*CASE WHEN won THEN 1 ELSE 0 END) ELSE 0 END) AS pnl_ch,
      sum(CASE WHEN mk_px>50 THEN c ELSE 0 END) AS ct_ri,
      sum(CASE WHEN mk_px>50 THEN c*(mk_px-100*CASE WHEN won THEN 1 ELSE 0 END) ELSE 0 END) AS pnl_ri,
      sum(CASE WHEN mk_px>=11 AND mk_px<20 AND sec_to_close>=240 THEN c ELSE 0 END) AS ct_flb,
      sum(CASE WHEN mk_px>=11 AND mk_px<20 AND sec_to_close>=240
               THEN c*(mk_px-100*CASE WHEN won THEN 1 ELSE 0 END) ELSE 0 END) AS pnl_flb
    FROM t GROUP BY 1,2;
    """
    d = con.execute(q).df()
    d.to_parquet(BOOT_PARQ, index=False)
    print(f"{len(d)} markets -> {BOOT_PARQ}")


def stage_boot():
    """Market-cluster bootstrap of the CONTRACT-WEIGHTED ratio estimator.

    The equal-weight-of-per-market-ratios estimator used earlier in this file
    (and elsewhere in the campaign) is biased here: per-market volume weights
    correlate with the market's own outcome, so the ratio's expectation is not
    zero even under perfect per-print calibration.  Everything reported as a
    headline number uses the ratio estimator with a market-cluster bootstrap.
    """
    d = pd.read_parquet(BOOT_PARQ)
    d["half"] = np.where(d.close_time < pd.Timestamp("2026-07-20", tz="UTC"), "H1", "H2")
    d["hr"] = d.close_time.dt.hour
    d["dow"] = d.close_time.dt.dayofweek
    d["week"] = d.close_time.dt.to_period("W").astype(str)
    rng = np.random.default_rng(7)
    B = 4000

    def boot(sub, num, den):
        N, D = sub[num].values, sub[den].values
        if D.sum() <= 0:
            return (np.nan,) * 4
        pt = N.sum() / D.sum()
        idx = rng.integers(0, len(sub), size=(B, len(sub)))
        bs = N[idx].sum(1) / np.maximum(D[idx].sum(1), 1e-9)
        return pt, np.percentile(bs, 2.5), np.percentile(bs, 97.5), pt / bs.std()

    def dboot(sub):
        a, b, c_, e = sub.pnl_ch.values, sub.ct_ch.values, sub.pnl_ri.values, sub.ct_ri.values
        pt = a.sum() / b.sum() - c_.sum() / e.sum()
        idx = rng.integers(0, len(sub), size=(B, len(sub)))
        bs = a[idx].sum(1) / b[idx].sum(1) - c_[idx].sum(1) / e[idx].sum(1)
        return pt, np.percentile(bs, 2.5), np.percentile(bs, 97.5), pt / bs.std()

    def row(nm, sub):
        p, lo, hi, t = boot(sub, "pnl_all", "ct_all")
        pc = boot(sub, "pnl_ch", "ct_ch")
        pr = boot(sub, "pnl_ri", "ct_ri")
        pf = boot(sub, "pnl_flb", "ct_flb")
        dp, dl, dh, dt = dboot(sub)
        eq = (sub.pnl_all / sub.ct_all).mean()
        emit("boot", slice=nm, n_markets=len(sub), contracts=float(sub.ct_all.sum()),
             maker_c_ratio=p, ci_lo=lo, ci_hi=hi, t_boot=t,
             maker_c_equalweight_BIASED=float(eq),
             cheap_c=pc[0], cheap_t=pc[3], rich_c=pr[0], rich_t=pr[3],
             cheap_minus_rich=dp, cmr_lo=dl, cmr_hi=dh, cmr_t=dt,
             flb_11_20c_tau4plus_c=pf[0], flb_t=pf[3])
        print(f"  {nm:<20} n={len(sub):5d} all={p:+.3f}[{lo:+.3f},{hi:+.3f}] t={t:+5.2f} "
              f"(eq-wt {eq:+.3f}) | cheap={pc[0]:+.3f} rich={pr[0]:+.3f} "
              f"diff={dp:+.3f}[{dl:+.3f},{dh:+.3f}] t={dt:+5.2f} | FLB={pf[0]:+.3f} t={pf[3]:+5.2f}")

    print("market-cluster bootstrap, contract-weighted ratio estimator (B=4000)")
    row("ALL", d)
    row("H1", d[d.half == "H1"])
    row("H2", d[d.half == "H2"])
    row("weekday", d[d.dow < 5])
    row("weekend", d[d.dow >= 5])
    row("09-13Z", d[d.hr.between(9, 13)])
    row("14-08Z", d[~d.hr.between(9, 13)])
    row("US 13-20Z", d[d.hr.between(13, 20)])
    row("overnight 01-08Z", d[d.hr.between(1, 8)])
    print("  -- weekly")
    for w, g in d.groupby("week"):
        if len(g) > 50:
            row(f"week {w[:10]}", g)
    flush()


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "help"
    if cmd == "bootbuild":
        stage_bootbuild()
        sys.exit(0)
    if cmd == "boot":
        stage_boot()
        sys.exit(0)
    if cmd == "window":
        stage_window()
        sys.exit(0)
    if cmd == "report":
        stage_report()
        sys.exit(0)
    if cmd == "agents":
        stage_agents()
        sys.exit(0)
    if cmd == "flow2":
        stage_flow2()
        sys.exit(0)
    if cmd == "presence":
        stage_presence()
        sys.exit(0)
    if cmd == "skew":
        stage_skew()
        sys.exit(0)
    if cmd == "minutes":
        stage_minutes()
        sys.exit(0)
    if cmd == "flow":
        stage_flow()
        sys.exit(0)
    if cmd == "pnlmap":
        stage_pnlmap()
        sys.exit(0)
    if cmd == "cells":
        stage_cells()
        sys.exit(0)
    if cmd == "regime":
        stage_regime()
        sys.exit(0)
    if cmd == "books":
        stage_books()
    elif cmd == "fingerprint":
        stage_fingerprint()
    else:
        print(__doc__)

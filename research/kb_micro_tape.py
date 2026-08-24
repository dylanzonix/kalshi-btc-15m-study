#!/usr/bin/env python
"""kb-micro part 5: the trade tape as its own object.

(a) minute-level aggregation of all 127.4M prints -> signed order-flow imbalance,
    print count, clip size, price dispersion; does OFI predict the NEXT minute's
    mid move, controlling for the concurrent and lagged BTC move?
(b) effective vs quoted spread, exactly, on the fine-book window (6 s books
    joined to the same recorder's trade tape), and approximately corpus-wide.
(c) trade size distribution / clustering (round-number clips, burstiness).
(d) sub-minute reversal in the tape: de-bounced by taker side.
(e) intraday seasonality of all of it.

Output: reports/kb_micro_tape.csv (+ reports/kb_micro_minflow.parquet)
"""
import os
import glob
import gzip
import json
import numpy as np
import pandas as pd
import duckdb
from kb_micro_ac import build_lags, ols_cluster
from kb_micro_pnl import cluster_t, taker_fee_c

ROOT = "/home/user/quant"
TRADES = os.path.join(ROOT, "data/kalshi_corpus/trades.parquet")
PANEL = os.path.join(ROOT, "reports", "kb_micro_panel.parquet")
FLOW = os.path.join(ROOT, "reports", "kb_micro_minflow.parquet")
OUT = os.path.join(ROOT, "reports", "kb_micro_tape.csv")


def minute_flow():
    if os.path.exists(FLOW):
        return pd.read_parquet(FLOW)
    con = duckdb.connect()
    con.execute("PRAGMA threads=4; PRAGMA memory_limit='6GB';")
    q = f"""
    SELECT ticker,
           CAST(floor(epoch(ts)/60)*60 AS BIGINT) AS end_period_ts,
           count(*)                                       AS n_prints,
           sum(count)                                     AS vol,
           sum(CASE WHEN taker_side='yes' THEN count ELSE -count END) AS signed_vol,
           sum(CASE WHEN taker_side='yes' THEN 1 ELSE -1 END)         AS signed_prints,
           sum(count*yes_price_cents)/nullif(sum(count),0) AS vwap_c,
           sum(CASE WHEN taker_side='yes' THEN count*yes_price_cents ELSE 0 END)
             /nullif(sum(CASE WHEN taker_side='yes' THEN count ELSE 0 END),0) AS vwap_buy_c,
           sum(CASE WHEN taker_side='no' THEN count*yes_price_cents ELSE 0 END)
             /nullif(sum(CASE WHEN taker_side='no' THEN count ELSE 0 END),0)  AS vwap_sell_c,
           min(yes_price_cents) AS lo_c, max(yes_price_cents) AS hi_c,
           count(DISTINCT yes_price_cents) AS n_levels,
           max(count) AS max_clip,
           quantile_cont(count, 0.5) AS med_clip,
           sum(CASE WHEN count >= 1000 THEN count ELSE 0 END) AS vol_big,
           first(yes_price_cents ORDER BY ts) AS px_first,
           last(yes_price_cents ORDER BY ts)  AS px_last
    FROM read_parquet('{TRADES}')
    GROUP BY 1,2
    """
    df = con.execute(q).df()
    # end_period_ts must be the bucket END (candles use [end-60, end])
    df["end_period_ts"] = df["end_period_ts"] + 60
    df.to_parquet(FLOW, index=False)
    print("minute flow rows:", len(df))
    return df


def tape_shape():
    """(c) size distribution / clustering, and per-second burstiness -- one pass."""
    con = duckdb.connect()
    con.execute("PRAGMA threads=4; PRAGMA memory_limit='6GB';")
    rows = []
    q1 = f"""
    SELECT count(*) n, sum(count) vol,
      avg(count) mean_clip, quantile_cont(count,0.5) p50, quantile_cont(count,0.9) p90,
      quantile_cont(count,0.99) p99, max(count) mx,
      sum(CASE WHEN count = round(count) AND count>0 THEN 1 ELSE 0 END)::DOUBLE/count(*) share_int,
      sum(CASE WHEN count IN (1,5,10,25,50,100,250,500,1000,2500,5000,10000) THEN 1 ELSE 0 END)::DOUBLE/count(*) share_round,
      sum(CASE WHEN taker_side='yes' THEN 1 ELSE 0 END)::DOUBLE/count(*) share_taker_yes,
      sum(CASE WHEN yes_price_cents = round(yes_price_cents) THEN count ELSE 0 END)/sum(count) share_vol_whole_cent
    FROM read_parquet('{TRADES}')
    """
    r = con.execute(q1).df().iloc[0]
    for k, v in r.items():
        rows.append(dict(section="tape_shape", stat=k, val=float(v)))

    # burstiness: prints per second, and the share of volume in the top-1% seconds
    q2 = f"""
    WITH s AS (
      SELECT ticker, CAST(epoch(ts) AS BIGINT) sec, count(*) np, sum(count) v
      FROM read_parquet('{TRADES}') GROUP BY 1,2)
    SELECT count(*) n_sec, avg(np) mean_prints_per_active_sec,
           quantile_cont(np,0.5) p50_prints, quantile_cont(np,0.99) p99_prints,
           max(np) max_prints, avg(v) mean_vol_per_active_sec
    FROM s
    """
    r2 = con.execute(q2).df().iloc[0]
    for k, v in r2.items():
        rows.append(dict(section="tape_shape", stat=k, val=float(v)))

    # sub-minute signed-run structure: autocorrelation of the taker side, print to print
    q3 = f"""
    WITH t AS (
      SELECT ticker, ts,
             CASE WHEN taker_side='yes' THEN 1 ELSE -1 END s,
             yes_price_cents p,
             row_number() OVER (PARTITION BY ticker ORDER BY ts) rn
      FROM read_parquet('{TRADES}')
      WHERE sec_to_close BETWEEN 120 AND 840)
    SELECT corr(s, ls) ac1_side, corr(dp, ldp) ac1_dpx, count(*) n
    FROM (SELECT s, lag(s) OVER (PARTITION BY ticker ORDER BY ts) ls,
                 p - lag(p) OVER (PARTITION BY ticker ORDER BY ts) dp,
                 lag(p) OVER (PARTITION BY ticker ORDER BY ts)
                   - lag(p,2) OVER (PARTITION BY ticker ORDER BY ts) ldp
          FROM t) x
    WHERE ls IS NOT NULL AND ldp IS NOT NULL
    """
    r3 = con.execute(q3).df().iloc[0]
    for k, v in r3.items():
        rows.append(dict(section="tape_shape", stat=k, val=float(v)))
    return rows


def fine_effective_spread():
    """(b) exact effective spread: fine trades matched to the prevailing 6 s book."""
    bk = pd.read_parquet(os.path.join(ROOT, "reports", "kb_micro_book_panel.parquet"),
                         columns=["ticker", "sec", "bid", "ask", "mid", "b1", "a1"])
    files = sorted(glob.glob(os.path.join(ROOT, "data/kalshi-fine", "2026-*",
                                          "trades_*.jsonl.gz")))
    recs = []
    seen = set()
    for f in files:
        try:
            with gzip.open(f, "rt") as fh:
                lines = fh.readlines()
        except EOFError:
            lines = []
            try:
                with gzip.open(f, "rt") as fh:
                    while True:
                        try:
                            ln = fh.readline()
                        except EOFError:
                            break
                        if not ln:
                            break
                        lines.append(ln)
            except EOFError:
                pass
        for line in lines:
            try:
                d = json.loads(line)
            except Exception:
                continue
            if d.get("kind") != "trades":
                continue
            for t in d.get("d") or []:
                tid = t.get("trade_id")
                if tid in seen:
                    continue
                seen.add(tid)
                recs.append((t["ticker"],
                             pd.Timestamp(t["created_time"]).value // 10**9,
                             float(t["yes_price_dollars"]) * 100.0,
                             float(t["count_fp"]),
                             1 if t["taker_side"] == "yes" else -1))
    tr = pd.DataFrame(recs, columns=["ticker", "sec", "px", "qty", "side"])
    if not len(tr):
        return [], None
    tr = tr.sort_values(["ticker", "sec"])
    bk = bk.sort_values(["ticker", "sec"])
    m = pd.merge_asof(tr, bk, on="sec", by="ticker", direction="backward",
                      tolerance=12)
    m = m.dropna(subset=["mid"])
    m["eff_half"] = m["side"] * (m["px"] - m["mid"])
    m["quoted_half"] = (m["ask"] - m["bid"]) / 2.0
    # realised spread / price impact at +30 s and +60 s
    for h in (30, 60):
        fut = bk.copy()
        fut["sec"] = fut["sec"] - h
        fut = fut.rename(columns={"mid": f"mid_p{h}"})[["ticker", "sec", f"mid_p{h}"]]
        m = pd.merge_asof(m.sort_values("sec"), fut.sort_values("sec"), on="sec",
                          by="ticker", direction="forward", tolerance=12)
        m[f"realized_{h}"] = m["side"] * (m["px"] - m[f"mid_p{h}"])
        m[f"impact_{h}"] = m["side"] * (m[f"mid_p{h}"] - m["mid"])
    rows = []
    w = m["qty"]
    for lab, col in [("eff_half_spread_c", "eff_half"), ("quoted_half_spread_c", "quoted_half"),
                     ("realized_half_30s_c", "realized_30"), ("realized_half_60s_c", "realized_60"),
                     ("impact_30s_c", "impact_30"), ("impact_60s_c", "impact_60")]:
        v = m[col]
        ok = np.isfinite(v)
        rows.append(dict(section="eff_spread", stat=lab, unweighted=float(v[ok].mean()),
                         vol_weighted=float(np.average(v[ok], weights=w[ok])),
                         median=float(v[ok].median()), n=int(ok.sum())))
    for lo, hi in [(0, 60), (60, 300), (300, 600), (600, 900)]:
        pass
    return rows, m


def main():
    rows = []
    rows += tape_shape()
    print("tape shape done")

    fl = minute_flow()
    d = pd.read_parquet(PANEL)
    d = d[(d.min_to_close >= 0) & (d.min_to_close <= 14)]
    d = d[d.two_sided & np.isfinite(d.btc10) & np.isfinite(d.sig1m)]
    d = d.merge(fl, on=["ticker", "end_period_ts"], how="left",
                suffixes=("", "_fl"))
    d = build_lags(d)
    g = d.groupby("ticker", sort=False)
    d["dmid_f1"] = g["dmid"].shift(-1)
    d["mid_f1"] = g["mid_c"].shift(-1)
    d["bid_f1"] = g["yes_bid_close"].shift(-1)
    d["ask_f1"] = g["yes_ask_close"].shift(-1)
    d["ofi"] = d["signed_vol"] / d["vol"].replace(0, np.nan)          # in [-1, 1]
    d["ofi_p"] = d["signed_prints"] / d["n_prints"].replace(0, np.nan)
    d["log_vol"] = np.log1p(d["vol"])
    d["ofi_l1"] = g["ofi"].shift(1)
    d["half"] = np.where(d.close_ts < d.close_ts.quantile(0.5), 1, 2)
    # vwap vs mid: where in the spread did the tape print?
    d["tape_lean"] = (d["vwap_c"] - d["mid_c"])

    # ---- (a) does OFI predict the next minute's mid move? ----
    for sig in ["ofi", "ofi_p", "tape_lean"]:
        for spec in ["pred", "pred_btcnow"]:
            cols = [sig, "dmid", "dbtc_c", "dbtc_c_l1"]
            if spec == "pred_btcnow":
                cols = cols + ["dbtc_c_f1"]
            for samp, s0 in [("all", d), ("tau>=6", d[d.min_to_close >= 6]),
                             ("tau<6", d[d.min_to_close < 6]),
                             ("H1", d[d.half == 1]), ("H2", d[d.half == 2])]:
                s = s0.dropna(subset=["dmid_f1"] + cols)
                if len(s) < 1000:
                    continue
                X = np.column_stack([np.ones(len(s))] + [s[c].to_numpy() for c in cols])
                b, se, n, ng = ols_cluster(s["dmid_f1"].to_numpy(), X, s["ticker"].to_numpy())
                rows.append(dict(section="ofi_reg", sig=sig, spec=spec, sample=samp,
                                 n=n, n_mkt=ng, beta=b[1], t=b[1] / se[1],
                                 sd_sig=s[sig].std(), pred_1sd_c=b[1] * s[sig].std(),
                                 sd_y=s["dmid_f1"].std()))
    # decile P&L on OFI
    for sig in ["ofi", "ofi_p", "tape_lean"]:
        s = d.dropna(subset=[sig, "mid_f1", "bid_f1", "ask_f1"]).copy()
        q = s.groupby("min_to_close")[sig].transform(
            lambda v: pd.qcut(v.rank(method="first"), 10, labels=False))
        side = np.where(q >= 9, 1.0, np.where(q <= 0, -1.0, 0.0))
        m = side != 0
        sd_, ss = side[m], s[m]
        gross = sd_ * (ss["mid_f1"] - ss["mid_c"]).to_numpy()
        entry = np.where(sd_ > 0, ss["yes_ask_close"], ss["yes_bid_close"])
        exitp = np.where(sd_ > 0, ss["bid_f1"], ss["ask_f1"])
        net = sd_ * (exitp - entry) - taker_fee_c(entry) - taker_fee_c(exitp)
        entry_mk = np.where(sd_ > 0, ss["yes_bid_close"], ss["yes_ask_close"])
        netmk = sd_ * (exitp - entry_mk) - taker_fee_c(exitp)
        for lab, v in (("gross_mid", gross), ("net_taker", net), ("net_makerin", netmk)):
            mu, t, n, ng = cluster_t(v, ss["ticker"].to_numpy())
            rows.append(dict(section="ofi_ls", sig=sig, cost=lab, mean_c=mu, t=t,
                             n=n, n_mkt=ng))

    # ---- corpus-wide approximate effective spread ----
    # prevailing quote = PREVIOUS minute's close (strictly no look-ahead)
    d["mid_prev"] = g["mid_c"].shift(1)
    d["spread_prev"] = g["spread_c"].shift(1)
    for lab, col in [("buy", "vwap_buy_c"), ("sell", "vwap_sell_c")]:
        s = d.dropna(subset=[col, "mid_prev"])
        sgn = 1.0 if lab == "buy" else -1.0
        eff = sgn * (s[col] - s["mid_prev"])
        rows.append(dict(section="eff_spread_corpus", stat=f"{lab}_eff_half_c",
                         unweighted=float(eff.mean()), median=float(eff.median()),
                         n=int(len(s)),
                         vol_weighted=float(np.average(eff, weights=s["vol"].fillna(0) + 1e-9))))
    rows.append(dict(section="eff_spread_corpus", stat="quoted_half_c",
                     unweighted=float(d["spread_c"].mean() / 2),
                     median=float(d["spread_c"].median() / 2), n=int(d["spread_c"].notna().sum())))

    # ---- (b) exact effective spread on the fine window ----
    fr, m = fine_effective_spread()
    rows += fr

    # ---- (e) seasonality of tape stats ----
    for h, s in d.groupby("hour_utc"):
        rows.append(dict(section="tape_hour", hour_utc=int(h), n=len(s),
                         mean_prints=float(s["n_prints"].mean()),
                         mean_vol=float(s["vol"].mean()),
                         med_clip=float(s["med_clip"].median()),
                         mean_spread=float(s["spread_c"].mean()),
                         mean_abs_ofi=float(s["ofi"].abs().mean())))
    # ---- tau profile ----
    for tau, s in d.groupby("min_to_close"):
        rows.append(dict(section="tape_tau", tau=float(tau), n=len(s),
                         mean_prints=float(s["n_prints"].mean()),
                         mean_vol=float(s["vol"].mean()),
                         med_clip=float(s["med_clip"].median()),
                         mean_spread=float(s["spread_c"].mean()),
                         mean_n_levels=float(s["n_levels"].mean())))

    out = pd.DataFrame(rows)
    out.to_csv(OUT, index=False)
    print("wrote", OUT, out.shape)
    for sec in ["tape_shape", "eff_spread", "eff_spread_corpus"]:
        print(f"\n=== {sec} ===")
        sub = out[out.section == sec]
        print(sub.dropna(axis=1, how="all").drop(columns=["section"]).to_string(index=False))
    print("\n=== OFI predictive regressions ===")
    print(out[out.section == "ofi_reg"][["sig", "spec", "sample", "n", "n_mkt", "beta",
                                         "t", "pred_1sd_c", "sd_y"]].round(3).to_string(index=False))
    print("\n=== OFI top-minus-bottom decile P&L ===")
    print(out[out.section == "ofi_ls"].pivot_table(index="sig", columns="cost",
                                                   values=["mean_c", "t"]).round(3).to_string())
    print("\n=== tape by tau ===")
    print(out[out.section == "tape_tau"].dropna(axis=1, how="all").drop(columns=["section"]).round(3).to_string(index=False))
    print("\n=== tape by hour ===")
    print(out[out.section == "tape_hour"].dropna(axis=1, how="all").drop(columns=["section"]).round(3).to_string(index=False))


if __name__ == "__main__":
    main()

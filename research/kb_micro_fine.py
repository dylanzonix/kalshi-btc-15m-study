#!/usr/bin/env python
"""kb-micro part 6: sub-minute scale, quote flicker, and the effective/realised
spread decomposition by price bucket and time-to-expiry.

(1) 6-second-scale autocorrelation of the binary mid, with and without a BTC
    control (Bybit 1 s tape) -- the finest scale we have a real two-sided quote at.
(4) quote flicker: how often the touch moves without a trade, and how often it
    comes straight back.
(4b) effective / realised / impact decomposition by YES-price bucket and tte.
     This is an INDEPENDENT check on findings/kalshi-flb-maker.md, which claims a
     maker selling 11-17c longshots at tau 5-15 min earns +3c/contract: in
     realised-spread language that claim is "realised half-spread is strongly
     positive in that cell".
(4c) Roll implied spread from the full 127 M-print corpus tape.

Output: reports/kb_micro_fine.csv
"""
import os
import glob
import gzip
import json
import numpy as np
import pandas as pd
import duckdb
from kb_micro_ac import ols_cluster
from kb_micro_pnl import cluster_t

ROOT = "/home/user/quant"
OUT = os.path.join(ROOT, "reports", "kb_micro_fine.csv")
BOOKPAN = os.path.join(ROOT, "reports", "kb_micro_book_panel.parquet")
TRCACHE = os.path.join(ROOT, "data/kb_micro/fine_trades.parquet")
TRADES = os.path.join(ROOT, "data/kalshi_corpus/trades.parquet")


def read_fine_trades():
    if os.path.exists(TRCACHE):
        return pd.read_parquet(TRCACHE)
    files = sorted(glob.glob(os.path.join(ROOT, "data/kalshi-fine", "2026-*",
                                          "trades_*.jsonl.gz")))
    recs, seen = [], set()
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
                             pd.Timestamp(t["created_time"]).value // 10 ** 9,
                             float(t["yes_price_dollars"]) * 100.0,
                             float(t["count_fp"]),
                             1 if t["taker_side"] == "yes" else -1))
    tr = pd.DataFrame(recs, columns=["ticker", "sec", "px", "qty", "side"])
    tr.to_parquet(TRCACHE, index=False)
    return tr


def main():
    rows = []
    bk = pd.read_parquet(BOOKPAN)
    bk = bk.sort_values(["ticker", "sec"]).reset_index(drop=True)
    g = bk.groupby("ticker", sort=False)
    bk["dmid"] = g["mid"].diff()
    bk["dmid_l1"] = g["dmid"].shift(1)
    bk["dmid_f1"] = g["dmid"].shift(-1)
    bk["dbtc_l1"] = g["dbtc_b6"].shift(1)
    bk["dbtc_f1"] = g["dbtc_f6"].shift(-1)

    # ---- (1) 6-second autocorrelation, with / without BTC control ----
    for spec, cols in [("raw", ["dmid"]),
                       ("btcctl_past", ["dmid", "dbtc_b6", "dbtc_l1"]),
                       ("btcctl_now", ["dmid", "dbtc_b6", "dbtc_l1", "dbtc_f6"])]:
        for samp, s0 in [("all", bk), ("tte>=300", bk[bk.tte >= 300]),
                         ("tte<300", bk[bk.tte < 300])]:
            s = s0.dropna(subset=["dmid_f1"] + cols)
            if len(s) < 500:
                continue
            X = np.column_stack([np.ones(len(s))] + [s[c].to_numpy() for c in cols])
            b, se, n, ng = ols_cluster(s["dmid_f1"].to_numpy(), X, s["ticker"].to_numpy())
            rows.append(dict(section="ac6s", spec=spec, sample=samp, n=n, n_mkt=ng,
                             b_dmid=b[1], t_dmid=b[1] / se[1],
                             sd_dmid=s["dmid"].std(), sd_y=s["dmid_f1"].std()))

    # ---- (4) quote flicker ----
    bk["dbid"] = g["bid"].diff()
    bk["dask"] = g["ask"].diff()
    bk["dbid_f1"] = g["dbid"].shift(-1)
    bk["dask_f1"] = g["dask"].shift(-1)
    for c in ("bid", "ask", "mid"):
        ch = g[c].diff()
        rows.append(dict(section="flicker", stat=f"{c}_changed_share",
                         val=float((ch.abs() > 1e-9).mean())))
    for c in ("dbid", "dask"):
        s = bk.dropna(subset=[c, c + "_f1"])
        s = s[s[c].abs() > 1e-9]
        rows.append(dict(section="flicker", stat=f"{c}_reversal_share",
                         val=float((np.sign(s[c + "_f1"]) == -np.sign(s[c])).mean()),
                         n=int(len(s))))
        rows.append(dict(section="flicker", stat=f"{c}_ac1",
                         val=float(np.corrcoef(s[c], s[c + "_f1"])[0, 1]), n=int(len(s))))
    # how many distinct touch prices per market-minute (quote churn)
    bk["minute"] = bk["sec"] // 60
    ch = bk.groupby(["ticker", "minute"]).agg(nb=("bid", "nunique"), na=("ask", "nunique"),
                                              k=("bid", "size"))
    rows.append(dict(section="flicker", stat="distinct_bids_per_min_mean",
                     val=float(ch["nb"].mean())))
    rows.append(dict(section="flicker", stat="distinct_asks_per_min_mean",
                     val=float(ch["na"].mean())))
    rows.append(dict(section="flicker", stat="snapshots_per_min_mean", val=float(ch["k"].mean())))

    # ---- (4b) effective / realised / impact by price bucket x tte ----
    tr = read_fine_trades()
    b2 = bk[["ticker", "sec", "bid", "ask", "mid", "tte", "close_ts"]].sort_values("sec")
    tr = tr.sort_values("sec")
    m = pd.merge_asof(tr, b2, on="sec", by="ticker", direction="backward", tolerance=12)
    m = m.dropna(subset=["mid"])
    for h in (30, 60, 120):
        fut = bk[["ticker", "sec", "mid"]].copy()
        fut["sec"] = fut["sec"] - h
        fut = fut.rename(columns={"mid": f"midp{h}"}).sort_values("sec")
        m = pd.merge_asof(m.sort_values("sec"), fut, on="sec", by="ticker",
                          direction="forward", tolerance=12)
        m[f"real{h}"] = m["side"] * (m["px"] - m[f"midp{h}"])
        m[f"imp{h}"] = m["side"] * (m[f"midp{h}"] - m["mid"])
    m["eff"] = m["side"] * (m["px"] - m["mid"])
    # settlement leg: what a maker who never exits actually earns
    mk = pd.read_parquet(os.path.join(ROOT, "data/kalshi_corpus/markets.parquet"),
                         columns=["ticker", "result"])
    m = m.merge(mk, on="ticker", how="left")
    m["settle_c"] = np.where(m["result"] == "yes", 100.0, 0.0)
    # maker takes the OTHER side of the taker at px: maker P&L to settlement
    m["maker_hold"] = -m["side"] * (m["settle_c"] - m["px"])

    m["pxb"] = pd.cut(m["px"], [0, 3, 10, 17, 25, 40, 60, 75, 83, 90, 97, 100],
                      right=False)
    m["tteb"] = pd.cut(m["tte"], [0, 120, 240, 300, 540, 900], right=False)
    for (pb, tb), s in m.groupby(["pxb", "tteb"], observed=True):
        if len(s) < 300:
            continue
        w = s["qty"].to_numpy()
        rows.append(dict(section="rs_grid", pxb=str(pb), tteb=str(tb), n=int(len(s)),
                         cts=float(w.sum()),
                         eff_vw=float(np.average(s["eff"], weights=w)),
                         real30_vw=float(np.average(s["real30"].fillna(0), weights=w)),
                         real60_vw=float(np.average(s["real60"].fillna(0), weights=w)),
                         imp60_vw=float(np.average(s["imp60"].fillna(0), weights=w)),
                         maker_hold_vw=float(np.average(s["maker_hold"], weights=w))))
    # the FLB cell, isolated
    for lab, mask in [("FLB 11-17c, tte 300-900s (maker sells longshot)",
                       (m.px >= 11) & (m.px <= 17) & (m.tte >= 300) & (m.tte <= 900)),
                      ("FLB 11-17c, tte 240-900s", (m.px >= 11) & (m.px <= 17) &
                       (m.tte >= 240) & (m.tte <= 900)),
                      ("FLB 11-17c, tte < 240s", (m.px >= 11) & (m.px <= 17) & (m.tte < 240)),
                      ("83-89c mirror, tte 300-900s", (m.px >= 83) & (m.px <= 89) &
                       (m.tte >= 300) & (m.tte <= 900)),
                      ("ATM 40-60c, tte 300-900s", (m.px >= 40) & (m.px <= 60) &
                       (m.tte >= 300) & (m.tte <= 900))]:
        s = m[mask]
        if len(s) < 100:
            continue
        w = s["qty"].to_numpy()
        rows.append(dict(section="rs_cell", cell=lab, n=int(len(s)), cts=float(w.sum()),
                         eff_vw=float(np.average(s["eff"], weights=w)),
                         real60_vw=float(np.average(s["real60"].fillna(0), weights=w)),
                         maker_hold_vw=float(np.average(s["maker_hold"], weights=w)),
                         n_mkt=int(s["ticker"].nunique())))

    # ---- (4c) Roll implied spread on the full corpus tape ----
    con = duckdb.connect()
    con.execute("PRAGMA threads=4; PRAGMA memory_limit='6GB';")
    for lo, hi, lab in [(120, 840, "tte 120-840s"), (0, 120, "tte 0-120s")]:
        q = f"""
        WITH t AS (SELECT ticker, ts, yes_price_cents p, sec_to_close
                   FROM read_parquet('{TRADES}')
                   WHERE sec_to_close >= {lo} AND sec_to_close < {hi}),
             d AS (SELECT p - lag(p) OVER (PARTITION BY ticker ORDER BY ts) dp,
                          lag(p) OVER (PARTITION BY ticker ORDER BY ts)
                            - lag(p,2) OVER (PARTITION BY ticker ORDER BY ts) ldp
                   FROM t)
        SELECT covar_pop(dp, ldp) cov1, var_pop(dp) v, count(*) n FROM d
        WHERE dp IS NOT NULL AND ldp IS NOT NULL
        """
        r = con.execute(q).df().iloc[0]
        roll = 2 * np.sqrt(max(-r["cov1"], 0))
        rows.append(dict(section="roll", cell=lab, cov1=float(r["cov1"]),
                         var_dp=float(r["v"]), n=float(r["n"]),
                         roll_spread_c=float(roll)))

    out = pd.DataFrame(rows)
    out.to_csv(OUT, index=False)
    print("wrote", OUT, out.shape)
    print("\n=== 6-second autocorrelation of the binary mid ===")
    print(out[out.section == "ac6s"][["spec", "sample", "n", "n_mkt", "b_dmid",
                                      "t_dmid", "sd_dmid"]].round(4).to_string(index=False))
    print("\n=== quote flicker (6 s books, 64 markets) ===")
    print(out[out.section == "flicker"][["stat", "val", "n"]].round(4).to_string(index=False))
    print("\n=== realised-spread grid, volume-weighted cents (maker's view = +eff, -impact) ===")
    print(out[out.section == "rs_grid"][["pxb", "tteb", "n", "cts", "eff_vw", "real30_vw",
                                         "real60_vw", "imp60_vw", "maker_hold_vw"]].round(3).to_string(index=False))
    print("\n=== named cells ===")
    print(out[out.section == "rs_cell"][["cell", "n", "n_mkt", "cts", "eff_vw", "real60_vw",
                                         "maker_hold_vw"]].round(3).to_string(index=False))
    print("\n=== Roll implied spread, full corpus tape ===")
    print(out[out.section == "roll"][["cell", "n", "cov1", "var_dp",
                                      "roll_spread_c"]].round(4).to_string(index=False))


if __name__ == "__main__":
    main()

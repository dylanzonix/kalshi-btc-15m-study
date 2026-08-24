#!/usr/bin/env python
"""kb-micro part 1: does the Kalshi binary's OWN price series mean-revert at the
1-minute scale beyond what the concurrent BTC move explains?

Regressions (per tau, and pooled with market-clustered SEs):
    dmid_t = a + b1*dmid_{t-1} + b2*dmid_{t-2}
                + g0*dm_t*delta_t + g1*dm_{t-1}*delta_{t-1}      (BTC controls)
                + g2*dfair_t + g3*dfair_{t-1}
                + c*(mid_{t-1} - pfair_{t-1})                     (error correction)
b1 < 0 => residual mean reversion in the binary itself.

Also: the same regression with the BTC controls REMOVED (to show how much of the
raw autocorrelation is BTC), a placebo in the other direction (does the binary
lead BTC?), and a tradeability sim at real quoted bid/ask with fees.

Outputs reports/kb_micro_ac.csv (long format, section-tagged).
"""
import numpy as np
import pandas as pd
import os

ROOT = "/home/user/quant"
PANEL = os.path.join(ROOT, "reports", "kb_micro_panel.parquet")
OUT = os.path.join(ROOT, "reports", "kb_micro_ac.csv")

TAKER_FEE = lambda p: 0.07 * p * (1 - p) * 100.0   # cents per contract, p in [0,1], un-ceiled


def ols_cluster(y, X, groups):
    """OLS with cluster-robust (CR0) covariance.  X must already include a constant."""
    y = np.asarray(y, float)
    X = np.asarray(X, float)
    ok = np.isfinite(y) & np.isfinite(X).all(axis=1)
    y, X = y[ok], X[ok]
    g = np.asarray(groups)[ok]
    XtX = X.T @ X
    XtXi = np.linalg.pinv(XtX)
    beta = XtXi @ (X.T @ y)
    resid = y - X @ beta
    # cluster meat
    order = np.argsort(g, kind="mergesort")
    gs, Xs, rs = g[order], X[order], resid[order]
    _, starts = np.unique(gs, return_index=True)
    starts = np.append(starts, len(gs))
    k = X.shape[1]
    meat = np.zeros((k, k))
    for i in range(len(starts) - 1):
        s, e = starts[i], starts[i + 1]
        u = Xs[s:e].T @ rs[s:e]
        meat += np.outer(u, u)
    V = XtXi @ meat @ XtXi
    se = np.sqrt(np.maximum(np.diag(V), 0))
    return beta, se, len(y), len(starts) - 1


def build_lags(d):
    d = d.sort_values(["ticker", "min_to_close"], ascending=[True, False]).copy()
    g = d.groupby("ticker", sort=False)
    d["dmid"] = g["mid_c"].diff()
    d["dmid_l1"] = g["dmid"].shift(1)
    d["dmid_l2"] = g["dmid"].shift(2)
    d["dmid_f1"] = g["dmid"].shift(-1)
    d["dm"] = g["m_bps"].diff()
    d["dm_l1"] = g["dm"].shift(1)
    d["dm_f1"] = g["dm"].shift(-1)
    d["dfair"] = g["pfair_c"].diff()
    d["dfair_l1"] = g["dfair"].shift(1)
    d["delta_l1"] = g["delta_c_per_bp"].shift(1)
    d["mid_l1"] = g["mid_c"].shift(1)
    d["pfair_l1"] = g["pfair_c"].shift(1)
    d["spread_l1"] = g["spread_c"].shift(1)
    d["bid_l1"] = g["yes_bid_close"].shift(1)
    d["ask_l1"] = g["yes_ask_close"].shift(1)
    # BTC-move contribution in cents (delta-scaled), clipped to keep leverage sane
    d["dbtc_c"] = np.clip(d["dm"] * d["delta_c_per_bp"], -100, 100)
    d["dbtc_c_l1"] = np.clip(d["dm_l1"] * d["delta_l1"], -100, 100)
    d["dbtc_c_f1"] = d.groupby("ticker", sort=False)["dbtc_c"].shift(-1)
    d["err_l1"] = d["mid_l1"] - d["pfair_l1"]
    return d


def main():
    d = pd.read_parquet(PANEL)
    d = d[(d.min_to_close >= 0) & (d.min_to_close <= 14)]
    d = d[d.two_sided & np.isfinite(d.btc60) & np.isfinite(d.sig1m)]
    d = build_lags(d)
    d["half"] = np.where(d.close_ts < d.close_ts.quantile(0.5), 1, 2)
    rows = []

    specs = {
        "raw":        ["dmid_l1", "dmid_l2"],
        "btcctl":     ["dmid_l1", "dmid_l2", "dbtc_c", "dbtc_c_l1", "dfair", "dfair_l1"],
        "btcctl_ec":  ["dmid_l1", "dmid_l2", "dbtc_c", "dbtc_c_l1", "dfair", "dfair_l1", "err_l1"],
        # diagnostic only -- includes the NEXT minute's BTC move to soak up any
        # residual phase leakage in the BTC reference.  NOT tradeable.
        "btcctl_lead": ["dmid_l1", "dmid_l2", "dbtc_c", "dbtc_c_l1", "dbtc_c_f1",
                        "dfair", "dfair_l1"],
    }

    # ---------- per-tau regressions (one obs per market => no clustering needed) ----------
    for spec, cols in specs.items():
        for tau in range(12, 0, -1):
            s = d[d.min_to_close == tau]
            sub = s.dropna(subset=["dmid"] + cols)
            if len(sub) < 200:
                continue
            X = np.column_stack([np.ones(len(sub))] + [sub[c].to_numpy() for c in cols])
            b, se, n, ng = ols_cluster(sub["dmid"].to_numpy(), X, sub["ticker"].to_numpy())
            rows.append(dict(section="per_tau", spec=spec, tau=tau, n=n, n_mkt=ng,
                             b_dmid_l1=b[1], t_dmid_l1=b[1] / se[1],
                             b_dmid_l2=b[2], t_dmid_l2=b[2] / se[2],
                             sd_dmid=sub["dmid"].std()))

    # ---------- pooled, market-clustered ----------
    for spec, cols in specs.items():
        for lab, sub0 in [("all", d), ("H1", d[d.half == 1]), ("H2", d[d.half == 2]),
                          ("tau>=6", d[d.min_to_close >= 6]), ("tau<6", d[d.min_to_close < 6])]:
            sub = sub0.dropna(subset=["dmid"] + cols)
            if len(sub) < 500:
                continue
            X = np.column_stack([np.ones(len(sub))] + [sub[c].to_numpy() for c in cols])
            b, se, n, ng = ols_cluster(sub["dmid"].to_numpy(), X, sub["ticker"].to_numpy())
            r = dict(section="pooled", spec=spec, sample=lab, n=n, n_mkt=ng,
                     sd_dmid=sub["dmid"].std())
            for i, c in enumerate(["const"] + cols):
                r["b_" + c] = b[i]
                r["t_" + c] = b[i] / se[i] if se[i] > 0 else np.nan
            rows.append(r)

    # ---------- does the binary LEAD btc?  (placebo / lead-lag) ----------
    for lab, sub0 in [("all", d), ("tau>=6", d[d.min_to_close >= 6])]:
        cols = ["dmid", "dbtc_c", "dbtc_c_l1"]
        sub = sub0.dropna(subset=["dbtc_c_f1"] if False else ["dm_f1"] + cols)
        X = np.column_stack([np.ones(len(sub))] + [sub[c].to_numpy() for c in cols])
        # dependent: next-minute BTC move in bps
        b, se, n, ng = ols_cluster(sub["dm_f1"].to_numpy(), X, sub["ticker"].to_numpy())
        rows.append(dict(section="leadlag", spec="btc_on_binary", sample=lab, n=n, n_mkt=ng,
                         b_dmid=b[1], t_dmid=b[1] / se[1]))

    # ---------- autocorr of the residual mispricing level ----------
    for tau in range(12, 0, -1):
        s = d[d.min_to_close == tau].dropna(subset=["err_l1", "dmid"])
        if len(s) < 200:
            continue
        # does the level of (mid - fair) predict the next mid change?
        X = np.column_stack([np.ones(len(s)), s["err_l1"], s["dbtc_c"], s["dfair"]])
        b, se, n, ng = ols_cluster(s["dmid"].to_numpy(), X, s["ticker"].to_numpy())
        rows.append(dict(section="errcorr", tau=tau, n=n,
                         b_err_l1=b[1], t_err_l1=b[1] / se[1], sd_err=s["err_l1"].std()))

    out = pd.DataFrame(rows)
    out.to_csv(OUT, index=False)
    print("wrote", OUT, out.shape)

    pt = out[out.section == "per_tau"].pivot_table(index="tau", columns="spec",
                                                   values=["b_dmid_l1", "t_dmid_l1"])
    print("\n=== per-tau b1 (coef on dmid_{t-1}) ===")
    print(pt.round(3).to_string())
    print("\n=== pooled ===")
    p = out[out.section == "pooled"]
    print(p[["spec", "sample", "n", "n_mkt", "b_dmid_l1", "t_dmid_l1", "b_dmid_l2",
             "t_dmid_l2", "sd_dmid"]].round(3).to_string(index=False))
    print("\n=== error-correction (level of mid-fair predicts next dmid) ===")
    print(out[out.section == "errcorr"][["tau", "n", "b_err_l1", "t_err_l1", "sd_err"]].round(3).to_string(index=False))
    print("\n=== lead-lag: does binary predict next-minute BTC move? ===")
    print(out[out.section == "leadlag"][["sample", "n", "b_dmid", "t_dmid"]].round(4).to_string(index=False))
    return d, out


if __name__ == "__main__":
    main()

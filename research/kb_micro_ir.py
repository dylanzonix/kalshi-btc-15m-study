#!/usr/bin/env python
"""kb-micro part 3: impulse response of the binary mid to a BTC shock
(overreaction / underreaction), plus the honestly-predictive (tradeable-form)
autocorrelation regression, plus intraday seasonality of everything.

Impulse response: for each market-minute t, regress the cumulative mid change
(mid_{t+k} - mid_{t-1}) on the delta-predicted contemporaneous move dbtc_c_t.
BTC 1-min moves are a near-martingale so E[future BTC | dbtc_c_t] ~ 0 and the
profile b_k IS the impulse response; b_0 > b_k (k>0) = overshoot-then-revert.
Reported both unconditionally and with the subsequent BTC moves as controls.

Output: reports/kb_micro_ir.csv
"""
import numpy as np
import pandas as pd
import os
from kb_micro_ac import build_lags, ols_cluster
from kb_micro_pnl import cluster_t, taker_fee_c

ROOT = "/home/user/quant"
PANEL = os.path.join(ROOT, "reports", "kb_micro_panel.parquet")
OUT = os.path.join(ROOT, "reports", "kb_micro_ir.csv")


def main():
    d = pd.read_parquet(PANEL)
    d = d[(d.min_to_close >= 0) & (d.min_to_close <= 14)]
    d = d[d.two_sided & np.isfinite(d.btc10) & np.isfinite(d.sig1m)]
    d = build_lags(d)
    g = d.groupby("ticker", sort=False)
    for k in range(1, 7):
        d[f"mid_f{k}"] = g["mid_c"].shift(-k)
        d[f"dbtc_f{k}"] = g["dbtc_c"].shift(-k)
    d["mid_l1v"] = g["mid_c"].shift(1)
    d["half"] = np.where(d.close_ts < d.close_ts.quantile(0.5), 1, 2)
    rows = []

    # ---------- impulse response ----------
    for band, sub0 in [("tau6-13", d[(d.min_to_close >= 6) & (d.min_to_close <= 13)]),
                       ("tau2-5", d[(d.min_to_close >= 2) & (d.min_to_close <= 5)])]:
        for shock in ["all", "big"]:
            s0 = sub0
            if shock == "big":
                thr = sub0["dbtc_c"].abs().quantile(0.90)
                s0 = sub0[sub0["dbtc_c"].abs() >= thr]
            for k in range(0, 6):
                need = ["dbtc_c", "mid_l1v"] + ([f"mid_f{k}"] if k > 0 else ["mid_c"])
                s = s0.dropna(subset=need)
                if len(s) < 300:
                    continue
                y = (s["mid_c"] if k == 0 else s[f"mid_f{k}"]) - s["mid_l1v"]
                X = np.column_stack([np.ones(len(s)), s["dbtc_c"]])
                b, se, n, ng = ols_cluster(y.to_numpy(), X, s["ticker"].to_numpy())
                # with subsequent-BTC controls
                ctl = [f"dbtc_f{j}" for j in range(1, k + 1)]
                s2 = s.dropna(subset=ctl) if ctl else s
                y2 = (s2["mid_c"] if k == 0 else s2[f"mid_f{k}"]) - s2["mid_l1v"]
                X2 = np.column_stack([np.ones(len(s2)), s2["dbtc_c"]] +
                                     [s2[c].to_numpy() for c in ctl])
                b2, se2, n2, _ = ols_cluster(y2.to_numpy(), X2, s2["ticker"].to_numpy())
                rows.append(dict(section="impulse", band=band, shock=shock, k=k, n=n,
                                 n_mkt=ng, beta=b[1], t=b[1] / se[1],
                                 beta_ctl=b2[1], t_ctl=b2[1] / se2[1],
                                 mean_abs_shock=s["dbtc_c"].abs().mean()))

    # ---------- honestly-predictive autocorrelation (tradeable form) ----------
    # dmid_{t+1} on information known at t only
    d["dmid_f1"] = g["dmid"].shift(-1)
    for lab, cols in [("own_only", ["dmid"]),
                      ("own_plus_btc", ["dmid", "dbtc_c", "dbtc_c_l1"]),
                      ("own_btc_err", ["dmid", "dbtc_c", "dbtc_c_l1", "err_l1", "spread_c"])]:
        for samp, s0 in [("all", d), ("tau>=6", d[d.min_to_close >= 6]),
                         ("tau<6", d[d.min_to_close < 6]),
                         ("H1", d[d.half == 1]), ("H2", d[d.half == 2])]:
            s = s0.dropna(subset=["dmid_f1"] + cols)
            if len(s) < 500:
                continue
            X = np.column_stack([np.ones(len(s))] + [s[c].to_numpy() for c in cols])
            b, se, n, ng = ols_cluster(s["dmid_f1"].to_numpy(), X, s["ticker"].to_numpy())
            yhat = X @ b
            r2 = 1 - np.var(s["dmid_f1"].to_numpy() - yhat) / np.var(s["dmid_f1"].to_numpy())
            r = dict(section="predictive", spec=lab, sample=samp, n=n, n_mkt=ng, r2=r2,
                     sd_y=s["dmid_f1"].std())
            for i, c in enumerate(["const"] + cols):
                r["b_" + c] = b[i]
                r["t_" + c] = b[i] / se[i] if se[i] > 0 else np.nan
            rows.append(r)

    # ---------- intraday seasonality ----------
    d["fwd1"] = d["mid_f1"] - d["mid_c"]
    for h, s in d.groupby("hour_utc"):
        s2 = s.dropna(subset=["dmid_f1", "dmid", "dbtc_c"])
        if len(s2) < 400:
            continue
        X = np.column_stack([np.ones(len(s2)), s2["dmid"], s2["dbtc_c"], s2["dbtc_c_l1"].fillna(0)])
        b, se, n, ng = ols_cluster(s2["dmid_f1"].to_numpy(), X, s2["ticker"].to_numpy())
        rows.append(dict(section="hour", hour_utc=int(h), n=n, n_mkt=ng,
                         b_dmid=b[1], t_dmid=b[1] / se[1],
                         mean_spread=s["spread_c"].mean(),
                         sd_dmid=s["dmid"].std(),
                         mean_vol=s["volume"].mean(),
                         mean_sig1m=s["sig1m"].mean()))

    out = pd.DataFrame(rows)
    out.to_csv(OUT, index=False)
    print("wrote", OUT, out.shape)
    print("\n=== impulse response: beta_k on the contemporaneous delta-predicted move ===")
    print(out[out.section == "impulse"].pivot_table(
        index=["band", "shock"], columns="k",
        values=["beta", "beta_ctl"]).round(3).to_string())
    print("\n=== predictive regression for dmid_{t+1} (only info known at t) ===")
    p = out[out.section == "predictive"]
    cols = [c for c in ["spec", "sample", "n", "n_mkt", "b_dmid", "t_dmid", "b_dbtc_c",
                        "t_dbtc_c", "b_err_l1", "t_err_l1", "r2", "sd_y"] if c in p.columns]
    print(p[cols].round(4).to_string(index=False))
    print("\n=== intraday (UTC hour) ===")
    print(out[out.section == "hour"][["hour_utc", "n", "b_dmid", "t_dmid", "mean_spread",
                                      "sd_dmid", "mean_vol", "mean_sig1m"]].round(3).to_string(index=False))


if __name__ == "__main__":
    main()

#!/usr/bin/env python
"""kb-micro part 8: (i) tradeability of the 6-second residual mean reversion,
(ii) large-print / clip-size effects, (iii) formal test of the decay in the
fill-weighted maker edge and whether it is a volatility-regime artefact.

Output: reports/kb_micro_final.csv
"""
import os
import numpy as np
import pandas as pd
from kb_micro_ac import ols_cluster, build_lags
from kb_micro_pnl import cluster_t, taker_fee_c
from kb_micro_maker import cluster_stats

ROOT = "/home/user/quant"
OUT = os.path.join(ROOT, "reports", "kb_micro_final.csv")
rows = []

# ---------------- (i) 6-second residual reversion, traded at real quotes -------
bk = pd.read_parquet(os.path.join(ROOT, "reports", "kb_micro_book_panel.parquet"))
bk = bk.sort_values(["ticker", "sec"]).reset_index(drop=True)
g = bk.groupby("ticker", sort=False)
bk["dmid"] = g["mid"].diff()
for h in (6, 30, 60):
    bk[f"mid_p{h}"] = g["mid"].shift(-max(1, h // 6))
    bk[f"bid_p{h}"] = g["bid"].shift(-max(1, h // 6))
    bk[f"ask_p{h}"] = g["ask"].shift(-max(1, h // 6))
bk["half"] = np.where(bk["close_ts"] < bk["close_ts"].median(), 1, 2)

# gamma fitted on H1 only, applied to H2 (walk-forward)
h1 = bk[(bk.half == 1)].dropna(subset=["dmid", "dbtc_b6"])
X = np.column_stack([np.ones(len(h1)), h1["dbtc_b6"]])
bcoef, _, _, _ = ols_cluster(h1["dmid"].to_numpy(), X, h1["ticker"].to_numpy())
gam = bcoef[1]
bk["sigE"] = -(bk["dmid"] - gam * bk["dbtc_b6"])     # fade the BTC-orthogonal move
bk["sigF"] = -bk["dmid"]                             # fade the raw move
print("gamma (H1-fitted, dmid on dbtc_b6):", round(gam, 4))

for sig in ("sigE", "sigF", "I1"):
    for h in (6, 30, 60):
        for samp, s0 in [("all", bk), ("H1", bk[bk.half == 1]), ("H2", bk[bk.half == 2])]:
            s = s0.dropna(subset=[sig, f"mid_p{h}", f"bid_p{h}", f"ask_p{h}"]).copy()
            if len(s) < 400:
                continue
            q = pd.qcut(s[sig].rank(method="first"), 10, labels=False)
            side = np.where(q >= 9, 1.0, np.where(q <= 0, -1.0, 0.0))
            m = side != 0
            sd_, ss = side[m], s[m]
            gross = sd_ * (ss[f"mid_p{h}"] - ss["mid"]).to_numpy()
            entry_t = np.where(sd_ > 0, ss["ask"], ss["bid"])
            entry_m = np.where(sd_ > 0, ss["bid"], ss["ask"])
            exitp = np.where(sd_ > 0, ss[f"bid_p{h}"], ss[f"ask_p{h}"])
            net_t = sd_ * (exitp - entry_t) - taker_fee_c(entry_t) - taker_fee_c(exitp)
            net_m = sd_ * (exitp - entry_m) - taker_fee_c(exitp)
            for lab, v in (("gross_mid", gross), ("net_taker", net_t), ("net_makerin", net_m)):
                mu, t, n, ng = cluster_t(v, ss["ticker"].to_numpy())
                rows.append(dict(section="rev6s_ls", sig=sig, h=h, sample=samp,
                                 cost=lab, mean_c=mu, t=t, n=n, n_mkt=ng))

# ---------------- (ii) clip-size effects ---------------------------------
d = pd.read_parquet(os.path.join(ROOT, "reports", "kb_micro_panel.parquet"))
d = d[(d.min_to_close >= 0) & (d.min_to_close <= 14)]
d = d[d.two_sided & np.isfinite(d.btc10) & np.isfinite(d.sig1m)]
fl = pd.read_parquet(os.path.join(ROOT, "reports", "kb_micro_minflow.parquet"))
d = d.merge(fl, on=["ticker", "end_period_ts"], how="left", suffixes=("", "_fl"))
d = build_lags(d)
gg = d.groupby("ticker", sort=False)
d["dmid_f1"] = gg["dmid"].shift(-1)
d["big_share"] = d["vol_big"] / d["vol"].replace(0, np.nan)
d["log_maxclip"] = np.log1p(d["max_clip"])
d["log_medclip"] = np.log1p(d["med_clip"])
d["sofi"] = d["signed_vol"] / d["vol"].replace(0, np.nan)
d["big_signed"] = d["big_share"] * np.sign(d["sofi"])
for sig in ["big_share", "log_maxclip", "log_medclip", "big_signed", "n_levels"]:
    s = d.dropna(subset=["dmid_f1", sig, "dmid", "dbtc_c", "dbtc_c_l1"])
    if len(s) < 1000:
        continue
    X = np.column_stack([np.ones(len(s)), s[sig], s["dmid"], s["dbtc_c"], s["dbtc_c_l1"]])
    b, se, n, ng = ols_cluster(s["dmid_f1"].to_numpy(), X, s["ticker"].to_numpy())
    rows.append(dict(section="clip_reg", sig=sig, n=n, n_mkt=ng, beta=b[1],
                     t=b[1] / se[1], sd_sig=s[sig].std(), pred_1sd_c=b[1] * s[sig].std()))
    # does a big-clip minute have a WIDER next-minute spread / more vol?
    X2 = np.column_stack([np.ones(len(s)), s[sig], s["spread_c"]])
    y2 = gg["spread_c"].shift(-1).reindex(s.index).to_numpy()
    ok = np.isfinite(y2)
    if ok.sum() > 1000:
        b2, se2, n2, ng2 = ols_cluster(y2[ok], X2[ok], s["ticker"].to_numpy()[ok])
        rows.append(dict(section="clip_spread", sig=sig, n=n2, n_mkt=ng2, beta=b2[1],
                         t=b2[1] / se2[1]))
# absolute-move reaction: |dmid_{t+1}| on clip size
d["abs_f1"] = d["dmid_f1"].abs()
for sig in ["big_share", "log_maxclip", "n_levels"]:
    s = d.dropna(subset=["abs_f1", sig, "dbtc_c"])
    X = np.column_stack([np.ones(len(s)), s[sig], s["dbtc_c"].abs(), s["spread_c"]])
    b, se, n, ng = ols_cluster(s["abs_f1"].to_numpy(), X, s["ticker"].to_numpy())
    rows.append(dict(section="clip_absmove", sig=sig, n=n, n_mkt=ng, beta=b[1],
                     t=b[1] / se[1], pred_1sd_c=b[1] * s[sig].std()))

# ---------------- (iii) decay of the fill-weighted maker edge ------------
cells = pd.read_parquet(os.path.join(ROOT, "data/kb_micro/maker_cells.parquet"))
cells["maker"] = np.where(cells["side"] > 0, "sold_yes", "bought_yes")
cells["wk"] = pd.to_datetime(cells["close_ts"], unit="s").dt.to_period("W")
flb = ((cells.px_c.between(11, 17) & (cells.maker == "sold_yes")) |
       (cells.px_c.between(83, 89) & (cells.maker == "bought_yes")))
# weekly BTC realised vol from the 1s corpus, matched to the same weeks
pan = pd.read_parquet(os.path.join(ROOT, "reports", "kb_micro_panel.parquet"),
                      columns=["close_ts", "sig1m", "spread_c", "volume"])
pan["wk"] = pd.to_datetime(pan["close_ts"], unit="s").dt.to_period("W")
wkvol = pan.groupby("wk").agg(sig1m=("sig1m", "mean"), spread=("spread_c", "mean"),
                              vol=("volume", "mean"))
for lab, sub in [("symmetric_all_prices_tte300+", cells[cells.tteb >= 3]),
                 ("FLB_exact_tte240+", cells[flb & (cells.tteb >= 2)]),
                 ("symmetric_all_prices_all_tte", cells)]:
    wk_rows = []
    for wk, s in sub.groupby("wk"):
        if s["cts"].sum() < 1e7:
            continue
        mu, t, ng, W = cluster_stats(s)
        wk_rows.append(dict(wk=wk, pnl_c=mu, t=t, n_mkt=ng, cts=W))
    w = pd.DataFrame(wk_rows).merge(wkvol, left_on="wk", right_index=True, how="left")
    x = np.arange(len(w))
    if len(w) >= 6:
        # OLS trend, weeks treated as independent observations
        Xw = np.column_stack([np.ones(len(w)), x])
        bw = np.linalg.lstsq(Xw, w["pnl_c"], rcond=None)[0]
        res = w["pnl_c"] - Xw @ bw
        sew = np.sqrt(np.sum(res ** 2) / (len(w) - 2) *
                      np.linalg.inv(Xw.T @ Xw)[1, 1])
        # with vol as a control
        Xv = np.column_stack([np.ones(len(w)), x, w["sig1m"]])
        bv = np.linalg.lstsq(Xv, w["pnl_c"], rcond=None)[0]
        resv = w["pnl_c"] - Xv @ bv
        sev = np.sqrt(np.sum(resv ** 2) / (len(w) - 3) * np.linalg.inv(Xv.T @ Xv)[1, 1])
        rows.append(dict(section="decay", cell=lab, n_weeks=len(w),
                         slope_c_per_week=bw[1], t_slope=bw[1] / sew,
                         slope_ctl_vol=bv[1], t_slope_ctl=bv[1] / sev,
                         first_half=w["pnl_c"].iloc[:len(w) // 2].mean(),
                         second_half=w["pnl_c"].iloc[len(w) // 2:].mean(),
                         corr_with_vol=float(np.corrcoef(w["pnl_c"], w["sig1m"])[0, 1]),
                         corr_with_spread=float(np.corrcoef(w["pnl_c"], w["spread"])[0, 1]),
                         corr_with_volume=float(np.corrcoef(w["pnl_c"], w["vol"])[0, 1])))
        for _, r in w.iterrows():
            rows.append(dict(section="decay_weekly", cell=lab, wk=str(r["wk"]),
                             pnl_c=r["pnl_c"], t=r["t"], n_mkt=r["n_mkt"], cts=r["cts"],
                             sig1m=r["sig1m"], spread=r["spread"]))

out = pd.DataFrame(rows)
out.to_csv(OUT, index=False)
print("wrote", OUT, out.shape)
print("\n=== 6-second residual mean reversion, top-minus-bottom decile ===")
print(out[out.section == "rev6s_ls"].pivot_table(index=["sig", "h", "sample"],
      columns="cost", values=["mean_c", "t"]).round(3).to_string())
print("\n=== clip-size / print-structure regressions (dep = next-minute mid change) ===")
print(out[out.section == "clip_reg"][["sig", "n", "n_mkt", "beta", "t", "pred_1sd_c"]].round(4).to_string(index=False))
print("\n=== clip size -> next-minute |mid move| ===")
print(out[out.section == "clip_absmove"][["sig", "n", "n_mkt", "beta", "t", "pred_1sd_c"]].round(4).to_string(index=False))
print("\n=== decay of the fill-weighted maker edge ===")
print(out[out.section == "decay"][["cell", "n_weeks", "slope_c_per_week", "t_slope",
                                   "slope_ctl_vol", "t_slope_ctl", "first_half",
                                   "second_half", "corr_with_vol", "corr_with_spread",
                                   "corr_with_volume"]].round(3).to_string(index=False))
print("\n=== weekly ===")
print(out[out.section == "decay_weekly"][["cell", "wk", "pnl_c", "t", "n_mkt", "sig1m",
                                          "spread"]].round(3).to_string(index=False))

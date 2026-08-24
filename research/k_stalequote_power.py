#!/usr/bin/env python3
"""Post-move drift (clustered) + power analysis for k-stalequote."""
import numpy as np, pandas as pd
SCR = "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad"
ROOT = "/home/user/quant"


def clustered(x, g):
    df = pd.DataFrame({"x": x, "g": g}).dropna()
    m = df["x"].mean()
    gs = df.groupby("g")["x"].sum(); gc = df.groupby("g")["x"].count()
    N = gc.sum(); resid = gs - gc * m
    se = np.sqrt((resid**2).sum()) / N
    return m, (m / se if se > 0 else 0), df["g"].nunique(), se


def main():
    bk = pd.read_parquet(f"{SCR}/kstale_merged.parquet")
    bk["mid"] = (bk["yes_bid"] + bk["yes_ask"]) / 2.0
    bk = bk[(bk["tte"] >= 120) & (bk["tte"] <= 840)].copy()
    bk["sec"] = np.floor(bk["ts"]).astype("int64")
    btc = pd.read_parquet(f"{SCR}/btc_1s_0823.parquet")[["sec", "close_ff"]].set_index("sec")["close_ff"]

    # events: completed BTC move over [t-10,t]; measure signed post-move mid drift
    for thr in [5, 8, 12]:
        ev = bk[np.abs(bk["r10"]) * 1e4 >= thr].copy()
        rows_5, rows_15, rows_30 = [], [], []
        grp = []
        for tk, g in bk.groupby("ticker"):
            g = g.sort_values("ts")
            grid = np.arange(int(np.floor(g["ts"].min())), int(np.ceil(g["ts"].max())) + 1)
            mid = pd.Series(g["mid"].values, index=np.floor(g["ts"].values).astype("int64"))
            mid = mid[~mid.index.duplicated(keep="last")].reindex(grid).ffill()
            for _, e in ev[ev.ticker == tk].iterrows():
                sgn = np.sign(e["r10"]); b = mid.reindex([e["sec"]]).values[0]
                if not np.isfinite(b):
                    continue
                for off, R in [(5, rows_5), (15, rows_15), (30, rows_30)]:
                    v = mid.reindex([e["sec"] + off]).values[0]
                    R.append(((v - b) * sgn) if np.isfinite(v) else np.nan)
                grp.append(tk)
        for off, R in [(5, rows_5), (15, rows_15), (30, rows_30)]:
            m, t, ng, se = clustered(R, grp)
            print(f"thr={thr:2d}bp post-move drift +{off:2d}s: {m:+.2f}c  t_clus={t:+.2f}  "
                  f"(n={np.isfinite(R).sum()} events, {ng} mkts)")
        print()

    # ---- Power analysis on the executable settlement test ----
    print("=== POWER ANALYSIS (executable taker-to-settlement) ===")
    # per-market P&L variability drives cluster SE. Use the w=10,thr=5 config as template.
    def leg_net(bk):
        entry = bk["yes_ask"].values; p = entry / 100
        return (bk["win_yes"].values * 100 - entry) - 0.07 * p * (1 - p) * 100
    # observed per-contract net-EV std of the taker bet, and per-market cluster count
    r = bk["r10"].values * 1e4
    sel = np.abs(r) >= 5
    entry = np.where(r >= 5, bk["yes_ask"].values, 100 - bk["yes_bid"].values)
    winside = np.where(r >= 5, bk["win_yes"].values, 1 - bk["win_yes"].values)
    p = entry / 100
    net = np.where(sel, winside * 100 - entry - 0.07 * p * (1 - p) * 100, np.nan)
    net_sel = net[sel]; sd = np.nanstd(net_sel)
    print(f"observed per-bet net P&L std ~{sd:.1f}c ; ~{sel.sum()} bets over {bk.ticker.nunique()} mkts "
          f"(~{sel.sum()/bk.ticker.nunique():.0f} bets/mkt)")
    # to detect a true edge of e cents at t=2 with market clustering:
    per_mkt = pd.DataFrame({"x": net_sel, "g": bk["ticker"].values[sel]}).groupby("g")["x"].mean()
    mkt_sd = per_mkt.std()
    print(f"per-MARKET mean net P&L std ~{mkt_sd:.1f}c (cluster unit)")
    for e in [1.0, 2.0, 3.0]:
        n_needed = (2.0 * mkt_sd / e) ** 2
        print(f"  to detect +{e:.0f}c/ct edge at t=2 (market-clustered): need ~{n_needed:.0f} markets "
              f"= ~{n_needed/96:.1f} days of full coverage (have {bk.ticker.nunique()})")


if __name__ == "__main__":
    main()

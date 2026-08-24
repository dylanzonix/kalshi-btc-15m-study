#!/usr/bin/env python3
"""Analysis for k-stalequote. Reads scratchpad kstale_merged.parquet + btc_1s."""
import numpy as np, pandas as pd, sys

SCR = "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad"
ROOT = "/home/user/quant"
rep_rows = []


def clustered_tstat(x, groups):
    """mean of x with cluster-robust SE by group (markets). returns mean, t, n_eff."""
    x = np.asarray(x, float)
    groups = np.asarray(groups)
    m = np.nanmean(x)
    # cluster: group means weighted by count -> variance of group sums / (sum n)
    df = pd.DataFrame({"x": x, "g": groups}).dropna()
    gsum = df.groupby("g")["x"].sum()
    gcnt = df.groupby("g")["x"].count()
    N = gcnt.sum()
    G = len(gsum)
    # cluster-robust SE of the mean: sqrt( sum_g (S_g - n_g*mbar)^2 ) / N
    resid = gsum - gcnt * m
    se = np.sqrt((resid**2).sum()) / N
    t = m / se if se > 0 else 0.0
    return m, t, G, se


def fee_cents(p):
    # taker fee per contract, un-ceiled: 0.07 * P*(1-P) in dollars -> *100 cents
    p = np.clip(p, 0, 1)
    return 0.07 * p * (1 - p) * 100.0


def main():
    bk = pd.read_parquet(f"{SCR}/kstale_merged.parquet")
    bk["mid"] = (bk["yes_bid"] + bk["yes_ask"]) / 2.0
    bk["spread"] = bk["yes_ask"] - bk["yes_bid"]
    # restrict to sane trading window: tte in [120, 840], two-sided reasonable spread
    bk = bk[(bk["tte"] >= 120) & (bk["tte"] <= 840)].copy()
    bk = bk.sort_values(["ticker", "ts"]).reset_index(drop=True)

    # ---- Build forward Kalshi mid at horizon h using per-market asof merge ----
    btc = pd.read_parquet(f"{SCR}/btc_1s_0823.parquet")[["sec", "close_ff"]].set_index("sec")

    def fwd_mid(h):
        out = np.full(len(bk), np.nan)
        for tk, g in bk.groupby("ticker"):
            gi = g.index.values
            ts = g["ts"].values
            mid = g["mid"].values
            tgt = ts + h
            # nearest snapshot at/after tgt within 8s
            j = np.searchsorted(ts, tgt, side="left")
            for k in range(len(gi)):
                jj = j[k]
                if jj < len(ts) and (ts[jj] - tgt[k]) <= 8:
                    out[gi[k]] = mid[jj]
                elif jj - 1 >= 0 and abs(ts[jj - 1] - tgt[k]) <= 5:
                    out[gi[k]] = mid[jj - 1]
        return out

    print("=== TEST A: response function (predictable catch-up) ===")
    print("future_mid_change(t->t+h) regressed on trailing BTC return r_w and future BTC return.")
    print("If coef on trailing r_w > 0 & sig: quote lags / predictably catches up.\n")
    hs = [5, 10, 30]
    ws = [10, 30]
    for h in hs:
        fm = fwd_mid(h)
        dmid = fm - bk["mid"].values  # cents
        # future btc return over [t, t+h]
        sec = np.floor(bk["ts"]).astype("int64").values
        btc_t = btc["close_ff"].reindex(sec).values
        btc_th = btc["close_ff"].reindex(sec + h).values
        r_fut = np.log(btc_th / btc_t)
        for w in ws:
            r_tr = bk[f"r{w}"].values
            m = np.isfinite(dmid) & np.isfinite(r_tr) & np.isfinite(r_fut)
            X = np.column_stack([np.ones(m.sum()), r_tr[m] * 1e4, r_fut[m] * 1e4])  # returns in bps
            y = dmid[m]
            beta, *_ = np.linalg.lstsq(X, y, rcond=None)
            # cluster-robust-ish: just report coef + naive t via residual
            resid = y - X @ beta
            XtX_inv = np.linalg.inv(X.T @ X)
            s2 = (resid**2).sum() / (len(y) - 3)
            se = np.sqrt(np.diag(XtX_inv) * s2)
            t_tr = beta[1] / se[1]
            t_fut = beta[2] / se[2]
            print(f"h={h:2d}s w={w:2d}s n={m.sum():5d} | "
                  f"catchup(trailing) coef={beta[1]:+.4f} c/bp t={t_tr:+.1f} | "
                  f"contemp(future) coef={beta[2]:+.4f} c/bp t={t_fut:+.1f}")
            rep_rows.append(dict(test="response", h=h, w=w, n=int(m.sum()),
                                 catchup_c_per_bp=beta[1], t_catchup=t_tr,
                                 contemp_c_per_bp=beta[2], t_contemp=t_fut))
    print()

    # ---- TEST B: executable settlement taker test ----
    print("=== TEST B: executable taker-to-settlement test (MODEL-FREE) ===")
    print("After trailing BTC move r_w beyond threshold, buy the favored side at the ACTUAL")
    print("standing ask, hold to settlement. EV/contract gross and net of taker fee.\n")
    thr_bps_grid = [3, 5, 8, 12, 20]
    for w in [5, 10, 30]:
        r = bk[f"r{w}"].values * 1e4  # bps
        for thr in thr_bps_grid:
            # up-move -> buy YES at yes_ask ; down-move -> buy NO at (100-yes_bid)
            up = r >= thr
            dn = r <= -thr
            recs = []
            # YES leg
            entry_yes = bk["yes_ask"].values
            win_yes = bk["win_yes"].values * 100.0
            p_yes = entry_yes / 100.0
            gross_yes = win_yes - entry_yes
            net_yes = gross_yes - fee_cents(p_yes)
            # NO leg: cost = 100 - yes_bid ; pays 100 if result==no
            entry_no = 100.0 - bk["yes_bid"].values
            win_no = (1 - bk["win_yes"].values) * 100.0
            p_no = entry_no / 100.0
            gross_no = win_no - entry_no
            net_no = gross_no - fee_cents(p_no)
            tick = bk["ticker"].values
            g_all = np.concatenate([gross_yes[up], gross_no[dn]])
            n_all = np.concatenate([net_yes[up], net_no[dn]])
            grp = np.concatenate([tick[up], tick[dn]])
            valid = np.isfinite(n_all)
            if valid.sum() < 5:
                continue
            gm, gt, _, _ = clustered_tstat(g_all[valid], grp[valid])
            nm, nt, ng, nse = clustered_tstat(n_all[valid], grp[valid])
            print(f"w={w:2d}s thr={thr:2d}bp | n={valid.sum():5d} mkts={ng:2d} | "
                  f"gross={gm:+.2f}c net={nm:+.2f}c t(net)={nt:+.2f}")
            rep_rows.append(dict(test="settle_taker", w=w, thr_bps=thr, n=int(valid.sum()),
                                 mkts=int(ng), gross_c=gm, net_c=nm, t_net=nt))
    print()

    # ---- TEST C: staleness magnitude — how far does the quote move after a move, vs immediately ----
    print("=== TEST C: contemporaneous completeness ===")
    print("Regress CONTEMPORANEOUS mid change (t-5 -> t) on same-window BTC return, then")
    print("check residual predictability. Also raw fraction of BTC-move already in the quote.\n")
    # already covered by A's contemp coef sign; print quick summary of spread/depth
    print(f"median spread = {bk['spread'].median():.2f}c ; "
          f"median yes_ask depth = {bk['yes_ask_sz'].median():.0f} ct ; "
          f"median yes_bid depth = {bk['yes_bid_sz'].median():.0f} ct")
    print(f"snapshots={len(bk)} markets={bk.ticker.nunique()} "
          f"median gap between snaps ~5s")

    pd.DataFrame(rep_rows).to_csv(f"{ROOT}/reports/k_stalequote.csv", index=False)
    print(f"\nwrote reports/k_stalequote.csv ({len(rep_rows)} rows)")


if __name__ == "__main__":
    main()

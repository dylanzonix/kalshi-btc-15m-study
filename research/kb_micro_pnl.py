#!/usr/bin/env python
"""kb-micro part 2: is the 1-minute residual mean reversion TRADEABLE?

Pre-registered signal grid (all computable at second S_t from data <= S_t):
  A  own_move   : s = -dmid_t                    (pure own-microstructure fade)
  B  resid_move : s = -(dmid_t - g*dbtc_c_t)     (fade only the BTC-orthogonal part;
                                                  g estimated on H1 ONLY, applied to H2)
  C  errcorr    : s = -(mid_t - pfair_t)         (fade deviation from the BTC fair value)
  D  btc_lag    : s = +dbtc_c_t - dmid_t         (binary has not caught up with BTC)

Fills, both variants, exactly as in findings/kalshi-backtest.md:
  delay 0 : trade at the very quote close that produced the signal (optimistic)
  delay 1 : trade at the NEXT minute's quote close   (conservative)
Costs:
  gross      = mid-to-mid, zero cost (upper bound / what a perfect maker on both
               legs would get, and only if he were filled)
  taker      = pay the full quoted spread on entry and exit + ceil(0.07*C*P*(1-P))c
               taker fee on both legs (P at the traded price)
  maker_in   = passive entry at the near touch, taker exit  (fee only on exit)
Holding horizons k = 1,2,3,5 minutes and hold-to-settlement.

Everything reported per decile of the signal and as a top-minus-bottom decile
spread, split-half, with market-clustered t-stats.
Output: reports/kb_micro_pnl.csv
"""
import numpy as np
import pandas as pd
import os
from kb_micro_ac import build_lags, ols_cluster

ROOT = "/home/user/quant"
PANEL = os.path.join(ROOT, "reports", "kb_micro_panel.parquet")
OUT = os.path.join(ROOT, "reports", "kb_micro_pnl.csv")


def taker_fee_c(price_c):
    """Kalshi taker fee, cents per contract, for one contract at price_c cents.
    ceil() is per ORDER; at any real clip size it amortises to the raw formula,
    so we use the un-ceiled formula (matches earlier studies)."""
    p = np.clip(price_c, 0, 100) / 100.0
    return 7.0 * p * (1.0 - p)


def cluster_t(x, groups):
    x = np.asarray(x, float)
    ok = np.isfinite(x)
    x, g = x[ok], np.asarray(groups)[ok]
    if len(x) < 10:
        return np.nan, np.nan, 0, 0
    df = pd.DataFrame({"x": x, "g": g})
    s = df.groupby("g")["x"].sum().to_numpy()
    n = len(x)
    ng = len(s)
    mean = x.mean()
    # cluster-robust SE of the mean
    cnt = df.groupby("g")["x"].size().to_numpy()
    u = s - mean * cnt
    var = (u ** 2).sum() / (n ** 2)
    se = np.sqrt(var)
    return mean, mean / se if se > 0 else np.nan, n, ng


def main():
    d = pd.read_parquet(PANEL)
    d = d[(d.min_to_close >= 0) & (d.min_to_close <= 14)]
    d = d[d.two_sided & np.isfinite(d.btc10) & np.isfinite(d.sig1m)]
    d = build_lags(d)
    g = d.groupby("ticker", sort=False)
    # forward quotes/mids
    for k in range(1, 7):
        d[f"mid_f{k}"] = g["mid_c"].shift(-k)
        d[f"bid_f{k}"] = g["yes_bid_close"].shift(-k)
        d[f"ask_f{k}"] = g["yes_ask_close"].shift(-k)
    d["med"] = np.where(d.result == "yes", 100.0, 0.0)   # settlement value, cents

    cut = d.close_ts.quantile(0.5)
    d["half"] = np.where(d.close_ts < cut, 1, 2)

    # ---- signal B: fit g on H1 only (no look-ahead into H2) ----
    h1 = d[(d.half == 1)].dropna(subset=["dmid", "dbtc_c"])
    X = np.column_stack([np.ones(len(h1)), h1["dbtc_c"]])
    b, _, _, _ = ols_cluster(h1["dmid"].to_numpy(), X, h1["ticker"].to_numpy())
    gam = b[1]
    print(f"signal-B beta on dbtc_c fitted on H1 only: {gam:.4f}")

    d["sigA"] = -d["dmid"]
    d["sigB"] = -(d["dmid"] - gam * d["dbtc_c"])
    d["sigC"] = -(d["mid_c"] - d["pfair_c"])
    d["sigD"] = d["dbtc_c"] - d["dmid"]

    rows = []
    SIGS = ["sigA", "sigB", "sigC", "sigD"]
    for sig in SIGS:
        for delay in (0, 1):
            for k in (1, 2, 3, 5, 99):
                sub = d.dropna(subset=[sig]).copy()
                # entry quotes
                if delay == 0:
                    eb, ea, em = sub["yes_bid_close"], sub["yes_ask_close"], sub["mid_c"]
                    off = 0
                else:
                    eb, ea, em = sub["bid_f1"], sub["ask_f1"], sub["mid_f1"]
                    off = 1
                if k == 99:
                    xb = xa = xm = sub["med"]
                    valid = np.isfinite(em)
                else:
                    kk = k + off
                    if kk > 6:
                        continue
                    xb, xa, xm = sub[f"bid_f{kk}"], sub[f"ask_f{kk}"], sub[f"mid_f{kk}"]
                    valid = np.isfinite(em) & np.isfinite(xm)
                sub = sub[valid]
                if len(sub) < 500:
                    continue
                eb, ea, em = eb[valid], ea[valid], em[valid]
                xb, xa, xm = xb[valid], xa[valid], xm[valid]
                s = sub[sig].to_numpy()
                # deciles of the signal within (tau) so the trade set is balanced
                q = sub.groupby("min_to_close")[sig].transform(
                    lambda v: pd.qcut(v.rank(method="first"), 10, labels=False))
                side = np.where(q >= 9, 1.0, np.where(q <= 0, -1.0, 0.0))
                m = side != 0
                if m.sum() < 200:
                    continue
                sd = side[m]
                gross = sd * (xm[m].to_numpy() - em[m].to_numpy())
                # taker: buy at ask, sell at bid, both legs, + fee both legs
                entry_px = np.where(sd > 0, ea[m], eb[m])
                exit_px = np.where(sd > 0, xb[m], xa[m])
                if k == 99:
                    exit_px = xm[m].to_numpy()          # settlement, no exit trade
                    exit_fee = 0.0
                else:
                    exit_fee = taker_fee_c(exit_px)
                net_tk = sd * (exit_px - entry_px) - taker_fee_c(entry_px) - exit_fee
                # maker entry at the near touch (buy at bid / sell at ask), taker exit
                entry_mk = np.where(sd > 0, eb[m], ea[m])
                net_mk = sd * (exit_px - entry_mk) - exit_fee
                tick = sub[m]["ticker"].to_numpy()
                for lab, v in (("gross_mid", gross), ("net_taker", net_tk),
                               ("net_makerin", net_mk)):
                    mu, t, n, ng = cluster_t(v, tick)
                    rows.append(dict(section="decile_ls", signal=sig, delay=delay,
                                     k=k, cost=lab, mean_c=mu, t=t, n=n, n_mkt=ng))
                # split-half on the headline cost model
                for hlab in (1, 2):
                    mm = sub[m]["half"].to_numpy() == hlab
                    if mm.sum() < 100:
                        continue
                    mu, t, n, ng = cluster_t(net_tk[mm], tick[mm])
                    rows.append(dict(section="decile_ls_half", signal=sig, delay=delay,
                                     k=k, cost="net_taker", half=hlab,
                                     mean_c=mu, t=t, n=n, n_mkt=ng))
                    mu, t, n, ng = cluster_t(gross[mm], tick[mm])
                    rows.append(dict(section="decile_ls_half", signal=sig, delay=delay,
                                     k=k, cost="gross_mid", half=hlab,
                                     mean_c=mu, t=t, n=n, n_mkt=ng))

    # ---- decile profile of the headline signal, k=1, delay=0 ----
    for sig in SIGS:
        sub = d.dropna(subset=[sig, "mid_f1"]).copy()
        q = sub.groupby("min_to_close")[sig].transform(
            lambda v: pd.qcut(v.rank(method="first"), 10, labels=False))
        sub["q"] = q
        sub["fwd"] = sub["mid_f1"] - sub["mid_c"]
        for qq, s2 in sub.groupby("q"):
            mu, t, n, ng = cluster_t(s2["fwd"].to_numpy(), s2["ticker"].to_numpy())
            rows.append(dict(section="decile_profile", signal=sig, decile=int(qq),
                             mean_sig=s2[sig].mean(), mean_c=mu, t=t, n=n, n_mkt=ng))

    out = pd.DataFrame(rows)
    out.to_csv(OUT, index=False)
    print("wrote", OUT, out.shape)
    p = out[out.section == "decile_ls"]
    print("\n=== top-minus-bottom decile, cents/contract ===")
    print(p.pivot_table(index=["signal", "delay", "k"], columns="cost",
                        values=["mean_c", "t"]).round(3).to_string())
    print("\n=== split-half (net_taker / gross_mid) ===")
    h = out[out.section == "decile_ls_half"]
    print(h.pivot_table(index=["signal", "delay", "k"], columns=["cost", "half"],
                        values=["mean_c", "t"]).round(3).to_string())
    print("\n=== decile profile (next-minute mid change, cents) ===")
    print(out[out.section == "decile_profile"].pivot_table(
        index="decile", columns="signal", values=["mean_c", "t"]).round(3).to_string())


if __name__ == "__main__":
    main()

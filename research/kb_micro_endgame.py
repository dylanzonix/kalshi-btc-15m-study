#!/usr/bin/env python
"""kb-micro part 9: the final-minute settlement-averaging mechanic.

KXBTC15M settles on the mean of the sixty 1-second BRTI prints in [T-60, T).
So inside the final minute part of the settlement value is ALREADY DETERMINED:
after e seconds have elapsed, with partial mean A and current price X,
    S_hat = (e*A + (60-e)*X)/60,     Var(S) = ((60-e)/60)^2 * sigma^2 * (60-e)/3
i.e. the remaining uncertainty collapses as (60-e)^{3/2}, far faster than the
sqrt(tau) any ordinary option model uses.  Between T-120 and T-60 the same
averaging gives Var(S) = sigma^2 * (tau - 40).

Question: does the quoted/traded price track that collapse?  If the market keeps
pricing on sqrt(tau) it will systematically UNDER-price near-certainties in the
final minute, and that would be exactly the informed flow that makes the passive
side lose money at tau < 120 s (kb-micro section 4c).

Fill model (conservative): we may only trade at a price and size that ACTUALLY
PRINTED, on the same side as the observed aggressor -- if the tape shows a taker
buying YES at p, then YES was genuinely offered at p for that many contracts.
Taker fee ceil-free 0.07*p*(1-p) dollars is charged on every fill.

Output: reports/kb_micro_endgame.csv
"""
import os
import numpy as np
import pandas as pd
import duckdb
from scipy.stats import norm
from kb_micro_maker import cluster_stats

ROOT = "/home/user/quant"
OUT = os.path.join(ROOT, "reports", "kb_micro_endgame.csv")
CACHE = os.path.join(ROOT, "data/kb_micro/endgame_prints.parquet")
TRADES = os.path.join(ROOT, "data/kalshi_corpus/trades.parquet")


def model_grid():
    """per (ticker, second) model probability for the last 120 seconds."""
    mk = pd.read_parquet(os.path.join(ROOT, "data/kalshi_corpus/markets.parquet"),
                         columns=["ticker", "close_ts", "strike_filled",
                                  "expiration_value_filled", "result"])
    mk = mk.rename(columns={"strike_filled": "K", "expiration_value_filled": "settle"})
    mk = mk[mk.K.notna() & mk.settle.notna() & mk.result.isin(["yes", "no"])]
    mk = mk.sort_values("close_ts").reset_index(drop=True)

    btc = pd.read_parquet(os.path.join(ROOT, "data/kalshi_corpus/btc_1s.parquet"),
                          columns=["sec", "close_ff", "stale_s"])
    btc = btc.sort_values("sec").reset_index(drop=True)
    sec0 = int(btc.sec.iloc[0])
    px = btc.close_ff.to_numpy(float)
    stale = btc.stale_s.to_numpy(float)
    good = np.isfinite(px) & (stale <= 60)
    n = len(px)

    # official-print basis, de-biased on the trailing 4 markets (k-basis recipe)
    idx_cl = mk.close_ts.to_numpy() - sec0
    okc = (idx_cl >= 60) & (idx_cl < n)
    a60 = np.full(len(mk), np.nan)
    cs = np.concatenate([[0.0], np.cumsum(np.where(good, px, 0.0))])
    ck = np.concatenate([[0.0], np.cumsum(good.astype(float))])
    ii = idx_cl[okc]
    cnt = ck[ii] - ck[ii - 60]
    tot = cs[ii] - cs[ii - 60]
    a60[okc] = np.where(cnt >= 45, tot / np.maximum(cnt, 1), np.nan)
    mk["basis"] = 1e4 * np.log(a60 / mk.settle.to_numpy())
    mk["basis_tr"] = mk["basis"].shift(1).rolling(4, min_periods=2).median()

    # trailing per-second vol, bps: EWMA of 1-min returns / sqrt(60), causal
    first_min = ((sec0 + 59) + 59) // 60 * 60
    msec = np.arange(first_min, sec0 + n, 60, dtype=np.int64)
    mi = msec - sec0
    mi = mi[(mi >= 59) & (mi < n)]
    msec = mi + sec0
    cnt2 = ck[mi + 1] - ck[mi + 1 - 60]
    tot2 = cs[mi + 1] - cs[mi + 1 - 60]
    mavg = np.where(cnt2 >= 45, tot2 / np.maximum(cnt2, 1), np.nan)
    lr = np.concatenate([[np.nan], np.diff(np.log(mavg)) * 1e4])
    lam = 0.5 ** (1 / 120.0)
    var = np.full(len(lr), np.nan)
    v = np.nan
    for i in range(len(lr)):
        var[i] = v
        if np.isfinite(lr[i]):
            v = lr[i] ** 2 if not np.isfinite(v) else lam * v + (1 - lam) * lr[i] ** 2
    sig1m = np.sqrt(var)
    sigmin0 = int(msec[0])

    rows = []
    T0 = 120
    for _, r in mk.iterrows():
        T = int(r.close_ts)
        base = T - sec0
        if base - 121 < 0 or base >= n:
            continue
        s_idx = np.arange(base - T0, base)          # seconds T-120 .. T-1
        X = px[s_idx]
        gk = good[s_idx]
        if gk.mean() < 0.6:
            continue
        Xf = pd.Series(np.where(gk, X, np.nan)).ffill().bfill().to_numpy()
        tau = T - (s_idx + sec0)                    # seconds remaining, 120..1
        # partial mean of the settlement window for the final 60 s
        win = s_idx >= (base - 60)
        w_px = np.where(good[base - 60:base], px[base - 60:base], np.nan)
        w_ok = np.isfinite(w_px)
        cw = np.concatenate([[0.0], np.nancumsum(np.where(w_ok, w_px, 0.0))])
        kw = np.concatenate([[0.0], np.cumsum(w_ok.astype(float))])
        e = np.arange(1, 61)                        # elapsed seconds of the window
        A = np.where(kw[1:] > 0, cw[1:] / np.maximum(kw[1:], 1), np.nan)
        si = (sigmin0 and (((s_idx[0] + sec0) - sigmin0) // 60)) or 0
        sg = sig1m[si] if 0 <= si < len(sig1m) else np.nan
        if not np.isfinite(sg):
            continue
        sps = sg / np.sqrt(60.0)                    # bps per second
        Shat = np.empty(T0)
        sdS = np.empty(T0)
        # first 60 seconds of the window (tau 120..61): ordinary, Var = sig^2*(tau-40)
        m1 = ~win
        Shat[m1] = Xf[m1]
        sdS[m1] = sps * np.sqrt(np.maximum(tau[m1] - 40.0, 1.0))
        # final 60 seconds: partial average known
        rem = tau[win].astype(float)                # 60 .. 1 remaining
        el = 60.0 - rem
        Aw = np.where(el >= 1, np.take(A, np.maximum(el.astype(int) - 1, 0)), np.nan)
        Aw = np.where(el >= 1, Aw, Xf[win])
        Shat[win] = (el * Aw + rem * Xf[win]) / 60.0
        sdS[win] = (rem / 60.0) * sps * np.sqrt(rem / 3.0)
        m_bps = 1e4 * np.log(Shat / r.K) - (r.basis_tr if np.isfinite(r.basis_tr) else 0.0)
        z = m_bps / np.maximum(sdS, 1e-9)
        rows.append(pd.DataFrame({
            "ticker": r.ticker, "sec": s_idx + sec0, "tau": tau,
            "p_model": 100.0 * norm.cdf(z), "z": z, "m_bps": m_bps, "sd_bps": sdS,
            "settle_c": 100.0 if r.result == "yes" else 0.0}))
    return pd.concat(rows, ignore_index=True)


def prints_last120():
    if os.path.exists(CACHE):
        return pd.read_parquet(CACHE)
    con = duckdb.connect()
    con.execute("PRAGMA threads=4; PRAGMA memory_limit='6GB';")
    q = f"""
    SELECT ticker, CAST(epoch(ts) AS BIGINT) sec,
           CAST(round(yes_price_cents*10) AS INT) px10,
           CASE WHEN taker_side='yes' THEN 1 ELSE -1 END side,
           sum(count) cts
    FROM read_parquet('{TRADES}') WHERE sec_to_close <= 120
    GROUP BY 1,2,3,4
    """
    df = con.execute(q).df()
    df.to_parquet(CACHE, index=False)
    return df


def main():
    grid = model_grid()
    print("model grid rows:", len(grid), "markets:", grid.ticker.nunique())
    pr = prints_last120()
    print("print groups:", len(pr), "contracts:", pr.cts.sum())
    m = pr.merge(grid, on=["ticker", "sec"], how="inner")
    m["px"] = m["px10"] / 10.0
    print("matched:", len(m), "contracts:", m.cts.sum(), "markets:", m.ticker.nunique())
    m["fee"] = 7.0 * (m.px / 100.0) * (1 - m.px / 100.0)
    # taker P&L mimicking the observed aggressor
    m["taker_pnl"] = m.side * (m.settle_c - m.px) - m.fee
    m["edge"] = m.side * (m.p_model - m.px)          # model's view of that trade
    m["cts_w"] = m.cts

    rows = []
    # calibration of the endgame model itself
    for lo, hi in [(1, 10), (10, 20), (20, 30), (30, 45), (45, 60), (60, 90), (90, 121)]:
        s = m[(m.tau >= lo) & (m.tau < hi)]
        if not len(s):
            continue
        for zb, zl, zh in [("|z|<1", 0, 1), ("1-2", 1, 2), ("2-3", 2, 3), ("3+", 3, 999)]:
            q = s[(s.z.abs() >= zl) & (s.z.abs() < zh)]
            if q.cts.sum() < 1e5:
                continue
            w = q.cts.to_numpy()
            rows.append(dict(section="calib", tau_lo=lo, tau_hi=hi, zband=zb,
                             cts=float(w.sum()),
                             mean_pmodel=float(np.average(q.p_model, weights=w)),
                             mean_px=float(np.average(q.px, weights=w)),
                             mean_settle=float(np.average(q.settle_c, weights=w)),
                             n_mkt=int(q.ticker.nunique())))
    # strategy: take every print whose model edge exceeds a margin
    for lo, hi in [(1, 15), (15, 30), (30, 60), (60, 121)]:
        for marg in (2, 4, 6, 10, 15, 20):
            s = m[(m.tau >= lo) & (m.tau < hi) & (m.edge >= marg)]
            if s.cts.sum() < 1e5:
                continue
            g = s.groupby("ticker").apply(
                lambda x: pd.Series({"pnl": float((x.taker_pnl * x.cts).sum()),
                                     "cts": float(x.cts.sum())}), include_groups=False)
            mu, t, ng, W = cluster_stats(g.reset_index().rename(
                columns={"pnl": "pnl", "cts": "cts"}))
            gross = float(np.average(s.side * (s.settle_c - s.px), weights=s.cts))
            rows.append(dict(section="policy", tau_lo=lo, tau_hi=hi, margin=marg,
                             cts=W, n_mkt=ng, net_c=mu, t=t, gross_c=gross,
                             mean_fee=float(np.average(s.fee, weights=s.cts)),
                             mean_px=float(np.average(s.px, weights=s.cts))))
    # what the ACTUAL takers earned in the endgame (fill-weighted, incl. fee)
    for lo, hi in [(1, 15), (15, 30), (30, 60), (60, 121)]:
        s = m[(m.tau >= lo) & (m.tau < hi)]
        g = s.groupby("ticker").apply(
            lambda x: pd.Series({"pnl": float((x.taker_pnl * x.cts).sum()),
                                 "cts": float(x.cts.sum())}), include_groups=False)
        mu, t, ng, W = cluster_stats(g.reset_index())
        gross = float(np.average(s.side * (s.settle_c - s.px), weights=s.cts))
        rows.append(dict(section="actual_takers", tau_lo=lo, tau_hi=hi, cts=W,
                         n_mkt=ng, net_c=mu, t=t, gross_c=gross))

    out = pd.DataFrame(rows)
    out.to_csv(OUT, index=False)
    print("wrote", OUT, out.shape)
    print("\n=== endgame model calibration: is the traded price tracking the averaging collapse? ===")
    print(out[out.section == "calib"][["tau_lo", "tau_hi", "zband", "cts", "n_mkt",
                                       "mean_pmodel", "mean_px", "mean_settle"]].round(2).to_string(index=False))
    print("\n=== policy: take every print the model likes by >= margin (fee paid) ===")
    print(out[out.section == "policy"][["tau_lo", "tau_hi", "margin", "cts", "n_mkt",
                                        "gross_c", "net_c", "t", "mean_fee", "mean_px"]].round(3).to_string(index=False))
    print("\n=== what the real aggressors earned in the endgame ===")
    print(out[out.section == "actual_takers"][["tau_lo", "tau_hi", "cts", "n_mkt",
                                               "gross_c", "net_c", "t"]].round(3).to_string(index=False))


if __name__ == "__main__":
    main()

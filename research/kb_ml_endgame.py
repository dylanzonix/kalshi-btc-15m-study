"""kb-ml: the endgame test — is the Kalshi price in the FINAL 60 SECONDS as informed
as the settlement-averaging mechanic allows?

`findings/k-basis.md` §9 shows that an observer of the BTC tape who has seen the first
(60-s) seconds of the settlement-averaging window can form the martingale estimate

    est(s) = [ sum of the prices already inside the window  +  s * P(T-s) ] / 60

and that this calls the official outcome 95.4 % right at T-60 s, 97.6 % at T-30 s and
97.8 % at T-20 s.  That is a *mechanical* information advantage that grows second by
second, and no ML model is needed to compute it.

Question: does the Kalshi TRADED price in those seconds already reflect it?
If it does, the 15-minute series is efficient right into the bell and there is nothing
here.  If it does not, the gap is the largest single mispricing available on the series.

Method (walk-forward, no look-ahead in the estimator's own calibration):
  * windows        sec_to_close in [50,40) [40,30) [30,20) [20,10) [10,0)
  * Kalshi price   contract-weighted VWAP of every print inside the window
  * tape estimate  est(s) above, from btc_1s Bybit 1-second closes, versus the
                   SAME tape's 60-second average at the market's open (the ratio
                   construction cancels the level basis, exactly as k-basis does)
  * sigma          the residual error of that estimate is fitted on the FIRST HALF of
                   markets only, per window, and applied unchanged to the second half
  * scoring        log-loss / Brier of the tape probability vs the Kalshi VWAP, on the
                   TEST half; market-clustered t on the per-market difference
  * P&L            cross the observed traded price, pay the real quadratic taker fee
"""
import os
import numpy as np
import pandas as pd
import duckdb
from scipy.stats import norm

CORP = "/home/user/quant/data/kalshi_corpus"
SCRATCH = "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad/kbml"
TAPE_AGG = os.path.join(SCRATCH, "endgame_tape.parquet")
REPORT = os.environ.get('KB_REPORT', '/home/user/quant/reports/kb_ml_endgame.csv')

WINDOWS = [(50, 40), (40, 30), (30, 20), (20, 10), (10, 0)]


def agg_tape():
    con = duckdb.connect()
    con.execute("PRAGMA threads=12; PRAGMA memory_limit='24GB'")
    parts = []
    for lo, hi in WINDOWS:
        q = f"""
        SELECT ticker, {hi} AS w_hi, {lo} AS w_lo,
               sum(count) AS ct, count(*) AS n,
               sum(count*yes_price_cents)/nullif(sum(count),0) AS vwap_c,
               sum(CASE WHEN taker_side='yes' THEN count ELSE 0 END) AS ct_yes,
               arg_max(yes_price_cents, ts) AS last_c
        FROM read_parquet('{CORP}/trades.parquet')
        WHERE sec_to_close >= {hi} AND sec_to_close < {lo}
        GROUP BY ticker
        """
        parts.append(con.sql(q).df())
        print(f"  window [{hi},{lo}) -> {len(parts[-1])} markets")
    out = pd.concat(parts, ignore_index=True)
    out.to_parquet(TAPE_AGG, index=False)
    return out


def main():
    tp = pd.read_parquet(TAPE_AGG) if os.path.exists(TAPE_AGG) else agg_tape()

    b = pd.read_parquet(os.path.join(CORP, "btc_1s.parquet"),
                        columns=["sec", "close_ff", "stale_s"])
    sec0 = int(b.sec.iloc[0])
    p = b.close_ff.to_numpy(np.float64).copy()
    st = b.stale_s.to_numpy(np.float64)
    p[(st > 300) | (st < 0) | ~np.isfinite(st)] = np.nan
    N = len(p)
    cs = np.concatenate([[0.0], np.nancumsum(p)])
    cn = np.concatenate([[0.0], np.cumsum(np.isfinite(p).astype(float))])
    del b

    def win_mean(a, bnd):
        """mean of real prints over [a, b) in epoch seconds (vectorised)."""
        i = np.clip(a - sec0, 0, N)
        j = np.clip(bnd - sec0, 0, N)
        s = cs[j] - cs[i]
        n = cn[j] - cn[i]
        return np.where(n > 0, s / np.maximum(n, 1), np.nan), n

    def at(idx):
        j = idx - sec0
        ok = (j >= 0) & (j < N)
        o = np.full(len(j), np.nan)
        o[ok] = p[j[ok]]
        return o

    mk = pd.read_parquet(os.path.join(CORP, "markets.parquet"))
    mk = mk[(mk.source == "api_full") & mk.result.notna() & mk.strike_filled.notna()].copy()
    mk["y"] = (mk.result == "yes").astype(float)
    d = tp.merge(mk[["ticker", "close_ts", "open_ts", "y", "strike_filled",
                     "expiration_value_filled"]], on="ticker", how="inner")
    d = d[d.ct > 0].copy()

    close = d.close_ts.to_numpy()
    # ANCHOR MATTERS.  Prints in window [hi, lo) happen between close-lo and close-hi.
    #  anchor="end"   : tape estimate at close-hi  -> the tape sees up to 10 s MORE than
    #                   the prints it is compared with.  Handicaps Kalshi, so a Kalshi
    #                   win on accuracy under this anchor is conservative...
    #  anchor="start" : tape estimate at close-lo  -> the tape sees strictly LESS than
    #                   every print in the window.  This is the only anchor under which a
    #                   P&L claim for the tape is free of look-ahead.
    ANCHOR = os.environ.get("KB_ANCHOR", "start")
    s = (d.w_lo if ANCHOR == "start" else d.w_hi).to_numpy().astype(float)
    print(f"anchor = {ANCHOR}  (tape estimate at close-{'w_lo' if ANCHOR=='start' else 'w_hi'})")
    # part of the averaging window already observed: [close-60, close-s)
    sa = np.minimum(s, 60.0).astype(np.int64)
    seen_mean, seen_n = win_mean(close - 60, close - sa)
    seen_sum = np.where(np.isfinite(seen_mean), seen_mean * (60 - sa), 0.0)
    last_px = at(close - sa - 1)                # last fully-closed 1s bar at the decision
    s = sa.astype(float)
    est = (seen_sum + s * last_px) / 60.0
    strike_px, _ = win_mean(d.open_ts.to_numpy() - 60, d.open_ts.to_numpy())
    d["est_move_bps"] = 1e4 * (np.log(est) - np.log(strike_px))
    d["p_kalshi"] = np.clip(d.vwap_c / 100.0, 0.005, 0.995)
    d = d[np.isfinite(d.est_move_bps)].copy()

    # ---- fit sigma per window on the FIRST HALF of markets only
    cut = np.median(d.close_ts)
    tr, te = d.close_ts < cut, d.close_ts >= cut
    rows = []
    d["p_tape"] = np.nan
    for lo, hi in WINDOWS:
        m = d.w_hi == hi
        a = m & tr
        if a.sum() < 200:
            continue
        # sigma = the value that makes Phi(move/sigma) best calibrated in-sample (MLE)
        from scipy.optimize import minimize_scalar
        mv = d.est_move_bps[a].to_numpy()
        yy = d.y[a].to_numpy()

        def nll(sg):
            q = np.clip(norm.cdf(mv / sg), 1e-6, 1 - 1e-6)
            return -np.mean(yy * np.log(q) + (1 - yy) * np.log(1 - q))

        r = minimize_scalar(nll, bounds=(0.05, 20.0), method="bounded")
        sg = r.x
        d.loc[m, "p_tape"] = norm.cdf(d.est_move_bps[m] / sg)
        rows.append(dict(section="sigma_fit", w_hi=hi, sigma_bps=sg,
                         n_train=int(a.sum())))
        print(f"window [{hi},{lo}): fitted sigma = {sg:.3f} bps (train n={a.sum()})")

    def ll(y, q):
        q = np.clip(q, 0.005, 0.995)
        return -(y * np.log(q) + (1 - y) * np.log(1 - q))

    def clus_t(x, g):
        x = np.asarray(x, float); ok = np.isfinite(x)
        x, g = x[ok], np.asarray(g)[ok]
        mu = x.mean(); c, _ = pd.factorize(g); G = c.max() + 1
        S = np.bincount(c, weights=x, minlength=G); n_ = np.bincount(c, minlength=G).astype(float)
        se = np.sqrt(np.sum((S - n_ * mu) ** 2) / len(x) ** 2 * G / max(G - 1, 1))
        return mu, (mu / se if se > 0 else np.nan), G

    print("\n=== TEST HALF: tape estimator vs the Kalshi traded price ===")
    for lo, hi in WINDOWS:
        m = te & (d.w_hi == hi) & d.p_tape.notna()
        s_ = d[m]
        if len(s_) < 100:
            continue
        lk = ll(s_.y.to_numpy(), s_.p_kalshi.to_numpy())
        lt = ll(s_.y.to_numpy(), s_.p_tape.to_numpy())
        mu, t, G = clus_t(lk - lt, s_.ticker.to_numpy())
        acc_k = float(((s_.p_kalshi > 0.5) == (s_.y > 0.5)).mean())
        acc_t = float(((s_.p_tape > 0.5) == (s_.y > 0.5)).mean())
        # taker P&L: buy the side the tape favours at the observed traded price
        side = np.where(s_.p_tape > s_.p_kalshi, 1, -1)
        px = np.where(side > 0, s_.vwap_c, 100 - s_.vwap_c)
        payoff = np.where(side > 0, 100 * s_.y, 100 * (1 - s_.y))
        gross = np.asarray(payoff - px, dtype=float)
        fee = 7.0 * (px / 100) * (1 - px / 100)
        edge = (np.abs(s_.p_tape - s_.p_kalshi) * 100).to_numpy()
        rows.append(dict(section="endgame", w_hi=hi, n=len(s_), markets=G,
                         ll_kalshi=lk.mean(), ll_tape=lt.mean(), d_ll=mu, t_mkt=t,
                         acc_kalshi=acc_k, acc_tape=acc_t,
                         mean_abs_edge_pp=float(edge.mean()),
                         gross_ct=float(gross.mean()), net_ct=float((gross - fee).mean()),
                         t_net=clus_t(np.asarray(gross - fee), s_.ticker.to_numpy())[1],
                         mean_px=float(px.mean()), mean_ct=float(s_.ct.mean())))
        print(f"[{hi:2d},{lo:2d})s n={len(s_):5d}  ll_kalshi={lk.mean():.4f} "
              f"ll_tape={lt.mean():.4f}  d={mu:+.4f} t={t:+.2f}  "
              f"acc {acc_k:.3f} vs {acc_t:.3f}  |edge|={edge.mean():.2f}pp  "
              f"gross={gross.mean():+.2f}c net={(gross-fee).mean():+.2f}c")
        # margin sweep
        for mg in (2, 5, 10, 20):
            sel = edge >= mg
            if sel.sum() < 30:
                continue
            g2 = np.asarray(gross)[sel] - np.asarray(fee)[sel]
            mu2, t2, G2 = clus_t(g2, s_.ticker.to_numpy()[sel])
            rows.append(dict(section="endgame_margin", w_hi=hi, margin_pp=mg,
                             n=int(sel.sum()), markets=G2, net_ct=mu2, t_net=t2,
                             gross_ct=float(np.asarray(gross)[sel].mean()),
                             mean_px=float(px[sel].mean())))
    R = pd.DataFrame(rows)
    R.to_csv(REPORT, index=False)
    print("\n=== margin sweep (net cents/contract, taker, real fee) ===")
    print(R[R.section == "endgame_margin"].round(3).to_string(index=False))


if __name__ == "__main__":
    main()

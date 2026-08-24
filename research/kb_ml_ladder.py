"""kb-ml: hourly-ladder (KXBTCD) implied-distribution features for the 15-minute panel.

Owned by study `kb-ml`.  READ-ONLY over data/kalshi_corpus/ladder_snapshots.parquet.

For every (hourly event, minute) curve we fit a normal to the two-sided part of the
ladder:   P(settle > K)  =  Phi( (M - K) / S )
by OLS of Phi^-1(P) on K over strikes with 0.03 < P < 0.97 and two_sided == True.
That yields
  lad_M     the ladder-implied MEDIAN of the hourly BRTI settlement print  (USD)
  lad_S     the ladder-implied standard deviation to the hourly close      (USD)
`lad_M` is quoted in BRTI units by construction, so a moneyness built from it needs
NO exchange-basis correction at all - it is the only proxy-free level estimate we have.

Coverage: only events whose candles are already downloaded (fixed-seed shuffled
subsample of the 1,593 hourly events, so unbiased in time).
"""
import os
import numpy as np
import pandas as pd
from scipy.stats import norm

CORP = "/home/user/quant/data/kalshi_corpus"
SCRATCH = "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad/kbml"
OUT = os.path.join(SCRATCH, "ladder_curve.parquet")


def main():
    s = pd.read_parquet(os.path.join(CORP, "ladder_snapshots.parquet"),
                        columns=["event_id", "close_ts", "minute_ts", "tte_s", "strike",
                                 "yes_bid_c", "yes_ask_c", "mid_c", "spread_c", "stale_s",
                                 "two_sided", "curve_n_two_sided",
                                 "edge_pinned_lo", "edge_pinned_hi"])
    s = s[s.two_sided & (s.curve_n_two_sided >= 4)].copy()
    s["p"] = s.mid_c / 100.0
    s = s[(s.p > 0.03) & (s.p < 0.97)]
    s["q"] = norm.ppf(s.p)
    s = s[np.isfinite(s.q)]
    print("usable two-sided ladder points:", len(s))

    # OLS of q on strike within each (event, minute):  q = a + b*K,  b = -1/S, M = -a/b
    s = s.sort_values(["event_id", "minute_ts", "strike"])
    key = s.event_id.astype(str) + "|" + s.minute_ts.astype(str)
    codes, uniq = pd.factorize(key, sort=False)
    K = s.strike.to_numpy(float)
    Q = s.q.to_numpy(float)
    nu = len(uniq)
    n = np.bincount(codes, minlength=nu).astype(float)
    sK = np.bincount(codes, weights=K, minlength=nu)
    sQ = np.bincount(codes, weights=Q, minlength=nu)
    sKK = np.bincount(codes, weights=K * K, minlength=nu)
    sKQ = np.bincount(codes, weights=K * Q, minlength=nu)
    den = n * sKK - sK * sK
    b = np.where(den != 0, (n * sKQ - sK * sQ) / np.where(den == 0, 1, den), np.nan)
    a = (sQ - b * sK) / n
    # R^2 of the normal fit (a skew/fat-tail diagnostic)
    sQQ = np.bincount(codes, weights=Q * Q, minlength=nu)
    ss_tot = sQQ - sQ * sQ / n
    ss_res = sQQ - a * sQ - b * sKQ
    r2 = np.where(ss_tot > 0, 1 - ss_res / np.where(ss_tot <= 0, 1, ss_tot), np.nan)

    ev = pd.Series(uniq).str.split("|", expand=True)
    out = pd.DataFrame({
        "event_id": ev[0].values,
        "minute_ts": ev[1].astype(np.int64).values,
        "lad_n": n,
        "lad_S": np.where(b < 0, -1.0 / b, np.nan),
        "lad_M": np.where(b != 0, -a / b, np.nan),
        "lad_fit_r2": r2,
    })
    meta = s.groupby(["event_id", "minute_ts"], sort=False).agg(
        lad_close_ts=("close_ts", "first"), lad_tte_s=("tte_s", "first"),
        lad_stale=("stale_s", "median"), lad_spread=("spread_c", "median"),
        lad_pin_lo=("edge_pinned_lo", "first"), lad_pin_hi=("edge_pinned_hi", "first"),
    ).reset_index()
    meta["event_id"] = meta.event_id.astype(str)
    out = out.merge(meta, on=["event_id", "minute_ts"], how="left")
    out = out[(out.lad_S > 0) & (out.lad_S < 20000) & out.lad_M.notna()]
    out["lad_sig_per_sqrt_s"] = out.lad_S / np.sqrt(np.maximum(out.lad_tte_s, 1))
    out.to_parquet(OUT, index=False)
    print("curves:", len(out), "events:", out.event_id.nunique())
    print(out[["lad_n", "lad_S", "lad_fit_r2", "lad_tte_s", "lad_sig_per_sqrt_s"]].describe().round(3).to_string())


if __name__ == "__main__":
    main()

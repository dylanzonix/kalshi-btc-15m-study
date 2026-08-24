#!/usr/bin/env python
"""kb-xsec cross-asset analysis.

Realised vol : exact, from each series' own settlement chain (strike = previous
               quarter-hour index print, expiration_value = this one's).
Implied vol  : scale-free, needs NO underlying tape.  If the market prices
               p = Phi( m / (sigma_imp * sqrt(tau_eff)) ) and the true move is
               m ~ N(0, sigma_real^2 * (15-tau)/15), then
                   z = Phi^-1(p) ~ N(0, (sigma_real/sigma_imp)^2 * (15-tau)/tau_eff)
               so sd(z) at a fixed tau IS the realised/implied vol ratio up to a known
               time factor -- and the RATIO of sd(z) between two series is a direct,
               underlying-free comparison of how each series prices its own vol.
"""
import os, sys, math
import numpy as np, pandas as pd
from scipy.stats import norm

ROOT = "/home/user/quant"
SCRATCH = os.environ.get("KB_SCRATCH",
    "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad/kb_xsec")
ALT = f"{SCRATCH}/alts"
OUT = []
def emit(section, **kw): OUT.append(dict(section=section, **kw))
SER = ["KXBTC15M", "KXETH15M", "KXSOL15M", "KXXRP15M", "KXDOGE15M"]


def main():
    d = pd.read_parquet(f"{ALT}/alt_markets.parquet")
    w = d.pivot_table(index="close_ts", columns="series", values="ret_bps").dropna()
    sd = w.std()
    print(f"common 15-min windows with all five series settled: {len(w):,}")
    print("\nrealised 15-min sd (bps) / ratio to BTC:")
    for s in SER:
        emit("realised_vol", key=s, n=int(len(w)), value=float(sd[s]),
             extra=float(sd[s] / sd["KXBTC15M"]))
        print(f"  {s:10s} {sd[s]:6.2f}  x{sd[s]/sd['KXBTC15M']:.3f}")

    # joint tail
    thr = w.abs().quantile(.95)
    big = (w.abs() > thr).sum(axis=1)
    print("\nsimultaneous top-5% |move| across the five series:")
    for k in range(6):
        obs = float((big == k).mean())
        exp = math.comb(5, k) * .05 ** k * .95 ** (5 - k)
        emit("joint_tail", key=f"k={k}", n=int(len(w)), value=obs, extra=exp)
        print(f"  k={k}: observed {obs:.5f}  independent {exp:.7f}  "
              f"excess {obs/exp if exp else float('nan'):>10.1f}x")

    # implied vol, scale-free
    q = pd.read_parquet(f"{ALT}/alt_candles.parquet")
    q = q[(q.bid_c > 0) & (q.ask_c < 100)]
    q["mid"] = (q.bid_c + q.ask_c) / 2 / 100.0
    q["tau"] = q.tte_s / 60.0
    q["z"] = norm.ppf(np.clip(q["mid"], 0.005, 0.995))
    rows = []
    for tau in (10, 7, 5, 3, 2):
        g = q[np.isclose(q.tau, tau)]
        if not len(g): continue
        tau_eff = tau - 2.0 / 3.0
        scale = math.sqrt((15.0 - tau) / tau_eff)
        r = {}
        for s in SER:
            gg = g[g.series == s]
            if len(gg) < 50: continue
            # robust sd (the clip and fat tails bite the raw sd)
            sdz = (gg.z.quantile(.75) - gg.z.quantile(.25)) / 1.349
            r[s] = sdz / scale                # = sigma_real / sigma_imp for that series
        if "KXBTC15M" not in r: continue
        row = dict(tau=tau, n=len(g))
        for s in SER:
            if s in r:
                row[s + "_realised_over_implied"] = r[s]
                row[s + "_vs_BTC"] = r[s] / r["KXBTC15M"]
        rows.append(row)
    t = pd.DataFrame(rows)
    print("\nscale-free realised/implied vol from sd(Phi^-1(mid)) at fixed tau")
    print("(1.00 = the series prices its own vol correctly; >1 = implied too LOW)")
    cols = ["tau", "n"] + [s + "_realised_over_implied" for s in SER]
    print(t[[c for c in cols if c in t.columns]].round(3).to_string(index=False))
    cols2 = ["tau"] + [s + "_vs_BTC" for s in SER if s != "KXBTC15M"]
    print("\nrelative to BTC (>1 = that series' implied vol is cheap vs BTC's):")
    print(t[[c for c in cols2 if c in t.columns]].round(3).to_string(index=False))
    for _, x in t.iterrows():
        for s in SER:
            k = s + "_realised_over_implied"
            if k in x and x[k] == x[k]:
                emit("implied_vol", key=f"tau{int(x.tau)}|{s}", n=int(x.n),
                     value=float(x[k]),
                     extra=float(x.get(s + "_vs_BTC", np.nan)))
    # per-series candle sample size
    print("\ncandle sample:", q.groupby("series").ticker.nunique().to_dict())
    pd.DataFrame(OUT).to_csv(f"{ROOT}/reports/kb_xsec_alts.csv", index=False)
    print("wrote reports/kb_xsec_alts.csv")


if __name__ == "__main__":
    main()

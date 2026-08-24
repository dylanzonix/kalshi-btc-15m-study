#!/usr/bin/env python3
"""Lead-lag cross-correlation + event study for k-stalequote.
Resamples each market's quotes to a 1s grid (ffill), computes 5s mid changes,
and cross-correlates with BTC 5s returns at lags -30..+30s.
Positive lag k means BTC move at t predicts Kalshi mid change at t+k (BTC leads)."""
import numpy as np, pandas as pd, sys
SCR = "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad"
ROOT = "/home/user/quant"


def main():
    bk = pd.read_parquet(f"{SCR}/kstale_merged.parquet")
    bk["mid"] = (bk["yes_bid"] + bk["yes_ask"]) / 2.0
    bk = bk[(bk["tte"] >= 120) & (bk["tte"] <= 840)].copy()
    btc = pd.read_parquet(f"{SCR}/btc_1s_0823.parquet")[["sec", "close_ff"]].set_index("sec")["close_ff"]

    lags = list(range(-30, 31, 5))
    H = 5  # change/return horizon
    # accumulate per-lag correlation across markets (pooled, standardized within market)
    xs = {k: [] for k in lags}
    ys = {k: [] for k in lags}
    tickers = {k: [] for k in lags}

    for tk, g in bk.groupby("ticker"):
        g = g.sort_values("ts")
        s0 = int(np.floor(g["ts"].min()))
        s1 = int(np.ceil(g["ts"].max()))
        if s1 - s0 < 60:
            continue
        grid = np.arange(s0, s1 + 1)
        # ffill mid onto 1s grid
        mid = pd.Series(g["mid"].values, index=np.floor(g["ts"].values).astype("int64"))
        mid = mid[~mid.index.duplicated(keep="last")].reindex(grid).ffill()
        dm = mid.values[H:] - mid.values[:-H]  # mid change over H sec, aligned to start index grid[:-H]
        base = grid[:-H]
        bpx = btc.reindex(grid).values
        for k in lags:
            # BTC return over [t+k, t+k+H]
            bt0 = btc.reindex(base + k).values
            bt1 = btc.reindex(base + k + H).values
            r = np.log(bt1 / bt0) * 1e4  # bps
            m = np.isfinite(dm) & np.isfinite(r)
            if m.sum() > 10:
                xs[k].append(r[m]); ys[k].append(dm[m]); tickers[k].append(np.full(m.sum(), tk))

    print("=== Lead-lag: corr( Kalshi mid change[t,t+5], BTC return[t+k,t+k+5] ) ===")
    print("k<0: Kalshi leads BTC.  k>0: BTC leads Kalshi (exploitable lag).  k=0: contemporaneous.\n")
    print(f"{'lag k':>6} {'corr':>8} {'beta c/bp':>10} {'n':>7}")
    best = None
    for k in lags:
        if not xs[k]:
            continue
        X = np.concatenate(xs[k]); Y = np.concatenate(ys[k])
        c = np.corrcoef(X, Y)[0, 1]
        beta = np.polyfit(X, Y, 1)[0]
        print(f"{k:>6} {c:>8.3f} {beta:>10.4f} {len(X):>7}")
        if best is None or abs(c) > abs(best[1]):
            best = (k, c)
    print(f"\npeak |corr| at lag k={best[0]}s (corr={best[1]:.3f}) "
          f"-> {'contemporaneous (no exploitable lag)' if best[0]==0 else ('BTC LEADS by '+str(best[0])+'s' if best[0]>0 else 'Kalshi leads')}")

    # ---- Event study: largest BTC 10s moves, average Kalshi mid path +/-30s ----
    print("\n=== Event study: avg Kalshi mid path around large BTC 10s moves ===")
    bk2 = bk.copy()
    bk2["sec"] = np.floor(bk2["ts"]).astype("int64")
    # define events on snapshots where |r10| large; measure mid at event-relative offsets
    ev = bk2[np.abs(bk2["r10"]) * 1e4 >= 8].copy()
    print(f"n events (|r10|>=8bp): {len(ev)} across {ev.ticker.nunique()} markets")
    offs = [-20, -15, -10, -5, 0, 5, 10, 15, 20, 30]
    # for each event, get mid at event sec + off (per its own market, ffilled 1s grid)
    rows = []
    for tk, g in bk2.groupby("ticker"):
        g = g.sort_values("ts")
        grid = np.arange(int(np.floor(g["ts"].min())), int(np.ceil(g["ts"].max())) + 1)
        mid = pd.Series(g["mid"].values, index=np.floor(g["ts"].values).astype("int64"))
        mid = mid[~mid.index.duplicated(keep="last")].reindex(grid).ffill()
        evg = ev[ev.ticker == tk]
        for _, e in evg.iterrows():
            sgn = np.sign(e["r10"])
            base_mid = mid.reindex([e["sec"]]).values[0]
            if not np.isfinite(base_mid):
                continue
            path = {}
            for o in offs:
                v = mid.reindex([e["sec"] + o]).values[0]
                path[o] = (v - base_mid) * sgn if np.isfinite(v) else np.nan  # cents, signed toward move
            rows.append(path)
    ep = pd.DataFrame(rows)
    print("avg signed mid move (c) relative to event t=0, direction = sign of BTC move:")
    print("  offset(s): " + "  ".join(f"{o:>+4}" for o in offs))
    print("  mid  (c) : " + "  ".join(f"{ep[o].mean():>+4.1f}" for o in offs))
    # fraction of total realized move that is already in by t=0
    total = ep[30].mean()
    at0 = ep[0].mean()
    print(f"\nby event t=0 the quote has already moved {at0:.1f}c of its {total:.1f}c "
          f"eventual (+30s) move = {100*at0/total:.0f}% already priced")
    print(f"remaining catch-up after t=0: {total-at0:.1f}c over 30s "
          f"(vs ~1c spread + ~1.75c fee to trade it)")


if __name__ == "__main__":
    main()

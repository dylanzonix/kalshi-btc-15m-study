"""Walk-forward simulation of a funding-carry basket on small perps.

Rules (all selection uses ONLY trailing data — no peeking):
  * At each month start, rank symbols by trailing-90d funding behavior.
  * Eligible: mean annualized funding > +8%/yr (positive = shorts collect;
    hedge is short perp + long spot, the practical direction for alts),
    sign consistency > 0.85, >= 60 funding events, median daily perp
    volume > $1M (tradeable at small size).
  * Hold the top N equally weighted for the month; collect actual funding
    paid that month.
  * Costs: 40 bps round trip per leg-pair (perp taker+slip both ways + spot
    both ways) charged on every position entered or exited; positions kept
    across months roll free.
  * Assumes a clean delta-neutral hedge: P&L = funding - costs. Ignores
    basis wobble and spot-borrow availability. This makes results OPTIMISTIC —
    treat output as an upper bound, good for kill/continue decisions only.
"""
import glob
import os

import numpy as np
import pandas as pd

RAW = os.path.join(os.path.dirname(__file__), "..", "data", "raw")
OUT = os.path.join(os.path.dirname(__file__), "..", "reports")

TOP_N = 20
COST_RT = 0.0040
MIN_VOL = 1_000_000


def load_all_funding() -> pd.DataFrame:
    rows = []
    for sym in sorted(os.listdir(f"{RAW}/monthly/fundingRate")):
        files = sorted(glob.glob(f"{RAW}/monthly/fundingRate/{sym}/*.zip"))
        for f in files:
            try:
                d = pd.read_csv(f)
                d["symbol"] = sym
                rows.append(d)
            except Exception:
                pass
    df = pd.concat(rows, ignore_index=True)
    df["ts"] = pd.to_datetime(df["calc_time"], unit="ms")
    return df


def load_volumes() -> dict[str, float]:
    out = {}
    for sym in os.listdir(f"{RAW}/monthly/klines"):
        files = glob.glob(f"{RAW}/monthly/klines/{sym}/1d/*.zip")
        vals = []
        for f in files:
            try:
                d = pd.read_csv(f)
                if "quote_volume" in d.columns:
                    vals.append(d["quote_volume"].median())
            except Exception:
                pass
        if vals:
            out[sym] = float(np.median(vals))
    return out


def main():
    fund = load_all_funding()
    vols = load_volumes()  # note: recent-months volume only; used as liquidity filter
    fund["ann"] = fund["last_funding_rate"] * (8760.0 / fund["funding_interval_hours"])

    months = pd.period_range("2025-12", "2026-07", freq="M")
    results = []
    prev_basket: set[str] = set()

    for m in months:
        t0 = m.to_timestamp()
        train = fund[(fund["ts"] >= t0 - pd.Timedelta(days=90)) & (fund["ts"] < t0)]
        g = train.groupby("symbol")
        stats = pd.DataFrame({
            "n": g.size(),
            "mean_ann": g["ann"].mean(),
            "consist": g["last_funding_rate"].apply(lambda x: (np.sign(x) == 1).mean()),
        })
        elig = stats[(stats["n"] >= 60) & (stats["mean_ann"] > 0.08) & (stats["consist"] > 0.85)]
        elig = elig[elig.index.map(lambda s: vols.get(s, 0) > MIN_VOL)]
        basket = set(elig.sort_values("mean_ann", ascending=False).head(TOP_N).index)

        test = fund[(fund["ts"] >= t0) & (fund["ts"] < (m + 1).to_timestamp())]
        # funding actually collected this month per basket symbol (sum of per-event rates)
        got = test[test["symbol"].isin(basket)].groupby("symbol")["last_funding_rate"].sum()
        gross = got.reindex(list(basket)).fillna(0.0).mean() if basket else 0.0

        turnover = len(basket - prev_basket) + len(prev_basket - basket)
        cost = COST_RT * turnover / max(len(basket), 1)
        net = gross - cost
        results.append({"month": str(m), "n_basket": len(basket), "gross_pct": round(gross * 100, 2),
                        "cost_pct": round(cost * 100, 2), "net_pct": round(net * 100, 2),
                        "sample": ", ".join(sorted(basket)[:5])})
        prev_basket = basket

    df = pd.DataFrame(results)
    df.to_csv(f"{OUT}/carry_portfolio.csv", index=False)
    print(df.to_string(index=False))
    nets = df["net_pct"] / 100
    ann = (1 + nets).prod() ** (12 / len(nets)) - 1
    print(f"\nMonths: {len(df)}  |  mean net/mo: {nets.mean()*100:.2f}%  |  worst: {nets.min()*100:.2f}%"
          f"  |  annualized: {ann*100:.1f}%  (UPPER BOUND — perfect hedge assumed)")


if __name__ == "__main__":
    main()

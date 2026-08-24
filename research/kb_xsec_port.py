#!/usr/bin/env python
"""kb-xsec : PORTFOLIO structure of the campaign's edges across the ~96 daily KXBTC15M
markets and their simultaneously-live siblings.

The 96 daily KXBTC15M markets are SEQUENTIAL, not simultaneous, so the portfolio question
is not "what is the covariance matrix of 96 positions" but "how many INDEPENDENT bets a
day does the flagship ladder really place".  This module measures that directly.

Per-market P&L proxy for the `kalshi-flb-maker` ladder, computed on the FULL corpus
(6,432 markets with candles, vs the parent study's 952-market tape sample):

  for each side s in {YES, NO} and each cent level L in 11..17,
    L is "activated" for s if s's quoted price traded strictly below L-1 at some minute
    with tau in [4, 15]  (the parent study's activation rule, on 1-minute quote closes);
    an activated level books  (L - 100*win_s)  cents per contract.

This is the ALL-FILLS upper bound on volume -- it is NOT a P&L claim.  It is the right
object for the correlation / effective-independent-bets question, which is what sizing
needs and which no study in the campaign has measured.
"""
import os, sys, math
import numpy as np, pandas as pd

ROOT = "/home/user/quant"
CORP = f"{ROOT}/data/kalshi_corpus"
SCRATCH = os.environ.get("KB_SCRATCH",
    "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad/kb_xsec")
LEVELS = list(range(11, 18))
S_CT = 250          # contracts per level per side (the parent study's honest queue share)


def build():
    mk = pd.read_parquet(f"{CORP}/markets.parquet",
                         columns=["ticker", "close_ts", "result", "volume", "source",
                                  "strike_filled", "expiration_value_filled"])
    mk = mk[mk.source == "api_full"]
    ck = pd.read_parquet(f"{CORP}/candles.parquet",
                         columns=["ticker", "min_to_close", "yes_bid_close", "yes_ask_close"])
    w = ck[(ck.min_to_close >= 4) & (ck.min_to_close <= 15)].copy()
    w["yes_px"] = w.yes_ask_close            # to SELL yes you post at the yes ask
    w["no_px"] = 100 - w.yes_bid_close       # to SELL no  you post at the no ask
    g = w.groupby("ticker").agg(yes_min=("yes_px", "min"), no_min=("no_px", "min"),
                                n_min=("min_to_close", "size"))
    d = mk.merge(g, on="ticker", how="inner")
    d["win_yes"] = (d.result == "yes").astype(int)
    pnl = np.zeros(len(d)); gain = np.zeros(len(d)); loss = np.zeros(len(d))
    nlev = np.zeros(len(d))
    for L in LEVELS:
        a_y = (d.yes_min.values <= L - 1)
        a_n = (d.no_min.values <= L - 1)
        wy = d.win_yes.values; wn = 1 - wy
        pnl += a_y * (L - 100.0 * wy) + a_n * (L - 100.0 * wn)
        gain += a_y * (1 - wy) * L + a_n * (1 - wn) * L
        loss += a_y * wy * (L - 100.0) + a_n * wn * (L - 100.0)
        nlev += a_y.astype(int) + a_n.astype(int)
    d["pnl_c"] = pnl                       # cents per contract-per-level, all fills
    d["gain_c"] = gain                     # premium kept on levels whose side lost
    d["loss_c"] = loss                     # payout on levels whose side won (crossings)
    d["n_levels"] = nlev
    d["pnl_usd"] = d.pnl_c * S_CT / 100.0
    d["move_bps"] = 1e4 * np.log(d.expiration_value_filled / d.strike_filled)
    d = d.sort_values("close_ts").reset_index(drop=True)
    d["day"] = pd.to_datetime(d.close_ts, unit="s").dt.date
    d.to_parquet(f"{SCRATCH}/ladder_pnl.parquet", index=False)
    return d


def analyse(d):
    print(f"markets: {len(d):,}  days: {d.day.nunique()}")
    print(f"levels activated/market: mean {d.n_levels.mean():.2f} (max {int(d.n_levels.max())} of 14)")
    x = d.pnl_usd
    print(f"\nper-market P&L (S={S_CT}/level/side, ALL activated levels fill):")
    print(f"  mean ${x.mean():.2f}  sd ${x.std():.0f}  min ${x.min():.0f}  "
          f"p1 ${x.quantile(.01):.0f}  p5 ${x.quantile(.05):.0f}  "
          f"median ${x.median():.0f}  p95 ${x.quantile(.95):.0f}")
    print(f"  P(loss) {float((x<0).mean()):.3f}   P(loss>$1k) {float((x<-1000).mean()):.4f}")

    # --- serial dependence across the sequential daily markets
    ac = [x.autocorr(lag=k) for k in range(1, 13)]
    print("\nautocorrelation of per-market P&L, lags 1..12: " +
          " ".join(f"{a:+.3f}" for a in ac))
    day = d.groupby("day").pnl_usd.agg(["sum", "size"])
    day = day[day["size"] >= 80]
    print(f"\nday totals (n={len(day)} full days): mean ${day['sum'].mean():.0f} "
          f"sd ${day['sum'].std():.0f} min ${day['sum'].min():.0f} "
          f"p5 ${day['sum'].quantile(.05):.0f}")
    # effective independent bets per day: var(day sum) / (n * var(market))
    n_per_day = day["size"].mean()
    var_ratio = day["sum"].var() / (n_per_day * d.pnl_usd.var())
    print(f"  var(day sum) / (n_day * var(market)) = {var_ratio:.2f}  "
          f"-> effective independent bets/day = {n_per_day/var_ratio:.1f} of {n_per_day:.0f}")

    # --- weekly / drawdown
    d2 = d.copy(); d2["cum"] = d2.pnl_usd.cumsum()
    dd = d2.cum - d2.cum.cummax()
    print(f"\nmax drawdown over the {d.day.nunique()}-day window: ${dd.min():,.0f} "
          f"({dd.min()/max(d2.cum.iloc[-1],1)*100:.0f}% of terminal equity ${d2.cum.iloc[-1]:,.0f})")
    wk = d.set_index(pd.to_datetime(d.close_ts, unit="s")).pnl_usd.resample("W").sum()
    print("weekly $: " + " ".join(f"{v:,.0f}" for v in wk.values))
    print(f"  weeks negative: {int((wk<0).sum())}/{len(wk)}")

    # --- Kelly on the empirical per-market distribution
    cap = S_CT * len(LEVELS) * 2 * 1.0          # $ collateral if every level fills

    def kelly_f(x):
        r = np.asarray(x, float) / cap
        rmin = r.min()
        hi = (-1.0 / rmin) * 0.999 if rmin < 0 else 100.0
        lo = 1e-9
        if np.mean(r) <= 0:
            return 0.0
        for _ in range(300):
            m = (lo + hi) / 2
            if np.mean(r / (1 + m * r)) > 0: lo = m
            else: hi = m
        return (lo + hi) / 2

    # HONEST CALIBRATION: crossings fill in full (the parent study's own assumption), so
    # the LOSS leg is taken as computed; the GAIN leg is scaled by alpha so the mean
    # matches the parent study's honest fill-modelled +$17.1/market at S=250.
    mg = d.gain_c.mean() * S_CT / 100.0
    ml = d.loss_c.mean() * S_CT / 100.0
    for target, lab in ((None, "all-fills upper bound"), (17.1, "calibrated to flb-maker")):
        if target is None:
            alpha = 1.0
        else:
            alpha = (target - ml) / mg
        p = (alpha * d.gain_c + d.loss_c) * S_CT / 100.0
        f = kelly_f(p)
        c2 = p.cumsum(); ddx = (c2 - c2.cummax()).min()
        dsum = p.groupby(d.day).sum()
        print(f"\n[{lab}] alpha_on_wins={alpha:.3f}  mean ${p.mean():.2f}/mkt  "
              f"sd ${p.std():.0f}  min ${p.min():.0f}")
        print(f"   Kelly f* = {f:.3f} of ${cap:,.0f} collateral -> full-Kelly bankroll "
              f"${cap/max(f,1e-9):,.0f}; quarter-Kelly ${4*cap/max(f,1e-9):,.0f}")
        print(f"   69-day max drawdown ${ddx:,.0f}; worst day ${dsum.min():,.0f}; "
              f"days negative {int((dsum<0).sum())}/{len(dsum)}; "
              f"terminal ${p.sum():,.0f} (${p.sum()/69*30:,.0f}/mo)")

    # --- what drives the tail
    q = d.copy()
    q["mb"] = pd.cut(q.move_bps.abs(), [-1, 5, 10, 20, 40, 1e9],
                     labels=["<5", "5-10", "10-20", "20-40", ">40"])
    print("\nP&L by |15-min move| (bps):")
    print(q.groupby("mb", observed=True).pnl_usd.agg(["size", "mean", "min"]).to_string())
    return d


if __name__ == "__main__":
    d = build()
    analyse(d)

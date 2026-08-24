#!/usr/bin/env python
"""kb-xsec : the NEAR-IDENTICAL-CLAIM basis between KXBTC15M and the KXBTCD ladder.

A KXBTC15M market closing at the top of an hour and a KXBTCD strike of that hour
settle on the *same* BRTI 60-second print.  When the 15m strike S lands within a few
dollars of a $100 ladder strike K, the two contracts are the same claim up to
P(min<=BRTI<=max), which is ~0.  Any quote gap is then a model-free arbitrage.
"""
import os, sys, math
import numpy as np, pandas as pd

ROOT = "/home/user/quant"
SCRATCH = os.environ.get("KB_SCRATCH",
    "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad/kb_xsec")
OUT = []
def emit(section, **kw): OUT.append(dict(section=section, **kw))

def fee_c(p):
    p = np.asarray(p, float) / 100.0
    return 7.0 * p * (1.0 - p)

def clus(x, g):
    x = np.asarray(x, float); ok = np.isfinite(x)
    x = x[ok]; g = np.asarray(g)[ok]; n = len(x)
    if n < 2: return np.nan, np.nan, n, 0
    m = x.mean(); df = pd.DataFrame({"e": x - m, "g": g})
    s = df.groupby("g")["e"].sum().values; G = len(s)
    if G < 2: return m, np.nan, n, G
    v = (s ** 2).sum() / n ** 2 * G / (G - 1)
    se = math.sqrt(v) if v > 0 else np.nan
    return m, (m / se if se and se > 0 else np.nan), n, G


def build_pairs(x):
    """One row per (15m market-minute, adjacent ladder strike) where that strike is a
    NEAR-IDENTICAL claim.  side='lo' -> ladder K<S  (ladder YES is a SUPER-claim of 15m YES)
                              'hi' -> ladder K>=S (ladder YES is a  SUB-claim of 15m YES)"""
    d = x[x.min_to_close >= 1].copy()
    lo = d[d.k_lo.notna()].copy()
    lo["side"] = "lo"; lo["K"] = lo.k_lo; lo["lbid"] = lo.lo_bid; lo["lask"] = lo.lo_ask
    lo["gap"] = lo.S - lo.k_lo; lo["lstale"] = lo.lo_stale; lo["lvol"] = lo.lo_vol
    hi = d[d.k_hi.notna()].copy()
    hi["side"] = "hi"; hi["K"] = hi.k_hi; hi["lbid"] = hi.hi_bid; hi["lask"] = hi.hi_ask
    hi["gap"] = hi.k_hi - hi.S; hi["lstale"] = hi.hi_stale; hi["lvol"] = hi.hi_vol
    p = pd.concat([lo, hi], ignore_index=True)
    p = p[(p.bid15 > 0) & (p.ask15 < 100)]
    p["mid15"] = (p.bid15 + p.ask15) / 2
    p["lmid"] = np.where((p.lbid > 0) & (p.lask < 100), (p.lbid + p.lask) / 2, np.nan)
    p["basis"] = p.mid15 - p.lmid          # + => 15m YES richer than the ladder claim
    p["date"] = pd.to_datetime(p.close_ts, unit="s").dt.date
    # arb legs, taker both sides
    p["arb_net"] = np.where(
        p.side == "hi",
        (p.lbid - p.ask15) - fee_c(p.ask15) - fee_c(p.lbid),   # buy 15m YES, sell ladder
        (p.bid15 - p.lask) - fee_c(p.bid15) - fee_c(p.lask))   # sell 15m YES, buy ladder
    p["arb_ok"] = np.where(p.side == "hi", p.lbid > 0, p.lask < 100)
    # exact realised payoff of the arb structure (>=0 by construction)
    lad_res = (p.settle > p.K).astype(int)
    p["arb_payoff"] = np.where(p.side == "hi", p.res15 - lad_res, lad_res - p.res15)
    return p


def main():
    x = pd.read_parquet(f"{SCRATCH}/xs15.parquet")
    p = build_pairs(x)
    print(f"pairs: {len(p):,} rows, {p.ticker.nunique()} markets, {p.date.nunique()} days")
    emit("tight", key="pair_rows", value=int(len(p)))
    emit("tight", key="pair_markets", value=int(p.ticker.nunique()))

    # ---- 1. the basis on near-identical claims, by strike-gap bucket
    p["gapb"] = pd.cut(p.gap, [-0.01, 1, 2, 5, 10, 25, 50, 100],
                       labels=["<=$1", "$1-2", "$2-5", "$5-10", "$10-25", "$25-50", "$50-100"])
    rows = []
    for (gb, sd), g in p[p.lmid.notna()].groupby(["gapb", "side"], observed=True):
        m, t, n, G = clus(g.basis, g.ticker)
        md, td, _, Gd = clus(g.basis, g.date)
        rows.append(dict(gap=str(gb), side=sd, n=n, n_mkt=G, n_day=Gd,
                         basis_mean_c=m, t_mkt=t, t_day=td,
                         basis_sd=g.basis.std(), basis_mad=g.basis.abs().median(),
                         p_absgt3=float((g.basis.abs() > 3).mean())))
        emit("basis_by_gap", key=f"{gb}|{sd}", n=n, value=float(m),
             t=float(t) if t == t else None, extra=float(g.basis.std()))
    r1 = pd.DataFrame(rows)
    print("\n=== basis (15m mid - ladder mid), same settlement print ===")
    print(r1.to_string(index=False))

    # ---- 2. arbitrage frequency / size by gap bucket
    rows = []
    for gb, g in p[p.arb_ok].groupby("gapb", observed=True):
        w = g[g.arb_net > 0]
        rows.append(dict(gap=str(gb), n=len(g), n_arb=len(w),
                         rate=len(w) / max(len(g), 1),
                         mean_net_c=w.arb_net.mean() if len(w) else np.nan,
                         max_net_c=w.arb_net.max() if len(w) else np.nan,
                         sum_net_c=w.arb_net.sum(),
                         min_payoff=int(g.arb_payoff.min()),
                         n_mkt=w.ticker.nunique(), n_day=w.date.nunique()))
        emit("arb_by_gap", key=str(gb), n=int(len(g)), value=float(len(w)),
             extra=float(w.arb_net.sum()))
    r2 = pd.DataFrame(rows)
    print("\n=== riskless arb (taker both legs, fee 7*p*(1-p) c/side) by strike gap ===")
    print(r2.to_string(index=False))
    print(f"payoff-violations (should be 0): {int((p[p.arb_ok].arb_payoff < 0).sum())}")

    # ---- 3. split-half + per-month stability of the arb
    p["half"] = np.where(p.close_ts < p.close_ts.median(), "H1", "H2")
    for h, g in p[p.arb_ok].groupby("half"):
        w = g[g.arb_net > 0]
        emit("arb_splithalf", key=h, n=int(len(g)), value=float(len(w)),
             extra=float(w.arb_net.sum()))
        print(f"[splithalf] {h}: n={len(g)} arbs={len(w)} sum_net={w.arb_net.sum():.1f}c "
              f"markets={w.ticker.nunique()}")

    # ---- 4. how much of the *time* is the bound informative?
    inf = p[p.lmid.notna()].copy()
    inf["bound_slack"] = np.where(inf.side == "hi", inf.bid15 - inf.lask,
                                  inf.lbid - inf.ask15)   # how far from crossing
    emit("tight", key="median_bound_slack_c", value=float(inf.bound_slack.median()))

    # ---- 5. maker variant: rest the cheap leg, take the rich leg (upper bound)
    mk = p[p.lmid.notna()].copy()
    mk["maker_net"] = np.where(
        mk.side == "hi",
        (mk.lbid - (mk.ask15 - 1)) - fee_c(mk.lbid),        # rest a bid 1c inside on 15m
        (mk.bid15 - (mk.lask - 1)) - fee_c(mk.bid15))
    w = mk[mk.maker_net > 0]
    emit("arb_maker1leg", key="n_positive", value=int(len(w)))
    emit("arb_maker1leg", key="sum_net_c", value=float(w.maker_net.sum()))
    print(f"\n[maker-1-leg upper bound] positive cells {len(w)} of {len(mk)}, "
          f"sum {w.maker_net.sum():.0f}c, markets {w.ticker.nunique()}")

    p.to_parquet(f"{SCRATCH}/pairs.parquet", index=False)
    pd.DataFrame(OUT).to_csv(f"{ROOT}/reports/kb_xsec_tight.csv", index=False)
    r1.to_csv(f"{SCRATCH}/basis_by_gap.csv", index=False)
    r2.to_csv(f"{SCRATCH}/arb_by_gap.csv", index=False)
    return p


if __name__ == "__main__":
    main()

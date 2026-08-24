#!/usr/bin/env python
"""kb-xsec : the same-print KXBTC15M<->KXBTCD arb re-measured on the LIVE book recorders,
with real resting SIZE on both legs, a staleness sweep, a persistence requirement and a
slippage haircut on the fast leg.

15m leg   : data/kalshi-fine  full book every 5.00 s (measured)
ladder leg: data/recorder2    full 188-strike KXBTCD book every 60.0 s per strike (measured)
The ladder quote is carried forward, never backwards.
Executable size at a crossing = min(top-of-book size on the two legs).
"""
import os, sys, math, itertools
import numpy as np, pandas as pd

ROOT = "/home/user/quant"
SCRATCH = os.environ.get("KB_SCRATCH",
    "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad/kb_xsec")
OUT = []
def emit(section, **kw): OUT.append(dict(section=section, **kw))


def fee_c(p):
    p = np.asarray(p, float) / 100.0
    return 7.0 * p * (1.0 - p)


def join(stale_cap):
    d15 = pd.read_parquet(f"{SCRATCH}/book15.parquet")
    dh = pd.read_parquet(f"{SCRATCH}/bookD.parquet")
    mk = pd.read_parquet(f"{ROOT}/data/kalshi_corpus/markets.parquet",
                         columns=["ticker", "strike_filled", "result", "expiration_value_filled"])
    d15 = d15.merge(mk, on="ticker", how="left")
    d15 = d15[(d15.close_ts % 3600 == 0) & d15.strike_filled.notna()]
    d15 = d15[(d15.yes_bid_c > 0) & (d15.yes_ask_c < 100)]
    dh = dh[dh.strike.notna()]
    out = []
    for tk, g in d15.groupby("ticker"):
        close_ts = g.close_ts.iloc[0]; S = g.strike_filled.iloc[0]
        res15 = 1 if g.result.iloc[0] == "yes" else 0
        settle = g.expiration_value_filled.iloc[0]
        L = dh[dh.close_ts == close_ts]
        if not len(L):
            continue
        klo = L[L.strike < S].strike.max(); khi = L[L.strike >= S].strike.min()
        g = g.sort_values("ts")
        for side, K in (("lo", klo), ("hi", khi)):
            if not np.isfinite(K):
                continue
            Lk = L[L.strike == K].sort_values("ts")[
                ["ts", "yes_bid_c", "yes_ask_c", "bid_sz", "ask_sz"]].rename(
                columns={"ts": "lts", "yes_bid_c": "lbid", "yes_ask_c": "lask",
                         "bid_sz": "lbid_sz", "ask_sz": "lask_sz"})
            if not len(Lk):
                continue
            Lk["ts2"] = Lk.lts
            m = pd.merge_asof(g[["ts", "yes_bid_c", "yes_ask_c", "bid_sz", "ask_sz", "tte"]],
                              Lk, left_on="ts", right_on="ts2", direction="backward")
            m["lstale"] = m.ts - m.lts
            m = m[m.lstale <= stale_cap]
            if not len(m):
                continue
            m["ticker"] = tk; m["side"] = side; m["K"] = K; m["S"] = S
            m["gap"] = (K - S) if side == "hi" else (S - K)
            m["res15"] = res15; m["lad_res"] = int(settle > K)
            out.append(m)
    a = pd.concat(out, ignore_index=True)
    return a[a.tte >= 60].copy()


def score(a, slip_c=0.0):
    hi = a.side == "hi"
    ask15 = a.yes_ask_c + np.where(hi, slip_c, 0.0)
    bid15 = a.yes_bid_c - np.where(~hi, slip_c, 0.0)
    gross = np.where(hi, a.lbid - ask15, bid15 - a.lask)
    fee = np.where(hi, fee_c(ask15) + fee_c(a.lbid), fee_c(bid15) + fee_c(a.lask))
    ok = np.where(hi, a.lbid > 0, a.lask < 100)
    payoff = np.where(hi, a.res15 - a.lad_res, a.lad_res - a.res15)
    size = np.where(hi, np.minimum(a.ask_sz, a.lbid_sz), np.minimum(a.bid_sz, a.lask_sz))
    return pd.DataFrame(dict(ticker=a.ticker, side=a.side, ts=a.ts, tte=a.tte, K=a.K,
                             gap=a.gap, lstale=a.lstale, gross=gross, net=gross - fee,
                             size=size, ok=ok, payoff=payoff))


def episodes(w, gapmin=60.0):
    w = w.sort_values(["ticker", "side", "ts"])
    w["newep"] = (w.groupby(["ticker", "side"])["ts"].diff().fillna(1e9) > gapmin)
    w["ep"] = w.groupby(["ticker", "side"])["newep"].cumsum()
    ep = w.groupby(["ticker", "side", "ep"]).agg(
        net=("net", "median"), net_max=("net", "max"), size=("size", "median"),
        n5=("net", "size"), tte=("tte", "max"), K=("K", "first"), gap=("gap", "first"))
    ep["dollars"] = ep.net * ep["size"] / 100.0
    return ep


def main():
    rows = []
    for stale_cap in (30, 60, 90):
        a = join(stale_cap)
        n_mkt = a.ticker.nunique()
        for slip in (0.0, 0.5, 1.0, 2.0):
            s = score(a, slip)
            s = s[s.ok]
            viol = int((s.payoff < 0).sum())
            for persist in (1, 2, 3):
                w = s[s.net > 0].copy()
                if len(w):
                    w = w.sort_values(["ticker", "side", "ts"])
                    w["newep"] = (w.groupby(["ticker", "side"])["ts"].diff().fillna(1e9) > 60)
                    w["ep"] = w.groupby(["ticker", "side"])["newep"].cumsum()
                    cnt = w.groupby(["ticker", "side", "ep"])["net"].transform("size")
                    w = w[cnt >= persist]
                ep = episodes(w) if len(w) else pd.DataFrame(columns=["dollars", "net", "size"])
                tot = float(ep.dollars.sum()) if len(ep) else 0.0
                rows.append(dict(stale_cap=stale_cap, slip_c=slip, persist_5s=persist,
                                 n_obs=len(s), n_cross=len(w), n_ep=len(ep),
                                 n_mkt=n_mkt, dollars=tot,
                                 per_mkt=tot / max(n_mkt, 1),
                                 per_month=tot / max(n_mkt, 1) * 24 * 30,
                                 payoff_viol=viol,
                                 med_ep_usd=float(ep.dollars.median()) if len(ep) else 0.0,
                                 med_net_c=float(ep.net.median()) if len(ep) else 0.0,
                                 med_size=float(ep["size"].median()) if len(ep) else 0.0))
    r = pd.DataFrame(rows)
    pd.set_option("display.width", 200)
    print(r.to_string(index=False))
    r.to_csv(f"{SCRATCH}/live_grid.csv", index=False)
    for _, x in r.iterrows():
        emit("live_arb_grid", key=f"stale{int(x.stale_cap)}_slip{x.slip_c}_p{int(x.persist_5s)}",
             n=int(x.n_ep), value=float(x.per_month), extra=float(x.dollars))

    # base case detail
    a = join(60); s = score(a, 1.0); s = s[s.ok]
    w = s[s.net > 0]
    ep = episodes(w)
    print("\n--- base case: stale<=60s, 1c slippage on the fast leg ---")
    print(f"obs {len(s):,} crossings {len(w)} episodes {len(ep)} "
          f"markets {a.ticker.nunique()} payoff violations {(s.payoff<0).sum()}")
    if len(ep):
        print(ep.sort_values("dollars", ascending=False).head(15).to_string())
    pd.DataFrame(OUT).to_csv(f"{ROOT}/reports/kb_xsec_live.csv", index=False)
    return r


if __name__ == "__main__":
    main()

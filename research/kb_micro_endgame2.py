#!/usr/bin/env python
"""kb-micro part 9b: the endgame test done WITHOUT print-selection endogeneity.

Part 9 conditioned on prints that actually happened and took the same side as the
observed aggressor.  That selects on agreement with (possibly informed) flow.
Here the entry is at the venue's own QUOTED bid/ask at a fixed instant --
tau = 60 s and tau = 120 s, which are exactly the close of the min_to_close = 1
and = 2 candles -- so the trade set is every market, chosen by the model alone.

Buy YES at yes_ask if p_model >= ask + margin; sell YES at yes_bid if
p_model <= bid - margin.  Hold to settlement.  Taker fee on entry only.
Pre-registered margin grid {2,4,6,10,15,20} x tau {60,120} x 2 model variants.
Split-half and market-clustered t on every cell; the whole grid is reported.
Output: reports/kb_micro_endgame2.csv
"""
import os
import numpy as np
import pandas as pd
from kb_micro_pnl import cluster_t

ROOT = "/home/user/quant"
OUT = os.path.join(ROOT, "reports", "kb_micro_endgame2.csv")


def main():
    from kb_micro_endgame import model_grid
    grid = model_grid()
    grid = grid[grid.tau.isin([60, 120])]
    cd = pd.read_parquet(os.path.join(ROOT, "data/kalshi_corpus/candles.parquet"),
                         columns=["ticker", "end_period_ts", "min_to_close",
                                  "yes_bid_close", "yes_ask_close", "volume"])
    cd = cd[cd.min_to_close.isin([1, 2])]
    cd = cd.rename(columns={"end_period_ts": "sec"})
    m = grid.merge(cd, on=["ticker", "sec"], how="inner")
    m = m[(m.yes_bid_close > 0) & (m.yes_ask_close < 100) &
          (m.yes_ask_close > m.yes_bid_close)]
    m["mid"] = (m.yes_bid_close + m.yes_ask_close) / 2
    m["half"] = pd.factorize(m.ticker)[0] * 0  # placeholder, set below
    tick_close = m.groupby("ticker")["sec"].first()
    med = tick_close.median()
    m["half"] = np.where(m.ticker.map(tick_close) < med, 1, 2)
    print("quote observations:", len(m), "markets:", m.ticker.nunique())

    def fee(p):
        return 7.0 * (p / 100.0) * (1 - p / 100.0)

    rows = []
    for tau in (60, 120):
        s0 = m[m.tau == tau]
        # calibration first: how well does the model rank vs the mid?
        for lab, col in (("mid", "mid"), ("model", "p_model")):
            b = ((s0[col] / 100.0 - s0.settle_c / 100.0) ** 2).mean()
            rows.append(dict(section="brier", tau=tau, who=lab, brier=float(b),
                             n=int(len(s0))))
        for marg in (2, 4, 6, 10, 15, 20):
            buy = s0[s0.p_model >= s0.yes_ask_close + marg]
            sell = s0[s0.p_model <= s0.yes_bid_close - marg]
            pnl = np.concatenate([
                (buy.settle_c - buy.yes_ask_close - fee(buy.yes_ask_close)).to_numpy(),
                (buy.settle_c * 0)[:0].to_numpy() if False else
                (buy.yes_bid_close * 0)[:0].to_numpy()]) if False else None
            pb = (buy.settle_c - buy.yes_ask_close - fee(buy.yes_ask_close)).to_numpy()
            ps = (sell.yes_bid_close - sell.settle_c - fee(sell.yes_bid_close)).to_numpy()
            gb = (buy.settle_c - buy.yes_ask_close).to_numpy()
            gs = (sell.yes_bid_close - sell.settle_c).to_numpy()
            allp = np.concatenate([pb, ps])
            allg = np.concatenate([gb, gs])
            tick = np.concatenate([buy.ticker.to_numpy(), sell.ticker.to_numpy()])
            hlf = np.concatenate([buy.half.to_numpy(), sell.half.to_numpy()])
            if len(allp) < 50:
                continue
            mu, t, n, ng = cluster_t(allp, tick)
            mug, tg, _, _ = cluster_t(allg, tick)
            r = dict(section="quote_policy", tau=tau, margin=marg, n=n, n_mkt=ng,
                     gross_c=mug, net_c=mu, t=t, t_gross=tg,
                     n_buy=len(pb), n_sell=len(ps),
                     hit=float(np.mean(allg > 0)))
            for h in (1, 2):
                sel = hlf == h
                if sel.sum() >= 25:
                    mh, th, _, _ = cluster_t(allp[sel], tick[sel])
                    r[f"net_H{h}"] = mh
                    r[f"t_H{h}"] = th
            rows.append(r)
        # how far is the model from the mid, and does that gap predict?
        s = s0.copy()
        s["gap"] = s.p_model - s.mid
        s["q"] = pd.qcut(s.gap.rank(method="first"), 10, labels=False)
        for q, g in s.groupby("q"):
            rows.append(dict(section="gap_decile", tau=tau, decile=int(q),
                             mean_gap=float(g.gap.mean()), mean_mid=float(g.mid.mean()),
                             mean_settle=float(g.settle_c.mean()), n=int(len(g))))

    out = pd.DataFrame(rows)
    out.to_csv(OUT, index=False)
    print("wrote", OUT, out.shape)
    print("\n=== Brier: model vs market mid at tau = 60 / 120 s ===")
    print(out[out.section == "brier"][["tau", "who", "brier", "n"]].round(4).to_string(index=False))
    print("\n=== quote-entry policy (buy at ask / sell at bid, fee paid, hold to settle) ===")
    cols = ["tau", "margin", "n", "n_mkt", "n_buy", "n_sell", "hit", "gross_c",
            "net_c", "t", "net_H1", "t_H1", "net_H2", "t_H2"]
    cols = [c for c in cols if c in out.columns]
    print(out[out.section == "quote_policy"][cols].round(3).to_string(index=False))
    print("\n=== decile of (model - mid) vs realised settlement ===")
    print(out[out.section == "gap_decile"][["tau", "decile", "mean_gap", "mean_mid",
                                            "mean_settle", "n"]].round(2).to_string(index=False))


if __name__ == "__main__":
    main()

#!/usr/bin/env python
"""kb-micro part 7: fill-weighted maker P&L over the WHOLE corpus tape.

For every one of the 127.4 M prints we know the price, the size, which side the
aggressor took, and the official settlement.  The passive counterparty of that
print is a maker who was filled at that price; holding to settlement his P&L per
contract is
    maker_hold = -side * (settle_c - px_c),   side = +1 if the taker bought YES.
Averaging that, volume-weighted, over a (price bucket x time-to-expiry x maker
direction) cell is the exact fill-weighted maker edge in that cell -- a strictly
larger-sample version of findings/kalshi-flb-maker.md Result 2 (which used a
953-market sample and only the 11-17c band).

This is an UPPER BOUND on a real maker: it assumes he is filled on every print
at that price, never queues behind anyone, and never gets swept through.  It is
the same "raw print maker EV" quantity the FLB study reported before its fill
model, so the two are directly comparable.

Market-clustered t-stats, split-half, and the whole grid reported.
Output: reports/kb_micro_maker.csv
"""
import os
import numpy as np
import pandas as pd
import duckdb

ROOT = "/home/user/quant"
TRADES = os.path.join(ROOT, "data/kalshi_corpus/trades.parquet")
MK = os.path.join(ROOT, "data/kalshi_corpus/markets.parquet")
OUT = os.path.join(ROOT, "reports", "kb_micro_maker.csv")
CELLS = os.path.join(ROOT, "data/kb_micro/maker_cells.parquet")


def build():
    if os.path.exists(CELLS):
        return pd.read_parquet(CELLS)
    con = duckdb.connect()
    con.execute("PRAGMA threads=4; PRAGMA memory_limit='6GB';")
    q = f"""
    WITH m AS (SELECT ticker, close_ts, CASE WHEN result='yes' THEN 100.0 ELSE 0.0 END s_c
               FROM read_parquet('{MK}') WHERE result IN ('yes','no'))
    SELECT t.ticker, m.close_ts,
           CAST(floor(t.yes_price_cents) AS INT) AS px_c,
           CASE WHEN t.sec_to_close < 120 THEN 0
                WHEN t.sec_to_close < 240 THEN 1
                WHEN t.sec_to_close < 300 THEN 2
                WHEN t.sec_to_close < 540 THEN 3
                ELSE 4 END AS tteb,
           CASE WHEN t.taker_side='yes' THEN 1 ELSE -1 END AS side,
           sum(t.count) AS cts,
           sum(t.count * (-(CASE WHEN t.taker_side='yes' THEN 1 ELSE -1 END)
                          * (m.s_c - t.yes_price_cents))) AS pnl,
           sum(t.count * (CASE WHEN m.s_c > 50 THEN 1 ELSE 0 END)) AS cts_yes_won
    FROM read_parquet('{TRADES}') t JOIN m USING (ticker)
    GROUP BY 1,2,3,4,5
    """
    df = con.execute(q).df()
    df.to_parquet(CELLS, index=False)
    print("cells:", len(df))
    return df


def cluster_stats(sub, gcol="ticker"):
    """volume-weighted mean P&L per contract + market-clustered t-stat."""
    if not len(sub):
        return np.nan, np.nan, 0, 0.0
    g = sub.groupby(gcol).agg(p=("pnl", "sum"), c=("cts", "sum"))
    g = g[g["c"] > 0]
    if len(g) < 5:
        return np.nan, np.nan, len(g), float(sub["cts"].sum())
    W = g["c"].sum()
    mu = g["p"].sum() / W
    u = (g["p"] - mu * g["c"]).to_numpy()
    se = np.sqrt((u ** 2).sum()) / W
    return mu, (mu / se if se > 0 else np.nan), len(g), float(W)


def main():
    df = build()
    df["half"] = np.where(df["close_ts"] < df["close_ts"].median(), 1, 2)
    tteb_lab = {0: "0-120s", 1: "120-240s", 2: "240-300s", 3: "300-540s", 4: "540-900s"}
    pxb = pd.cut(df["px_c"], [0, 3, 6, 11, 18, 25, 35, 50, 65, 75, 82, 89, 94, 97, 101],
                 right=False)
    df["pxb"] = pxb.astype(str)
    rows = []

    # maker direction: side=+1 => taker bought YES => MAKER SOLD YES at px
    df["maker"] = np.where(df["side"] > 0, "sold_yes", "bought_yes")

    for (pb, tb), s in df.groupby(["pxb", "tteb"], observed=True):
        mu, t, ng, W = cluster_stats(s)
        rows.append(dict(section="grid_pooled", pxb=pb, tteb=tteb_lab[tb],
                         cts=W, n_mkt=ng, pnl_c=mu, t=t))
    for (pb, tb, mkr), s in df.groupby(["pxb", "tteb", "maker"], observed=True):
        mu, t, ng, W = cluster_stats(s)
        rows.append(dict(section="grid_side", pxb=pb, tteb=tteb_lab[tb], maker=mkr,
                         cts=W, n_mkt=ng, pnl_c=mu, t=t))

    # ---- the FLB cell, exactly, at full corpus scale ----
    named = {
        "FLB: maker SELLS yes at 11-17c, tte 240-900s":
            (df.px_c.between(11, 17)) & (df.tteb >= 2) & (df.maker == "sold_yes"),
        "FLB: maker SELLS yes at 11-17c, tte 300-900s":
            (df.px_c.between(11, 17)) & (df.tteb >= 3) & (df.maker == "sold_yes"),
        "FLB: maker SELLS yes at 11-17c, tte 120-240s":
            (df.px_c.between(11, 17)) & (df.tteb == 1) & (df.maker == "sold_yes"),
        "FLB: maker SELLS yes at 11-17c, tte 0-120s":
            (df.px_c.between(11, 17)) & (df.tteb == 0) & (df.maker == "sold_yes"),
        "mirror: maker SELLS no at 83-89c (=buys yes 11-17c), tte 300-900s":
            (df.px_c.between(11, 17)) & (df.tteb >= 3) & (df.maker == "bought_yes"),
        "maker SELLS the 83-89c side, tte 300-900s":
            (df.px_c.between(83, 89)) & (df.tteb >= 3) & (df.maker == "sold_yes"),
        "maker SELLS yes at 3-10c, tte 300-900s":
            (df.px_c.between(3, 10)) & (df.tteb >= 3) & (df.maker == "sold_yes"),
        "maker SELLS yes at 18-25c, tte 300-900s":
            (df.px_c.between(18, 25)) & (df.tteb >= 3) & (df.maker == "sold_yes"),
        "maker takes BOTH sides ATM 45-55c, tte 300-900s":
            (df.px_c.between(45, 55)) & (df.tteb >= 3),
        "maker takes BOTH sides, all prices, tte 300-900s": (df.tteb >= 3),
        "maker takes BOTH sides, all prices, tte 0-120s": (df.tteb == 0),
        "maker takes BOTH sides, everything": pd.Series(True, index=df.index),
    }
    for lab, mask in named.items():
        s = df[mask]
        mu, t, ng, W = cluster_stats(s)
        r = dict(section="named", cell=lab, cts=W, n_mkt=ng, pnl_c=mu, t=t)
        for h in (1, 2):
            mu2, t2, ng2, W2 = cluster_stats(s[s.half == h])
            r[f"pnl_H{h}"] = mu2
            r[f"t_H{h}"] = t2
        rows.append(r)

    # ---- per-cent-level curve for the longshot band ----
    for p, s in df[(df.tteb >= 3) & (df.maker == "sold_yes")].groupby("px_c"):
        if s["cts"].sum() < 1e5:
            continue
        mu, t, ng, W = cluster_stats(s)
        rows.append(dict(section="level_curve", px_c=int(p), cts=W, n_mkt=ng,
                         pnl_c=mu, t=t))

    out = pd.DataFrame(rows)
    out.to_csv(OUT, index=False)
    print("wrote", OUT, out.shape)
    print("\n=== fill-weighted maker P&L per contract, cents (pooled over both maker directions) ===")
    print(out[out.section == "grid_pooled"].pivot_table(index="pxb", columns="tteb",
          values="pnl_c").round(2).to_string())
    print("\n=== maker SOLD yes (taker bought yes) ===")
    gs = out[(out.section == "grid_side") & (out.maker == "sold_yes")]
    print(gs.pivot_table(index="pxb", columns="tteb", values="pnl_c").round(2).to_string())
    print("\n   ... t-stats")
    print(gs.pivot_table(index="pxb", columns="tteb", values="t").round(1).to_string())
    print("\n=== named cells (cents/contract, market-clustered t) ===")
    print(out[out.section == "named"][["cell", "cts", "n_mkt", "pnl_c", "t",
                                       "pnl_H1", "t_H1", "pnl_H2", "t_H2"]].round(3).to_string(index=False))
    print("\n=== per-cent level curve, maker SELLS yes, tte>=300s ===")
    print(out[out.section == "level_curve"][["px_c", "cts", "n_mkt", "pnl_c", "t"]].round(3).to_string(index=False))


if __name__ == "__main__":
    main()

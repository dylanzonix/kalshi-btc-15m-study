#!/usr/bin/env python
"""kb-xsec part 2:
  A. DISPERSION / rich-cheap map on the KXBTCD ladder, symmetrised so the sample's BTC
     drift cannot masquerade as a favourite-longshot bias.
  B. Deviation from the JOINT fit -> does it predict the strike's own outcome, or its
     own subsequent quote (executable both ways)?
  C. MIRROR relative value: trade the LADDER using the (better-priced) 15m market as the
     consensus anchor, on near-identical-claim pairs.
  D. Within-ladder monotonicity arbitrage with the real taker fee.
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


# --------------------------------------------------------------- A
def dispersion(c):
    d = c[c.two_sided & c.edge_pinned_lo & c.edge_pinned_hi & (c.stale_s <= 300)].copy()
    d["day"] = pd.to_datetime(d.close_ts, unit="s").dt.date
    d["yes_win"] = (d.settle > d.strike).astype(int)
    # symmetrised: always look at the CHEAP side
    long_is_yes = d.mid_c < 50
    d["ls_price"] = np.where(long_is_yes, d.mid_c, 100 - d.mid_c)
    d["ls_win"] = np.where(long_is_yes, d.yes_win, 1 - d.yes_win)
    d["ls_ask"] = np.where(long_is_yes, d.yes_ask_c, 100 - d.yes_bid_c)
    d["ls_bid"] = np.where(long_is_yes, d.yes_bid_c, 100 - d.yes_ask_c)
    d["buyer_ev"] = d.ls_win * 100.0 - d.ls_price          # per contract, mid, no fee
    d["maker_ev"] = -(d.buyer_ev)                          # sell at mid, maker fee 0
    d["pb"] = pd.cut(d.ls_price, [0, 3, 6, 10, 14, 18, 25, 35, 50],
                     labels=["0-3", "3-6", "6-10", "10-14", "14-18", "18-25", "25-35", "35-50"])
    d["tb"] = pd.cut(d.tte_s, [-1, 120, 300, 600, 900, 1800, 3600, 1e9],
                     labels=["0-2m", "2-5m", "5-10m", "10-15m", "15-30m", "30-60m", ">60m"])
    rows = []
    for lab, g in d.groupby("pb", observed=True):
        m, t, n, G = clus(g.buyer_ev, g.event_id)
        md, td, _, Gd = clus(g.buyer_ev, g.day)
        rows.append(dict(price=str(lab), n=n, n_ev=G, n_day=Gd,
                         mean_price=g.ls_price.mean(), win_pct=g.ls_win.mean() * 100,
                         buyer_ev_c=m, t_event=t, t_day=td))
        emit("dispersion_price", key=str(lab), n=n, value=float(m),
             t=float(td) if td == td else None, extra=float(g.ls_win.mean() * 100))
    r1 = pd.DataFrame(rows)
    print("=== A. symmetrised longshot calibration on the KXBTCD ladder (quote mid) ===")
    print(r1.to_string(index=False))

    rows = []
    for (tb, pb), g in d[d.ls_price.between(8, 25)].groupby(["tb", "pb"], observed=True):
        if len(g) < 300: continue
        m, t, n, G = clus(g.buyer_ev, g.event_id)
        md, td, _, Gd = clus(g.buyer_ev, g.day)
        rows.append(dict(tte=str(tb), price=str(pb), n=n, n_ev=G, mean_p=g.ls_price.mean(),
                         win=g.ls_win.mean() * 100, buyer_ev=m, t_ev=t, t_day=td))
    r2 = pd.DataFrame(rows)
    print("\n=== A2. by time-to-expiry x price (the 15m study's harvest band, on the hourly ladder) ===")
    print(r2.to_string(index=False))
    for _, x in r2.iterrows():
        emit("dispersion_tte", key=f"{x.tte}|{x.price}", n=int(x.n), value=float(x.buyer_ev),
             t=float(x.t_day) if x.t_day == x.t_day else None)

    # executable maker sketch: sell the longshot at its ASK (0 maker fee), hold to settle
    rows = []
    for (tb, pb), g in d[d.ls_price.between(8, 25)].groupby(["tb", "pb"], observed=True):
        if len(g) < 300: continue
        ev = g.ls_ask - g.ls_win * 100.0          # sold at ask, maker fee 0
        m, t, n, G = clus(ev, g.event_id)
        md, td, _, Gd = clus(ev, g.day)
        rows.append(dict(tte=str(tb), price=str(pb), n=n, n_ev=G,
                         maker_sell_at_ask_c=m, t_ev=t, t_day=td))
    r3 = pd.DataFrame(rows)
    print("\n=== A3. maker: sell the longshot at the quoted ASK, hold to settlement (fee 0) ===")
    print(r3.to_string(index=False))
    for _, x in r3.iterrows():
        emit("dispersion_maker", key=f"{x.tte}|{x.price}", n=int(x.n),
             value=float(x.maker_sell_at_ask_c),
             t=float(x.t_day) if x.t_day == x.t_day else None)
    return d, r1, r2, r3


# --------------------------------------------------------------- B
def converge(f):
    d = f[(f.kind == "lognormal") & f.fit_loo_c.notna() & (f.stale_s <= 120)].copy()
    d = d.sort_values(["event_id", "strike", "minute_ts"])
    key = ["event_id", "strike"]
    for h in (1, 2, 5):
        nxt = d[key + ["minute_ts", "mid_c", "bid_c", "ask_c"]].copy()
        nxt["minute_ts"] = nxt.minute_ts - 60 * h
        nxt = nxt.rename(columns={"mid_c": f"mid_f{h}", "bid_c": f"bid_f{h}",
                                  "ask_c": f"ask_f{h}"})
        d = d.merge(nxt, on=key + ["minute_ts"], how="left")
    rows = []
    for h in (1, 2, 5):
        g = d[d[f"mid_f{h}"].notna()].copy()
        g["dmid"] = g[f"mid_f{h}"] - g.mid_c
        beta = np.polyfit(g.dev_c, g.dmid, 1)[0]
        _, tb, n, G = clus(-g.dev_c * g.dmid, g.event_id)
        emit("converge_beta", key=f"h{h}", n=n, value=float(beta),
             t=float(tb) if tb == tb else None)
        for thr in (1, 2, 3, 5):
            ch = g[(g.fit_loo_c - g.ask_c) >= thr]
            ri = g[(g.bid_c - g.fit_loo_c) >= thr]
            pnl = np.concatenate([
                (ch[f"bid_f{h}"].values - ch.ask_c.values)
                - fee_c(ch.ask_c.values) - fee_c(ch[f"bid_f{h}"].values),
                (ri.bid_c.values - ri[f"ask_f{h}"].values)
                - fee_c(ri.bid_c.values) - fee_c(ri[f"ask_f{h}"].values)])
            ev = np.concatenate([ch.event_id.values, ri.event_id.values])
            m, t, n2, G2 = clus(pnl, ev)
            rows.append(dict(h=h, thr=thr, n=n2, n_ev=G2, net_c=m, t=t, beta=beta))
            emit("converge_trade", key=f"h{h}_thr{thr}", n=n2, value=float(m),
                 t=float(t) if t == t else None)
    r = pd.DataFrame(rows)
    print("\n=== B. deviation from the joint fit -> subsequent quote (taker in, taker out) ===")
    print(r.to_string(index=False))
    return r


# --------------------------------------------------------------- C
def mirror(p, gaps=(5, 10, 25), margins=(1, 2, 3, 5, 8, 12)):
    """Trade the LADDER strike, using the 15m mid as the consensus fair value, on pairs
    whose strikes are near-identical claims.  Hold to settlement.  Taker fee on entry."""
    p = p[p.lmid.notna()].copy()
    p["day"] = pd.to_datetime(p.close_ts, unit="s").dt.date
    p["lad_res"] = (p.settle > p.K).astype(int)
    rows = []
    for gmax in gaps:
        d = p[p.gap <= gmax]
        for m in margins:
            # BOUND-AWARE.  side='lo' (K<S): true p(K) >= p15, so only BUYING the ladder
            # below the 15m consensus is justified.  side='hi' (K>=S): p(K) <= p15, so
            # only SELLING the ladder above the consensus is justified.
            buy = d[(d.side == "lo") & ((d.mid15 - d.lask) >= m)].copy()
            buy["pnl"] = buy.lad_res * 100.0 - buy.lask - fee_c(buy.lask)
            sell = d[(d.side == "hi") & ((d.lbid - d.mid15) >= m)].copy()
            sell["pnl"] = sell.lbid - sell.lad_res * 100.0 - fee_c(sell.lbid)
            tr = pd.concat([buy, sell])
            if len(tr) < 20:
                rows.append(dict(gap_max=gmax, margin=m, n=len(tr), n_mkt=tr.ticker.nunique(),
                                 net_c=np.nan, t=np.nan)); continue
            mm, tt, n, G = clus(tr.pnl, tr.ticker)
            _, td, _, Gd = clus(tr.pnl, tr.day)
            rows.append(dict(gap_max=gmax, margin=m, n=n, n_mkt=G, n_day=Gd,
                             net_c=mm, t_mkt=tt, t_day=td,
                             hit=float((tr.pnl > 0).mean())))
            emit("mirror", key=f"gap{gmax}_m{m}", n=n, value=float(mm),
                 t=float(td) if td == td else None)
    r = pd.DataFrame(rows)
    print("\n=== C. mirror RV: trade the LADDER off the 15m consensus (near-identical claims) ===")
    print(r.to_string(index=False))
    return r


# --------------------------------------------------------------- D
def monotone(c):
    d = c[c.two_sided & c.edge_pinned_lo & c.edge_pinned_hi & (c.stale_s <= 300)]
    curves = 0; gross_bad = 0; net_bad = 0; best = []
    for (e, mt), g in d.groupby(["event_id", "minute_ts"], sort=False):
        if len(g) < 2: continue
        curves += 1
        g = g.sort_values("strike")
        b = g.yes_bid_c.values; a = g.yes_ask_c.values
        cb = np.maximum.accumulate(b[::-1])[::-1]
        gr = cb[1:] - a[:-1]
        if (gr > 0).any():
            gross_bad += 1
            i = int(np.argmax(gr))
            net = gr[i] - fee_c(a[i]) - fee_c(cb[i + 1])
            best.append((e, mt, float(gr[i]), float(net)))
            if net > 0: net_bad += 1
    emit("monotone", key="curves", value=int(curves))
    emit("monotone", key="gross_crossed", value=int(gross_bad))
    emit("monotone", key="net_positive_after_fees", value=int(net_bad))
    print(f"\n=== D. within-ladder monotonicity: curves={curves:,} "
          f"gross-crossed={gross_bad} ({gross_bad/max(curves,1):.4%}) "
          f"net-positive after taker fees={net_bad} ===")
    if best:
        bb = pd.DataFrame(best, columns=["event_id", "minute_ts", "gross_c", "net_c"])
        print(bb.sort_values("net_c", ascending=False).head(8).to_string(index=False))
    return best


if __name__ == "__main__":
    c = pd.read_parquet(f"{SCRATCH}/curves.parquet")
    f = pd.read_parquet(f"{SCRATCH}/fitdev.parquet")
    p = pd.read_parquet(f"{SCRATCH}/pairs.parquet")
    dispersion(c)
    converge(f)
    mirror(p)
    monotone(c)
    pd.DataFrame(OUT).to_csv(f"{ROOT}/reports/kb_xsec_dispersion.csv", index=False)
    print("\nwrote reports/kb_xsec_dispersion.csv")

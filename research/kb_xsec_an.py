#!/usr/bin/env python
"""kb-xsec analysis: cross-market consistency between KXBTC15M and the KXBTCD ladder
that settles on the SAME BRTI print, plus the ladder's own cross-sectional structure.

Writes long-format rows to reports/kb_xsec.csv (section,key,...,value).
"""
import os, sys, math, json
import numpy as np
import pandas as pd
from scipy.stats import norm

ROOT = "/home/user/quant"
SCRATCH = os.environ.get("KB_SCRATCH",
    "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad/kb_xsec")
OUT = []


def emit(section, **kw):
    OUT.append(dict(section=section, **kw))


def fee_c(price_c):
    p = np.asarray(price_c, dtype=float) / 100.0
    return 7.0 * p * (1.0 - p)


def clus_t(x, groups):
    """Mean of x with a one-way cluster-robust SE (clusters = groups)."""
    x = np.asarray(x, float)
    ok = np.isfinite(x)
    x = x[ok]; g = np.asarray(groups)[ok]
    n = len(x)
    if n < 2:
        return np.nan, np.nan, 0, 0
    m = x.mean()
    df = pd.DataFrame({"e": x - m, "g": g})
    s = df.groupby("g")["e"].sum().values
    G = len(s)
    if G < 2:
        return m, np.nan, n, G
    var = (s ** 2).sum() / (n ** 2) * (G / max(G - 1, 1))
    se = math.sqrt(var) if var > 0 else np.nan
    return m, (m / se if se and se > 0 else np.nan), n, G


# ================================================================= section 1
def sec_identity(x):
    """Validate the venue-guaranteed identity on settled outcomes before pricing it."""
    ok = x.res15 == (x.settle >= x.S).astype(int)
    emit("identity", key="res15==(settle>=S)", n=int(len(x)), value=float(ok.mean()))
    h = x[x.k_hi.notna()]
    sub = ((h.settle > h.k_hi).astype(int) <= h.res15)
    emit("identity", key="ladder(K>=S) implies 15m YES", n=int(len(h)), value=float(sub.mean()))
    l = x[x.k_lo.notna()]
    sup = (l.res15 <= (l.settle > l.k_lo).astype(int))
    emit("identity", key="15m YES implies ladder(K<S)", n=int(len(l)), value=float(sup.mean()))
    print("identity checks:", ok.mean(), sub.mean(), sup.mean())


# ================================================================= section 2
def sec_arb(x, stale_max=None, tag=""):
    """Riskless cross-market arbitrage, taker on both legs.
       A: buy 15m YES @ask15, sell ladder K_hi YES @bid   (K_hi >= S)
       B: sell 15m YES @bid15, buy ladder K_lo YES @ask   (K_lo <  S)
    Both have payoff >= 0 in every state of the world."""
    d = x[(x.min_to_close >= 1)].copy()
    if stale_max is not None:
        d = d[((d.hi_stale.isna()) | (d.hi_stale <= stale_max)) &
              ((d.lo_stale.isna()) | (d.lo_stale <= stale_max))]
    # leg A
    A = d[(d.k_hi.notna()) & (d.hi_bid > 0) & (d.ask15 < 100)].copy()
    A["gross"] = A.hi_bid - A.ask15
    A["net"] = A.gross - fee_c(A.ask15) - fee_c(A.hi_bid)
    A["payoff_chk"] = A.res15 - (A.settle > A.k_hi).astype(int)
    # leg B
    B = d[(d.k_lo.notna()) & (d.lo_ask < 100) & (d.bid15 > 0)].copy()
    B["gross"] = B.bid15 - B.lo_ask
    B["net"] = B.gross - fee_c(B.bid15) - fee_c(B.lo_ask)
    B["payoff_chk"] = (B.settle > B.k_lo).astype(int) - B.res15
    for nm, Z in (("A_buy15_sell_ladder_hi", A), ("B_sell15_buy_ladder_lo", B)):
        emit("arb" + tag, key=nm + "|n_obs", value=int(len(Z)))
        emit("arb" + tag, key=nm + "|n_markets", value=int(Z.ticker.nunique()))
        emit("arb" + tag, key=nm + "|gross>0_share", value=float((Z.gross > 0).mean()))
        emit("arb" + tag, key=nm + "|net>0_share", value=float((Z.net > 0).mean()))
        emit("arb" + tag, key=nm + "|net>0_count", value=int((Z.net > 0).sum()))
        emit("arb" + tag, key=nm + "|gross_p99_c", value=float(Z.gross.quantile(.99)))
        emit("arb" + tag, key=nm + "|gross_max_c", value=float(Z.gross.max()))
        emit("arb" + tag, key=nm + "|net_max_c", value=float(Z.net.max()))
        emit("arb" + tag, key=nm + "|min_payoff_violation",
             value=int((Z.payoff_chk < 0).sum()))
        w = Z[Z.net > 0]
        if len(w):
            emit("arb" + tag, key=nm + "|winners_mean_net_c", value=float(w.net.mean()))
            emit("arb" + tag, key=nm + "|winners_n_markets", value=int(w.ticker.nunique()))
        print(f"[arb{tag}] {nm}: n={len(Z)} gross>0 {(Z.gross>0).mean():.4%} "
              f"net>0 {(Z.net>0).sum()} max_net {Z.net.max():.2f}c "
              f"payoff_violations {(Z.payoff_chk<0).sum()}")
    return A, B


# ================================================================= section 3
def _interp_p(k_lo, p_lo, k_hi, p_hi, S):
    """probit-linear-in-log-strike interpolation of the ladder CDF at S."""
    p_lo = np.clip(p_lo, 1e-4, 1 - 1e-4); p_hi = np.clip(p_hi, 1e-4, 1 - 1e-4)
    z_lo = norm.ppf(p_lo); z_hi = norm.ppf(p_hi)
    xl = np.log(k_lo); xh = np.log(k_hi); xs = np.log(S)
    w = np.where(xh > xl, (xs - xl) / np.where(xh > xl, xh - xl, 1.0), 0.0)
    return norm.cdf(z_lo + w * (z_hi - z_lo))


def sec_relval(x, stale_max=300):
    """Is the LADDER's implied probability at the 15m strike a better forecast of the
    15m outcome than the 15m market's own mid?"""
    d = x[(x.min_to_close >= 1) & (x.min_to_close <= 14)].copy()
    d = d[(d.k_lo.notna()) & (d.k_hi.notna())]
    d = d[(d.lo_bid > 0) & (d.lo_ask < 100) & (d.hi_bid > 0) & (d.hi_ask < 100)]
    d = d[(d.lo_stale <= stale_max) & (d.hi_stale <= stale_max)]
    d = d[(d.bid15 > 0) & (d.ask15 < 100)]
    d["mid15"] = (d.bid15 + d.ask15) / 2.0
    d["lo_mid"] = (d.lo_bid + d.lo_ask) / 2.0
    d["hi_mid"] = (d.hi_bid + d.hi_ask) / 2.0
    d["p_lad"] = 100.0 * _interp_p(d.k_lo.values, d.lo_mid.values / 100,
                                   d.k_hi.values, d.hi_mid.values / 100, d.S.values)
    d["disagree"] = d.p_lad - d.mid15
    d["err15"] = d.res15 * 100.0 - d.mid15
    d["errlad"] = d.res15 * 100.0 - d.p_lad
    emit("relval", key="n_obs", value=int(len(d)))
    emit("relval", key="n_markets", value=int(d.ticker.nunique()))
    emit("relval", key="disagree_mean_c", value=float(d.disagree.mean()))
    emit("relval", key="disagree_sd_c", value=float(d.disagree.std()))
    emit("relval", key="disagree_mad_c", value=float(d.disagree.abs().median()))
    # Brier
    b15 = ((d.mid15 / 100 - d.res15) ** 2).mean()
    blad = ((d.p_lad / 100 - d.res15) ** 2).mean()
    bavg = (((d.p_lad + d.mid15) / 200 - d.res15) ** 2).mean()
    emit("relval", key="brier_15m_mid", value=float(b15))
    emit("relval", key="brier_ladder_interp", value=float(blad))
    emit("relval", key="brier_average", value=float(bavg))
    # does disagreement predict the 15m error?  regress err15 on disagree
    for lab, sub in [("all", d)] + [(f"tau{t}", d[d.min_to_close == t]) for t in (10, 5, 2)]:
        if len(sub) < 50:
            continue
        beta = np.polyfit(sub.disagree, sub.err15, 1)[0]
        m, t_, n, G = clus_t(sub.disagree * sub.err15, sub.ticker)
        emit("relval", key=f"beta_err15_on_disagree|{lab}", n=n, value=float(beta))
        emit("relval", key=f"cov_disagree_err15|{lab}", n=n, t=float(t_) if t_==t_ else None,
             value=float(m))
    print(f"[relval] n={len(d)} disagree sd={d.disagree.std():.2f}c "
          f"brier 15m={b15:.5f} ladder={blad:.5f} avg={bavg:.5f}")
    return d


def sec_relval_trade(d, grid=(1, 2, 3, 4, 5, 6, 8, 10, 15, 20)):
    """Pre-registered grid: trade the 15m market when the ladder disagrees by >= m cents.
    Taker: buy YES at ask15 when p_lad - ask15 >= m; buy NO at 100-bid15 when
    bid15 - p_lad >= m.  Hold to settlement.  One trade per market (first trigger)."""
    rows = []
    d = d.sort_values(["ticker", "min_to_close"], ascending=[True, False])
    for m in grid:
        for delay in (0, 1):
            buy = d[(d.p_lad - d.ask15) >= m].copy()
            buy["side"] = "yes"; buy["px"] = buy.ask15
            sell = d[(d.bid15 - d.p_lad) >= m].copy()
            sell["side"] = "no"; sell["px"] = 100 - sell.bid15
            tr = pd.concat([buy, sell], ignore_index=True)
            if delay == 1:
                nxt = d[["ticker", "min_to_close", "bid15", "ask15"]].copy()
                nxt["min_to_close"] = nxt.min_to_close + 1     # signal at t, fill at t-1min
                tr = tr.drop(columns=["bid15", "ask15"]).merge(
                    nxt, on=["ticker", "min_to_close"], how="inner")
                tr["px"] = np.where(tr.side == "yes", tr.ask15, 100 - tr.bid15)
            if not len(tr):
                continue
            tr = tr.sort_values(["ticker", "min_to_close"], ascending=[True, False])
            tr = tr.groupby("ticker", as_index=False).first()
            payoff = np.where(tr.side == "yes", tr.res15 * 100.0, (1 - tr.res15) * 100.0)
            tr["gross"] = payoff - tr.px
            tr["net"] = tr.gross - fee_c(tr.px)
            mg, tg, n, G = clus_t(tr.gross, tr.ticker)
            mn, tn, _, _ = clus_t(tr.net, tr.ticker)
            rows.append(dict(margin_c=m, delay=delay, n=n, hit=float((tr.gross > 0).mean()),
                             gross_c=mg, net_c=mn, t_net=tn))
            emit("relval_trade", key=f"m{m}_d{delay}", n=n, value=float(mn),
                 t=float(tn) if tn == tn else None, extra=float(mg))
    r = pd.DataFrame(rows)
    print("[relval_trade]\n", r.to_string(index=False))
    return r


# ================================================================= section 4
def sec_richcheap(f):
    """Cross-sectional rich/cheap map on the ladder: deviation from the joint fit, and
    calibration of the quote itself, by moneyness / price bucket.  Cluster by EVENT."""
    d = f[(f.kind == "lognormal") & f.fit_loo_c.notna()].copy()
    d = d[d.stale_s <= 300]
    d["err"] = d.outcome * 100.0 - d.mid_c
    d["tteb"] = pd.cut(d.tte_s, [-1, 300, 900, 1800, 3600, 1e9],
                       labels=["0-5m", "5-15m", "15-30m", "30-60m", ">60m"])
    d["pb"] = pd.cut(d.mid_c, [0, 5, 10, 20, 35, 65, 80, 90, 95, 100],
                     labels=["<5", "5-10", "10-20", "20-35", "35-65", "65-80",
                             "80-90", "90-95", ">95"])
    for lab, g in d.groupby("pb", observed=True):
        m, t_, n, G = clus_t(g.err, g.event_id)
        emit("richcheap_calib", key=str(lab), n=n, value=float(m),
             t=float(t_) if t_ == t_ else None, extra=float(g.mid_c.mean()))
        md, td, _, _ = clus_t(g.dev_c, g.event_id)
        emit("richcheap_dev", key=str(lab), n=n, value=float(md),
             t=float(td) if td == td else None, extra=G)
    tab = (d.groupby("pb", observed=True)
             .apply(lambda g: pd.Series({
                 "n": len(g), "mean_mid": g.mid_c.mean(),
                 "win%": g.outcome.mean() * 100,
                 "err_c": clus_t(g.err, g.event_id)[0],
                 "t": clus_t(g.err, g.event_id)[1],
                 "dev_c": clus_t(g.dev_c, g.event_id)[0],
                 "t_dev": clus_t(g.dev_c, g.event_id)[1]}), include_groups=False))
    print("[richcheap] quote calibration + deviation-from-joint-fit by price bucket")
    print(tab.to_string())
    return d, tab


def sec_dev_predicts(d):
    """Does deviation from the JOINT fit predict the strike's own outcome?
    (i.e. is the consensus surface a better forecast than the individual quote?)"""
    rows = []
    for lab, g in [("all", d)] + list(d.groupby("tteb", observed=True)):
        if len(g) < 200:
            continue
        # signed: cheap (dev<0) should win more than its mid says
        m, t_, n, G = clus_t(-g.dev_c * g.err, g.event_id)
        beta = np.polyfit(g.dev_c, g.err, 1)[0]
        b15 = ((g.mid_c / 100 - g.outcome) ** 2).mean()
        bfit = ((g.fit_loo_c.clip(0, 100) / 100 - g.outcome) ** 2).mean()
        rows.append(dict(bucket=str(lab), n=n, n_ev=G, beta_err_on_dev=beta,
                         cov_t=t_, brier_mid=b15, brier_fit=bfit))
        emit("dev_predicts", key=str(lab), n=n, value=float(beta),
             t=float(t_) if t_ == t_ else None, extra=float(bfit - b15))
    r = pd.DataFrame(rows)
    print("[dev_predicts]\n", r.to_string(index=False))
    return r


def sec_dev_converge(f):
    """Does deviation from the joint fit predict the strike's own subsequent quote move?
    Executable version: cross the spread now, exit at mid / at bid-ask later."""
    d = f[(f.kind == "lognormal") & f.fit_loo_c.notna()].copy()
    d = d[d.stale_s <= 120]
    d = d.sort_values(["event_id", "strike", "minute_ts"])
    key = ["event_id", "strike"]
    for h in (1, 2, 5):
        nxt = d[key + ["minute_ts", "mid_c", "bid_c", "ask_c", "stale_s"]].copy()
        nxt["minute_ts"] = nxt.minute_ts - 60 * h
        nxt = nxt.rename(columns={"mid_c": f"mid_f{h}", "bid_c": f"bid_f{h}",
                                  "ask_c": f"ask_f{h}", "stale_s": f"stale_f{h}"})
        d = d.merge(nxt, on=key + ["minute_ts"], how="left")
    rows = []
    for h in (1, 2, 5):
        g = d[d[f"mid_f{h}"].notna()].copy()
        g["dmid"] = g[f"mid_f{h}"] - g.mid_c
        m, t_, n, G = clus_t(-g.dev_c * g.dmid, g.event_id)
        beta = np.polyfit(g.dev_c, g.dmid, 1)[0]
        # executable: buy at ask when fit says cheap by >= thr, exit at bid h minutes later
        for thr in (1, 2, 3, 5):
            cheap = g[(g.fit_loo_c - g.ask_c) >= thr]
            rich = g[(g.bid_c - g.fit_loo_c) >= thr]
            pnl = np.concatenate([
                (cheap[f"bid_f{h}"] - cheap.ask_c).values - fee_c(cheap.ask_c).values
                - fee_c(cheap[f"bid_f{h}"]).values,
                (rich.bid_c - rich[f"ask_f{h}"]).values - fee_c(rich.bid_c).values
                - fee_c(rich[f"ask_f{h}"]).values])
            ev = np.concatenate([cheap.event_id.values, rich.event_id.values])
            mm, tt, nn, GG = clus_t(pnl, ev)
            rows.append(dict(h=h, thr=thr, n=nn, n_ev=GG, net_c=mm, t=tt))
            emit("dev_converge", key=f"h{h}_thr{thr}", n=nn, value=float(mm),
                 t=float(tt) if tt == tt else None)
        emit("dev_converge", key=f"beta_dmid_on_dev_h{h}", n=n, value=float(beta),
             t=float(t_) if t_ == t_ else None)
        print(f"[converge] h={h}m beta(dmid|dev)={beta:+.3f} (mean-reversion if <0), n={n}")
    r = pd.DataFrame(rows)
    print(r.to_string(index=False))
    return r


# ================================================================= section 5
def sec_monotone(c):
    """Within-ladder no-arb: bid(K_hi) > ask(K_lo) for K_hi > K_lo is a free spread.
    With the real taker fee on both legs."""
    d = c[c.two_sided & c.edge_pinned_lo & c.edge_pinned_hi & (c.stale_s <= 300)]
    viol = 0; net_pos = 0; curves = 0; best = []
    for (e, mt), g in d.groupby(["event_id", "minute_ts"], sort=False):
        if len(g) < 2:
            continue
        curves += 1
        g = g.sort_values("strike")
        b = g.yes_bid_c.values; a = g.yes_ask_c.values
        # for every pair lo<hi: profit = bid[hi] - ask[lo]
        cb = np.maximum.accumulate(b[::-1])[::-1]     # max bid at strike >= i
        gross = cb[1:] - a[:-1]
        if (gross > 0).any():
            viol += 1
            i = int(np.argmax(gross))
            net = gross[i] - fee_c(a[i]) - fee_c(cb[i + 1])
            best.append((e, mt, float(gross[i]), float(net)))
            if net > 0:
                net_pos += 1
    emit("monotone", key="curves", value=int(curves))
    emit("monotone", key="gross_crossed_curves", value=int(viol))
    emit("monotone", key="net_positive_curves", value=int(net_pos))
    print(f"[monotone] curves={curves} gross-crossed={viol} ({viol/max(curves,1):.4%}) "
          f"net-positive after fees={net_pos}")
    return pd.DataFrame(best, columns=["event_id", "minute_ts", "gross_c", "net_c"])


if __name__ == "__main__":
    x = pd.read_parquet(f"{SCRATCH}/xs15.parquet")
    print(f"xs15: {len(x):,} rows / {x.ticker.nunique()} markets")
    sec_identity(x)
    sec_arb(x, stale_max=None, tag="")
    sec_arb(x, stale_max=60, tag="_fresh60")
    d = sec_relval(x)
    sec_relval_trade(d)
    f = pd.read_parquet(f"{SCRATCH}/fitdev.parquet")
    dd, tab = sec_richcheap(f)
    sec_dev_predicts(dd)
    # converge moved to kb_xsec_an2.py (executable version)
    c = pd.read_parquet(f"{SCRATCH}/curves.parquet")
    sec_monotone(c)
    pd.DataFrame(OUT).to_csv(f"{ROOT}/reports/kb_xsec.csv", index=False)
    print("wrote reports/kb_xsec.csv")

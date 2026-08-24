"""kc-dras: the third cancel-trigger family for the KXBTC15M maker ladder.

Wave-B literature (arXiv 2607.08199, "Volatility in Prediction Markets: A
Structural Approach") fits 880k HOURLY Kalshi observations to a two-channel
conditional variance:

    h^2  =  p(1-p)/tau   +   K * nu(V) * s^2 / 4

a Wright-Fisher deadline-resolution term plus a Glosten-Milgrom order-flow term
in quoted spread s and activity nu(V) ~ sqrt(V). The claim we test on 15-minute
crypto: s^2*sqrt(V) (spread squared x trailing volume) predicts the binary's
OWN subsequent jump magnitude INDEPENDENTLY of the deadline clock -- using only
the market's own book+tape (no spot feed, no external data, no latency).

`findings/cancel-overlay.md` killed two cancel-trigger families for the ladder:
spot-move triggers (60 cells, negative even at 0 latency) and moneyness triggers
(+$3.6/mkt, t=0.17). This is the third, orthogonal family.

Subcommands:
  fit    -- Part 1: reproduce the functional form (predictive regression on
            103k market-minutes, market-clustered SE) + standalone jump-
            prediction skill (decile lift within tau bins, split-half).
  cancel -- Part 2: build the cancel rule, pre-registered grid
            (threshold x lookback x which-side), evaluate on the maker ladder
            exactly as cancel-overlay.md did. Part 3: LIP toxicity-gate value.

Usage: .venv/bin/python research/kc_dras.py [fit|cancel]
Own files only: research/kc_dras.py, findings/kc-dras.md, reports/kc_dras*.csv
Read-only on all corpus/other-study files. No API calls.
"""
import os
import sys

import numpy as np
import pandas as pd

ROOT = "/home/user/quant"
CANDLES = os.path.join(ROOT, "data/kalshi_corpus/candles.parquet")
MARKETS = os.path.join(ROOT, "data/kalshi_corpus/markets.parquet")
TRADES = os.path.join(ROOT, "data/kalshi_corpus/trades.parquet")


# ----------------------------------------------------------------------------
# panel construction from candles (own book+tape only)
# ----------------------------------------------------------------------------
def build_panel():
    """One row per (market, minute t) with regressors measured AT t and the
    realized next-minute jump as target. No look-ahead: every regressor uses
    only data with min_to_close >= current."""
    c = pd.read_parquet(CANDLES, columns=[
        "ticker", "min_to_close", "yes_bid_close", "yes_ask_close",
        "price_close", "volume", "open_interest"])
    c = c[c.min_to_close >= 0].copy()
    c["mid"] = (c.yes_bid_close + c.yes_ask_close) / 2.0
    c["spread"] = c.yes_ask_close - c.yes_bid_close
    # drop rows with a broken book (bid 0 & ask 100 => no market, the -1 bucket)
    c = c[(c.yes_ask_close < 100.0) | (c.yes_bid_close > 0.0)]
    # order within market from open (14) toward close (0)
    c = c.sort_values(["ticker", "min_to_close"],
                      ascending=[True, False]).reset_index(drop=True)
    g = c.groupby("ticker", sort=False)
    c["mid_next"] = g.mid.shift(-1)
    # trailing volume over lookback windows (contracts), inclusive of t
    for L in (1, 2, 3):
        c[f"vL{L}"] = g.volume.transform(
            lambda s: s.rolling(L, min_periods=1).sum())
    c["jump"] = c.mid_next - c.mid          # cents
    c["absjump"] = c.jump.abs()
    c["j2"] = c.jump ** 2
    # regressors (cents units for prices/spread; contracts for volume)
    c["p"] = c.mid / 100.0
    c["pq"] = c.p * (1.0 - c.p)             # moneyness p(1-p) in [0,.25]
    c["tau"] = c.min_to_close.clip(lower=1) # minutes remaining at t (>=1)
    c["dr"] = c.pq / c.tau                  # deadline-resolution term
    # order-flow term s^2*sqrt(V) for each lookback
    for L in (1, 2, 3):
        c[f"as{L}"] = (c.spread ** 2) * np.sqrt(c[f"vL{L}"])
        c[f"sv{L}"] = np.sqrt(c[f"vL{L}"])  # sqrt volume alone
        c[f"vv{L}"] = c[f"vL{L}"]           # linear volume alone
    c["s2"] = c.spread ** 2
    # target defined only where next minute exists
    c = c[c.mid_next.notna()].copy()
    return c


# ----------------------------------------------------------------------------
# OLS with cluster-robust (by ticker) standard errors
# ----------------------------------------------------------------------------
def ols_cluster(y, X, groups):
    """Return beta, cluster-robust SE, t, R^2. X includes intercept col."""
    y = np.asarray(y, float)
    X = np.asarray(X, float)
    n, k = X.shape
    XtX = X.T @ X
    XtX_inv = np.linalg.pinv(XtX)
    beta = XtX_inv @ (X.T @ y)
    resid = y - X @ beta
    # cluster-robust meat
    meat = np.zeros((k, k))
    gidx = pd.Series(np.arange(n)).groupby(np.asarray(groups))
    for _, idx in gidx.indices.items():
        Xg = X[idx]
        ug = resid[idx]
        sg = Xg.T @ ug
        meat += np.outer(sg, sg)
    G = len(gidx.indices)
    dof = G / (G - 1) * (n - 1) / (n - k)
    cov = dof * (XtX_inv @ meat @ XtX_inv)
    se = np.sqrt(np.diag(cov))
    sst = ((y - y.mean()) ** 2).sum()
    r2 = 1.0 - (resid ** 2).sum() / sst
    return beta, se, beta / se, r2, G


def zscore(s):
    return (s - s.mean()) / s.std()


def fit():
    pd.set_option("display.width", 220)
    c = build_panel()
    print(f"panel: {len(c):,} market-minutes, {c.ticker.nunique():,} markets")
    print(f"target |jump| mean {c.absjump.mean():.3f}c, "
          f"jump^2 mean {c.j2.mean():.1f}, spread mean {c.spread.mean():.3f}c "
          f"(=={(c.spread==1).mean()*100:.0f}%@1c, "
          f"<=0.1c {(c.spread<=0.1).mean()*100:.0f}%)")

    rows = []

    # ---- Part 1a: nested predictive regressions for jump^2 ----
    # standardized regressors so betas are comparable; L=1 lookback headline.
    def spec(name, cols, L=None):
        d = c.dropna(subset=cols).copy()
        Xcols = ["_const"] + cols
        d["_const"] = 1.0
        # z-score non-constant regressors and target for standardized betas
        Z = d[cols].apply(zscore)
        Z.insert(0, "_const", 1.0)
        yz = zscore(d.j2)
        beta, se, t, r2, G = ols_cluster(yz, Z.values, d.ticker.values)
        for i, cn in enumerate(Xcols):
            rows.append(dict(section="fit", spec=name, term=cn,
                             beta_std=beta[i], se=se[i], t=t[i],
                             r2=r2, n=len(d), n_mkts=G))
        return r2

    print("\n=== Part 1: predictive regression of next-minute jump^2 "
          "(standardized betas, market-clustered t) ===")
    r2a = spec("M1_DRonly", ["dr"])
    r2b = spec("M2_DR+AS(s2sqrtV)", ["dr", "as1"])
    r2c = spec("M3_DR+sqrtV+s2", ["dr", "sv1", "s2"])
    r2d = spec("M4_DR+sqrtV", ["dr", "sv1"])
    r2e = spec("M5_DR+linV+s2", ["dr", "vv1", "s2"])
    r2f = spec("M6_full", ["dr", "pq", "sv1", "s2", "as1"])
    ft = pd.DataFrame([r for r in rows if r["section"] == "fit"])
    print(ft[["spec", "term", "beta_std", "t", "r2"]].to_string(index=False))
    print(f"\nincremental R^2: DR={r2a:.4f}  +AS={r2b:.4f} "
          f"(dAS={r2b-r2a:+.4f})  DR+sqrtV={r2d:.4f} (dV={r2d-r2a:+.4f})  "
          f"DR+sqrtV+s2={r2c:.4f} (ds2|V={r2c-r2d:+.4f})")

    # ---- raw-unit AS coefficient for the paper's functional form ----
    d = c.dropna(subset=["dr", "as1"]).copy()
    d["_const"] = 1.0
    beta, se, t, r2, G = ols_cluster(
        d.j2.values, d[["_const", "dr", "as1"]].values, d.ticker.values)
    rows.append(dict(section="rawfit", spec="j2~DR+AS", term="AS(s2sqrtV)",
                     beta_std=beta[2], se=se[2], t=t[2], r2=r2, n=len(d),
                     n_mkts=G))
    print(f"\nraw-unit fit j2 = {beta[0]:.2f} + {beta[1]:.4f}*DR "
          f"+ {beta[2]:.3e}*(s^2 sqrtV);  AS t={t[2]:.2f}  (paper: K>0)")

    # ---- lookback sensitivity of the AS coefficient ----
    print("\n=== AS-term lookback sensitivity (standardized, +DR control) ===")
    for L in (1, 2, 3):
        d = c.dropna(subset=["dr", f"as{L}"]).copy()
        Z = d[["dr", f"as{L}"]].apply(zscore)
        Z.insert(0, "_const", 1.0)
        b, se, t, r2, G = ols_cluster(zscore(d.j2), Z.values, d.ticker.values)
        print(f"  L={L}min: AS beta_std={b[2]:+.4f}  t={t[2]:+.2f}  r2={r2:.4f}")
        rows.append(dict(section="lookback", spec=f"L{L}", term="as",
                         beta_std=b[2], se=se[2], t=t[2], r2=r2, n=len(d),
                         n_mkts=G))

    # ---- Part 1b: does the AS term add skill WITHIN tau (deadline held) ----
    # tau fixed effects + p(1-p) control, then AS. If it survives, the signal
    # is orthogonal to the deadline clock (the paper's core claim).
    print("\n=== AS term with tau fixed-effects + moneyness control ===")
    d = c.dropna(subset=["as1"]).copy()
    tau_d = pd.get_dummies(d.tau.astype(int), prefix="tau", drop_first=True) \
        .astype(float)
    base = pd.concat([pd.Series(1.0, index=d.index, name="_const"),
                      zscore(d.pq).rename("pq"), tau_d], axis=1)
    Xa = pd.concat([base, zscore(d[["sv1", "s2", "as1"]])], axis=1)
    b, se, t, r2, G = ols_cluster(zscore(d.j2), Xa.values, d.ticker.values)
    names = list(Xa.columns)
    for nm in ("sv1", "s2", "as1", "pq"):
        i = names.index(nm)
        print(f"  {nm:6s} beta_std={b[i]:+.4f}  t={t[i]:+.2f}")
        rows.append(dict(section="tau_fe", spec="tauFE+pq", term=nm,
                         beta_std=b[i], se=se[i], t=t[i], r2=r2, n=len(d),
                         n_mkts=G))

    # ---- Part 1c: standalone jump-prediction skill (decile lift) ----
    # within tau bins so the deadline clock is held fixed; rank by AS(L=1).
    print("\n=== standalone signal: mean |jump| by AS(s2sqrtV) decile, "
          "WITHIN tau bins ===")
    d = c.dropna(subset=["as1", "absjump"]).copy()
    d["taubin"] = pd.cut(d.tau, [0, 2, 4, 8, 15],
                         labels=["1-2", "3-4", "5-8", "9-14"])
    dec_rows = []
    for tb, g in d.groupby("taubin", observed=True):
        g = g.copy()
        g["dec"] = pd.qcut(g.as1.rank(method="first"), 10,
                           labels=False)
        top = g[g.dec == 9].absjump.mean()
        bot = g[g.dec == 0].absjump.mean()
        med = g.absjump.median()
        # spearman rank corr of AS vs |jump| within the bin
        sp = g[["as1", "absjump"]].corr(method="spearman").iloc[0, 1]
        dec_rows.append(dict(taubin=str(tb), n=len(g),
                             absjump_bot_decile=bot, absjump_top_decile=top,
                             lift=top / bot if bot else np.nan, spearman=sp))
        rows.append(dict(section="decile", spec=str(tb), term="AS_top/bot",
                         beta_std=top / bot if bot else np.nan, se=np.nan,
                         t=sp, r2=np.nan, n=len(g), n_mkts=g.ticker.nunique()))
    print(pd.DataFrame(dec_rows).to_string(index=False))

    # compare with sqrt(V) alone and s^2 alone as the ranker
    print("\n=== ranker comparison (spearman vs |jump|, within tau bins, "
          "volume-weighted mean over bins) ===")
    cmp_rows = []
    for ranker in ("as1", "sv1", "s2", "dr", "vv1"):
        sps = []
        ns = []
        for tb, g in d.groupby("taubin", observed=True):
            sp = g[[ranker, "absjump"]].corr(method="spearman").iloc[0, 1]
            sps.append(sp)
            ns.append(len(g))
        wsp = np.average(sps, weights=ns)
        cmp_rows.append(dict(ranker=ranker, mean_spearman=wsp))
        rows.append(dict(section="ranker", spec=ranker, term="spearman",
                         beta_std=wsp, se=np.nan, t=np.nan, r2=np.nan,
                         n=len(d), n_mkts=d.ticker.nunique()))
    print(pd.DataFrame(cmp_rows).to_string(index=False))

    # ---- Part 1d: split-half stability of the AS standardized coefficient ----
    print("\n=== split-half stability (chronological, AS beta_std +DR) ===")
    order = c.groupby("ticker", sort=False).ngroup()  # chronological-ish
    # use close ordering via ticker sort; robust split by market median date
    mk = pd.read_parquet(MARKETS, columns=["ticker", "close_ts"])
    c2 = c.merge(mk, on="ticker", how="left")
    cut = c2.close_ts.median()
    for half, sel in (("H1_early", c2.close_ts <= cut),
                      ("H2_late", c2.close_ts > cut)):
        d = c2[sel].dropna(subset=["dr", "as1"]).copy()
        Z = d[["dr", "as1"]].apply(zscore)
        Z.insert(0, "_const", 1.0)
        b, se, t, r2, G = ols_cluster(zscore(d.j2), Z.values, d.ticker.values)
        print(f"  {half}: n={len(d):,} mkts={G}  AS beta_std={b[2]:+.4f} "
              f"t={t[2]:+.2f}")
        rows.append(dict(section="splithalf", spec=half, term="as1",
                         beta_std=b[2], se=se[2], t=t[2], r2=r2, n=len(d),
                         n_mkts=G))

    rep = pd.DataFrame(rows)
    rep.to_csv(os.path.join(ROOT, "reports/kc_dras_fit.csv"), index=False)
    print("\nwrote reports/kc_dras_fit.csv")


# ----------------------------------------------------------------------------
# Part 2: cancel rule on the maker ladder (pre-registered grid) + Part 3 gate
# ----------------------------------------------------------------------------
import glob                                                        # noqa: E402
import pyarrow.parquet as pq                                       # noqa: E402

SCRATCH = ("/tmp/claude-1000/-home-user-quant/"
           "54e10503-a72d-40c1-a406-f79320afa684/scratchpad")
DEPTH_F = os.path.join(SCRATCH, "depth_levels.csv")

# ---- pre-registered grid (fixed before any P&L was looked at) ----
LEVELS = list(range(11, 18))        # 11..17c ladder, both sides
S = 1000.0                          # contracts / level / side (base study)
QUANTS = [0.50, 0.70, 0.80, 0.90]  # fire when stat >= this cross-market qtile
LOOKS = [1, 2, 3]                   # trailing-volume lookback (minutes)
SIDES = ["both", "toward"]         # which side to pull
LATENCIES = [0.0, 5.0]             # seconds signal->cancel effective
BOUNDS = [240, 180, 120, 60]       # extension monitoring boundaries (sec_to_close)


def build_triggers():
    """Per-market cancel boundary (sec_to_close) for every pre-registered
    config, computed from candles only (own book+tape). Returns dict
    ticker -> {(sideRule, q, L): {'yes': cancel_sec, 'no': cancel_sec}} where
    cancel_sec is the boundary at which the side is pulled (np.inf = never).
    Latency is applied later at fill time."""
    c = pd.read_parquet(CANDLES, columns=[
        "ticker", "min_to_close", "yes_bid_close", "yes_ask_close", "volume"])
    c = c[c.min_to_close >= 0].copy()
    c["mid"] = (c.yes_bid_close + c.yes_ask_close) / 2.0
    c["spread"] = c.yes_ask_close - c.yes_bid_close
    c = c.sort_values(["ticker", "min_to_close"],
                      ascending=[True, False]).reset_index(drop=True)
    g = c.groupby("ticker", sort=False)
    for L in LOOKS:
        c[f"vL{L}"] = g.volume.transform(
            lambda s: s.rolling(L, min_periods=1).sum())
        c[f"as{L}"] = (c.spread ** 2) * np.sqrt(c[f"vL{L}"])
    c["mid_prev"] = g.mid.shift(1)          # previous minute (higher m_to_c)
    c["midchg"] = c.mid - c.mid_prev        # >0: mid rising (yes -> adverse)
    ext = c[c.min_to_close.isin([4, 3, 2, 1])].copy()
    ext["bsec"] = (ext.min_to_close * 60).astype(int)   # boundary sec_to_close
    # cross-market quantile thresholds per (boundary, L)
    thr = {}
    for L in LOOKS:
        for b in BOUNDS:
            sub = ext[ext.bsec == b][f"as{L}"].dropna()
            for q in QUANTS:
                thr[(L, b, q)] = sub.quantile(q)
    trig = {}
    for tk, gg in ext.groupby("ticker", sort=False):
        gg = gg.sort_values("bsec", ascending=False)   # 240,180,120,60
        rec = {}
        for L in LOOKS:
            for q in QUANTS:
                fired_both = np.inf
                fired_yes = np.inf
                fired_no = np.inf
                for r in gg.itertuples():
                    if not np.isfinite(getattr(r, f"as{L}")):
                        continue
                    hot = getattr(r, f"as{L}") >= thr[(L, r.bsec, q)]
                    if not hot:
                        continue
                    if fired_both == np.inf:
                        fired_both = r.bsec
                    # toward: pull the side the mid is moving toward
                    if fired_yes == np.inf and r.midchg > 0:
                        fired_yes = r.bsec
                    if fired_no == np.inf and r.midchg < 0:
                        fired_no = r.bsec
                rec[("both", q, L)] = {"yes": fired_both, "no": fired_both}
                rec[("toward", q, L)] = {"yes": fired_yes, "no": fired_no}
        trig[tk] = rec
    return trig


def cancel():
    pd.set_option("display.width", 240)
    # depth by level (same input as cancel-overlay.md)
    dd = pd.read_csv(DEPTH_F)
    dpth = dd.groupby("p_c").sz.median().to_dict()
    mk = pd.read_parquet(MARKETS, columns=["ticker", "result", "close_ts"])
    mk = mk[mk.result.isin(["yes", "no"])]
    res = dict(zip(mk.ticker, mk.result))

    print("building triggers from candles...")
    trig = build_triggers()

    cfgs = [(sr, q, L, la) for sr in SIDES for q in QUANTS
            for L in LOOKS for la in LATENCIES]
    cutset = sorted({b - la for b in BOUNDS for la in LATENCIES})  # cancel secs
    base_pnl = {}
    ext_pnl = {c: {} for c in cfgs}
    ext_none = {}                      # rest-to-expiry extension (no gate)
    dec = {c: dict(avoid_loss=0.0, forgone_win=0.0) for c in cfgs}

    pf = pq.ParquetFile(TRADES)
    cols = ["ticker", "yes_price_cents", "count", "taker_side", "sec_to_close"]
    done = 0
    for rg in range(pf.num_row_groups):
        df = pf.read_row_group(rg, columns=cols).to_pandas()
        for tk, g in df.groupby("ticker", sort=False):
            if tk not in res or tk not in trig:
                continue
            yes_won = res[tk] == "yes"
            g = g.sort_values("sec_to_close", ascending=False)  # time order
            sec = g.sec_to_close.values
            yp = g.yes_price_cents.values
            cnt = g["count"].values
            tky = (g.taker_side.values == "yes")
            base_pnl.setdefault(tk, 0.0)
            ext_none.setdefault(tk, 0.0)
            for c in cfgs:
                ext_pnl[c].setdefault(tk, 0.0)
            for sd in ("yes", "no"):
                win = (yes_won if sd == "yes" else not yes_won)
                price = yp if sd == "yes" else (100.0 - yp)
                bought = tky if sd == "yes" else ~tky
                won_i = 1 if win else 0
                for p in LEVELS:
                    below = price < (p - 1)
                    if not below.any():
                        continue
                    i0 = below.argmax()
                    act = np.arange(len(g)) > i0
                    D = dpth.get(p, 1700.0)
                    bucket = act & bought & (price >= p) & (price < p + 1)
                    above = act & (price >= p + 1)
                    inbase = sec > 240
                    inext = (sec <= 240) & (sec > 0)
                    # ---- base window (unchanged; the hard T-4 ladder) ----
                    if (above & inbase).any():
                        f_base = S
                    else:
                        f_base = min(S, cnt[bucket & inbase].sum()
                                     * S / (S + D))
                    base_pnl[tk] += f_base * (p - 100 * won_i)
                    s_rem = S - f_base
                    if s_rem <= 0:
                        continue
                    share = s_rem / (s_rem + D)
                    eb = bucket & inext
                    ex = above & inext
                    if not eb.any() and not ex.any():
                        continue
                    b_sec = sec[eb]
                    b_cnt = cnt[eb]
                    x_sec = sec[ex] if ex.any() else np.array([])

                    def fill(cancel_sec):
                        # prints BEFORE cancel have sec_to_close > cancel_sec
                        if x_sec.size and (x_sec > cancel_sec).any():
                            return s_rem
                        return min(s_rem,
                                   b_cnt[b_sec > cancel_sec].sum() * share)

                    fnc = fill(-1.0)          # rest-to-expiry (no cancel)
                    ext_none[tk] += fnc * (p - 100 * won_i)
                    for c in cfgs:
                        sr, q, L, la = c
                        cb = trig[tk][(sr, q, L)][sd]
                        cs = (cb - la) if np.isfinite(cb) else -1.0
                        f = fill(cs)
                        ext_pnl[c][tk] += f * (p - 100 * won_i)
                        av = fnc - f
                        if av > 0:
                            if win:
                                dec[c]["avoid_loss"] += av * (100 - p)
                            else:
                                dec[c]["forgone_win"] += av * p
        done += df.ticker.nunique()
        if rg % 20 == 0:
            print(f"  rg {rg}/{pf.num_row_groups} (~{done} mkts)", flush=True)

    tickers = sorted(base_pnl)
    bp = pd.Series(base_pnl).reindex(tickers).fillna(0.0)
    en = pd.Series(ext_none).reindex(tickers).fillna(0.0)
    n = len(bp)

    def tstat(x):
        return x.mean() / (x.std() / np.sqrt(len(x))) if x.std() > 0 \
            else np.nan

    print(f"\nsim markets: {n}; base ladder (hard T-4, S={S:.0f}, pro-rata): "
          f"{bp.mean()/100:+.1f} $/mkt, t={tstat(bp):.2f}")
    print(f"no-gate extension (rest to expiry past T-4): "
          f"{en.mean()/100:+.1f} $/mkt, t={tstat(en):.2f}")

    # ---- sweep table (extension pnl vs $0 hard cutoff) ----
    from scipy import stats as _st
    rows = []
    for c in cfgs:
        sr, q, L, la = c
        ep = pd.Series(ext_pnl[c]).reindex(tickers).fillna(0.0)
        t = tstat(ep)
        p_two = 2 * (1 - _st.norm.cdf(abs(t))) if np.isfinite(t) else np.nan
        rows.append(dict(section="sweep", side_rule=sr, quantile=q,
                         lookback=L, latency=la, n_mkts=n,
                         ext_pnl_mkt_usd=ep.mean() / 100, ext_t=t, pval=p_two,
                         avoid_loss_mkt=dec[c]["avoid_loss"] / n / 100,
                         forgone_win_mkt=dec[c]["forgone_win"] / n / 100,
                         total_mkt_usd=(bp + ep).mean() / 100))
    sweep = pd.DataFrame(rows).sort_values("ext_pnl_mkt_usd", ascending=False)
    # Benjamini-Hochberg on the sweep p-values
    pv = sweep.pval.values
    m = len(pv)
    order = np.argsort(pv)
    bh = np.empty(m)
    bh[order] = np.minimum.accumulate(
        (pv[order] * m / (np.arange(m) + 1))[::-1])[::-1]
    sweep["bh_qval"] = np.clip(bh, 0, 1)
    print("\n=== Part 2: cancel-rule sweep (extension P&L $/mkt vs $0 hard "
          "cutoff; 48 pre-registered cells) ===")
    print(sweep[["side_rule", "quantile", "lookback", "latency",
                 "ext_pnl_mkt_usd", "ext_t", "pval", "bh_qval",
                 "avoid_loss_mkt", "forgone_win_mkt"]]
          .head(12).to_string(index=False))
    print("...worst cells:")
    print(sweep[["side_rule", "quantile", "lookback", "latency",
                 "ext_pnl_mkt_usd", "ext_t"]].tail(4).to_string(index=False))
    nsig = (sweep.bh_qval < 0.05).sum()
    npos = (sweep.ext_pnl_mkt_usd > 0).sum()
    print(f"\ncells with positive extension P&L: {npos}/{m}; "
          f"cells surviving BH q<0.05: {nsig}/{m}; "
          f"best cell {sweep.ext_pnl_mkt_usd.max():+.1f} $/mkt "
          f"(t={sweep.iloc[0].ext_t:.2f}, BH q={sweep.iloc[0].bh_qval:.2f})")

    # ---- split-half on the best cell ----
    best = tuple(sweep.iloc[0][["side_rule", "quantile", "lookback",
                                "latency"]])
    bc = (best[0], best[1], int(best[2]), best[3])
    ep = pd.Series(ext_pnl[bc]).reindex(tickers).fillna(0.0)
    cts = mk.set_index("ticker").close_ts.reindex(tickers)
    cut = cts.median()
    h1 = ep[(cts <= cut).values]
    h2 = ep[(cts > cut).values]
    print(f"\nsplit-half of best cell {bc}: "
          f"H1 {h1.mean()/100:+.1f} $/mkt (t={tstat(h1):.2f}); "
          f"H2 {h2.mean()/100:+.1f} $/mkt (t={tstat(h2):.2f})")
    rows.append(dict(section="splithalf", side_rule="best_H1",
                     ext_pnl_mkt_usd=h1.mean()/100, ext_t=tstat(h1), n_mkts=len(h1)))
    rows.append(dict(section="splithalf", side_rule="best_H2",
                     ext_pnl_mkt_usd=h2.mean()/100, ext_t=tstat(h2), n_mkts=len(h2)))

    # ---- base + none summary rows ----
    rows.append(dict(section="base", side_rule="hardT4",
                     ext_pnl_mkt_usd=bp.mean()/100, ext_t=tstat(bp), n_mkts=n))
    rows.append(dict(section="base", side_rule="rest_to_expiry",
                     ext_pnl_mkt_usd=en.mean()/100, ext_t=tstat(en), n_mkts=n))

    # ---- Part 3: LIP toxicity-gate concentration curve (candles only) ----
    gate_rows = lip_gate()
    allrows = rows + gate_rows
    pd.DataFrame(allrows).to_csv(
        os.path.join(ROOT, "reports/kc_dras_cancel.csv"), index=False)
    print("\nwrote reports/kc_dras_cancel.csv")


def lip_gate():
    """Part 3: value of s^2*sqrt(V) as an ADVERSE-SELECTION gate for a two-sided
    LIP quoter. A resting two-sided quote loses ~|next jump| to adverse
    selection when the mid moves against a fill; the subsidy/spread is earned on
    every quiet minute. A useful gate skips the minutes carrying the most
    adverse selection while forgoing the fewest quoting minutes. We compare the
    concentration curve of avoided adverse-selection (sum |jump|) vs forgone
    quoting-minutes for s^2*sqrtV against moneyness, |recent move|, spread, and
    a random gate. LIP needs a two-sided book, which on KXBTC15M exists near the
    money -> restrict to 20<=mid<=80."""
    print("\n=== Part 3: LIP toxicity-gate concentration "
          "(near-ATM 20-80c, gate skips top-q% flagged minutes) ===")
    c = build_panel()
    d = c[(c.mid >= 20) & (c.mid <= 80)].copy()
    g = d.groupby("ticker", sort=False)
    d["lastmove"] = (d.mid - g.mid.shift(1)).abs()
    d = d.dropna(subset=["as1", "absjump", "dr", "lastmove"])
    tot_adv = d.absjump.sum()
    tot_min = len(d)
    out = []
    for ranker, label in [("as1", "s2sqrtV"), ("dr", "moneyness_DR"),
                          ("lastmove", "abs_recent_move"),
                          ("s2", "spread2"), ("_rand", "random")]:
        if ranker == "_rand":
            key = np.random.RandomState(0).rand(len(d))
        else:
            key = d[ranker].values
        order = np.argsort(-key)                 # highest stat first (skip these)
        adv_sorted = d.absjump.values[order]
        cum_adv = np.cumsum(adv_sorted) / tot_adv
        for skip in (0.05, 0.10, 0.20, 0.30):
            k = int(skip * tot_min)
            out.append(dict(section="lip_gate", ranker=label, skip_frac=skip,
                            avoided_advsel_share=cum_adv[k - 1] if k else 0.0))
    gt = pd.DataFrame(out)
    piv = gt.pivot_table(index="ranker", columns="skip_frac",
                         values="avoided_advsel_share")
    print("share of total adverse-selection (sum|next jump|) avoided by "
          "skipping the top-q% flagged minutes:")
    print(piv.round(3).to_string())
    print("(diagonal reference: skipping x% at random avoids ~x%. A useful "
          "gate sits well above the 'random' row.)")
    return out


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "fit":
        fit()
    elif cmd == "cancel":
        cancel()
    else:
        print(__doc__)

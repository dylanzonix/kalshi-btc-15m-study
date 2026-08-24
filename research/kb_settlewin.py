#!/usr/bin/env python
"""
kb-settlewin — the Kalshi BTC settlement window as a distinct phenomenon.

DEFENSIVE / DETECTION study.  We characterise whether BTC behaves anomalously
during the 60-second windows that decide Kalshi KXBTC15M (every :00/:15/:30/:45)
and KXBTCD (every :00), and whether any anomaly scales with the stake at risk or
with moneyness -- the signatures that separate incidental flow from
stake-driven activity.  Nothing here designs or proposes any trading intended to
influence a settlement price.

Stages (run as subcommands):
  binpanel   Binance 1m klines Sep-2024..Aug-2026 -> minute-of-hour seasonality
             panel (the long placebo: the effect must be ABSENT before the
             Kalshi series existed / was liquid).
  sec        btc_1s.parquet -> per-window 1-second realised vol / volume /
             order-flow / reversal, settlement windows vs matched controls.
  stake      merge Kalshi market-level stake (OI, volume) + hourly-ladder stake
             and test the OI interaction.
  money      moneyness interaction at T-60s.
  resid      official-BRTI-vs-offshore-proxy residual vs Kalshi order flow
             (the sharpest manipulation-detection test) + strike-leg placebo.
  hedge      delta/hedging-flow arithmetic.
  report     assemble reports/kb_settlewin.csv

All read-only.  No Kalshi API calls at all (pure corpus work).
"""
import os
import sys
import io
import zipfile
import glob
import numpy as np
import pandas as pd

ROOT = "/home/user/quant"
SCRATCH = "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad"
CORPUS = os.path.join(ROOT, "data/kalshi_corpus")
os.makedirs(SCRATCH, exist_ok=True)

KL_COLS = ["open_time", "open", "high", "low", "close", "volume", "close_time",
           "quote_volume", "count", "taker_buy_volume", "taker_buy_quote_volume", "ignore"]


# ---------------------------------------------------------------- utilities
def cluster_stats(y, groups):
    """mean of y with one-way cluster-robust SE (clusters = groups). Returns
    (mean, se, t, n, n_clusters)."""
    y = np.asarray(y, dtype=float)
    g = np.asarray(groups)
    ok = np.isfinite(y)
    y, g = y[ok], g[ok]
    n = len(y)
    if n < 3:
        return np.nan, np.nan, np.nan, n, 0
    mu = y.mean()
    e = y - mu
    df = pd.DataFrame({"e": e, "g": g})
    s = df.groupby("g")["e"].sum().values
    G = len(s)
    if G < 2:
        return mu, np.nan, np.nan, n, G
    # var(mean) = sum_g (sum_i e_ig)^2 / n^2, with small-G correction
    var = (s ** 2).sum() / (n ** 2) * (G / (G - 1.0))
    se = np.sqrt(var)
    return mu, se, mu / se if se > 0 else np.nan, n, G


def ols_cluster(X, y, groups, names):
    """OLS with cluster-robust (CR1) covariance. X includes intercept column."""
    X = np.asarray(X, float)
    y = np.asarray(y, float)
    g = np.asarray(groups)
    ok = np.isfinite(y) & np.isfinite(X).all(axis=1)
    X, y, g = X[ok], y[ok], g[ok]
    n, k = X.shape
    XtX = X.T @ X
    XtXi = np.linalg.pinv(XtX)
    beta = XtXi @ (X.T @ y)
    e = y - X @ beta
    df = pd.DataFrame(X * e[:, None])
    df["g"] = g
    S = df.groupby("g").sum().values          # G x k
    G = S.shape[0]
    meat = S.T @ S
    cov = XtXi @ meat @ XtXi * (G / (G - 1.0)) * ((n - 1.0) / (n - k))
    se = np.sqrt(np.diag(cov))
    out = pd.DataFrame({"term": names, "beta": beta, "se": se, "t": beta / se})
    out.attrs["n"] = n
    out.attrs["G"] = G
    return out


ROWS = []


def emit(section, **kw):
    ROWS.append(dict(section=section, **kw))


def flush(path):
    df = pd.DataFrame(ROWS)
    df.to_csv(path, index=False)
    print(f"wrote {path}  ({len(df)} rows)")


# ------------------------------------------------------------ stage: binpanel
def load_binance_1m():
    cache = os.path.join(SCRATCH, "bin1m.parquet")
    if os.path.exists(cache):
        return pd.read_parquet(cache)
    frames = []
    files = sorted(glob.glob(os.path.join(ROOT, "data/raw/monthly/klines/BTCUSDT/1m/*.zip")))
    files += sorted(glob.glob(os.path.join(ROOT, "data/raw/daily/klines/BTCUSDT/1m/*.zip")))
    for f in files:
        with zipfile.ZipFile(f) as z:
            name = z.namelist()[0]
            raw = z.read(name)
        head = raw[:20].decode("utf-8", "ignore")
        hdr = 0 if head.startswith("open_time") else None
        d = pd.read_csv(io.BytesIO(raw), header=hdr, names=None if hdr == 0 else KL_COLS)
        d = d[KL_COLS]
        frames.append(d)
    d = pd.concat(frames, ignore_index=True)
    d = d.drop_duplicates("open_time").sort_values("open_time").reset_index(drop=True)
    # open_time is ms
    d["ts"] = pd.to_datetime(d["open_time"], unit="ms", utc=True)
    d.to_parquet(cache, index=False)
    return d


def stage_binpanel():
    d = load_binance_1m()
    print("binance 1m bars:", len(d), d["ts"].min(), "->", d["ts"].max())
    d = d[d["volume"] > 0].copy()
    d["ret"] = np.log(d["close"] / d["open"])
    d["absret_bps"] = np.abs(d["ret"]) * 1e4
    d["rng_bps"] = np.log(d["high"] / d["low"]) * 1e4
    d["qv"] = d["quote_volume"]
    d["cnt"] = d["count"]
    d["ofi"] = 2.0 * d["taker_buy_volume"] / d["volume"] - 1.0
    d["absofi"] = np.abs(d["ofi"])
    d["moh"] = d["ts"].dt.minute
    d["hour"] = d["ts"].dt.hour
    d["day"] = d["ts"].dt.floor("D")
    d["month"] = d["ts"].dt.to_period("M").astype(str)
    d["is_q"] = (d["moh"] % 15 == 14)          # the KXBTC15M settlement minute
    d["is_h"] = (d["moh"] == 59)               # also KXBTCD settlement minute

    metrics = ["rng_bps", "absret_bps", "qv", "cnt", "absofi"]
    # within (day, hour) log-demean -> removes level, vol regime, time-of-day
    for m in metrics:
        x = np.log(d[m].clip(lower=1e-9))
        d["L_" + m] = x - x.groupby([d["day"], d["hour"]]).transform("mean")

    # ---- full minute-of-hour profile, whole sample and by era
    for era_name, sel in [("all", slice(None)),
                          ("2024H2", d["ts"] < "2025-01-01"),
                          ("2025H1", (d["ts"] >= "2025-01-01") & (d["ts"] < "2025-07-01")),
                          ("2025H2", (d["ts"] >= "2025-07-01") & (d["ts"] < "2026-01-01")),
                          ("2026H1", (d["ts"] >= "2026-01-01") & (d["ts"] < "2026-06-01")),
                          ("2026_corpus", d["ts"] >= "2026-06-15")]:
        dd = d if isinstance(sel, slice) else d[sel]
        if len(dd) == 0:
            continue
        for m in metrics:
            prof = dd.groupby("moh")["L_" + m].mean()
            for moh, v in prof.items():
                emit("moh_profile", era=era_name, metric=m, moh=int(moh), value=float(v),
                     n=int((dd["moh"] == moh).sum()))

    # ---- headline contrast: quarter-hour settlement minute vs the 14 others,
    #      day-clustered.  Exclude :59 from the "quarter" set when isolating.
    for era_name, sel in [("all", slice(None)),
                          ("2024H2", d["ts"] < "2025-01-01"),
                          ("2025H1", (d["ts"] >= "2025-01-01") & (d["ts"] < "2025-07-01")),
                          ("2025H2", (d["ts"] >= "2025-07-01") & (d["ts"] < "2026-01-01")),
                          ("2026H1", (d["ts"] >= "2026-01-01") & (d["ts"] < "2026-06-01")),
                          ("2026_corpus", d["ts"] >= "2026-06-15")]:
        dd = d if isinstance(sel, slice) else d[sel]
        if len(dd) == 0:
            continue
        for m in metrics:
            col = "L_" + m
            # contrast 1: minute 14/29/44 (15m settlement, NOT hour boundary) vs rest
            a = dd[dd["moh"].isin([14, 29, 44])]
            b = dd[~dd["moh"].isin([14, 29, 44, 59])]
            diff = a.groupby("day")[col].mean() - b.groupby("day")[col].mean()
            mu, se, t, n, G = cluster_stats(diff.values, diff.index.values)
            emit("contrast", era=era_name, metric=m, which="q15_not_hour_vs_rest",
                 diff_log=mu, se=se, t=t, n_days=G)
            # contrast 2: minute 59 (hour boundary, 15m + hourly ladder) vs rest
            a = dd[dd["moh"] == 59]
            diff = a.groupby("day")[col].mean() - b.groupby("day")[col].mean()
            mu, se, t, n, G = cluster_stats(diff.values, diff.index.values)
            emit("contrast", era=era_name, metric=m, which="min59_vs_rest",
                 diff_log=mu, se=se, t=t, n_days=G)
            # contrast 3: minute 59 vs minutes 14/29/44 (extra hourly stake, same
            # boundary-ness within the venue's grid -- but confounded by the
            # generic hour boundary; reported for completeness)
            a = dd[dd["moh"] == 59]
            b2 = dd[dd["moh"].isin([14, 29, 44])]
            diff = a.groupby("day")[col].mean() - b2.groupby("day")[col].mean()
            mu, se, t, n, G = cluster_stats(diff.values, diff.index.values)
            emit("contrast", era=era_name, metric=m, which="min59_vs_q15",
                 diff_log=mu, se=se, t=t, n_days=G)

    # ---- monthly time series of the q15 effect (does it appear when the
    #      Kalshi series appears?)
    for m in metrics:
        col = "L_" + m
        for mo, dd in d.groupby("month"):
            a = dd[dd["moh"].isin([14, 29, 44])]
            b = dd[~dd["moh"].isin([14, 29, 44, 59])]
            diff = a.groupby("day")[col].mean() - b.groupby("day")[col].mean()
            mu, se, t, n, G = cluster_stats(diff.values, diff.index.values)
            emit("monthly", metric=m, month=mo, diff_log=mu, se=se, t=t, n_days=G)

    flush(os.path.join(SCRATCH, "kb_settlewin_binpanel.csv"))


# ------------------------------------------------------------- shared loaders
def load_markets():
    m = pd.read_parquet(os.path.join(CORPUS, "markets.parquet"))
    m = m[m["source"] == "api_full"].copy()
    m["close_ts"] = m["close_ts"].astype("int64")
    return m


def load_stake():
    """Per 15-min close: the 15m market's stake plus (at :00) the hourly ladder's."""
    m = load_markets()
    lad = pd.read_parquet(os.path.join(CORPUS, "ladders_markets.parquet"))
    lad = lad[lad["series"] == "KXBTCD"]
    ev = lad.groupby("close_ts").agg(lad_oi=("open_interest", "sum"),
                                     lad_vol=("volume", "sum"),
                                     lad_n=("ticker", "size")).reset_index()
    m = m.merge(ev, on="close_ts", how="left")
    m["lad_oi"] = m["lad_oi"].fillna(0.0)
    m["lad_vol"] = m["lad_vol"].fillna(0.0)
    m["stake_oi"] = m["open_interest"] + m["lad_oi"]
    return m


def load_quotes_T60():
    """Kalshi's own quote at exactly T-60s (candle bar with min_to_close == 1)."""
    c = pd.read_parquet(os.path.join(CORPUS, "candles.parquet"),
                        columns=["ticker", "min_to_close", "yes_bid_close",
                                 "yes_ask_close", "price_close", "open_interest", "volume"])
    out = {}
    for mtc, name in [(1, "t60"), (2, "t120"), (5, "t300"), (0, "t0")]:
        s = c[c["min_to_close"] == mtc].set_index("ticker")
        d = pd.DataFrame({
            f"bid_{name}": s["yes_bid_close"], f"ask_{name}": s["yes_ask_close"],
            f"px_{name}": s["price_close"], f"oi_{name}": s["open_interest"]})
        d[f"mid_{name}"] = (d[f"bid_{name}"] + d[f"ask_{name}"]) / 2.0
        out[name] = d
    q = pd.concat(out.values(), axis=1)
    return q.reset_index()


def load_tape_buckets():
    p = os.path.join(SCRATCH, "kb_tape_buckets.parquet")
    t = pd.read_parquet(p)
    w = t.pivot_table(index="ticker", columns="bucket",
                      values=["ct", "net_yes", "vwap_yes_c", "prints"])
    w.columns = [f"{a}_{b}" for a, b in w.columns]
    return w.reset_index()


def load_btc1s():
    s = pd.read_parquet(os.path.join(CORPUS, "btc_1s.parquet"),
                        columns=["sec", "close_ff", "stale_s", "quote_volume", "trades"])
    return s


# ------------------------------------------------------------------ stage sec
def stage_sec():
    """1-second realised vol / volume / reversal in the settlement window vs
    matched control windows, incl. the venue-maintenance placebo."""
    s = load_btc1s()
    base = int(s["sec"].iloc[0])
    n = len(s)
    px = s["close_ff"].to_numpy(float)
    stale = s["stale_s"].to_numpy(float)
    qv = np.nan_to_num(s["quote_volume"].to_numpy(float))
    tr = np.nan_to_num(s["trades"].to_numpy(float))
    lp = np.log(np.where(px > 0, px, np.nan))
    del s

    # cumulative helpers
    cqv = np.concatenate([[0.0], np.nancumsum(qv)])
    ctr = np.concatenate([[0.0], np.nancumsum(tr)])
    d = np.diff(lp, prepend=np.nan)
    d2 = np.nan_to_num(d * d)
    cd2 = np.concatenate([[0.0], np.cumsum(d2)])
    LP0 = 11.0  # de-mean before cumsum to keep float64 cancellation harmless
    clp = np.concatenate([[0.0], np.cumsum(np.nan_to_num(lp - LP0))])
    cok = np.concatenate([[0.0], np.cumsum(np.isfinite(lp).astype(float))])
    cfresh = np.concatenate([[0.0], np.cumsum((stale == 0).astype(float))])

    def win(a, b):
        """metrics over [a,b) in absolute epoch seconds -> dict of arrays"""
        i = np.asarray(a) - base
        j = np.asarray(b) - base
        good = (i >= 0) & (j <= n)
        i = np.clip(i, 0, n)
        j = np.clip(j, 0, n)
        nn = (j - i).astype(float)
        cnt = cok[j] - cok[i]
        return dict(
            rv_bps=np.where(good & (cnt > 0), np.sqrt(np.maximum(cd2[j] - cd2[i], 0)) * 1e4, np.nan),
            qv=np.where(good, cqv[j] - cqv[i], np.nan),
            trades=np.where(good, ctr[j] - ctr[i], np.nan),
            avg=np.where(good & (cnt == nn), (clp[j] - clp[i]) / np.maximum(nn, 1), np.nan),
            fresh=np.where(good, cfresh[j] - cfresh[i], np.nan),
        )

    def point(t):
        i = np.asarray(t) - base
        ok = (i >= 0) & (i < n)
        i = np.clip(i, 0, n - 1)
        return np.where(ok, lp[i] - LP0, np.nan)

    # ---- the boundary grid: every quarter-hour in the corpus span, flagged by
    #      whether a Kalshi 15-min market actually settled on it.
    m = load_stake()
    lo = int(m["close_ts"].min())
    hi = int(m["close_ts"].max())
    grid = np.arange(lo, hi + 1, 900)
    have = set(m["close_ts"].astype(int).tolist())
    g = pd.DataFrame({"T": grid})
    g["has_mkt"] = g["T"].isin(have)
    g["ts"] = pd.to_datetime(g["T"], unit="s", utc=True)
    g["hour"] = g["ts"].dt.hour
    g["dow"] = g["ts"].dt.dayofweek
    g["day"] = g["ts"].dt.floor("D")
    g["moh"] = g["ts"].dt.minute
    g["is_hour"] = g["moh"] == 0
    print("boundaries:", len(g), " with market:", int(g["has_mkt"].sum()),
          " WITHOUT (maintenance/outage):", int((~g["has_mkt"]).sum()))
    for h, sub in g[~g["has_mkt"]].groupby("hour"):
        emit("maint_hours", hour=int(h), n=len(sub), n_thu=int((sub["dow"] == 3).sum()))

    T = g["T"].to_numpy()
    W = win(T - 60, T)                    # the settlement window
    C1 = win(T - 120, T - 60)
    C2 = win(T - 180, T - 120)
    C3 = win(T - 300, T - 240)
    POST = win(T, T + 60)
    PW = win(T - 510, T - 450)            # pseudo-boundary window (minute 7 of qtr)
    PP = win(T - 450, T - 390)            # pseudo-boundary post window
    TR = win(T - 960, T - 60)             # trailing 15 min (ends when the window opens)
    POST5 = win(T, T + 300)

    for k in ["rv_bps", "qv", "trades"]:
        g["TRAIL_" + k] = TR[k]
        g["POST5_" + k] = POST5[k]
    g["TRAIL_fresh"] = TR["fresh"]
    g["p_post5"] = point(T + 300)

    for k in ["rv_bps", "qv", "trades", "fresh"]:
        g["W_" + k] = W[k]
        g["C1_" + k] = C1[k]
        g["C2_" + k] = C2[k]
        g["C3_" + k] = C3[k]
        g["POST_" + k] = POST[k]
        g["PW_" + k] = PW[k]
    g["W_avg"] = W["avg"]; g["PW_avg"] = PW["avg"]
    g["p_start"] = point(T - 60)
    g["p_end"] = point(T)
    g["p_post"] = point(T + 60)
    g["pw_start"] = point(T - 510)
    g["pw_end"] = point(T - 450)
    g["pw_post"] = point(T - 390)

    # data-quality gate: Bybit must actually be printing around the window
    g["ok"] = (g["W_fresh"] >= 20) & (g["C1_fresh"] >= 20) & (g["POST_fresh"] >= 20) \
        & np.isfinite(g["W_avg"]) & np.isfinite(g["p_start"]) & np.isfinite(g["p_post"])
    g["ok_pw"] = (g["PW_fresh"] >= 20) & np.isfinite(g["PW_avg"]) & np.isfinite(g["pw_start"]) \
        & np.isfinite(g["pw_post"])
    print("usable boundaries:", int(g["ok"].sum()), " pseudo:", int(g["ok_pw"].sum()))

    # ---------- ratio metrics (window vs its own adjacent control)
    for k in ["rv_bps", "qv", "trades"]:
        g["lr_" + k] = np.log((g["W_" + k] + 1e-9) / (g["C1_" + k] + 1e-9))
        g["lr2_" + k] = np.log((g["W_" + k] + 1e-9) / ((g["C1_" + k] + g["C2_" + k]) / 2 + 1e-9))
        g["lrpw_" + k] = np.log((g["PW_" + k] + 1e-9) / (g["C3_" + k] + 1e-9))

    gg = g[g["ok"]].copy()

    # ---------- headline: settlement window vs adjacent minute, split by whether
    #            a Kalshi market was actually settling on that boundary
    for k in ["rv_bps", "qv", "trades"]:
        for lab, sub in [("has_mkt", gg[gg["has_mkt"]]), ("no_mkt", gg[~gg["has_mkt"]])]:
            mu, se, t, nn, G = cluster_stats(sub["lr_" + k], sub["day"])
            emit("win_vs_adj", metric=k, group=lab, mean_log=mu, se=se, t=t, n=nn, n_days=G)
        # matched DiD: treated = boundaries with a market, control = maintenance
        # boundaries, matched on hour-of-day (only hours where both exist).
        hrs = sorted(set(gg.loc[~gg["has_mkt"], "hour"]))
        sub = gg[gg["hour"].isin(hrs)]
        a = sub[sub["has_mkt"]].groupby("hour")["lr_" + k].mean()
        b = sub[~sub["has_mkt"]].groupby("hour")["lr_" + k].mean()
        emit("win_vs_adj_did", metric=k, hours=str(hrs),
             treated=float(a.mean()), control=float(b.mean()),
             did=float((a - b).mean()), n_ctrl=int((~sub["has_mkt"]).sum()))

    # ---------- reversal test (analytic null slope = +0.5 for a random walk)
    def reversal(sub, pre, avg, post, tag, extra=None):
        push = (sub[avg] - sub[pre]) * 1e4
        nxt = (sub[post] - sub[avg]) * 1e4
        ok = np.isfinite(push) & np.isfinite(nxt)
        push, nxt = push[ok], nxt[ok]
        days = sub["day"][ok]
        X = np.column_stack([np.ones(len(push)), push])
        r = ols_cluster(X, nxt, days, ["const", "push"])
        emit("reversal", which=tag, slope=float(r["beta"][1]), se=float(r["se"][1]),
             t=float(r["t"][1]), t_vs_half=float((r["beta"][1] - 0.5) / r["se"][1]),
             n=r.attrs["n"], n_days=r.attrs["G"], **(extra or {}))

    reversal(gg[gg["has_mkt"]], "p_start", "W_avg", "p_post", "settlement_has_mkt")
    reversal(gg[~gg["has_mkt"]], "p_start", "W_avg", "p_post", "settlement_no_mkt")
    pw = g[g["ok_pw"]]
    reversal(pw, "pw_start", "PW_avg", "pw_post", "pseudo_boundary_T-450")

    gg.to_parquet(os.path.join(SCRATCH, "kb_sec_boundaries.parquet"), index=False)
    g.to_parquet(os.path.join(SCRATCH, "kb_sec_grid.parquet"), index=False)
    flush(os.path.join(SCRATCH, "kb_settlewin_sec.csv"))


# ------------------------------------------------------------------ stage mkt
def build_panel():
    cache = os.path.join(SCRATCH, "kb_panel.parquet")
    if os.path.exists(cache):
        return pd.read_parquet(cache)
    m = load_stake()
    q = load_quotes_T60()
    tb = load_tape_buckets()
    bas = pd.read_parquet(os.path.join(CORPUS, "basis.parquet"))
    keep = ["ticker", "official_settle", "official_strike", "official_move_bps",
            "bybit_perp__avg60_ff__settle", "bybit_perp__avg60_ff__strike",
            "bybit_perp__avg60_ff__basis_bps", "bybit_perp__avg60_ff__move_bps",
            "bybit_perp__avg60_ff__dbasis_bps", "bybit_perp__avg60_ff__nobs_settle"]
    bas = bas[keep]
    g = pd.read_parquet(os.path.join(SCRATCH, "kb_sec_grid.parquet"))
    g = g.rename(columns={"T": "close_ts"})

    p = (m.merge(q, on="ticker", how="left")
           .merge(tb, on="ticker", how="left")
           .merge(bas, on="ticker", how="left")
           .merge(g.drop(columns=["has_mkt", "ts"]), on="close_ts", how="left"))
    p = p.sort_values("close_ts").reset_index(drop=True)

    # ---- causal de-biasing of the level basis (trailing median, 4 prior markets)
    lvl = p["bybit_perp__avg60_ff__basis_bps"]
    trail = lvl.shift(1).rolling(4, min_periods=3).median()
    # only usable when the 4 prior markets are contiguous (no maintenance gap)
    contig = p["close_ts"].diff(4) == 3600
    p["lvl_bps"] = lvl
    p["trail_lvl_bps"] = np.where(contig, trail, np.nan)
    # push_off > 0  <=>  the official print sits ABOVE the offshore consensus
    p["push_off_bps"] = -(p["lvl_bps"] - p["trail_lvl_bps"])
    # differenced version (uses this market's own strike leg)
    p["push_diff_bps"] = -p["bybit_perp__avg60_ff__dbasis_bps"]

    # ---- underlying-side push and reversal, from the 1s tape
    p["push_1s_bps"] = (p["W_avg"] - p["p_start"]) * 1e4
    p["post_1s_bps"] = (p["p_post"] - p["W_avg"]) * 1e4
    p["post5_1s_bps"] = (p["p_post5"] - p["W_avg"]) * 1e4
    p["trail_rv_bps"] = p["TRAIL_rv_bps"]
    p["lr_rv"] = np.log((p["W_rv_bps"] + 1e-9) / (p["C1_rv_bps"] + 1e-9))
    p["lr_qv"] = np.log((p["W_qv"] + 1e-9) / (p["C1_qv"] + 1e-9))
    p["lr_trades"] = np.log((p["W_trades"] + 1e-9) / (p["C1_trades"] + 1e-9))
    # window rv scaled by the market's own trailing 15-min vol (per-minute)
    p["rv_ratio"] = p["W_rv_bps"] / (p["trail_rv_bps"] / np.sqrt(15.0) + 1e-9)

    # ---- Kalshi flow
    for a, b in [("b0_60", "w"), ("b60_120", "p1"), ("b120_300", "p2"),
                 ("b300_600", "p3"), ("b600_900", "p4")]:
        p["ct_" + b] = p.get("ct_" + a)
        p["net_" + b] = p.get("net_yes_" + a)
    p["ct_pre"] = p["ct_p1"].fillna(0) + p["ct_p2"].fillna(0)
    p["net_pre"] = p["net_p1"].fillna(0) + p["net_p2"].fillna(0)
    p["imb_pre"] = p["net_pre"] / p["ct_pre"].replace(0, np.nan)     # 60-300 s pre-close
    p["imb_w"] = p["net_w"] / p["ct_w"].replace(0, np.nan)           # inside the window
    p["ct_all"] = p[["ct_w", "ct_p1", "ct_p2", "ct_p3", "ct_p4"]].fillna(0).sum(axis=1)
    p["net_all"] = p[["net_w", "net_p1", "net_p2", "net_p3", "net_p4"]].fillna(0).sum(axis=1)
    p["imb_all"] = p["net_all"] / p["ct_all"].replace(0, np.nan)

    # ---- moneyness at T-60 (the venue's own quote: no proxy, no look-ahead)
    p["mid60"] = p["mid_t60"] / 100.0
    p["atm60"] = np.abs(p["mid60"] - 0.5)
    p["ts"] = pd.to_datetime(p["close_ts"], unit="s", utc=True)
    p["day"] = p["ts"].dt.floor("D")
    p["hour"] = p["ts"].dt.hour
    p["moh"] = p["ts"].dt.minute
    p["yes"] = (p["result"] == "yes").astype(float)
    p["log_oi"] = np.log(p["open_interest"].clip(lower=1))
    p["log_stake"] = np.log(p["stake_oi"].clip(lower=1))
    p.to_parquet(cache, index=False)
    return p


def stage_mkt():
    p = build_panel()
    print("panel:", p.shape, " push_off non-null:", int(p["push_off_bps"].notna().sum()))

    # data gates
    base = p[(p["W_fresh"] >= 20) & (p["volume"] > 0)].copy()
    g_off = base[base["push_off_bps"].notna() & base["mid60"].notna()].copy()
    print("gated:", len(base), "off-residual sample:", len(g_off))

    # ---------------- 1. is the window anomalous, conditional on moneyness? -----
    #   moneyness measured by Kalshi's own mid at T-60 (a coin-flip market is the
    #   only one a small push could flip).
    edges = [0.0, 0.05, 0.10, 0.20, 0.30, 0.40, 0.50]
    base["atm_bin"] = pd.cut(base["atm60"], edges, include_lowest=True)
    for met in ["lr_rv", "lr_qv", "lr_trades", "rv_ratio"]:
        for b, sub in base.groupby("atm_bin", observed=True):
            mu, se, t, n, G = cluster_stats(sub[met], sub["day"])
            emit("moneyness", metric=met, atm_bin=str(b), mean=mu, se=se, t=t, n=n, n_days=G)
        # contrast: near-the-money (|mid-.5|<=.10) vs deep (>0.40)
        a = base[base["atm60"] <= 0.10]
        c = base[base["atm60"] > 0.40]
        da = a.groupby("day")[met].mean()
        dc = c.groupby("day")[met].mean()
        j = pd.concat([da, dc], axis=1, keys=["a", "c"]).dropna()
        mu, se, t, n, G = cluster_stats(j["a"] - j["c"], j.index)
        emit("moneyness", metric=met, atm_bin="ATM_minus_DEEP", mean=mu, se=se, t=t,
             n=n, n_days=G)

    # ---------------- 2. does the anomaly scale with the stake? -----------------
    for met in ["lr_rv", "lr_qv", "lr_trades", "rv_ratio"]:
        sub = base.dropna(subset=[met, "log_stake", "trail_rv_bps"])
        X = np.column_stack([np.ones(len(sub)),
                             sub["log_stake"] - sub["log_stake"].mean(),
                             np.log(sub["trail_rv_bps"].clip(lower=1e-6))])
        r = ols_cluster(X, sub[met], sub["day"], ["const", "log_stake", "log_trail_rv"])
        emit("stake", metric=met, term="log_stake", beta=float(r["beta"][1]),
             se=float(r["se"][1]), t=float(r["t"][1]), n=r.attrs["n"], n_days=r.attrs["G"])
        # WITHIN the :00 boundaries only -- the hourly ladder adds 0.06-2.8 M
        # contracts of stake on the identical print, and the hour-boundary
        # confound is held fixed by construction.
        s0 = sub[sub["moh"] == 0]
        X = np.column_stack([np.ones(len(s0)),
                             np.log(s0["lad_oi"].clip(lower=1)) - np.log(s0["lad_oi"].clip(lower=1)).mean(),
                             np.log(s0["trail_rv_bps"].clip(lower=1e-6))])
        r = ols_cluster(X, s0[met], s0["day"], ["const", "log_lad_oi", "log_trail_rv"])
        emit("stake", metric=met, term="log_lad_oi_at_hour", beta=float(r["beta"][1]),
             se=float(r["se"][1]), t=float(r["t"][1]), n=r.attrs["n"], n_days=r.attrs["G"])
        # triple interaction: stake x near-the-money
        sub2 = sub.dropna(subset=["atm60"])
        nt = (sub2["atm60"] <= 0.10).astype(float)
        ls = sub2["log_stake"] - sub2["log_stake"].mean()
        X = np.column_stack([np.ones(len(sub2)), ls, nt, ls * nt,
                             np.log(sub2["trail_rv_bps"].clip(lower=1e-6))])
        r = ols_cluster(X, sub2[met], sub2["day"],
                        ["const", "log_stake", "near_atm", "stake_x_atm", "log_trail_rv"])
        emit("stake", metric=met, term="stake_x_nearATM", beta=float(r["beta"][3]),
             se=float(r["se"][3]), t=float(r["t"][3]), n=r.attrs["n"], n_days=r.attrs["G"])

    # ---------------- 3. official-vs-offshore residual ---------------------------
    #   push_off > 0  <=>  the official BRTI print printed ABOVE what the offshore
    #   tape implies.  A push confined to BRTI's US constituent venues shows up
    #   here and nowhere else.
    for met in ["push_off_bps", "push_diff_bps", "push_1s_bps"]:
        s = g_off.dropna(subset=[met])
        mu, se, t, n, G = cluster_stats(np.abs(s[met]), s["day"])
        emit("resid_level", metric=met, stat="mean_abs", mean=mu, se=se, t=t, n=n, n_days=G)
        mu, se, t, n, G = cluster_stats(s[met], s["day"])
        emit("resid_level", metric=met, stat="mean", mean=mu, se=se, t=t, n=n, n_days=G)
        emit("resid_level", metric=met, stat="std", mean=float(s[met].std()), n=len(s))
        emit("resid_level", metric=met, stat="kurtosis", mean=float(s[met].kurtosis()), n=len(s))
        # by moneyness
        for b, sub in s.groupby(pd.cut(s["atm60"], edges, include_lowest=True), observed=True):
            mu, se, t, nn, G = cluster_stats(np.abs(sub[met]), sub["day"])
            emit("resid_money", metric=met, atm_bin=str(b), mean_abs=mu, se=se, t=t,
                 n=nn, n_days=G)
        # by stake quintile
        s = s.copy()
        s["stq"] = pd.qcut(s["stake_oi"], 5, labels=False, duplicates="drop")
        for b, sub in s.groupby("stq"):
            mu, se, t, nn, G = cluster_stats(np.abs(sub[met]), sub["day"])
            emit("resid_stake", metric=met, stake_q=int(b), mean_abs=mu, se=se, t=t,
                 n=nn, n_days=G, median_stake=float(sub["stake_oi"].median()))

    # ---------------- 4. does Kalshi flow LEAD the residual? --------------------
    #   Pre-window flow (60-300 s before close) cannot be reacting to a window
    #   that has not opened.  In-window flow can.  The contrast identifies
    #   "someone pushed" against "someone was watching the index".
    tests = [
        ("push_off_bps", "imb_pre", "pre-window flow -> official-vs-offshore residual"),
        ("push_off_bps", "imb_w", "in-window flow -> official-vs-offshore residual"),
        ("push_off_bps", "imb_all", "whole-market flow -> residual"),
        ("push_1s_bps", "imb_pre", "pre-window flow -> offshore window push"),
        ("push_1s_bps", "imb_w", "in-window flow -> offshore window push"),
        ("push_diff_bps", "imb_pre", "pre-window flow -> differenced residual"),
    ]
    for yv, xv, desc in tests:
        s = g_off.dropna(subset=[yv, xv, "trail_rv_bps"])
        X = np.column_stack([np.ones(len(s)), s[xv],
                             np.log(s["trail_rv_bps"].clip(lower=1e-6))])
        r = ols_cluster(X, s[yv], s["day"], ["const", xv, "log_trail_rv"])
        emit("flow_lead", y=yv, x=xv, desc=desc, beta=float(r["beta"][1]),
             se=float(r["se"][1]), t=float(r["t"][1]), n=r.attrs["n"], n_days=r.attrs["G"])
        # near-the-money interaction
        nt = (s["atm60"] <= 0.10).astype(float)
        X = np.column_stack([np.ones(len(s)), s[xv], nt, s[xv] * nt,
                             np.log(s["trail_rv_bps"].clip(lower=1e-6))])
        r = ols_cluster(X, s[yv], s["day"], ["const", xv, "near", "x_near", "ltv"])
        emit("flow_lead", y=yv, x=xv + "_x_nearATM", desc=desc + " [x near-ATM]",
             beta=float(r["beta"][3]), se=float(r["se"][3]), t=float(r["t"][3]),
             n=r.attrs["n"], n_days=r.attrs["G"])

    # placebos: this market's pre-window flow vs the NEXT market's residual and
    # vs its own (already-closed) strike-leg residual
    q = g_off.copy().sort_values("close_ts")
    q["push_off_next"] = q["push_off_bps"].shift(-1).where(q["close_ts"].diff(-1) == -900)
    q["push_off_prev"] = q["push_off_bps"].shift(1).where(q["close_ts"].diff(1) == 900)
    for yv, tag in [("push_off_next", "placebo_next_market"),
                    ("push_off_prev", "placebo_previous_window")]:
        s = q.dropna(subset=[yv, "imb_pre", "trail_rv_bps"])
        X = np.column_stack([np.ones(len(s)), s["imb_pre"],
                             np.log(s["trail_rv_bps"].clip(lower=1e-6))])
        r = ols_cluster(X, s[yv], s["day"], ["const", "imb_pre", "ltv"])
        emit("flow_lead", y=yv, x="imb_pre", desc=tag, beta=float(r["beta"][1]),
             se=float(r["se"][1]), t=float(r["t"][1]), n=r.attrs["n"], n_days=r.attrs["G"])

    # ---------------- 5. excess outcome flips vs the Gaussian noise model -------
    #   k-basis: proxy calls the settlement right 97.8 % of the time and the whole
    #   error is Gaussian with sigma_d = 0.74 bps.  Systematic pushing near the
    #   money would show as EXCESS flips concentrated in high-stake markets.
    s = base.dropna(subset=["bybit_perp__avg60_ff__dbasis_bps", "official_move_bps"])
    proxy_move = s["official_move_bps"] + s["bybit_perp__avg60_ff__dbasis_bps"]
    s = s.assign(proxy_yes=(proxy_move >= 0).astype(float),
                 mv=s["official_move_bps"].abs())
    s["wrong"] = (s["proxy_yes"] != s["yes"]).astype(float)
    sd = float(s["bybit_perp__avg60_ff__dbasis_bps"].std())
    from math import erf, sqrt
    phi = np.vectorize(lambda z: 0.5 * (1 + erf(z / sqrt(2))))
    s["pred_wrong"] = 1 - phi(s["mv"] / sd)
    for b, sub in s.groupby(pd.qcut(s["stake_oi"], 5, labels=False, duplicates="drop")):
        emit("flips", stake_q=int(b), n=len(sub), wrong=float(sub["wrong"].mean()),
             pred_wrong=float(sub["pred_wrong"].mean()),
             excess=float(sub["wrong"].mean() - sub["pred_wrong"].mean()),
             median_stake=float(sub["stake_oi"].median()))
    for b, sub in s.groupby(pd.cut(s["mv"], [0, .5, 1, 2, 3, 5, 1e9], include_lowest=True),
                            observed=True):
        emit("flips", move_bin=str(b), n=len(sub), wrong=float(sub["wrong"].mean()),
             pred_wrong=float(sub["pred_wrong"].mean()),
             excess=float(sub["wrong"].mean() - sub["pred_wrong"].mean()))
    # directional: does the official print flip TOWARD the aggressive Kalshi side
    # more often than away?
    s2 = s.dropna(subset=["imb_pre"])
    flips = s2[s2["wrong"] == 1].copy()
    flips["toward"] = ((flips["yes"] == 1) & (flips["imb_pre"] > 0)) | \
                      ((flips["yes"] == 0) & (flips["imb_pre"] < 0))
    mu, se, t, n, G = cluster_stats(flips["toward"].astype(float) - 0.5, flips["day"])
    emit("flips", stat="flip_toward_preflow_minus_half", mean=mu, se=se, t=t, n=n, n_days=G)
    allm = s2.copy()
    allm["toward"] = ((allm["yes"] == 1) & (allm["imb_pre"] > 0)) | \
                     ((allm["yes"] == 0) & (allm["imb_pre"] < 0))
    mu, se, t, n, G = cluster_stats(allm["toward"].astype(float) - 0.5, allm["day"])
    emit("flips", stat="outcome_toward_preflow_minus_half(all)", mean=mu, se=se, t=t,
         n=n, n_days=G)

    # ---------------- 6. reversal, conditioned -----------------------------------
    for tag, sub in [("all", base),
                     ("nearATM", base[base["atm60"] <= 0.10]),
                     ("deep", base[base["atm60"] > 0.40]),
                     ("stake_hi", base[base["stake_oi"] > base["stake_oi"].quantile(.8)]),
                     ("stake_lo", base[base["stake_oi"] < base["stake_oi"].quantile(.2)])]:
        s = sub.dropna(subset=["push_1s_bps", "post_1s_bps"])
        X = np.column_stack([np.ones(len(s)), s["push_1s_bps"]])
        r = ols_cluster(X, s["post_1s_bps"], s["day"], ["const", "push"])
        emit("reversal_cond", group=tag, horizon="60s", slope=float(r["beta"][1]),
             se=float(r["se"][1]), t_vs_half=float((r["beta"][1] - 0.5) / r["se"][1]),
             n=r.attrs["n"], n_days=r.attrs["G"])
        s = sub.dropna(subset=["push_1s_bps", "post5_1s_bps"])
        X = np.column_stack([np.ones(len(s)), s["push_1s_bps"]])
        r = ols_cluster(X, s["post5_1s_bps"], s["day"], ["const", "push"])
        emit("reversal_cond", group=tag, horizon="300s", slope=float(r["beta"][1]),
             se=float(r["se"][1]), t_vs_half=float((r["beta"][1] - 0.5) / r["se"][1]),
             n=r.attrs["n"], n_days=r.attrs["G"])

    flush(os.path.join(SCRATCH, "kb_settlewin_mkt.csv"))


# ----------------------------------------------------------------- stage mkt2
def ladder_flip_stake():
    """For hourly (:00) expiries: the ladder's OI and the part of it that is
    genuinely IN PLAY at T-60s (sum of OI_k * p_k(1-p_k) from the T-60 quote
    curve).  Uses only quotes observable at T-60 -- no look-ahead."""
    s = pd.read_parquet(os.path.join(CORPUS, "ladder_snapshots.parquet"),
                        columns=["event_id", "close_ts", "tte_s", "strike", "yes_bid_c",
                                 "yes_ask_c", "mid_c", "two_sided", "open_interest"])
    s = s[s["tte_s"] == 60].copy()
    s["p"] = np.where(s["two_sided"], s["mid_c"] / 100.0,
                      np.where(s["yes_bid_c"] >= 99, 1.0,
                               np.where(s["yes_ask_c"] <= 1, 0.0, np.nan)))
    s["oi"] = s["open_interest"].fillna(0.0)
    s["flip"] = s["oi"] * s["p"] * (1 - s["p"])
    out = s.groupby("close_ts").agg(lad_oi60=("oi", "sum"),
                                    lad_flip60=("flip", "sum"),
                                    lad_ns=("strike", "size")).reset_index()
    return out


def stage_mkt2():
    p = build_panel()
    p["pq"] = p["mid60"] * (1 - p["mid60"])          # continuous "in play" measure
    # 4-minute trend into the close, observable at T-60 (offshore tape, past only)
    s = load_btc1s()
    base = int(s["sec"].iloc[0]); n = len(s)
    lp = np.log(s["close_ff"].to_numpy(float)) - 11.0
    def pt(t):
        i = np.asarray(t) - base
        ok = (i >= 0) & (i < n)
        return np.where(ok, lp[np.clip(i, 0, n - 1)], np.nan)
    T = p["close_ts"].to_numpy()
    p["trend_bps"] = (pt(T - 60) - pt(T - 300)) * 1e4
    del s, lp

    base_df = p[(p["W_fresh"] >= 20) & (p["volume"] > 0)].copy()
    lf = ladder_flip_stake()
    base_df = base_df.merge(lf, on="close_ts", how="left")
    h0 = base_df[base_df["moh"] == 0].copy()
    hq = base_df[base_df["moh"] != 0].copy()
    print("base", len(base_df), "hour-boundaries", len(h0), "with ladder T-60 curve",
          int(h0["lad_flip60"].notna().sum()), "quarter-boundaries", len(hq))

    METS = ["lr_rv", "lr_qv", "lr_trades", "rv_ratio", "abs_push_off", "abs_push_1s"]
    for df in (base_df, h0, hq):
        df["abs_push_off"] = df["push_off_bps"].abs()
        df["abs_push_1s"] = df["push_1s_bps"].abs()

    def reg(df, met, terms, label, idx=1):
        cols = ["log_trail_rv"] + [t for t in terms]
        d = df.dropna(subset=[met, "trail_rv_bps"] + terms)
        if len(d) < 50:
            emit("stake2", metric=met, term=label, n=len(d))
            return
        X = [np.ones(len(d)), np.log(d["trail_rv_bps"].clip(lower=1e-6))]
        for t in terms:
            v = d[t].astype(float)
            X.append((v - v.mean()) / (v.std() + 1e-12))
        r = ols_cluster(np.column_stack(X), d[met], d["day"],
                        ["const", "log_trail_rv"] + terms)
        emit("stake2", metric=met, term=label, beta=float(r["beta"][1 + idx]),
             se=float(r["se"][1 + idx]), t=float(r["t"][1 + idx]),
             n=r.attrs["n"], n_days=r.attrs["G"])

    # ---- 1. stake, cleanly identified INSIDE each boundary type -------------
    for met in METS:
        # (a) whole sample, confounded by the :00 hour boundary  [reference]
        reg(base_df, met, ["log_stake"], "log_stake_ALL_confounded")
        # (b) quarter-hour boundaries only (:15/:30/:45): 15-min OI varies 6x
        reg(hq, met, ["log_oi"], "log_oi_within_q15")
        # (c) hour boundaries only: the hourly ladder adds 0.06-2.8M contracts
        reg(h0, met, ["log_oi"], "log_oi_within_hour")
        h0b = h0.copy(); h0b["log_lad"] = np.log(h0b["lad_oi"].clip(lower=1))
        reg(h0b, met, ["log_lad"], "log_ladderOI_within_hour")
        # (d) hour boundaries with a T-60 ladder curve: OI genuinely IN PLAY
        h0c = h0.dropna(subset=["lad_flip60"]).copy()
        h0c["log_flip"] = np.log(h0c["lad_flip60"].clip(lower=1))
        reg(h0c, met, ["log_flip"], "log_ladder_FLIPPABLE_within_hour")
        # (e) moneyness, continuous, both boundary types
        reg(base_df, met, ["pq"], "pq_inplay_ALL")
        reg(hq, met, ["pq"], "pq_inplay_within_q15")
        # (f) the interaction the angle asks for: stake x in-play
        d = base_df.dropna(subset=["pq", "log_stake"]).copy()
        d["x"] = ((d["log_stake"] - d["log_stake"].mean()) / d["log_stake"].std()) * \
                 ((d["pq"] - d["pq"].mean()) / d["pq"].std())
        reg(d, met, ["log_stake", "pq", "x"], "stake_x_pq_interaction", idx=3)

    # ---- 2. boundary-type profile ------------------------------------------
    for met in METS:
        for moh, sub in base_df.groupby("moh"):
            mu, se, t, nn, G = cluster_stats(sub[met], sub["day"])
            emit("boundary_type", metric=met, moh=int(moh), mean=mu, se=se, t=t,
                 n=nn, n_days=G)

    # ---- 3. venue-maintenance DiD (2x2: Thursday x maintenance hours) -------
    gg = pd.read_parquet(os.path.join(SCRATCH, "kb_sec_grid.parquet"))
    gg = gg[gg["ok"]].copy()
    gg["thu"] = (gg["dow"] == 3).astype(float)
    maint_hours = [6, 7, 8, 9]
    gg["mh"] = gg["hour"].isin(maint_hours).astype(float)
    for k in ["rv_bps", "qv", "trades"]:
        y = "lr_" + k
        d = gg.dropna(subset=[y])
        X = np.column_stack([np.ones(len(d)), d["thu"], d["mh"], d["thu"] * d["mh"]])
        r = ols_cluster(X, d[y], d["day"], ["const", "thu", "maint_hours", "DiD"])
        emit("maint_did", metric=k, beta=float(r["beta"][3]), se=float(r["se"][3]),
             t=float(r["t"][3]), n=r.attrs["n"], n_days=r.attrs["G"],
             n_treated=int(((d["thu"] == 1) & (d["mh"] == 1)).sum()),
             n_no_market=int((~d["has_mkt"]).sum()))
        # direct contrast inside the maintenance hours: market vs no market
        d2 = d[d["mh"] == 1]
        X = np.column_stack([np.ones(len(d2)), (~d2["has_mkt"]).astype(float)])
        r = ols_cluster(X, d2[y], d2["day"], ["const", "no_market"])
        emit("maint_did", metric=k, term="no_market_within_maint_hours",
             beta=float(r["beta"][1]), se=float(r["se"][1]), t=float(r["t"][1]),
             n=r.attrs["n"], n_days=r.attrs["G"])

    # ---- 4. flow -> residual, standardized, with a trend control ------------
    d = base_df.dropna(subset=["push_off_bps", "imb_pre", "imb_w", "trail_rv_bps",
                               "trend_bps"]).copy()
    for xv in ["imb_pre", "imb_w", "imb_all"]:
        dd = d.dropna(subset=[xv])
        z = (dd[xv] - dd[xv].mean()) / dd[xv].std()
        for yv in ["push_off_bps", "push_diff_bps", "push_1s_bps"]:
            X = np.column_stack([np.ones(len(dd)), z,
                                 np.log(dd["trail_rv_bps"].clip(lower=1e-6)),
                                 dd["trend_bps"]])
            r = ols_cluster(X, dd[yv], dd["day"], ["const", xv, "ltv", "trend"])
            emit("flow2", y=yv, x=xv, beta_per_sd=float(r["beta"][1]),
                 se=float(r["se"][1]), t=float(r["t"][1]), n=r.attrs["n"],
                 n_days=r.attrs["G"])
    # extreme-flow subset: the "someone took a big directional position" set
    for q in [0.05, 0.10]:
        lo, hi = d["imb_pre"].quantile(q), d["imb_pre"].quantile(1 - q)
        ext = d[(d["imb_pre"] <= lo) | (d["imb_pre"] >= hi)].copy()
        ext["sgn"] = np.sign(ext["imb_pre"])
        mu, se, t, nn, G = cluster_stats(ext["sgn"] * ext["push_off_bps"], ext["day"])
        emit("flow2", y="push_off_bps", x=f"sign(imb_pre) tail {int(q*100)}%",
             beta_per_sd=mu, se=se, t=t, n=nn, n_days=G)
        mu, se, t, nn, G = cluster_stats(ext["sgn"] * ext["push_1s_bps"], ext["day"])
        emit("flow2", y="push_1s_bps", x=f"sign(imb_pre) tail {int(q*100)}%",
             beta_per_sd=mu, se=se, t=t, n=nn, n_days=G)

    # ---- 5. paired directional test: does the OFFICIAL print align with the
    #        pre-window Kalshi flow MORE than the offshore proxy does? ---------
    s = base_df.dropna(subset=["bybit_perp__avg60_ff__dbasis_bps", "official_move_bps",
                               "imb_pre"]).copy()
    proxy_move = s["official_move_bps"] + s["bybit_perp__avg60_ff__dbasis_bps"]
    s["off_yes"] = (s["official_move_bps"] >= 0).astype(float)
    s["prx_yes"] = (proxy_move >= 0).astype(float)
    sgn = np.sign(s["imb_pre"]).replace(0, np.nan)
    s["tw_off"] = ((s["off_yes"] * 2 - 1) == sgn).astype(float)
    s["tw_prx"] = ((s["prx_yes"] * 2 - 1) == sgn).astype(float)
    s["dtw"] = s["tw_off"] - s["tw_prx"]
    for tag, sub in [("all", s),
                     ("|move|<1bps", s[s["official_move_bps"].abs() < 1]),
                     ("|move|<2bps", s[s["official_move_bps"].abs() < 2]),
                     ("stake_top20%", s[s["stake_oi"] > s["stake_oi"].quantile(.8)]),
                     ("pq_top10%", s[s["pq"] > s["pq"].quantile(.9)])]:
        mu, se, t, nn, G = cluster_stats(sub["dtw"], sub["day"])
        emit("paired_direction", group=tag, mean_diff=mu, se=se, t=t, n=nn, n_days=G,
             toward_official=float(sub["tw_off"].mean()),
             toward_proxy=float(sub["tw_prx"].mean()))

    # ---- 6. reversal by boundary type and by clean stake --------------------
    def rev(sub, tag, extra=None):
        ss = sub.dropna(subset=["push_1s_bps", "post_1s_bps"])
        if len(ss) < 60:
            return
        X = np.column_stack([np.ones(len(ss)), ss["push_1s_bps"]])
        r = ols_cluster(X, ss["post_1s_bps"], ss["day"], ["const", "push"])
        emit("reversal2", group=tag, slope=float(r["beta"][1]), se=float(r["se"][1]),
             t_vs_half=float((r["beta"][1] - 0.5) / r["se"][1]), n=r.attrs["n"],
             n_days=r.attrs["G"], **(extra or {}))
    for moh, sub in base_df.groupby("moh"):
        rev(sub, f"moh={int(moh)}")
    h0q = h0.copy()
    h0q["ladq"] = pd.qcut(h0q["lad_oi"], 3, labels=False, duplicates="drop")
    for b, sub in h0q.groupby("ladq"):
        rev(sub, f"hour_boundary ladderOI tercile {int(b)}",
            extra=dict(median_lad_oi=float(sub["lad_oi"].median())))
    hqq = hq.copy()
    hqq["oiq"] = pd.qcut(hqq["open_interest"], 3, labels=False, duplicates="drop")
    for b, sub in hqq.groupby("oiq"):
        rev(sub, f"q15_boundary OI tercile {int(b)}",
            extra=dict(median_oi=float(sub["open_interest"].median())))
    rev(base_df[base_df["pq"] > base_df["pq"].quantile(.9)], "pq_top10pct")
    rev(base_df[base_df["pq"] < base_df["pq"].quantile(.5)], "pq_bottom50pct")

    flush(os.path.join(SCRATCH, "kb_settlewin_mkt2.csv"))


# ---------------------------------------------------------------- stage hedge
def stage_hedge():
    """How much BTC would a Kalshi market maker have to trade to delta-hedge the
    expiring book?  This is arithmetic, not a claim about anyone's behaviour."""
    p = build_panel()
    sigma15 = 19.60e-4          # k-basis: sd of the official 15-min move
    S = float(p["official_settle"].median())
    rows = []
    for tau_min in [15, 10, 5, 2, 1, 0.5]:
        v = sigma15 * np.sqrt(tau_min / 15.0)          # fractional vol still to come
        # ATM binary: dV/dS * S = N * phi(0) / v   (USD delta per N $1 contracts)
        per_1m = 1e6 * 0.3989423 / v
        rows.append((tau_min, v * 1e4, per_1m))
        emit("hedge", tau_min=tau_min, sigma_remaining_bps=v * 1e4,
             usd_delta_per_1M_atm=per_1m)
    med_oi = float(p["open_interest"].median())
    lad = float(p.loc[p["moh"] == 0, "lad_oi"].median())
    emit("hedge", stat="median_15m_OI_contracts", value=med_oi)
    emit("hedge", stat="median_hourly_ladder_OI_contracts", value=lad)
    # BTC traded in the settlement window, from the 1s tape
    q = p["W_qv"].dropna()
    emit("hedge", stat="median_offshore_quote_volume_in_window_usd", value=float(q.median()))
    emit("hedge", stat="p90_offshore_quote_volume_in_window_usd", value=float(q.quantile(.9)))
    # what fraction of a hedge would the window's whole traded volume absorb?
    v60 = sigma15 * np.sqrt(1 / 15.0)
    emit("hedge", stat="usd_delta_at_T60_for_median_OI",
         value=med_oi * 0.3989423 / v60)
    emit("hedge", stat="ratio_delta_to_window_volume",
         value=(med_oi * 0.3989423 / v60) / float(q.median()))
    for r in rows:
        print(f"tau={r[0]:>5} min  sigma_rem={r[1]:6.2f} bps  USD delta per $1M ATM = ${r[2]:,.0f}")
    flush(os.path.join(SCRATCH, "kb_settlewin_hedge.csv"))


# ---------------------------------------------------------------- stage extra
def stage_extra():
    """Power-focused re-runs and the two placebo designs that need their own
    (smaller) effective sample sizes handled honestly."""
    p = build_panel()
    p["pq"] = p["mid60"] * (1 - p["mid60"])
    s1 = load_btc1s()
    base_s = int(s1["sec"].iloc[0]); nn = len(s1)
    lp = np.log(s1["close_ff"].to_numpy(float)) - 11.0

    def pt(t):
        i = np.asarray(t) - base_s
        ok = (i >= 0) & (i < nn)
        return np.where(ok, lp[np.clip(i, 0, nn - 1)], np.nan)
    T = p["close_ts"].to_numpy()
    p["trend_bps"] = (pt(T - 60) - pt(T - 300)) * 1e4
    del s1, lp
    base = p[(p["W_fresh"] >= 20) & (p["volume"] > 0)].copy()

    # ---- A. the flow->residual test WHERE IT COULD MATTER (near the money) ----
    subsets = [("all", base),
               ("mid60 in [.2,.8]", base[(base["mid60"] > .2) & (base["mid60"] < .8)]),
               ("mid60 in [.35,.65]", base[(base["mid60"] > .35) & (base["mid60"] < .65)]),
               ("|official move|<2bps", base[base["official_move_bps"].abs() < 2]),
               ("|official move|<1bps", base[base["official_move_bps"].abs() < 1]),
               ("stake top 20%", base[base["stake_oi"] > base["stake_oi"].quantile(.8)])]
    for tag, sub in subsets:
        for xv in ["imb_pre", "imb_w"]:
            d = sub.dropna(subset=["push_off_bps", xv, "trail_rv_bps", "trend_bps"])
            if len(d) < 60:
                continue
            z = (d[xv] - d[xv].mean()) / d[xv].std()
            X = np.column_stack([np.ones(len(d)), z,
                                 np.log(d["trail_rv_bps"].clip(lower=1e-6)), d["trend_bps"]])
            r = ols_cluster(X, d["push_off_bps"], d["day"], ["c", xv, "ltv", "tr"])
            emit("power", subset=tag, x=xv, y="push_off_bps",
                 beta_bps_per_sd=float(r["beta"][1]), se=float(r["se"][1]),
                 t=float(r["t"][1]), n=r.attrs["n"], n_days=r.attrs["G"])

    # ---- B. maintenance placebo at the DAY level (effective n = 10 Thursdays) --
    gg = pd.read_parquet(os.path.join(SCRATCH, "kb_sec_grid.parquet"))
    gg = gg[gg["ok"]].copy()
    mh = gg["hour"].isin([6, 7, 8, 9])
    for k in ["rv_bps", "qv", "trades"]:
        y = "lr_" + k
        # per-day: (maintenance-hours boundaries) - (that day's other boundaries)
        a = gg[mh].groupby("day")[y].mean()
        b = gg[~mh].groupby("day")[y].mean()
        dd = (a - b).dropna()
        thu = pd.Series(dd.index.dayofweek == 3, index=dd.index)
        t_thu = dd[thu.values]
        t_oth = dd[~thu.values]
        se = np.sqrt(t_thu.var(ddof=1) / len(t_thu) + t_oth.var(ddof=1) / len(t_oth))
        emit("maint_daylevel", metric=k, thu_mean=float(t_thu.mean()),
             other_mean=float(t_oth.mean()), diff=float(t_thu.mean() - t_oth.mean()),
             se=float(se), t=float((t_thu.mean() - t_oth.mean()) / se),
             n_thu_days=int(len(t_thu)), n_other_days=int(len(t_oth)))

    # ---- C. the "last-minute ramp" across eras (Binance long panel) -----------
    d = load_binance_1m()
    d = d[d["volume"] > 0].copy()
    d["ts"] = pd.to_datetime(d["open_time"], unit="ms", utc=True)
    d["rng_bps"] = np.log(d["high"] / d["low"]) * 1e4
    d["qv"] = d["quote_volume"]
    d["moh"] = d["ts"].dt.minute
    d["day"] = d["ts"].dt.floor("D")
    eras = [("2024H2", "2024-09-01", "2025-01-01"),
            ("2025H1", "2025-01-01", "2025-07-01"),
            ("2025H2", "2025-07-01", "2026-01-01"),
            ("2026H1", "2026-01-01", "2026-06-01"),
            ("2026_corpus", "2026-06-15", "2026-09-01")]
    for met in ["rng_bps", "qv"]:
        d["L"] = np.log(d[met].clip(lower=1e-9))
        d["L"] = d["L"] - d.groupby([d["day"], d["ts"].dt.hour])["L"].transform("mean")
        for name, lo, hi in eras:
            e = d[(d["ts"] >= lo) & (d["ts"] < hi)]
            piv = e.pivot_table(index="day", columns="moh", values="L")
            step59 = (piv[59] - piv[58]).dropna()
            stepq = pd.concat([piv[14] - piv[13], piv[29] - piv[28],
                               piv[44] - piv[43]], axis=1).mean(axis=1).dropna()
            for tag, v in [("step_59_minus_58", step59), ("step_q15_minus_prev", stepq)]:
                emit("ramp", metric=met, era=name, which=tag, mean=float(v.mean()),
                     se=float(v.std(ddof=1) / np.sqrt(len(v))), n_days=int(len(v)))
        # DiD across eras vs the 2024H2 baseline
        for name, lo, hi in eras[1:]:
            e = d[(d["ts"] >= lo) & (d["ts"] < hi)]
            b = d[(d["ts"] >= eras[0][1]) & (d["ts"] < eras[0][2])]
            def steps(x):
                piv = x.pivot_table(index="day", columns="moh", values="L")
                return ((piv[59] - piv[58]).dropna(),
                        pd.concat([piv[14] - piv[13], piv[29] - piv[28],
                                   piv[44] - piv[43]], axis=1).mean(axis=1).dropna())
            e59, eq = steps(e)
            b59, bq = steps(b)
            for tag, ev, bv in [("step59", e59, b59), ("stepq15", eq, bq)]:
                se = np.sqrt(ev.var(ddof=1) / len(ev) + bv.var(ddof=1) / len(bv))
                emit("ramp_did", metric=met, era=name, which=tag,
                     diff=float(ev.mean() - bv.mean()), se=float(se),
                     t=float((ev.mean() - bv.mean()) / se))

    flush(os.path.join(SCRATCH, "kb_settlewin_extra.csv"))


def load_sym_1m(sym):
    cache = os.path.join(SCRATCH, f"bin1m_{sym}.parquet")
    if os.path.exists(cache):
        return pd.read_parquet(cache)
    frames = []
    files = sorted(glob.glob(os.path.join(ROOT, f"data/raw/monthly/klines/{sym}/1m/*.zip")))
    files += sorted(glob.glob(os.path.join(ROOT, f"data/raw/daily/klines/{sym}/1m/*.zip")))
    for f in files:
        with zipfile.ZipFile(f) as z:
            raw = z.read(z.namelist()[0])
        hdr = 0 if raw[:9].decode("utf-8", "ignore").startswith("open_time") else None
        d = pd.read_csv(io.BytesIO(raw), header=hdr, names=None if hdr == 0 else KL_COLS)
        frames.append(d[KL_COLS])
    d = pd.concat(frames, ignore_index=True).drop_duplicates("open_time")
    d = d.sort_values("open_time").reset_index(drop=True)
    d["ts"] = pd.to_datetime(d["open_time"], unit="ms", utc=True)
    d.to_parquet(cache, index=False)
    return d


def stage_ramp2():
    """Two falsification tests for the 'Kalshi stake drives the last-minute ramp'
    story: (1) the ramp should be equal at 15/30/60-minute boundaries, since the
    KXBTC15M stake is identical at all of them; (2) it should be much weaker on
    assets whose Kalshi crypto series are a small fraction of BTC's."""
    eras = [("2024H2", "2024-09-01", "2025-01-01"),
            ("2025H1", "2025-01-01", "2025-07-01"),
            ("2025H2", "2025-07-01", "2026-01-01"),
            ("2026H1", "2026-01-01", "2026-06-01"),
            ("2026_corpus", "2026-06-15", "2026-09-01")]

    def steps_for(d, met):
        d = d[d["volume"] > 0].copy()
        d["rng_bps"] = np.log(d["high"] / d["low"]) * 1e4
        d["qv"] = d["quote_volume"]
        d["moh"] = d["ts"].dt.minute
        d["day"] = d["ts"].dt.floor("D")
        d["L"] = np.log(d[met].clip(lower=1e-9))
        d["L"] = d["L"] - d.groupby([d["day"], d["ts"].dt.hour])["L"].transform("mean")
        return d

    BOUND = {"h60_(:58->:59)": (58, 59), "h30_(:28->:29)": (28, 29),
             "q15a_(:13->:14)": (13, 14), "q15b_(:43->:44)": (43, 44)}
    for sym in ["BTCUSDT", "ETHUSDT", "SOLUSDT", "DOGEUSDT", "XRPUSDT"]:
        try:
            raw = load_sym_1m(sym)
        except Exception as e:
            print("skip", sym, e)
            continue
        for met in ["rng_bps", "qv"]:
            d = steps_for(raw, met)
            store = {}
            for name, lo, hi in eras:
                e = d[(d["ts"] >= lo) & (d["ts"] < hi)]
                piv = e.pivot_table(index="day", columns="moh", values="L")
                for bname, (a, b) in BOUND.items():
                    if a not in piv or b not in piv:
                        continue
                    v = (piv[b] - piv[a]).dropna()
                    store[(name, bname)] = v
                    emit("ramp_sym", sym=sym, metric=met, era=name, boundary=bname,
                         mean=float(v.mean()),
                         se=float(v.std(ddof=1) / np.sqrt(len(v))), n_days=int(len(v)))
            for name, _, _ in eras[1:]:
                for bname in BOUND:
                    if (name, bname) not in store or ("2024H2", bname) not in store:
                        continue
                    ev, bv = store[(name, bname)], store[("2024H2", bname)]
                    se = np.sqrt(ev.var(ddof=1) / len(ev) + bv.var(ddof=1) / len(bv))
                    emit("ramp_sym_did", sym=sym, metric=met, era=name, boundary=bname,
                         diff=float(ev.mean() - bv.mean()), se=float(se),
                         t=float((ev.mean() - bv.mean()) / se))
    flush(os.path.join(SCRATCH, "kb_settlewin_ramp2.csv"))


# ----------------------------------------------------------------- stage econ
def stage_econ():
    """What a settlement push would COST on BTC, against what it could PAY on
    Kalshi.  Market-integrity arithmetic; not a design for anything."""
    # ---- BTC price impact (Kyle lambda) from Binance 1m signed taker flow
    d = load_binance_1m()
    d = d[(d["volume"] > 0) & (d["ts"] >= "2026-06-15")].copy()
    d["ret_bps"] = np.log(d["close"] / d["open"]) * 1e4
    d["signed_musd"] = (2 * d["taker_buy_quote_volume"] - d["quote_volume"]) / 1e6
    d["day"] = d["ts"].dt.floor("D")
    X = np.column_stack([np.ones(len(d)), d["signed_musd"]])
    r = ols_cluster(X, d["ret_bps"], d["day"], ["const", "lambda"])
    lam = float(r["beta"][1])
    emit("impact", venue="binance_perp_1m", stat="lambda_bps_per_M_net_taker",
         value=lam, se=float(r["se"][1]), t=float(r["t"][1]), n=r.attrs["n"])
    emit("impact", venue="binance_perp_1m", stat="median_1m_quote_volume_usd",
         value=float(d["quote_volume"].median()))
    emit("impact", venue="binance_perp_1m", stat="median_abs_signed_musd",
         value=float(d["signed_musd"].abs().median()))
    for push in [1.0, 2.0, 3.0, 5.0]:
        emit("impact", venue="binance_perp_1m", stat=f"net_taker_USD_to_move_{push}bps",
             value=push / lam * 1e6)

    # ---- Kalshi acquisition cost: sweep the live books (read-only)
    import gzip, json, glob as _g
    files = sorted(_g.glob(os.path.join(ROOT, "data/kalshi-fine/*/book_*.jsonl.gz")))
    snaps = {}
    for f in files:
        try:
            with gzip.open(f, "rt") as fh:
                for line in fh:
                    o = json.loads(line)
                    if o.get("kind") != "ob" or o.get("role") != "active":
                        continue
                    tk = o.get("ticker", "")
                    if not tk.startswith("KXBTC15M-"):
                        continue
                    ob = (o.get("d") or {}).get("orderbook_fp") or {}
                    if not ob.get("yes_dollars") and not ob.get("no_dollars"):
                        continue
                    snaps.setdefault(tk, []).append((o["t"] / 1000.0, ob))
        except (EOFError, OSError):
            continue
    m = load_markets().set_index("ticker")
    sizes = [1e4, 5e4, 1e5, 2e5, 4e5]
    rows = []
    for tk, lst in snaps.items():
        if tk not in m.index:
            continue
        T = float(m.loc[tk, "close_ts"])
        lst.sort()
        for tau, lab in [(60, "T-60s"), (300, "T-300s"), (600, "T-600s")]:
            target = T - tau
            best = min(lst, key=lambda x: abs(x[0] - target))
            if abs(best[0] - target) > 15:
                continue
            ob = best[1]
            for side, arr_key in [("buy_yes", "no_dollars"), ("buy_no", "yes_dollars")]:
                arr = ob.get(arr_key) or []
                lv = sorted(((float(a), float(b)) for a, b in arr), reverse=True)
                if not lv:
                    continue
                best_cost = 1.0 - lv[0][0]
                cum = 0.0
                spend = 0.0
                for q, sz in lv:
                    c = 1.0 - q
                    take = sz
                    cum += take
                    spend += take * c
                    rows.append((tk, lab, side, cum, spend, best_cost))
    # turn the running ladder into cost-to-fill-N
    cost = {}
    cur = None
    for tk, lab, side, cum, spend, best_cost in rows:
        key = (tk, lab, side)
        cost.setdefault(key, []).append((cum, spend, best_cost))
    recs = []
    for (tk, lab, side), lst in cost.items():
        lst.sort()
        for N in sizes:
            hit = next((x for x in lst if x[0] >= N), None)
            if hit is None:
                recs.append(dict(ticker=tk, tau=lab, side=side, N=N, avg_c=np.nan,
                                 slip_c=np.nan, filled=False))
                continue
            # linear interpolation inside the marginal level
            prev = [x for x in lst if x[0] < N]
            c0, s0 = (prev[-1][0], prev[-1][1]) if prev else (0.0, 0.0)
            c1, s1 = hit[0], hit[1]
            frac = (N - c0) / max(c1 - c0, 1e-9)
            spend = s0 + frac * (s1 - s0)
            recs.append(dict(ticker=tk, tau=lab, side=side, N=N,
                             avg_c=spend / N * 100, slip_c=(spend / N - hit[2]) * 100,
                             filled=True))
    R = pd.DataFrame(recs)
    print("book snapshots:", len(snaps), "markets; sweep rows:", len(R))
    if len(R):
        for (lab, N), sub in R.groupby(["tau", "N"]):
            emit("kalshi_sweep", tau=lab, N=int(N), n_markets=int(sub["ticker"].nunique()),
                 pct_fillable=float(sub["filled"].mean()),
                 median_avg_price_c=float(sub["avg_c"].median()),
                 median_slippage_c=float(sub["slip_c"].median()),
                 p90_slippage_c=float(sub["slip_c"].quantile(.9)))
        R.to_csv(os.path.join(SCRATCH, "kb_kalshi_sweep.csv"), index=False)
    flush(os.path.join(SCRATCH, "kb_settlewin_econ.csv"))


def stage_probe():
    """Placebo / robustness checks on the only two BH-surviving cells that point
    in the direction the angle hypothesises."""
    p = build_panel()
    p["pq"] = p["mid60"] * (1 - p["mid60"])
    base = p[(p["W_fresh"] >= 20) & (p["volume"] > 0)].copy()
    base["abs_push_off"] = base["push_off_bps"].abs()
    base["abs_push_1s"] = base["push_1s_bps"].abs()
    # pseudo-boundary versions of the same dependent variables (T-450 instead of T)
    base["lr_rv_pw"] = np.log((base["PW_rv_bps"] + 1e-9) / (base["C3_rv_bps"] + 1e-9))
    base["rv_ratio_pw"] = base["PW_rv_bps"] / (base["trail_rv_bps"] / np.sqrt(15.0) + 1e-9)
    base["push_pw_bps"] = (base["PW_avg"] - base["pw_start"]) * 1e4
    base["post_pw_bps"] = (base["pw_post"] - base["PW_avg"]) * 1e4

    # ---- A. the stake x in-play interaction, split by boundary type ----------
    for tag, sub in [("ALL", base), ("q15_only", base[base["moh"] != 0]),
                     ("hour_only", base[base["moh"] == 0])]:
        for met in ["rv_ratio", "rv_ratio_pw", "lr_rv", "lr_rv_pw"]:
            d = sub.dropna(subset=[met, "pq", "log_stake", "trail_rv_bps"])
            if len(d) < 100:
                continue
            zs = (d["log_stake"] - d["log_stake"].mean()) / d["log_stake"].std()
            zp = (d["pq"] - d["pq"].mean()) / d["pq"].std()
            X = np.column_stack([np.ones(len(d)), zs, zp, zs * zp,
                                 np.log(d["trail_rv_bps"].clip(lower=1e-6))])
            r = ols_cluster(X, d[met], d["day"], ["c", "stake", "pq", "inter", "ltv"])
            emit("probe_interaction", subset=tag, metric=met,
                 beta=float(r["beta"][3]), se=float(r["se"][3]), t=float(r["t"][3]),
                 n=r.attrs["n"], n_days=r.attrs["G"])

    # ---- B. reversal by ladder-OI tercile, WITH the pseudo-boundary placebo --
    h0 = base[base["moh"] == 0].copy()
    h0["ladq"] = pd.qcut(h0["lad_oi"], 3, labels=False, duplicates="drop")
    for b, sub in h0.groupby("ladq"):
        for tag, pre, avg, post in [("settlement", "p_start", "W_avg", "p_post"),
                                    ("pseudo_T-450", "pw_start", "PW_avg", "pw_post")]:
            s = sub.dropna(subset=[pre, avg, post])
            push = (s[avg] - s[pre]) * 1e4
            nxt = (s[post] - s[avg]) * 1e4
            X = np.column_stack([np.ones(len(s)), push])
            r = ols_cluster(X, nxt, s["day"], ["c", "push"])
            emit("probe_reversal", ladder_oi_tercile=int(b), window=tag,
                 slope=float(r["beta"][1]), se=float(r["se"][1]),
                 t_vs_half=float((r["beta"][1] - 0.5) / r["se"][1]),
                 n=r.attrs["n"], n_days=r.attrs["G"],
                 median_lad_oi=float(sub["lad_oi"].median()))
    # split-half of the surviving cell
    h0t = h0[h0["ladq"] == h0["ladq"].max()].sort_values("close_ts")
    half = len(h0t) // 2
    for name, s in [("H1", h0t.iloc[:half]), ("H2", h0t.iloc[half:])]:
        s = s.dropna(subset=["push_1s_bps", "post_1s_bps"])
        X = np.column_stack([np.ones(len(s)), s["push_1s_bps"]])
        r = ols_cluster(X, s["post_1s_bps"], s["day"], ["c", "push"])
        emit("probe_reversal", ladder_oi_tercile=99, window="settlement_" + name,
             slope=float(r["beta"][1]), se=float(r["se"][1]),
             t_vs_half=float((r["beta"][1] - 0.5) / r["se"][1]),
             n=r.attrs["n"], n_days=r.attrs["G"])

    # ---- B2. is the rv_ratio interaction just the normaliser? ---------------
    for tag, sub in [("ALL", base), ("q15_only", base[base["moh"] != 0])]:
        d = sub.dropna(subset=["W_rv_bps", "C1_rv_bps", "C2_rv_bps", "trail_rv_bps",
                               "pq", "log_stake"])
        d = d[(d["W_rv_bps"] > 0) & (d["C1_rv_bps"] > 0) & (d["C2_rv_bps"] > 0)]
        zs = (d["log_stake"] - d["log_stake"].mean()) / d["log_stake"].std()
        zp = (d["pq"] - d["pq"].mean()) / d["pq"].std()
        X = np.column_stack([np.ones(len(d)), zs, zp, zs * zp,
                             np.log(d["C1_rv_bps"]), np.log(d["C2_rv_bps"]),
                             np.log(d["trail_rv_bps"])])
        r = ols_cluster(X, np.log(d["W_rv_bps"]), d["day"],
                        ["c", "stake", "pq", "inter", "lc1", "lc2", "ltr"])
        emit("probe_interaction", subset=tag, metric="log_W_rv | free vol controls",
             beta=float(r["beta"][3]), se=float(r["se"][3]), t=float(r["t"][3]),
             n=r.attrs["n"], n_days=r.attrs["G"])

    # ---- B2b. split-half + a shuffled-pq placebo for that interaction --------
    q15 = base[base["moh"] != 0].sort_values("close_ts").copy()
    q15["pq_next"] = q15["pq"].shift(-1)
    half = len(q15) // 2
    for tag, sub, pqcol in [("H1", q15.iloc[:half], "pq"),
                            ("H2", q15.iloc[half:], "pq"),
                            ("placebo_pq_of_next_market", q15, "pq_next")]:
        d = sub.dropna(subset=["rv_ratio", pqcol, "log_stake", "trail_rv_bps"])
        zs = (d["log_stake"] - d["log_stake"].mean()) / d["log_stake"].std()
        zp = (d[pqcol] - d[pqcol].mean()) / d[pqcol].std()
        X = np.column_stack([np.ones(len(d)), zs, zp, zs * zp,
                             np.log(d["trail_rv_bps"].clip(lower=1e-6))])
        r = ols_cluster(X, d["rv_ratio"], d["day"], ["c", "s", "p", "inter", "ltv"])
        emit("probe_interaction", subset="q15_" + tag, metric="rv_ratio",
             beta=float(r["beta"][3]), se=float(r["se"][3]), t=float(r["t"][3]),
             n=r.attrs["n"], n_days=r.attrs["G"])
    # and the same interaction on the settlement-PRICE metrics, which is what
    # would actually matter for integrity
    for met in ["abs_push_off", "abs_push_1s", "push_off_bps"]:
        d = q15.dropna(subset=[met, "pq", "log_stake", "trail_rv_bps"])
        zs = (d["log_stake"] - d["log_stake"].mean()) / d["log_stake"].std()
        zp = (d["pq"] - d["pq"].mean()) / d["pq"].std()
        X = np.column_stack([np.ones(len(d)), zs, zp, zs * zp,
                             np.log(d["trail_rv_bps"].clip(lower=1e-6))])
        r = ols_cluster(X, d[met], d["day"], ["c", "s", "p", "inter", "ltv"])
        emit("probe_interaction", subset="q15_only", metric=met + " [x-interaction]",
             beta=float(r["beta"][3]), se=float(r["se"][3]), t=float(r["t"][3]),
             n=r.attrs["n"], n_days=r.attrs["G"])

    # ---- B3. cross-asset hour-boundary reversal (1-minute approximation) -----
    #   push = ln(hl2[:59] / close[:58]);  post = ln(close[:00] / hl2[:59]).
    #   Random-walk null for this construction is +1 (post has 2x the horizon of
    #   the residual half-minute), so only the CROSS-ASSET comparison is used.
    for sym in ["BTCUSDT", "ETHUSDT", "SOLUSDT", "DOGEUSDT", "XRPUSDT"]:
        try:
            raw = load_sym_1m(sym)
        except Exception:
            continue
        d = raw[raw["volume"] > 0].copy()
        d["moh"] = d["ts"].dt.minute
        d["hl2"] = (d["high"] + d["low"]) / 2.0
        d["day"] = d["ts"].dt.floor("D")
        d = d.sort_values("open_time").reset_index(drop=True)
        contig = d["open_time"].diff() == 60000
        d["prev_close"] = d["close"].shift(1).where(contig)
        d["next_close"] = d["close"].shift(-1).where(d["open_time"].diff(-1) == -60000)
        for bmin, blab in [(59, "hour :59->:00"), (14, "q15 :14->:15"),
                           (29, "q15 :29->:30"), (44, "q15 :44->:45")]:
            for era, lo, hi in [("2024H2", "2024-09-01", "2025-01-01"),
                                ("2026_corpus", "2026-06-15", "2026-09-01")]:
                s = d[(d["moh"] == bmin) & (d["ts"] >= lo) & (d["ts"] < hi)].dropna(
                    subset=["prev_close", "next_close"])
                if len(s) < 200:
                    continue
                push = np.log(s["hl2"] / s["prev_close"]) * 1e4
                post = np.log(s["next_close"] / s["hl2"]) * 1e4
                X = np.column_stack([np.ones(len(s)), push])
                r = ols_cluster(X, post, s["day"], ["c", "push"])
                emit("probe_xasset_rev", sym=sym, boundary=blab, era=era,
                     slope=float(r["beta"][1]), se=float(r["se"][1]),
                     t=float(r["t"][1]), n=r.attrs["n"], n_days=r.attrs["G"])

    # ---- C. defensive number: what the offshore proxy costs at T-60 ----------
    sd_d = 0.742          # k-basis differenced-basis sd, bps
    sd_60 = float((base["p_end"] - base["p_start"]).std() * 1e4)
    emit("defensive", stat="sd_of_60s_move_bps", value=sd_60)
    for tag, s in [("total uncertainty at T-60 (k-basis 9)", 2.66),
                   ("irreducible proxy component", sd_d)]:
        emit("defensive", stat=tag + " [bps]", value=s)
    emit("defensive", stat="ATM prob error from proxy at T-60 [pp]",
         value=100 * 0.3989423 * sd_d / 2.66)
    for lo, hi, nm in [(0.35, 0.65, "mid60 in [.35,.65]"), (0.2, 0.8, "mid60 in [.2,.8]"),
                       (0.1, 0.9, "mid60 in [.1,.9]")]:
        s = base[(base["mid60"] > lo) & (base["mid60"] < hi)]
        emit("defensive", stat=f"share of markets {nm} at T-60",
             value=float(len(s) / len(base)), n=len(s))
    flush(os.path.join(SCRATCH, "kb_settlewin_probe.csv"))


def stage_report():
    parts = ["binpanel", "sec", "mkt", "mkt2", "extra", "econ", "hedge", "ramp2", "probe"]
    frames = []
    for pt in parts:
        f = os.path.join(SCRATCH, f"kb_settlewin_{pt}.csv")
        if os.path.exists(f):
            d = pd.read_csv(f)
            d.insert(0, "stage", pt)
            frames.append(d)
    out = pd.concat(frames, ignore_index=True, sort=False)
    dest = os.path.join(ROOT, "reports/kb_settlewin.csv")
    out.to_csv(dest, index=False)
    print(f"wrote {dest}  rows={len(out)}  sections={out['section'].nunique()}")

    # ---- multiplicity over the PRIMARY family (the tests that answer the
    #      four questions the angle poses).  Benjamini-Hochberg at FDR 10 %.
    from scipy import stats as st
    prim = []
    m2 = out[(out["stage"] == "mkt2")]
    for _, r in m2[m2["section"] == "stake2"].iterrows():
        if r["term"] in ("log_stake_ALL_confounded",) or pd.isna(r.get("t")):
            continue
        prim.append((f"stake2:{r['metric']}:{r['term']}", float(r["t"])))
    for _, r in m2[m2["section"] == "boundary_type"].iterrows():
        if r["metric"] in ("lr_rv", "lr_qv", "lr_trades"):
            prim.append((f"boundary:{r['metric']}:moh{int(r['moh'])}", float(r["t"])))
    for _, r in m2[m2["section"] == "maint_did"].iterrows():
        prim.append((f"maint:{r['metric']}:{r.get('term','DiD')}", float(r["t"])))
    for _, r in m2[m2["section"] == "flow2"].iterrows():
        prim.append((f"flow:{r['y']}~{r['x']}", float(r["t"])))
    for _, r in m2[m2["section"] == "reversal2"].iterrows():
        prim.append((f"rev:{r['group']}", float(r["t_vs_half"])))
    P = pd.DataFrame(prim, columns=["test", "t"]).dropna()
    P["p"] = 2 * (1 - st.norm.cdf(P["t"].abs()))
    P = P.sort_values("p").reset_index(drop=True)
    n = len(P)
    P["bh_thresh"] = 0.10 * (P.index + 1) / n
    P["bh_pass"] = P["p"] <= P["bh_thresh"]
    # step-up: everything up to the largest passing index
    idx = P.index[P["bh_pass"]].max() if P["bh_pass"].any() else -1
    P["survives_BH10"] = P.index <= idx if idx >= 0 else False
    P.to_csv(os.path.join(ROOT, "reports/kb_settlewin_multiplicity.csv"), index=False)
    print(f"primary family n={n}; Bonferroni |t| cutoff = "
          f"{st.norm.ppf(1 - 0.05 / (2 * n)):.2f}; BH-10% survivors = "
          f"{int(P['survives_BH10'].sum())}")
    print(P.head(12).to_string(index=False))


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "binpanel"
    {"binpanel": stage_binpanel, "sec": stage_sec, "mkt": stage_mkt,
     "mkt2": stage_mkt2, "hedge": stage_hedge, "extra": stage_extra,
     "econ": stage_econ, "ramp2": stage_ramp2, "report": stage_report, "probe": stage_probe}[cmd]()

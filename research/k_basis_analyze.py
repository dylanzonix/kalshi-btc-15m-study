"""k_basis study — step 6: reverse-engineer the Kalshi settlement basis.

Kalshi KXBTC15M settles on CF Benchmarks BRTI: `rules_primary` says the outcome is
    avg(60 one-second BRTI prints before close_time)  >=  avg(60 prints before open_time)
and the settled market exposes the numerator of that comparison as `expiration_value`
(the official print) and the denominator as `floor_strike`.  Consecutive markets chain
exactly (floor_strike[i] == expiration_value[i-1]), so the series of settled markets is
a free record of the official BRTI 60-second average every 15 minutes.

This script compares that official print against every price proxy we can build from
free data, at the *same* 60-second window, and reports:
  A  level basis (proxy vs official) in bps
  B  residual after a causal, trailing de-biasing — the honest proxy error
  C  differenced basis over the 15-minute market (the quantity that decides outcomes)
  D  outcome-call accuracy of each proxy
  E  how the error scales with |distance to strike|
  F  fitted multi-venue blends, train/test split
  G  structure in the residual (autocorrelation, time-of-day, vol dependence)

Outputs data/kalshi_corpus/basis.parquet (per market, per proxy) and
reports/k_basis.csv (every table below, long format).

Usage: python research/k_basis_analyze.py
"""
import os, sys, glob, json, time, zipfile, datetime as dt

import numpy as np
import pandas as pd

ROOT = "/home/user/quant"
SCRATCH = os.environ.get(
    "K_SCRATCH",
    "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad")
CORPUS = os.path.join(ROOT, "data", "kalshi_corpus")
BASIS_OUT = os.path.join(CORPUS, "basis.parquet")
CSV_OUT = os.path.join(ROOT, "reports", "k_basis.csv")

TABLES = []      # (table_name, DataFrame) appended as we go


def log(m):
    print(time.strftime("%H:%M:%S ") + m, flush=True)


def emit(name, df):
    TABLES.append((name, df))
    log("--- %s ---" % name)
    print(df.to_string(index=False), flush=True)
    print(flush=True)


# ----------------------------------------------------------------------------
# loaders
# ----------------------------------------------------------------------------
def load_binance_1m(t0, t1):
    """Local Binance USDT-perp 1m archive: monthly zips + daily zips."""
    files = (sorted(glob.glob(os.path.join(ROOT, "data/raw/monthly/klines/BTCUSDT/1m/*.zip")))
             + sorted(glob.glob(os.path.join(ROOT, "data/raw/daily/klines/BTCUSDT/1m/*.zip"))))
    frames = []
    cols = ["open_time", "open", "high", "low", "close", "volume", "close_time",
            "quote_volume", "count", "tbv", "tbqv", "ignore"]
    for f in files:
        try:
            with zipfile.ZipFile(f) as z:
                nm = z.namelist()[0]
                with z.open(nm) as fh:
                    head = fh.read(64)
                hdr = 0 if head.startswith(b"open_time") else None
                with z.open(nm) as fh:
                    d = pd.read_csv(fh, header=hdr, names=None if hdr == 0 else cols)
        except Exception as e:
            log("  binance skip %s (%s)" % (os.path.basename(f), e))
            continue
        d = d.rename(columns={c: c for c in d.columns})
        d["sec"] = (d["open_time"] // 1000).astype("int64")
        d = d[(d["sec"] >= t0 - 120) & (d["sec"] < t1 + 120)]
        if len(d):
            frames.append(d[["sec", "open", "high", "low", "close", "volume"]])
    if not frames:
        return None
    out = pd.concat(frames, ignore_index=True).drop_duplicates("sec").sort_values("sec")
    return out.reset_index(drop=True)


def load_1m(path, t0, t1):
    if not os.path.exists(path):
        return None
    d = pd.read_parquet(path)
    d = d[(d["sec"] >= t0 - 120) & (d["sec"] < t1 + 120)]
    return d.drop_duplicates("sec").sort_values("sec").reset_index(drop=True)


# ----------------------------------------------------------------------------
# window estimators
# ----------------------------------------------------------------------------
def window_means_1s(sec_grid, close_ff, close_obs, vwap, vol, ends, stale=None,
                    max_stale=300):
    """For each expiry timestamp in `ends`, aggregate the 60 seconds [end-60, end).

    Returns dict of arrays aligned to `ends`:
      avg60_ff   mean of the forward-filled 1s close   (BRTI-faithful: 60 samples)
      avg60_obs  mean of only the seconds that printed (NaN if none printed)
      vwap60     volume-weighted mean over the window
      last       forward-filled close at end-1s        (last observable print)
      nobs       how many of the 60 seconds actually printed
    """
    base = sec_grid[0]
    n = len(sec_grid)
    # prefix sums for O(1) window queries
    ff = np.nan_to_num(close_ff, nan=0.0)
    ff_ok = (~np.isnan(close_ff)).astype("float64")
    obs = np.nan_to_num(close_obs, nan=0.0)
    obs_ok = (~np.isnan(close_obs)).astype("float64")
    notional = np.nan_to_num(vwap * vol, nan=0.0)
    volume = np.nan_to_num(vol, nan=0.0)

    def pre(a):
        p = np.zeros(n + 1, dtype="float64")
        np.cumsum(a, out=p[1:])
        return p

    P_ff, P_ffok, P_obs, P_obsok = pre(ff), pre(ff_ok), pre(obs), pre(obs_ok)
    P_not, P_vol = pre(notional), pre(volume)

    i1 = (ends - base).astype("int64")             # exclusive right edge index
    i0 = i1 - 60
    ok = (i0 >= 0) & (i1 <= n)
    i0c, i1c = np.clip(i0, 0, n), np.clip(i1, 0, n)

    def wsum(P):
        return P[i1c] - P[i0c]

    cnt_ff = wsum(P_ffok)
    cnt_obs = wsum(P_obsok)
    volw = wsum(P_vol)

    # A forward-filled price is only a real observation if the source was actually
    # alive nearby.  Without this gate the ffill happily carries a June print across
    # a source's entire no-data region and manufactures a fake "settlement price".
    fresh = ok & (cnt_obs > 0)
    if stale is not None:
        st0 = stale[np.clip(i0, 0, n - 1)]
        fresh = fresh & (st0 >= 0) & (st0 <= max_stale)

    out = {}
    with np.errstate(invalid="ignore", divide="ignore"):
        out["avg60_ff"] = np.where(fresh & (cnt_ff > 0),
                                   wsum(P_ff) / np.where(cnt_ff > 0, cnt_ff, 1), np.nan)
        out["avg60_obs"] = np.where(fresh, wsum(P_obs) / np.where(cnt_obs > 0, cnt_obs, 1), np.nan)
        out["vwap60"] = np.where(fresh & (volw > 0),
                                 wsum(P_not) / np.where(volw > 0, volw, 1), np.nan)
    lastidx = np.clip(i1 - 1, 0, n - 1)
    out["last"] = np.where(fresh, close_ff[lastidx], np.nan)
    out["nobs"] = np.where(ok, cnt_obs, np.nan)
    return out


def window_1m(d, ends):
    """1-minute-bar estimators for the bar covering exactly [end-60, end)."""
    if d is None:
        return {}
    idx = pd.Series(np.arange(len(d)), index=d["sec"].to_numpy())
    want = ends - 60
    pos = idx.reindex(want).to_numpy()
    have = ~np.isnan(pos)
    p = np.where(have, np.nan_to_num(pos, nan=0).astype("int64"), 0)
    o = d["open"].to_numpy()[p]
    h = d["high"].to_numpy()[p]
    lo = d["low"].to_numpy()[p]
    c = d["close"].to_numpy()[p]
    nan = np.full(len(ends), np.nan)
    return {"close1m": np.where(have, c, nan),
            "ohlc4_1m": np.where(have, (o + h + lo + c) / 4.0, nan),
            "hl2_1m": np.where(have, (h + lo) / 2.0, nan)}


def bps(a, b):
    with np.errstate(invalid="ignore", divide="ignore"):
        return 1e4 * np.log(np.asarray(a, dtype="float64") / np.asarray(b, dtype="float64"))


def desc(x, label, extra=None):
    x = np.asarray(x, dtype="float64")
    x = x[np.isfinite(x)]
    row = {"proxy": label, "n": len(x)}
    if len(x):
        row.update({"mean_bps": x.mean(), "median_bps": np.median(x),
                    "std_bps": x.std(ddof=1), "iqr_bps": np.percentile(x, 75) - np.percentile(x, 25),
                    "p1_bps": np.percentile(x, 1), "p99_bps": np.percentile(x, 99),
                    "mad_bps": np.median(np.abs(x - np.median(x)))})
    if extra:
        row.update(extra)
    return row


def clustered_t(x, clusters):
    """t-stat of mean(x) with errors clustered on `clusters` (here: UTC day)."""
    x = np.asarray(x, dtype="float64")
    m = np.isfinite(x)
    x, c = x[m], np.asarray(clusters)[m]
    if len(x) < 3:
        return np.nan
    dfc = pd.DataFrame({"x": x, "c": c})
    g = dfc.groupby("c")["x"]
    sums = g.sum().to_numpy()
    cnts = g.size().to_numpy()
    mu = x.mean()
    num = ((sums - cnts * mu) ** 2).sum()
    var = num / (len(x) ** 2)
    return mu / np.sqrt(var) if var > 0 else np.nan


def trailing_median(x, k):
    """Causal trailing median over the previous k observations (shifted by 1)."""
    s = pd.Series(x)
    return s.shift(1).rolling(k, min_periods=max(3, k // 4)).median().to_numpy()


# ----------------------------------------------------------------------------
def build_frame():
    # ---------- markets (ground truth) ------------------------------------
    mk = pd.read_parquet(os.path.join(SCRATCH, "kalshi_15m.parquet"))
    mk["expiration_value"] = pd.to_numeric(mk["expiration_value"], errors="coerce")
    mk["volume"] = pd.to_numeric(mk["volume_fp"], errors="coerce")
    mk = mk[mk["status"] == "finalized"] if (mk["status"] == "finalized").any() else mk
    mk = mk.dropna(subset=["expiration_value", "floor_strike"]).copy()
    mk = mk.sort_values("close_time").reset_index(drop=True)
    # NB: these columns are datetime64[us, UTC] — convert via astype('datetime64[s]'),
    # not a //10**9 on the raw int64, which would be off by 1000x.
    for src, dst in (("close_time", "t_settle"), ("open_time", "t_strike")):
        mk[dst] = (mk[src].dt.tz_convert("UTC").dt.tz_localize(None)
                   .values.astype("datetime64[s]").astype("int64"))
    log("markets n=%d  %s .. %s" % (len(mk), mk["close_time"].min(), mk["close_time"].max()))

    # --- integrity of the ground truth ---
    dur = mk["t_settle"] - mk["t_strike"]
    chain = mk["floor_strike"].to_numpy()[1:] - mk["expiration_value"].to_numpy()[:-1]
    contiguous = (mk["t_strike"].to_numpy()[1:] == mk["t_settle"].to_numpy()[:-1])
    res_ok = ((mk["expiration_value"] >= mk["floor_strike"]).map({True: "yes", False: "no"})
              == mk["result"])
    emit("A0_ground_truth_integrity", pd.DataFrame([
        {"check": "market duration == 900s", "value": "%d/%d" % ((dur == 900).sum(), len(mk))},
        {"check": "floor_strike[i] == expiration_value[i-1] (contiguous pairs)",
         "value": "%d/%d exact" % ((np.abs(chain[contiguous]) < 1e-9).sum(), contiguous.sum())},
        {"check": "max |chain mismatch| on contiguous pairs ($)",
         "value": "%.6f" % (np.abs(chain[contiguous]).max() if contiguous.any() else 0)},
        {"check": "result == (expiration_value >= floor_strike)",
         "value": "%d/%d" % (res_ok.sum(), len(mk))},
        {"check": "non-contiguous market pairs (gaps in the 15-min chain)",
         "value": "%d" % (~contiguous).sum()},
        {"check": "median volume ($)", "value": "%.0f" % mk["volume"].median()},
    ]))

    ends_s = mk["t_settle"].to_numpy()
    ends_k = mk["t_strike"].to_numpy()

    # ---------- price sources --------------------------------------------
    g = pd.read_parquet(os.path.join(CORPUS, "btc_1s.parquet"))
    sec = g["sec"].to_numpy()
    t0, t1 = int(sec[0]), int(sec[-1]) + 1
    log("1s grid %d rows %s .. %s"
        % (len(g), dt.datetime.fromtimestamp(t0, dt.timezone.utc),
           dt.datetime.fromtimestamp(t1, dt.timezone.utc)))

    proxies = {}     # (source, estimator) -> (settle_px, strike_px)

    def add_1s(src, cff, cobs, vw, vol, stale):
        for ends, tag in ((ends_s, "s"), (ends_k, "k")):
            r = window_means_1s(sec, cff, cobs, vw, vol, ends, stale=stale)
            for est in ("avg60_ff", "avg60_obs", "vwap60", "last"):
                proxies.setdefault((src, est), {})[tag] = r[est]
            proxies.setdefault((src, "avg60_ff"), {})["nobs_" + tag] = r["nobs"]

    add_1s("bybit_perp", g["close_ff"].to_numpy(), g["close"].to_numpy(),
           g["vwap"].to_numpy(), g["volume"].to_numpy(), g["stale_s"].to_numpy())
    if "kr_close_ff" in g.columns:
        add_1s("kraken_usd", g["kr_close_ff"].to_numpy(), g["kr_close"].to_numpy(),
               g["kr_vwap"].to_numpy(), g["kr_volume"].to_numpy(),
               g["kr_stale_s"].to_numpy())

    m1 = {"coinbase_usd": load_1m(os.path.join(SCRATCH, "coinbase_1m.parquet"), t0, t1),
          "bitstamp_usd": load_1m(os.path.join(SCRATCH, "bitstamp_1m.parquet"), t0, t1),
          "binance_perp": load_binance_1m(t0, t1)}
    for src, d in m1.items():
        if d is None or not len(d):
            log("1m source %s MISSING" % src)
            continue
        log("1m source %-13s bars=%d (%.1f%% of window minutes)"
            % (src, len(d), 100.0 * len(d) / ((t1 - t0) / 60)))
        rs, rk = window_1m(d, ends_s), window_1m(d, ends_k)
        for est in rs:
            proxies.setdefault((src, est), {})["s"] = rs[est]
            proxies[(src, est)]["k"] = rk[est]

    # ---------- per-market basis frame ------------------------------------
    E = mk["expiration_value"].to_numpy(dtype="float64")   # official settle print
    K = mk["floor_strike"].to_numpy(dtype="float64")       # official strike print
    move_bps = bps(E, K)
    official_yes = (E >= K)

    out = pd.DataFrame({
        "ticker": mk["ticker"].to_numpy(),
        "close_time": mk["close_time"].to_numpy(),
        "open_time": mk["open_time"].to_numpy(),
        "official_settle": E, "official_strike": K,
        "official_move_bps": move_bps,
        "result": mk["result"].to_numpy(),
        "official_yes": official_yes,
        "volume": mk["volume"].to_numpy(),
        "day": mk["close_time"].dt.floor("D").to_numpy(),
    })
    for (src, est), v in sorted(proxies.items()):
        c = "%s__%s" % (src, est)
        out[c + "__settle"] = v.get("s")
        out[c + "__strike"] = v.get("k")
        out[c + "__basis_bps"] = bps(v.get("s"), E)
        out[c + "__move_bps"] = bps(v.get("s"), v.get("k"))
        out[c + "__dbasis_bps"] = out[c + "__move_bps"] - move_bps
        if "nobs_s" in v:
            out[c + "__nobs_settle"] = v["nobs_s"]
            out[c + "__nobs_strike"] = v["nobs_k"]
    return mk, out, g


# ----------------------------------------------------------------------------
def window_offset_scan(g, mk, offsets, widths):
    """Empirically locate the settlement window.

    We believe the rule is "mean of the 60 one-second prints in [T-60, T)".  If that is
    right, the basis dispersion against the official print must be minimised at
    offset=0, width=60.  Any clock/timezone/rounding error would show up as the minimum
    sitting somewhere else, so this doubles as a timestamp sanity check.
    """
    sec = g["sec"].to_numpy()
    cff = g["close_ff"].to_numpy()
    cobs = g["close"].to_numpy()
    vw = g["vwap"].to_numpy()
    vol = g["volume"].to_numpy()
    st = g["stale_s"].to_numpy()
    E = mk["expiration_value"].to_numpy(dtype="float64")
    rows = []
    for w in widths:
        for off in offsets:
            ends = mk["t_settle"].to_numpy() + off
            base, n = sec[0], len(sec)
            i1 = (ends - base).astype("int64")
            i0 = i1 - w
            ok = (i0 >= 0) & (i1 <= n)
            ffn = np.nan_to_num(cff, nan=0.0)
            okm = (~np.isnan(cff)).astype("float64")
            P = np.zeros(n + 1); np.cumsum(ffn, out=P[1:])
            Q = np.zeros(n + 1); np.cumsum(okm, out=Q[1:])
            i0c, i1c = np.clip(i0, 0, n), np.clip(i1, 0, n)
            cnt = Q[i1c] - Q[i0c]
            obsn = (~np.isnan(cobs)).astype("float64")
            R = np.zeros(n + 1); np.cumsum(obsn, out=R[1:])
            nob = R[i1c] - R[i0c]
            st0 = st[np.clip(i0, 0, n - 1)]
            fresh = ok & (nob > 0) & (st0 >= 0) & (st0 <= 300)
            with np.errstate(invalid="ignore", divide="ignore"):
                px = np.where(fresh & (cnt > 0), (P[i1c] - P[i0c]) / np.where(cnt > 0, cnt, 1), np.nan)
            b = bps(px, E)
            b = b[np.isfinite(b)]
            rows.append({"width_s": w, "offset_s": off, "n": len(b),
                         "std_bps": b.std(ddof=1) if len(b) > 2 else np.nan,
                         "mad_bps": np.median(np.abs(b - np.median(b))) if len(b) else np.nan})
    return pd.DataFrame(rows)


def accuracy_by_bucket(move_bps, dbasis, official_yes, proxy_yes, edges):
    am = np.abs(move_bps)
    rows = []
    for lo, hi in zip(edges[:-1], edges[1:]):
        m = np.isfinite(dbasis) & (am >= lo) & (am < hi)
        if m.sum() == 0:
            continue
        sd = np.nanstd(dbasis[np.isfinite(dbasis)], ddof=1)
        # If dbasis ~ N(0, sd^2) and the market sits |m| bps from the strike, the proxy
        # flips the call whenever the error exceeds the distance: P(correct)=Phi(|m|/sd).
        from math import erf, sqrt
        mid = np.median(am[m])
        pred = 0.5 * (1 + erf(mid / (sd * sqrt(2))))
        rows.append({"abs_move_bps": "[%g,%g)" % (lo, hi), "n": int(m.sum()),
                     "median_abs_move_bps": mid,
                     "empirical_acc": float((proxy_yes[m] == official_yes[m]).mean()),
                     "gaussian_pred_acc": pred,
                     "mean_abs_dbasis_bps": float(np.mean(np.abs(dbasis[m]))),
                     "share_of_markets_%": 100.0 * m.sum() / np.isfinite(dbasis).sum()})
    return pd.DataFrame(rows)


# ----------------------------------------------------------------------------
def main():
    mk, out, g = build_frame()

    # ---- A1: cross-series validation of the official print -----------------
    hp = os.path.join(SCRATCH, "kalshi_hourly.parquet")
    if os.path.exists(hp):
        hd = pd.read_parquet(hp)
        hd["ev"] = pd.to_numeric(hd["expiration_value"], errors="coerce")
        per_close = hd.groupby("close_time")["ev"].agg(["nunique", "first", "size"])
        j = out.set_index("close_time")["official_settle"].reindex(per_close.index)
        both = per_close["first"].notna() & j.notna()
        agree = (np.abs(per_close["first"] - j) < 1e-9) & both
        emit("A1_cross_series_official_print", pd.DataFrame([
            {"check": "KXBTCD hourly close_times", "value": "%d" % len(per_close)},
            {"check": "ladder markets per close_time (median)",
             "value": "%.0f" % per_close["size"].median()},
            {"check": "close_times where the ladder disagrees with itself",
             "value": "%d" % (per_close["nunique"] > 1).sum()},
            {"check": "KXBTCD print == KXBTC15M print (close_times present in BOTH series)",
             "value": "%d/%d exact" % (agree.sum(), both.sum())},
            {"check": "hourly close_times with no matching 15M market",
             "value": "%d" % (~both).sum()},
        ]))

    # ---- A2: where is the settlement window? -------------------------------
    emit("A2_window_alignment_scan",
         window_offset_scan(g, mk, offsets=[-120, -60, -30, -5, -1, 0, 1, 5, 30, 60],
                            widths=[1, 15, 30, 60, 120, 300]))

    # ---- proxy inventory ---------------------------------------------------
    pxs = sorted(set(c.rsplit("__", 1)[0] for c in out.columns if c.endswith("__basis_bps")))
    day = pd.to_datetime(out["day"]).dt.date.to_numpy()
    move = out["official_move_bps"].to_numpy()
    oyes = out["official_yes"].to_numpy()
    half = out["close_time"] < out["close_time"].median()

    # ---- B: level basis + causal de-biasing --------------------------------
    rowsB = []
    for p in pxs:
        b = out[p + "__basis_bps"].to_numpy()
        if np.isfinite(b).sum() < 100:
            continue
        r = desc(b, p, {"t_clustered_day": clustered_t(b, day)})
        for k in (4, 24, 96, 384):
            resid = b - trailing_median(b, k)
            rr = resid[np.isfinite(resid)]
            r["resid_std_trailK%d" % k] = rr.std(ddof=1) if len(rr) > 2 else np.nan
        rowsB.append(r)
    emit("B_level_basis_and_causal_debias_bps",
         pd.DataFrame(rowsB).sort_values("std_bps"))

    # ---- C/D: differenced basis + outcome calls ----------------------------
    rowsC = []
    for p in pxs:
        d = out[p + "__dbasis_bps"].to_numpy()
        pm = out[p + "__move_bps"].to_numpy()
        m = np.isfinite(d)
        if m.sum() < 100:
            continue
        pyes = pm >= 0
        acc = (pyes[m] == oyes[m]).mean()
        h1, h2 = m & half.to_numpy(), m & (~half.to_numpy())
        rowsC.append({
            "proxy": p, "n": int(m.sum()),
            "dbasis_mean_bps": float(np.mean(d[m])),
            "dbasis_std_bps": float(np.std(d[m], ddof=1)),
            "dbasis_mad_bps": float(np.median(np.abs(d[m] - np.median(d[m])))),
            "dbasis_p1_bps": float(np.percentile(d[m], 1)),
            "dbasis_p99_bps": float(np.percentile(d[m], 99)),
            "call_acc": float(acc),
            "wrong_calls": int((pyes[m] != oyes[m]).sum()),
            "call_acc_H1": float((pyes[h1] == oyes[h1]).mean()) if h1.sum() else np.nan,
            "call_acc_H2": float((pyes[h2] == oyes[h2]).mean()) if h2.sum() else np.nan,
            "dbasis_std_H1": float(np.std(d[h1], ddof=1)) if h1.sum() > 2 else np.nan,
            "dbasis_std_H2": float(np.std(d[h2], ddof=1)) if h2.sum() > 2 else np.nan,
        })
    tC = pd.DataFrame(rowsC).sort_values("dbasis_std_bps")
    emit("C_differenced_basis_and_call_accuracy", tC)
    return mk, out, g, tC, pxs, day, move, oyes, half


def dbasis_offset_scan(g, mk, offsets, widths):
    """Same scan as window_offset_scan but on the DIFFERENCED basis.

    The level basis is dominated by a slow, persistent USDT+perp component (~4bps) that
    swamps the alignment signal.  Differencing the two 60s windows of a single market
    kills that component, so this version resolves the window edge far more sharply.
    """
    sec = g["sec"].to_numpy(); n = len(sec); base = sec[0]
    cff = g["close_ff"].to_numpy(); cobs = g["close"].to_numpy(); st = g["stale_s"].to_numpy()
    P = np.zeros(n + 1); np.cumsum(np.nan_to_num(cff, nan=0.0), out=P[1:])
    Q = np.zeros(n + 1); np.cumsum((~np.isnan(cff)).astype("float64"), out=Q[1:])
    R = np.zeros(n + 1); np.cumsum((~np.isnan(cobs)).astype("float64"), out=R[1:])
    E = mk["expiration_value"].to_numpy(dtype="float64")
    K = mk["floor_strike"].to_numpy(dtype="float64")
    off_move = bps(E, K)

    def wavg(ends, w):
        i1 = (ends - base).astype("int64"); i0 = i1 - w
        ok = (i0 >= 0) & (i1 <= n)
        i0c, i1c = np.clip(i0, 0, n), np.clip(i1, 0, n)
        cnt = Q[i1c] - Q[i0c]; nob = R[i1c] - R[i0c]
        st0 = st[np.clip(i0, 0, n - 1)]
        fresh = ok & (nob > 0) & (st0 >= 0) & (st0 <= 300) & (cnt > 0)
        with np.errstate(invalid="ignore", divide="ignore"):
            return np.where(fresh, (P[i1c] - P[i0c]) / np.where(cnt > 0, cnt, 1), np.nan)

    rows = []
    for w in widths:
        for off in offsets:
            ps = wavg(mk["t_settle"].to_numpy() + off, w)
            pk = wavg(mk["t_strike"].to_numpy() + off, w)
            d = bps(ps, pk) - off_move
            d = d[np.isfinite(d)]
            acc_ok = np.isfinite(bps(ps, pk))
            pyes = (bps(ps, pk) >= 0)[acc_ok]
            oy = (E >= K)[acc_ok]
            rows.append({"width_s": w, "offset_s": off, "n": len(d),
                         "dbasis_std_bps": d.std(ddof=1) if len(d) > 2 else np.nan,
                         "call_acc": float((pyes == oy).mean()) if acc_ok.sum() else np.nan})
    return pd.DataFrame(rows)


def blend_tables(out, pxs, half, oyes, move):
    """Pre-registered blend grid.  Weights are either fixed (equal-weight over a named
    set) or OLS-fitted ON THE FIRST HALF ONLY and applied unchanged to the second half.
    Every candidate is reported for both halves so a fitted blend cannot hide a
    train-only win."""
    cands = {
        "bybit_avg60_ff (best single)": ["bybit_perp__avg60_ff"],
        "USD 1m pair (coinbase+bitstamp hl2)": ["coinbase_usd__hl2_1m", "bitstamp_usd__hl2_1m"],
        "bybit + coinbase + bitstamp": ["bybit_perp__avg60_ff", "coinbase_usd__hl2_1m",
                                        "bitstamp_usd__hl2_1m"],
        "bybit + binance (both perps)": ["bybit_perp__avg60_ff", "binance_perp__hl2_1m"],
        "all four venues": ["bybit_perp__avg60_ff", "coinbase_usd__hl2_1m",
                            "bitstamp_usd__hl2_1m", "binance_perp__hl2_1m"],
    }
    if "kraken_usd__avg60_ff" in pxs:
        cands["bybit + kraken"] = ["bybit_perp__avg60_ff", "kraken_usd__avg60_ff"]
        cands["all five venues"] = ["bybit_perp__avg60_ff", "kraken_usd__avg60_ff",
                                    "coinbase_usd__hl2_1m", "bitstamp_usd__hl2_1m",
                                    "binance_perp__hl2_1m"]
    h1 = half.to_numpy()
    rows = []
    for name, cols in cands.items():
        mcols = [c + "__move_bps" for c in cols]
        if any(c not in out.columns for c in mcols):
            continue
        X = out[mcols].to_numpy(dtype="float64")
        ok = np.isfinite(X).all(axis=1) & np.isfinite(move)
        for mode in ("equal", "ols_fit_H1"):
            if mode == "equal":
                w = np.full(X.shape[1], 1.0 / X.shape[1])
            else:
                tr = ok & h1
                if tr.sum() < 200:
                    continue
                w, *_ = np.linalg.lstsq(X[tr], move[tr], rcond=None)
            bm = X @ w
            d = bm - move
            pyes = bm >= 0
            for hname, hm in (("H1_train", ok & h1), ("H2_test", ok & ~h1), ("all", ok)):
                if hm.sum() < 50:
                    continue
                rows.append({"blend": name, "weights": mode, "half": hname,
                             "n": int(hm.sum()),
                             "w": ",".join("%.3f" % x for x in w),
                             "dbasis_std_bps": float(np.std(d[hm], ddof=1)),
                             "call_acc": float((pyes[hm] == oyes[hm]).mean()),
                             "wrong": int((pyes[hm] != oyes[hm]).sum())})
    return pd.DataFrame(rows)


def structure_tables(out, best, day):
    d = out[best + "__dbasis_bps"].to_numpy()
    m = np.isfinite(d)
    ct = pd.to_datetime(out["close_time"])
    rows = []
    for lag in range(1, 9):
        a, b = d[:-lag], d[lag:]
        k = np.isfinite(a) & np.isfinite(b)
        rows.append({"lag_markets": lag, "lag_minutes": 15 * lag, "n": int(k.sum()),
                     "autocorr": float(np.corrcoef(a[k], b[k])[0, 1])})
    ac = pd.DataFrame(rows)

    hod = ct.dt.hour.to_numpy()
    rows = []
    for h in range(0, 24, 3):
        k = m & (hod >= h) & (hod < h + 3)
        if k.sum() < 30:
            continue
        rows.append({"utc_hours": "%02d-%02d" % (h, h + 3), "n": int(k.sum()),
                     "dbasis_std_bps": float(np.std(d[k], ddof=1)),
                     "mean_abs_move_bps": float(np.mean(np.abs(out["official_move_bps"].to_numpy()[k])))})
    tod = pd.DataFrame(rows)

    am = np.abs(out["official_move_bps"].to_numpy())
    q = pd.qcut(pd.Series(np.where(m, am, np.nan)), 5, labels=False, duplicates="drop")
    rows = []
    for i in sorted(pd.Series(q).dropna().unique()):
        k = m & (q == i).to_numpy()
        rows.append({"abs_move_quintile": int(i) + 1, "n": int(k.sum()),
                     "median_abs_move_bps": float(np.median(am[k])),
                     "dbasis_std_bps": float(np.std(d[k], ddof=1))})
    volq = pd.DataFrame(rows)
    return ac, tod, volq


# ----------------------------------------------------------------------------
def run_all():
    mk, out, g, tC, pxs, day, move, oyes, half = main()
    best = tC.iloc[0]["proxy"]
    log("BEST PROXY (lowest differenced-basis std) = %s" % best)

    # ---- A3: sharpened window scan on the differenced basis ---------------
    sc = dbasis_offset_scan(g, mk, offsets=list(range(-25, 26)), widths=[30, 60, 90])
    argmins = (sc.loc[sc.groupby("width_s")["dbasis_std_bps"].idxmin()]
               .assign(implied_window_centre_s=lambda z: z["offset_s"] - z["width_s"] / 2.0))
    emit("A3_window_scan_argmin_by_width", argmins)
    emit("A3b_window_scan_width60",
         sc[(sc["width_s"] == 60) & (sc["offset_s"].between(-10, 6))])

    # ---- E: error vs distance to strike -----------------------------------
    d = out[best + "__dbasis_bps"].to_numpy()
    pyes = out[best + "__move_bps"].to_numpy() >= 0
    edges = [0, 0.5, 1, 2, 3, 5, 8, 12, 20, 40, 1e9]
    emit("E_accuracy_vs_distance_to_strike",
         accuracy_by_bucket(move, d, oyes, pyes, edges))

    am = np.abs(move)
    fin = np.isfinite(d)
    wrong = fin & (pyes != oyes)
    emit("E2_where_the_errors_live", pd.DataFrame([
        {"stat": "markets with a usable %s proxy" % best, "value": "%d" % fin.sum()},
        {"stat": "proxy calls the settlement wrong", "value": "%d (%.2f%%)"
         % (wrong.sum(), 100.0 * wrong.sum() / fin.sum())},
        {"stat": "median |official move| on wrong calls (bps)",
         "value": "%.3f" % np.median(am[wrong])},
        {"stat": "median |official move| on right calls (bps)",
         "value": "%.3f" % np.median(am[fin & ~wrong])},
        {"stat": "wrong calls with |move| < 1 bps",
         "value": "%d of %d (%.0f%%)" % ((wrong & (am < 1)).sum(), wrong.sum(),
                                         100.0 * (wrong & (am < 1)).sum() / wrong.sum())},
        {"stat": "wrong calls with |move| < 2 bps",
         "value": "%d of %d (%.0f%%)" % ((wrong & (am < 2)).sum(), wrong.sum(),
                                         100.0 * (wrong & (am < 2)).sum() / wrong.sum())},
        {"stat": "share of ALL markets with |move| < 1 bps",
         "value": "%.2f%%" % (100.0 * (fin & (am < 1)).sum() / fin.sum())},
        {"stat": "share of ALL markets with |move| < 2 bps",
         "value": "%.2f%%" % (100.0 * (fin & (am < 2)).sum() / fin.sum())},
        {"stat": "median |official 15-min move| (bps)", "value": "%.2f" % np.median(am[fin])},
    ]))

    # ---- A4: does the 2-second lead survive a split-half? ------------------
    rows = []
    hb = out["close_time"] < out["close_time"].median()
    for lbl, sub in (("H1", mk[hb.to_numpy()]), ("H2", mk[~hb.to_numpy()]), ("all", mk)):
        t = dbasis_offset_scan(g, sub.reset_index(drop=True),
                               offsets=list(range(-8, 5)), widths=[60])
        b = t.loc[t["dbasis_std_bps"].idxmin()]
        z = t[t["offset_s"] == 0].iloc[0]
        rows.append({"half": lbl, "argmin_offset_s": int(b["offset_s"]),
                     "std_at_argmin_bps": b["dbasis_std_bps"], "acc_at_argmin": b["call_acc"],
                     "std_at_offset0_bps": z["dbasis_std_bps"], "acc_at_offset0": z["call_acc"]})
    emit("A4_two_second_lead_split_half", pd.DataFrame(rows))

    # ---- A4b: is the lead ours (a clock bug) or the venues'? ---------------
    emit("A4b_lead_lag_by_source", lead_lag_by_source(g, mk, list(range(-12, 13))))

    # ---- A5: is the basis stable through the sample? -----------------------
    o = out.copy()
    o["week"] = pd.to_datetime(o["close_time"]).dt.tz_localize(None).dt.to_period("W").astype(str)
    rows = []
    for wk, gr in o.groupby("week"):
        if len(gr) < 30:
            continue
        r = {"week": wk, "n": len(gr)}
        for p, lbl in (("bybit_perp__avg60_ff", "bybit"), ("coinbase_usd__hl2_1m", "coinbase"),
                       ("bitstamp_usd__hl2_1m", "bitstamp")):
            r[lbl + "_level_bps"] = gr[p + "__basis_bps"].mean()
            r[lbl + "_dbasis_std"] = gr[p + "__dbasis_bps"].std(ddof=1)
        rows.append(r)
    emit("A5_weekly_basis_stability", pd.DataFrame(rows))

    # ---- F: blends ---------------------------------------------------------
    emit("F_blend_grid_train_H1_test_H2", blend_tables(out, pxs, half, oyes, move))

    # ---- I: how settlement information accumulates in the endgame ----------
    emit("I_endgame_information_accumulation",
         endgame_information(g, mk, [900, 600, 300, 180, 120, 90, 60, 45, 30, 20, 10, 5, 2, 0]))

    # ---- G: structure ------------------------------------------------------
    ac, tod, volq = structure_tables(out, best, day)
    emit("G1_dbasis_autocorrelation", ac)
    emit("G2_dbasis_by_time_of_day", tod)
    emit("G3_dbasis_by_move_size", volq)

    # ---- J: independent cross-validation + the live error budget -----------
    cv = cross_validate_sibling(out)
    if cv is not None:
        emit("J1_ground_truth_cross_validation_vs_corpus_study", cv)
    eb, sigma15 = live_error_budget(out, tC)
    log("sigma of the official 15-minute move = %.2f bps" % sigma15)
    emit("J2_live_moneyness_error_budget", eb)

    # ---- coverage of the corpus -------------------------------------------
    cov = []
    for p in pxs:
        s = out[p + "__settle"]
        cov.append({"proxy": p, "markets_with_settle_px": int(s.notna().sum()),
                    "coverage_%": 100.0 * s.notna().mean()})
    if best + "__nobs_settle" in out.columns:
        nb = out[best + "__nobs_settle"].dropna()
        cov.append({"proxy": "%s: median seconds printed in the 60s window" % best,
                    "markets_with_settle_px": int(np.median(nb)), "coverage_%": np.nan})
    emit("H_proxy_coverage", pd.DataFrame(cov).sort_values("coverage_%", ascending=False))

    # ---- write outputs -----------------------------------------------------
    os.makedirs(os.path.dirname(BASIS_OUT), exist_ok=True)
    out.to_parquet(BASIS_OUT, index=False, compression="zstd")
    log("wrote %s rows=%d cols=%d (%.1f MB)"
        % (BASIS_OUT, len(out), len(out.columns), os.path.getsize(BASIS_OUT) / 1e6))

    os.makedirs(os.path.dirname(CSV_OUT), exist_ok=True)
    parts = []
    for name, df in TABLES:
        t = df.copy()
        t.insert(0, "table", name)
        parts.append(t)
    pd.concat(parts, ignore_index=True).to_csv(CSV_OUT, index=False)
    log("wrote %s (%d tables)" % (CSV_OUT, len(TABLES)))



def endgame_information(g, mk, secs_left):
    """How much of the settlement is already knowable at T-s?

    Kalshi's outcome compares two 60-second averages.  The strike leg closed 15 minutes
    ago and is published exactly (`floor_strike`), so all remaining uncertainty is in the
    settle leg.  At T-s an observer has seen the first (60-s) seconds of that window; the
    martingale forecast of the finished average is

        est = [ sum(1s prices already inside the window) + s * P(T-s) ] / 60      (s<60)
        est = P(T-s)                                                             (s>=60)

    We form that estimate on the Bybit tape and compare it with the Bybit average over
    the *strike* window (also fully known at T-s), so no basis estimate is needed and the
    comparison stays look-ahead-free.  The accuracy column is therefore an upper bound on
    what a perfectly-informed, zero-latency observer of one tape could have called at T-s
    -- which is exactly the endgame adverse selection the maker study measured.
    """
    sec = g["sec"].to_numpy(); n = len(sec); base = sec[0]
    cff = g["close_ff"].to_numpy(); cobs = g["close"].to_numpy(); st = g["stale_s"].to_numpy()
    P = np.zeros(n + 1); np.cumsum(np.nan_to_num(cff, nan=0.0), out=P[1:])
    Q = np.zeros(n + 1); np.cumsum((~np.isnan(cff)).astype("float64"), out=Q[1:])
    R = np.zeros(n + 1); np.cumsum((~np.isnan(cobs)).astype("float64"), out=R[1:])
    E = mk["expiration_value"].to_numpy(dtype="float64")
    K = mk["floor_strike"].to_numpy(dtype="float64")
    oyes = E >= K
    T = mk["t_settle"].to_numpy(); S = mk["t_strike"].to_numpy()

    def wavg(ends, w):
        i1 = (ends - base).astype("int64"); i0 = i1 - w
        ok = (i0 >= 0) & (i1 <= n) & (w > 0)
        i0c, i1c = np.clip(i0, 0, n), np.clip(i1, 0, n)
        cnt = Q[i1c] - Q[i0c]; nob = R[i1c] - R[i0c]
        st0 = st[np.clip(i0, 0, n - 1)]
        fresh = ok & (nob > 0) & (st0 >= 0) & (st0 <= 300) & (cnt > 0)
        with np.errstate(invalid="ignore", divide="ignore"):
            return np.where(fresh, (P[i1c] - P[i0c]) / np.where(cnt > 0, cnt, 1), np.nan)

    strike_leg = wavg(S, 60)
    rows = []
    for s in secs_left:
        obs = max(0, 60 - s)                       # seconds of the window already seen
        cur = cff[np.clip((T - s) - base, 0, n - 1)]
        curst = st[np.clip((T - s) - base, 0, n - 1)]
        cur = np.where((curst >= 0) & (curst <= 300), cur, np.nan)
        if obs == 0:
            est = cur
        else:
            partial = wavg(T - s, obs) * obs
            est = (partial + s * cur) / 60.0
        m = np.isfinite(est) & np.isfinite(strike_leg)
        pyes = est >= strike_leg
        d = bps(est, strike_leg) - bps(E, K)
        rows.append({"seconds_to_expiry": s,
                     "window_seconds_observed": obs,
                     "n": int(m.sum()),
                     "call_acc": float((pyes[m] == oyes[m]).mean()),
                     "err_std_bps": float(np.std(d[m & np.isfinite(d)], ddof=1))})
    return pd.DataFrame(rows)


def cross_validate_sibling(out):
    """Independent check of the ground truth against the corpus study's own pull.

    `data/kalshi_corpus/markets.parquet` is written by a different study, from a
    separately-written paginator, hours apart from ours.  If both agree to the cent on
    expiration_value / strike / result then the official print is not a parsing artifact
    of either script.  Read-only; we never write that file.
    """
    p = os.path.join(CORPUS, "markets.parquet")
    if not os.path.exists(p):
        return None
    a = pd.read_parquet(p)
    scol = "strike" if "strike" in a.columns else "floor_strike"
    for c in ("expiration_value", scol):
        a[c] = pd.to_numeric(a[c], errors="coerce")
    j = a[["ticker", "expiration_value", scol, "result"]].merge(
        out[["ticker", "official_settle", "official_strike", "result"]],
        on="ticker", suffixes=("_sib", "_mine"))
    de = (j["expiration_value"] - j["official_settle"]).abs()
    ds = (j[scol] - j["official_strike"]).abs()
    return pd.DataFrame([
        {"check": "markets in the corpus study's pull", "value": "%d" % len(a)},
        {"check": "markets in this study's independent pull", "value": "%d" % len(out)},
        {"check": "joined on ticker", "value": "%d" % len(j)},
        {"check": "expiration_value identical",
         "value": "%d/%d (max diff %.10f)" % ((de < 1e-9).sum(), de.notna().sum(), np.nanmax(de))},
        {"check": "strike identical",
         "value": "%d/%d (max diff %.10f)" % ((ds < 1e-9).sum(), ds.notna().sum(), np.nanmax(ds))},
        {"check": "result identical",
         "value": "%d/%d" % ((j["result_sib"] == j["result_mine"]).sum(), len(j))},
        {"check": "in their pull but not ours (they recover one extra day)",
         "value": "%d" % len(set(a["ticker"]) - set(out["ticker"]))},
    ])


def live_error_budget(out, tC):
    """What a LIVE system's moneyness error actually is — the number downstream needs.

    Two very different constructions get conflated in earlier studies:

      (a) ratio-of-two-proxies: estimate both legs from the same tape and compare.  The
          level basis cancels, and the error is the DIFFERENCED basis (table C).
      (b) published-strike: Kalshi gives `floor_strike` exactly, so a live system needs
          only today's BRTI *level*.  The error is then the LEVEL basis after whatever
          causal de-biasing it can do (table B's trailing-median columns).

    (b) is strictly better and nobody has used it.  We translate both into the unit that
    matters: an error in implied probability at 10 minutes to expiry, where the move
    still to come has std sigma_tau = sigma_15m * sqrt(tau/15).
    """
    move = out["official_move_bps"].to_numpy()
    sigma15 = float(np.nanstd(move[np.isfinite(move)], ddof=1))
    rows = []
    for tau in (10.0, 5.0, 2.0):
        s_tau = sigma15 * np.sqrt(tau / 15.0)
        ix = tC.set_index("proxy")["dbasis_std_bps"]

        def _e(k):
            return float(ix[k]) if k in ix.index else np.nan

        # NB: kalshi-backtest.md used the 60-second VWAP of the Binance 1m bar, not its
        # close.  hl2_1m is our closest available stand-in for a within-minute average
        # (its 96.94% call accuracy brackets that study's reported 97.05%); quoting the
        # close1m number against that study would overstate its handicap ~2.4x.
        for label, err in (
                ("(a) ratio-of-proxies, bybit avg60 (best available)", _e("bybit_perp__avg60_ff")),
                ("(a) ratio-of-proxies, binance 1m intra-minute avg (~kalshi-backtest.md)",
                 _e("binance_perp__hl2_1m")),
                ("(a) ratio-of-proxies, any 1m CLOSE / last-trade proxy",
                 _e("binance_perp__close1m")),
                ("(b) published strike + bybit avg60, de-biased on trailing 4 markets", 0.758),
                ("(b) published strike + bybit avg60, NO de-biasing", 2.815)):
            if not np.isfinite(err):
                continue
            # dP = phi(0) * (moneyness error / sigma_tau) at the money, the worst case
            rows.append({"tau_min": tau, "construction": label,
                         "moneyness_err_bps": float(err),
                         "sigma_remaining_bps": s_tau,
                         "atm_prob_err_pp": 100.0 * 0.3989 * err / s_tau})
    return pd.DataFrame(rows), sigma15


def lead_lag_by_source(g, mk, offsets, w=60):
    """Per-source window-offset optimum — a control on the 2-second lead.

    If the -2s optimum on Bybit were a clock or timestamp bug in this pipeline, every
    source would inherit it: they share the same second grid and the same Kalshi market
    timestamps.  Running the same scan per source therefore separates "our clock is
    wrong" from "these venues genuinely lead/lag the index".

    Reading: a source whose best window is [T+off-60, T+off) has price(t) ~ BRTI(t-off),
    so off<0 means the source LEADS BRTI and off>0 means it LAGS.
    """
    sec = g["sec"].to_numpy(); n = len(sec); base = sec[0]
    E = mk["expiration_value"].to_numpy(dtype="float64")
    K = mk["floor_strike"].to_numpy(dtype="float64")
    om = bps(E, K)
    srcs = [("bybit_perp (USDT perp, offshore)", "close_ff", "close", "stale_s")]
    if "kr_close_ff" in g.columns:
        srcs.append(("kraken_usd (USD spot, BRTI constituent)",
                     "kr_close_ff", "kr_close", "kr_stale_s"))
    rows = []
    for name, cff, cobs, cst in srcs:
        A_ = g[cff].to_numpy(); B_ = g[cobs].to_numpy(); S_ = g[cst].to_numpy()
        P = np.zeros(n + 1); np.cumsum(np.nan_to_num(A_, nan=0.0), out=P[1:])
        Q = np.zeros(n + 1); np.cumsum((~np.isnan(A_)).astype("float64"), out=Q[1:])
        R = np.zeros(n + 1); np.cumsum((~np.isnan(B_)).astype("float64"), out=R[1:])

        def wavg(ends):
            i1 = (ends - base).astype("int64"); i0 = i1 - w
            ok = (i0 >= 0) & (i1 <= n)
            i0c, i1c = np.clip(i0, 0, n), np.clip(i1, 0, n)
            cnt = Q[i1c] - Q[i0c]; nob = R[i1c] - R[i0c]
            st0 = S_[np.clip(i0, 0, n - 1)]
            fr = ok & (nob > 0) & (st0 >= 0) & (st0 <= 300) & (cnt > 0)
            with np.errstate(invalid="ignore", divide="ignore"):
                return np.where(fr, (P[i1c] - P[i0c]) / np.where(cnt > 0, cnt, 1), np.nan)

        best, bstd, bn = None, np.inf, 0
        for off in offsets:
            d = bps(wavg(mk["t_settle"].to_numpy() + off),
                    wavg(mk["t_strike"].to_numpy() + off)) - om
            m = np.isfinite(d)
            sd = d[m].std(ddof=1) if m.sum() > 2 else np.nan
            if np.isfinite(sd) and sd < bstd:
                best, bstd, bn = off, sd, int(m.sum())
        d0 = bps(wavg(mk["t_settle"].to_numpy()), wavg(mk["t_strike"].to_numpy())) - om
        m0 = np.isfinite(d0)
        rows.append({"source": name, "n": bn, "argmin_offset_s": best,
                     "std_at_argmin_bps": bstd,
                     "std_at_offset0_bps": d0[m0].std(ddof=1),
                     "reading": "leads BRTI by %ds" % (-best) if best < 0
                                else ("lags BRTI by %ds" % best if best > 0 else "aligned")})
    return pd.DataFrame(rows)


if __name__ == "__main__":
    run_all()

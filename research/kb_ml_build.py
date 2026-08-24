"""kb-ml: build the market x minute feature matrix for the KXBTC15M ML attempt.

Owned by study `kb-ml`.  READ-ONLY over data/kalshi_corpus/*.  Writes only to the
session scratchpad.

Sample unit  : (market, decision minute) with tau = min_to_close in 1..14.
Decision time: t = close_ts - 60*tau  (the end of the candle bucket, which is the
               only instant whose Kalshi quote has an unambiguous timestamp).
Information  : everything strictly at or before t.  BTC 1-second bars are used
               only for seconds s with s+1 <= t.
Targets      : y_settle (official outcome), and forward binary mid changes.
"""
import os, time, json
import numpy as np
import pandas as pd
import duckdb

CORP = "/home/user/quant/data/kalshi_corpus"
SCRATCH = "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad/kbml"
os.makedirs(SCRATCH, exist_ok=True)
OUT = os.path.join(SCRATCH, "panel.parquet")

# ---------------------------------------------------------------- BTC 1s block
RET_H = [10, 30, 60, 120, 300, 600, 900, 1800, 3600]
RV_W = [60, 300, 900, 3600, 14400]
AVG_W = [5, 10, 30, 60]


def rolling_sum(a, w):
    """causal rolling sum of length w, NaN-safe (NaNs treated as 0, count tracked)."""
    v = np.nan_to_num(a, nan=0.0)
    c = np.isfinite(a).astype(np.float64)
    cs = np.concatenate([[0.0], np.cumsum(v)])
    cc = np.concatenate([[0.0], np.cumsum(c)])
    s = cs[w:] - cs[:-w]
    n = cc[w:] - cc[:-w]
    out_s = np.full(a.shape, np.nan)
    out_n = np.full(a.shape, np.nan)
    out_s[w - 1:] = s
    out_n[w - 1:] = n
    return out_s, out_n


def build_btc():
    t0 = time.time()
    b = pd.read_parquet(os.path.join(CORP, "btc_1s.parquet"),
                        columns=["sec", "close_ff", "stale_s", "volume", "trades",
                                 "kr_close_ff", "kr_stale_s"])
    sec0 = int(b["sec"].iloc[0])
    assert (np.diff(b["sec"].values) == 1).all(), "btc_1s grid not contiguous"
    p = b["close_ff"].to_numpy(np.float64).copy()
    stale = b["stale_s"].to_numpy(np.float64)
    p[(stale > 300) | (stale < 0) | ~np.isfinite(stale)] = np.nan
    kp = b["kr_close_ff"].to_numpy(np.float64).copy()
    kst = b["kr_stale_s"].to_numpy(np.float64)
    kp[(kst > 300) | (kst < 0) | ~np.isfinite(kst)] = np.nan
    vol = b["volume"].to_numpy(np.float64)
    ntr = b["trades"].to_numpy(np.float64)
    del b

    F = {"p": p}
    lp = np.log(p)
    F["lp"] = lp
    # trailing averages of the level (the settlement is an average, so an average
    # is the right estimator of the level as well as being less microstructure-noisy)
    for w in AVG_W:
        s, n = rolling_sum(p, w)
        F[f"avg{w}"] = np.where(n >= max(1, w // 4), s / np.maximum(n, 1), np.nan)
    # returns
    for h in RET_H:
        r = np.full(lp.shape, np.nan)
        r[h:] = lp[h:] - lp[:-h]
        F[f"ret{h}"] = r * 1e4  # bps
    # realized vol from 1s returns
    r1 = np.full(lp.shape, np.nan)
    r1[1:] = lp[1:] - lp[:-1]
    r1sq = r1 ** 2
    for w in RV_W:
        s, n = rolling_sum(r1sq, w)
        F[f"rv{w}"] = np.sqrt(np.where(n >= w * 0.2, s / np.maximum(n, 1) * w, np.nan)) * 1e4
    # vol-of-vol: dispersion of the 60s rv over the last 900s
    rv60 = F["rv60"]
    s, n = rolling_sum(rv60, 900)
    mu = np.where(n >= 200, s / np.maximum(n, 1), np.nan)
    s2, n2 = rolling_sum(rv60 ** 2, 900)
    mu2 = np.where(n2 >= 200, s2 / np.maximum(n2, 1), np.nan)
    F["volvol900"] = np.sqrt(np.maximum(mu2 - mu ** 2, 0))
    # tape intensity
    for w in (60, 300):
        s, _ = rolling_sum(vol, w)
        F[f"btcvol{w}"] = s
        s, _ = rolling_sum(ntr, w)
        F[f"btctr{w}"] = s
    # USD-vs-USDT spot spread (Kraken is a BRTI constituent; only ~31% coverage)
    F["kr_basis_bps"] = (np.log(p) - np.log(kp)) * 1e4
    F["stale_s"] = stale
    print(f"  btc block: {len(F)} series in {time.time()-t0:.0f}s")
    return sec0, F


# ---------------------------------------------------------------- main build
def main():
    sec0, F = build_btc()
    N = len(F["p"])

    def at(idx, name):
        """value of series `name` at absolute epoch seconds `idx` (vectorised)."""
        j = idx - sec0
        ok = (j >= 0) & (j < N)
        out = np.full(len(j), np.nan)
        out[ok] = F[name][j[ok]]
        return out

    mk = pd.read_parquet(os.path.join(CORP, "markets.parquet"))
    mk = mk[(mk.source == "api_full") & mk.result.notna()].copy()
    mk = mk[mk.strike_filled.notna() & mk.expiration_value_filled.notna()]
    mk["y"] = (mk.result == "yes").astype(np.int8)
    mk = mk.sort_values("close_ts").reset_index(drop=True)
    print(f"markets: {len(mk)}  yes={mk.y.mean():.4f}")

    cd = pd.read_parquet(os.path.join(CORP, "candles.parquet"))
    cd = cd[(cd.min_to_close >= 0) & (cd.min_to_close <= 15)].copy()
    cd["m"] = cd.min_to_close.astype(int)

    tm = pd.read_parquet(os.path.join(SCRATCH, "trade_minute.parquet"))

    df = cd.merge(mk[["ticker", "close_ts", "open_ts", "strike_filled",
                      "expiration_value_filled", "y", "volume", "open_interest"]]
                  .rename(columns={"volume": "mkt_volume", "open_interest": "mkt_oi"}),
                  on="ticker", how="inner")
    df = df.merge(tm, on=["ticker", "m"], how="left")
    df = df.sort_values(["close_ts", "ticker", "m"], ascending=[True, True, False]).reset_index(drop=True)
    # sanity: bucket end must equal close_ts - 60*m
    bad = (df.end_period_ts != df.close_ts - 60 * df.m).sum()
    assert bad == 0, f"{bad} candle buckets mis-aligned"

    # ---- Kalshi binary quote features (state at the bucket end = decision time)
    df["k_bid"] = df.yes_bid_close
    df["k_ask"] = df.yes_ask_close
    df["k_mid"] = (df.k_bid + df.k_ask) / 2.0
    df["k_spread"] = df.k_ask - df.k_bid
    df["k_last"] = df.price_close
    df["k_lastmid"] = df.k_last - df.k_mid
    df["k_vol"] = df.volume
    df["k_oi"] = df.open_interest

    g = df.groupby("ticker", sort=False)
    # NOTE rows are ordered m descending (14 -> 0) inside a market, i.e. FORWARD in time.
    for lag in (1, 2, 3, 5):
        df[f"k_mid_l{lag}"] = g["k_mid"].shift(lag)
        df[f"k_dmid{lag}"] = df.k_mid - df[f"k_mid_l{lag}"]
    df["k_mid_open"] = g["k_mid"].transform("first")
    df["k_dmid_open"] = df.k_mid - df.k_mid_open
    df["k_cumvol"] = g["k_vol"].cumsum()
    df["k_doi"] = df.k_oi - g["k_oi"].shift(1)
    df["k_spread_l1"] = g["k_spread"].shift(1)
    df["k_vol_l1"] = g["k_vol"].shift(1)
    for c in ["tr_ct", "tr_n", "tr_ct_yes", "tr_ct_big", "tr_ct_big_yes", "tr_ct_hitask"]:
        df[c] = df[c].fillna(0.0)
        df["cum_" + c] = g[c].cumsum()
    df["tr_imb"] = np.where(df.tr_ct > 0, 2 * df.tr_ct_yes / df.tr_ct - 1, np.nan)
    df["tr_imb_cum"] = np.where(df.cum_tr_ct > 0, 2 * df.cum_tr_ct_yes / df.cum_tr_ct - 1, np.nan)
    df["tr_imb_big"] = np.where(df.tr_ct_big > 0, 2 * df.tr_ct_big_yes / df.tr_ct_big - 1, np.nan)
    df["tr_askshare"] = np.where(df.tr_ct > 0, df.tr_ct_hitask / df.tr_ct, np.nan)
    df["tr_vwap_mid"] = df.tr_vwap_c - df.k_mid
    df["tr_range"] = df.tr_hi_c - df.tr_lo_c
    df["tr_logsz"] = np.log1p(df.tr_sz_mean)
    df["tr_logct"] = np.log1p(df.tr_ct)
    df["tr_tail10_share"] = np.where(df.tr_ct > 0, df.tr_ct_tail10 / df.tr_ct, np.nan)

    # ---- forward targets on the binary itself (mid change over the next k minutes)
    for k in (1, 2, 3):
        df[f"fwd_mid{k}"] = g["k_mid"].shift(-k)
        df[f"y_dmid{k}"] = df[f"fwd_mid{k}"] - df.k_mid
    df["fwd_bid1"] = g["k_bid"].shift(-1)
    df["fwd_ask1"] = g["k_ask"].shift(-1)

    # ---- BTC features at the decision second
    t = df.close_ts.to_numpy() - 60 * df.m.to_numpy()
    df["t_sec"] = t
    tq = t - 1                     # last fully-closed 1-second bar at time t
    for name in list(F.keys()):
        if name in ("lp",):
            continue
        df["b_" + name] = at(tq, name)
    # strike proxy: the same 60s-average construction, over [open-60, open)
    strike_px = at(df.open_ts.to_numpy() - 1, "avg60")
    df["b_strike_px"] = strike_px
    for w in AVG_W:
        df[f"mny{w}_bps"] = 1e4 * (np.log(df["b_avg" + str(w)]) - np.log(strike_px))
    df["mny_last_bps"] = 1e4 * (np.log(df.b_p) - np.log(strike_px))

    # ---- averaging-aware normalisation (tau_eff = tau - 2/3 minutes)
    tau_min = df.m.astype(float)
    df["tau_min"] = tau_min
    tau_eff_s = np.maximum((tau_min - 2.0 / 3.0) * 60.0, 1.0)
    df["tau_eff_s"] = tau_eff_s
    for rvw in RV_W:
        sig = df["b_rv" + str(rvw)] / np.sqrt(rvw)       # bps per sqrt(second)
        df[f"sig1s_{rvw}"] = sig
        df[f"z{rvw}"] = df.mny10_bps / (sig * np.sqrt(tau_eff_s))
    # the closed-form fair value from the trailing-vol model (k=0.75 from kalshi-backtest)
    from scipy.stats import norm
    df["fv_model"] = norm.cdf(df.mny10_bps / (0.75 * df.sig1s_900 * np.sqrt(tau_eff_s)))
    df["fv_model_rv300"] = norm.cdf(df.mny10_bps / (0.75 * df.sig1s_300 * np.sqrt(tau_eff_s)))

    # ---- context
    ct = pd.to_datetime(df.close_ts, unit="s", utc=True)
    df["hour_utc"] = ct.dt.hour
    df["dow"] = ct.dt.dayofweek
    df["quarter_of_hour"] = (ct.dt.minute // 15)
    df["day"] = ct.dt.floor("D")
    # trailing regime + previous-market outcomes (strictly causal: known at open_ts)
    mk2 = mk[["ticker", "close_ts", "y", "strike_filled", "expiration_value_filled", "volume"]].copy()
    mk2["move_bps"] = 1e4 * (np.log(mk2.expiration_value_filled) - np.log(mk2.strike_filled))
    mk2 = mk2.sort_values("close_ts").reset_index(drop=True)
    for lag in (1, 2, 3, 4):
        mk2[f"prev_y{lag}"] = mk2.y.shift(lag)
        mk2[f"prev_move{lag}"] = mk2.move_bps.shift(lag)
    mk2["prev_absmove_mean4"] = mk2.move_bps.abs().shift(1).rolling(4).mean()
    mk2["prev_absmove_mean96"] = mk2.move_bps.abs().shift(1).rolling(96).mean()
    mk2["prev_y_mean8"] = mk2.y.shift(1).rolling(8).mean()
    mk2["prev_logvol4"] = np.log1p(mk2.volume.shift(1).rolling(4).mean())
    keep = ["ticker"] + [c for c in mk2.columns if c.startswith("prev_")]
    df = df.merge(mk2[keep], on="ticker", how="left")

    # market age within the corpus (for a drift check)
    df["mkt_idx"] = df.close_ts.rank(method="dense").astype(int)

    df.to_parquet(OUT, index=False)
    print(f"panel: {df.shape} -> {OUT}")
    print(df.groupby("m").size().to_string())
    return df


if __name__ == "__main__":
    main()

#!/usr/bin/env python
"""kb-micro: build the market x minute panel for the Kalshi-own-microstructure study.

Joins candles.parquet (1-min yes_bid/yes_ask/price OHLC) to markets.parquet
(published strike + official settlement) and to btc_1s.parquet (BTC reference,
Bybit perp 1s bars).  Produces, per market-minute:
    mid_c, spread_c, quoted bid/ask, volume
    btc avg60 at the bucket end (matched to the settlement construction)
    de-biased log-moneyness vs the published strike, in bps
    causal EWMA vol, model fair value pfair (cents), its delta
No future data anywhere: the vol EWMA and the basis de-bias use only strictly
earlier markets / minutes.

Output: reports/kb_micro_panel.parquet  (not a findings file; intermediate)
"""
import numpy as np
import pandas as pd
from scipy.stats import norm
import os

ROOT = "/home/user/quant"
OUT = os.path.join(ROOT, "reports", "kb_micro_panel.parquet")


def build():
    mk = pd.read_parquet(os.path.join(ROOT, "data/kalshi_corpus/markets.parquet"),
                         columns=["ticker", "close_ts", "open_ts", "strike_filled",
                                  "expiration_value_filled", "result", "volume", "source"])
    mk = mk.rename(columns={"strike_filled": "K", "expiration_value_filled": "settle"})
    mk = mk[mk["K"].notna() & mk["settle"].notna()].copy()
    mk = mk.sort_values("close_ts").reset_index(drop=True)

    # ---- BTC 1s -> 60s trailing average (settlement construction) ----
    btc = pd.read_parquet(os.path.join(ROOT, "data/kalshi_corpus/btc_1s.parquet"),
                          columns=["sec", "close_ff", "stale_s"])
    btc = btc.sort_values("sec").reset_index(drop=True)
    sec0 = int(btc["sec"].iloc[0])
    n = len(btc)
    assert int(btc["sec"].iloc[-1]) - sec0 + 1 == n, "btc_1s not a dense second grid"
    px = btc["close_ff"].to_numpy(dtype=float)
    stale = btc["stale_s"].to_numpy(dtype=float)
    ok = np.isfinite(px) & (stale <= 300)
    pxo = np.where(ok, px, 0.0)
    cs = np.concatenate([[0.0], np.cumsum(pxo)])
    ck = np.concatenate([[0.0], np.cumsum(ok.astype(float))])
    W = 60
    # avg over [i-59, i] inclusive
    cnt = ck[W:] - ck[:-W]
    tot = cs[W:] - cs[:-W]
    avg60 = np.full(n, np.nan)
    avg60[W - 1:] = np.where(cnt >= 45, tot / np.maximum(cnt, 1), np.nan)

    def avg60_at(secs):
        idx = np.asarray(secs, dtype=np.int64) - sec0
        out = np.full(len(idx), np.nan)
        m = (idx >= 0) & (idx < n)
        out[m] = avg60[idx[m]]
        return out

    # short trailing averages: phase-aligned BTC reference for MICROSTRUCTURE work.
    # avg60 lags instantaneous BTC by ~30 s, which by itself makes any series that
    # tracks BTC "predict" the next change of avg60.  Never use avg60 as a
    # contemporaneous control in a 1-minute regression.
    def mk_avgW(WW, minc):
        c2 = np.concatenate([[0.0], np.cumsum(pxo)])
        k2 = np.concatenate([[0.0], np.cumsum(ok.astype(float))])
        cn = k2[WW:] - k2[:-WW]
        tt = c2[WW:] - c2[:-WW]
        a = np.full(n, np.nan)
        a[WW - 1:] = np.where(cn >= minc, tt / np.maximum(cn, 1), np.nan)
        return a

    avg10 = mk_avgW(10, 4)
    avg30 = mk_avgW(30, 12)

    def at(arr, secs):
        idx = np.asarray(secs, dtype=np.int64) - sec0
        out = np.full(len(idx), np.nan)
        m = (idx >= 0) & (idx < n)
        out[m] = arr[idx[m]]
        return out

    # ---- causal EWMA vol of BTC 1-min log returns (bps per minute) ----
    first_min = ((sec0 + W - 1) + 59) // 60 * 60
    last_min = (sec0 + n - 1) // 60 * 60
    minute_sec = np.arange(first_min, last_min + 1, 60, dtype=np.int64)
    mavg = avg60_at(minute_sec)
    lr = np.diff(np.log(mavg)) * 1e4          # bps, minute t-1 -> t
    lr = np.concatenate([[np.nan], lr])
    hl = 120.0                                 # 2h halflife (winner in kalshi-backtest)
    lam = 0.5 ** (1.0 / hl)
    var = np.full(len(lr), np.nan)
    v = np.nan
    for i in range(len(lr)):
        var[i] = v                             # value BEFORE absorbing return i => causal
        r = lr[i]
        if np.isfinite(r):
            v = r * r if not np.isfinite(v) else lam * v + (1 - lam) * r * r
    sig1m = np.sqrt(var)                       # bps per sqrt(minute), known at minute end
    sig_map = pd.Series(sig1m, index=minute_sec)
    sig_min0 = int(minute_sec[0])

    # ---- basis de-bias: trailing median over previous 4 settled markets ----
    mk["btc_at_close"] = avg60_at(mk["close_ts"].to_numpy())
    mk["basis_bps"] = 1e4 * np.log(mk["btc_at_close"] / mk["settle"])
    mk["basis_tr"] = mk["basis_bps"].shift(1).rolling(4, min_periods=2).median()

    # ---- candles ----
    cd = pd.read_parquet(os.path.join(ROOT, "data/kalshi_corpus/candles.parquet"),
                         columns=["ticker", "end_period_ts", "min_to_close",
                                  "price_close", "price_open", "price_mean",
                                  "yes_bid_close", "yes_ask_close",
                                  "yes_bid_open", "yes_ask_open",
                                  "volume", "open_interest"])
    cd = cd.merge(mk[["ticker", "close_ts", "open_ts", "K", "settle", "result",
                      "basis_tr", "volume"]].rename(columns={"volume": "mkt_volume"}),
                  on="ticker", how="inner")
    cd = cd.sort_values(["close_ts", "ticker", "end_period_ts"]).reset_index(drop=True)

    cd["btc60"] = avg60_at(cd["end_period_ts"].to_numpy())
    cd["btc10"] = at(avg10, cd["end_period_ts"].to_numpy())
    cd["btc30"] = at(avg30, cd["end_period_ts"].to_numpy())
    _ix = (cd["end_period_ts"].to_numpy(dtype=np.int64) - sig_min0) // 60
    _v = np.full(len(cd), np.nan)
    _m = (_ix >= 0) & (_ix < len(sig1m))
    _v[_m] = sig1m[_ix[_m]]
    cd["sig1m"] = _v

    # moneyness in bps vs published strike, de-biased.
    # PRIMARY = btc10 (phase-aligned, ~5 s lag).  m60 kept only for reference.
    cd["m_bps"] = 1e4 * np.log(cd["btc10"] / cd["K"]) - cd["basis_tr"]
    cd["m_bps60"] = 1e4 * np.log(cd["btc60"] / cd["K"]) - cd["basis_tr"]
    cd["m_bps30"] = 1e4 * np.log(cd["btc30"] / cd["K"]) - cd["basis_tr"]
    tau = cd["min_to_close"].to_numpy(dtype=float)
    tau_eff = np.maximum(tau - 2.0 / 3.0, 1.0 / 60.0)
    KVOL = 0.75                                 # vol multiplier fitted on train in wave-2
    sd = KVOL * cd["sig1m"].to_numpy() * np.sqrt(tau_eff)
    z = cd["m_bps"].to_numpy() / np.maximum(sd, 1e-9)
    cd["z"] = z
    cd["sd_bps"] = sd
    cd["pfair_c"] = 100.0 * norm.cdf(z)
    cd["delta_c_per_bp"] = 100.0 * norm.pdf(z) / np.maximum(sd, 1e-9)

    # quotes
    b = cd["yes_bid_close"].to_numpy(dtype=float)
    a = cd["yes_ask_close"].to_numpy(dtype=float)
    two = (b > 0) & (a < 100) & (a > b)
    cd["two_sided"] = two
    cd["mid_c"] = np.where(two, (a + b) / 2.0, np.nan)
    cd["spread_c"] = np.where(two, a - b, np.nan)
    bo = cd["yes_bid_open"].to_numpy(dtype=float)
    ao = cd["yes_ask_open"].to_numpy(dtype=float)
    two_o = (bo > 0) & (ao < 100) & (ao > bo)
    cd["mid_open_c"] = np.where(two_o, (ao + bo) / 2.0, np.nan)

    cd["hour_utc"] = ((cd["end_period_ts"] // 3600) % 24).astype(int)
    cd["y"] = (cd["result"] == "yes").astype(float)
    cd.to_parquet(OUT, index=False)
    print("wrote", OUT, cd.shape)
    print(cd[["min_to_close", "mid_c", "spread_c", "pfair_c", "z", "sig1m"]].describe().to_string())
    print("two_sided share", two.mean(), " btc60 finite", np.isfinite(cd["btc60"]).mean())
    return cd


if __name__ == "__main__":
    build()

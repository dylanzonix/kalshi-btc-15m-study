"""Analysis stage for the Kalshi KXBTC15M backtest. See kalshi_backtest.py docstring.

Run: .venv/bin/python research/kalshi_backtest.py analyze
"""
import calendar
import glob
import json
import math
import os
import time

import numpy as np
import pandas as pd
from scipy.stats import norm

SCRATCH = "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad"
MARKETS_F = os.path.join(SCRATCH, "kxbtc15m_markets.jsonl")
CANDLES_F = os.path.join(SCRATCH, "kxbtc15m_candles.jsonl")
RAW = "/home/user/quant/data/raw"
REPORT = "/home/user/quant/reports/kalshi_backtest.csv"

KCOLS = ["open_time", "open", "high", "low", "close", "volume", "close_time",
         "quote_volume", "count", "taker_buy_volume", "taker_buy_quote_volume", "ignore"]

TRAIN_END = calendar.timegm(time.strptime("2026-07-16T00:00:00Z", "%Y-%m-%dT%H:%M:%SZ"))
BINANCE_END = calendar.timegm(time.strptime("2026-08-22T00:00:00Z", "%Y-%m-%dT%H:%M:%SZ"))


def ts(s):
    return calendar.timegm(time.strptime(s, "%Y-%m-%dT%H:%M:%SZ"))


def load_binance():
    files = sorted(glob.glob(f"{RAW}/monthly/klines/BTCUSDT/1m/BTCUSDT-1m-2026-0[678].zip")) + \
            sorted(glob.glob(f"{RAW}/daily/klines/BTCUSDT/1m/BTCUSDT-1m-2026-08-*.zip"))
    parts = []
    for f in files:
        df = pd.read_csv(f, header=None, names=KCOLS)
        if isinstance(df.iloc[0]["open_time"], str) and not str(df.iloc[0]["open_time"]).isdigit():
            df = df.iloc[1:].reset_index(drop=True)
        parts.append(df)
    b = pd.concat(parts, ignore_index=True)
    for c in ["open_time", "open", "high", "low", "close", "volume", "quote_volume"]:
        b[c] = pd.to_numeric(b[c])
    b = b.drop_duplicates("open_time").sort_values("open_time").reset_index(drop=True)
    b["end_ts"] = (b["open_time"] // 1000 + 60).astype(np.int64)  # bar covers [end-60, end)
    b["vwap"] = np.where(b["volume"] > 0, b["quote_volume"] / b["volume"], b["close"])
    b["r"] = np.log(b["close"]).diff()
    r2 = b["r"] ** 2
    # trailing vol estimators, indexed by bar END time (uses returns through that bar only)
    for h in (120, 240, 360):
        b[f"sig_ewma{h}"] = np.sqrt(r2.ewm(halflife=h).mean())
    b["sig_roll24h"] = np.sqrt(r2.rolling(1440, min_periods=720).mean())
    return b.set_index("end_ts")


def load_markets():
    ms = [json.loads(l) for l in open(MARKETS_F)]
    out = {}
    for m in ms:
        if m["result"] not in ("yes", "no") or not m.get("floor_strike") \
                or not m.get("expiration_value"):
            continue
        out[m["ticker"]] = dict(
            ticker=m["ticker"], open_ts=ts(m["open_time"]), close_ts=ts(m["close_time"]),
            strike=float(m["floor_strike"]), settle=float(m["expiration_value"]),
            result=1 if m["result"] == "yes" else 0, volume=float(m["volume_fp"] or 0))
    return out


def load_candles():
    out = {}
    for l in open(CANDLES_F):
        d = json.loads(l)
        if "error" in d or not d.get("candlesticks"):
            continue
        rows = {}
        for c in d["candlesticks"]:
            t = int(c["end_period_ts"])
            try:
                bid = float(c["yes_bid"]["close_dollars"])
                ask = float(c["yes_ask"]["close_dollars"])
            except (KeyError, TypeError):
                continue
            rows[t] = (bid, ask)
        out[d["ticker"]] = rows
    return out


def fee(p):
    """Kalshi taker fee per contract, un-ceiled: 0.07*P*(1-P) dollars."""
    return 0.07 * p * (1 - p)


def build_obs(mkts, candles, bin1m, sig_col, k_vol=1.0):
    """One row per (market, decision-minute): model P, quotes, outcome."""
    idx = bin1m.index
    close_s = bin1m["close"]
    vwap_s = bin1m["vwap"]
    sig_s = bin1m[sig_col]
    rows = []
    for tk, cd in candles.items():
        m = mkts.get(tk)
        if m is None or m["close_ts"] > BINANCE_END:
            continue
        o, c = m["open_ts"], m["close_ts"]
        if o not in idx or c not in idx:
            continue
        kb = vwap_s.get(o)          # strike proxy: vwap of Binance bar ending at open
        settle_proxy = vwap_s.get(c)
        if not (kb and kb > 0):
            continue
        for t in range(o + 60, c - 60, 60):   # tau = 14 .. 2 min
            q = cd.get(t)
            if q is None or t not in idx:
                continue
            bid, ask = q
            p_t = close_s.get(t)
            sg = sig_s.get(t)
            if p_t is None or sg is None or not np.isfinite(sg) or sg <= 0:
                continue
            tau = (c - t) / 60.0
            tau_eff = tau - 2.0 / 3.0
            d = math.log(p_t / kb)
            pm = norm.cdf(d / (k_vol * sg * math.sqrt(tau_eff)))
            rows.append((tk, t, tau, bid, ask, pm, m["result"], m["close_ts"],
                         m["strike"], m["settle"], settle_proxy, kb, m["volume"]))
    df = pd.DataFrame(rows, columns=["ticker", "t", "tau", "bid", "ask", "p_model",
                                     "y", "close_ts", "strike", "settle",
                                     "settle_proxy", "strike_proxy", "mkt_vol"])
    df["mid"] = (df["bid"] + df["ask"]) / 2
    df["train"] = df["close_ts"] < TRAIN_END
    return df


def backtest(df, margin, delay=0):
    """One position per market: first minute where model clears quote by margin.

    delay=0: fill at the SAME minute's quote close (optimistic — quote may be
    stale vs the Binance print used for the signal).
    delay=1: trigger at minute t, fill at minute t+60's quote close
    (conservative — includes real adverse selection of a 1-min delay).
    """
    trades = []
    for tk, g in df.groupby("ticker", sort=False):
        g = g.sort_values("t")
        by_t = {int(r["t"]): r for _, r in g.iterrows()}
        tradable = g[(g["ask"] < 0.99) & (g["bid"] > 0.01) & (g["ask"] > g["bid"] - 1e-9)]
        for _, r in tradable.iterrows():
            side = None
            if r["p_model"] > r["ask"] + margin:
                side = "yes"
            elif r["p_model"] < r["bid"] - margin:
                side = "no"
            if side is None:
                continue
            fr = r if delay == 0 else by_t.get(int(r["t"]) + 60)
            if fr is None:
                break  # no next-minute quote; trade dies
            price = fr["ask"] if side == "yes" else 1 - fr["bid"]
            if not (0.01 < price < 0.99):
                break
            won = r["y"] if side == "yes" else 1 - r["y"]
            gross = won - price
            pnl = gross - fee(price)
            trades.append((tk, side, r["t"], r["tau"], price, r["p_model"],
                           r["y"], gross, pnl, r["train"], r["close_ts"]))
            break
    return pd.DataFrame(trades, columns=["ticker", "side", "t", "tau", "price",
                                         "p_model", "y", "gross", "net", "train",
                                         "close_ts"])


def brier(p, y):
    return float(np.mean((p - y) ** 2))


def main():
    print("loading binance...", flush=True)
    b = load_binance()
    mkts = load_markets()
    candles = load_candles()
    print(f"binance bars={len(b)}, markets={len(mkts)}, candle sets={len(candles)}")

    # ---- settlement-basis check: official BRTI print vs Binance proxy
    rows = []
    for tk, m in mkts.items():
        if m["close_ts"] > BINANCE_END or m["close_ts"] not in b.index:
            continue
        sp = b["vwap"].get(m["close_ts"])
        kb = b["vwap"].get(m["open_ts"])
        if sp and kb:
            rows.append((m["settle"], sp, m["strike"], kb, m["result"]))
    bs = pd.DataFrame(rows, columns=["settle", "settle_proxy", "strike", "strike_proxy", "y"])
    bs["basis_bps"] = (bs["settle"] / bs["settle_proxy"] - 1) * 1e4
    proxy_up = (bs["settle_proxy"] >= bs["strike_proxy"]).astype(int)
    agree = float((proxy_up == bs["y"]).mean())
    print("\n=== BASIS: BRTI settle vs Binance vwap proxy ===")
    print(bs["basis_bps"].describe().round(2))
    print(f"sign agreement (proxy outcome vs official result): {agree:.4f}  n={len(bs)}")

    # ---- fit on train: vol spec + multiplier by Brier
    fit = []
    for sc in ["sig_ewma120", "sig_ewma240", "sig_ewma360", "sig_roll24h"]:
        df0 = build_obs(mkts, candles, b, sc, 1.0)
        tr = df0[df0["train"]]
        # refit multiplier analytically-ish via grid
        best = None
        for k in np.arange(0.40, 1.85, 0.05):
            z = norm.ppf(np.clip(tr["p_model"], 1e-9, 1 - 1e-9))  # z = d/(sig*sqrt)
            pk = norm.cdf(z / k)
            bsc = brier(pk, tr["y"])
            if best is None or bsc < best[1]:
                best = (k, bsc)
        fit.append((sc, best[0], best[1]))
        print(f"train fit {sc}: k*={best[0]:.2f} brier={best[1]:.5f} (n={len(tr)})")
    fit.sort(key=lambda x: x[2])
    sig_col, k_vol, _ = fit[0]
    print(f"CHOSEN vol spec: {sig_col}, k={k_vol:.2f}")

    df = build_obs(mkts, candles, b, sig_col, k_vol)
    tr, te = df[df["train"]], df[~df["train"]]

    # ---- calibration of market mid prices (test set only, tau buckets)
    print("\n=== CALIBRATION: market mid vs realized (all obs) ===")
    for tau in (10, 5, 2):
        sub = df[df["tau"] == tau]
        cal = sub.groupby(pd.cut(sub["mid"], np.arange(0, 1.01, 0.1)), observed=False).agg(
            n=("y", "size"), mid=("mid", "mean"), win=("y", "mean"))
        st = sub[~sub["train"]]
        print(f"\ntau={tau}min  brier(mid)={brier(sub['mid'], sub['y']):.5f} "
              f"brier(model)={brier(sub['p_model'], sub['y']):.5f} n={len(sub)} | "
              f"TEST-only: mid={brier(st['mid'], st['y']):.5f} "
              f"model={brier(st['p_model'], st['y']):.5f} n={len(st)}")
        print(cal.round(3).to_string())

    # ---- margin sweep, walk-forward
    out = []
    for margin in [0.02, 0.03, 0.04, 0.05, 0.06, 0.08, 0.10]:
      for delay in (0, 1):
        t_all = backtest(df, margin, delay)
        for label, seg in [("train", t_all[t_all["train"]]), ("test", t_all[~t_all["train"]])]:
            if len(seg) == 0:
                out.append(dict(margin=margin, delay=delay, seg=label, n=0)); continue
            days = (seg["close_ts"].max() - seg["close_ts"].min()) / 86400 + 1
            out.append(dict(
                margin=margin, delay=delay, seg=label, n=len(seg),
                n_yes=int((seg["side"] == "yes").sum()),
                hit=round(float((seg["net"] > 0).mean()), 4),
                gross_pc=round(float(seg["gross"].mean()), 4),
                net_pc=round(float(seg["net"].mean()), 4),
                net_t=round(float(seg["net"].mean() / (seg["net"].std() / math.sqrt(len(seg)))), 2)
                if seg["net"].std() > 0 else np.nan,
                avg_price=round(float(seg["price"].mean()), 3),
                avg_tau=round(float(seg["tau"].mean()), 2),
                trades_per_day=round(len(seg) / days, 1),
                net_total=round(float(seg["net"].sum()), 2)))
    sweep = pd.DataFrame(out)
    print("\n=== MARGIN SWEEP (per-contract $; net incl. 0.07*P*(1-P) fee) ===")
    print(sweep.to_string(index=False))
    sweep.to_csv(REPORT, index=False)
    print(f"\nwrote {REPORT}")

    # pick margin by train net_total, dump that config's trades for capacity math
    trn = sweep[(sweep["seg"] == "train") & (sweep["n"] > 30) & (sweep["delay"] == 1)]
    if len(trn):
        m_star = float(trn.loc[trn["net_total"].idxmax(), "margin"])
        for dl in (0, 1):
            backtest(df, m_star, dl).to_parquet(
                os.path.join(SCRATCH, f"trades_mstar_d{dl}.parquet"))
        print(f"chosen margin (train delay=1 net_total): {m_star}; trades saved")

    # persist chosen-model obs summary for findings
    df.to_parquet(os.path.join(SCRATCH, "obs.parquet"))
    print("saved obs.parquet; sig=", sig_col, "k=", k_vol)


if __name__ == "__main__":
    main()

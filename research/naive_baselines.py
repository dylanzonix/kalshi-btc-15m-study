"""Naive baseline kills — calibration study (hypothesis 8).

Purpose: verify the harness does NOT hand out free positives. Run the classic
naive strategies through src/engine.py on BTCUSDT and SOLUSDT 1m-derived bars,
gross and net of costs. Expectation: everything ~zero or negative net. If any
naive thing shows net Sharpe > 1, suspect a harness leak.

Strategies (all signal-on-close-t, engine fills at open t+1):
  a) momentum: sign of trailing 1h / 4h / 24h return, hourly bars, hourly rebal
  b) mean reversion: fade trailing 1h move when |move| > 2 * trailing sigma
     (rolling 168h std of 1h returns, shifted — past-only), hold 1/2/4 hours
  c) RSI(14) daily: long if RSI<30, short if RSI>70, else flat, daily rebal

No parameters are tuned. Split-half (H1/H2) reported for every run as a
stability check, plus full-period. Funding is NOT applied (price-only signals;
we are testing the price engine, not carry).
"""
import glob
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import engine

RAW = os.path.join(os.path.dirname(__file__), "..", "data", "raw")
OUT = os.path.join(os.path.dirname(__file__), "..", "reports")
os.makedirs(OUT, exist_ok=True)

SYMS = ["BTCUSDT", "SOLUSDT"]
KCOLS = ["open_time", "open", "high", "low", "close", "volume", "close_time",
         "quote_volume", "count", "taker_buy_volume", "taker_buy_quote_volume", "ignore"]


def read_klines(path):
    try:
        d = pd.read_csv(path)
        if "open_time" not in d.columns:
            d = pd.read_csv(path, header=None, names=KCOLS)
        return d
    except Exception:
        return None


def load_1m(sym):
    files = sorted(glob.glob(f"{RAW}/monthly/klines/{sym}/1m/*.zip")) + \
            sorted(glob.glob(f"{RAW}/daily/klines/{sym}/1m/*.zip"))
    parts = [d for f in files if (d := read_klines(f)) is not None]
    df = pd.concat(parts, ignore_index=True)
    df["ts"] = pd.to_datetime(df["open_time"], unit="ms")
    df = df.drop_duplicates("ts").set_index("ts").sort_index()
    return df[["open", "high", "low", "close"]].astype(float)


def resample(df, rule):
    out = df.resample(rule).agg(
        {"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
    return out


# ---------------- signal builders (all past-only) ----------------

def momentum_target(bars, lookback_h):
    ret = bars["close"].pct_change(lookback_h)
    return np.sign(ret).fillna(0.0)


def meanrev_target(bars, hold_h, sigma_win=168, z=2.0):
    r1 = bars["close"].pct_change()
    sigma = r1.rolling(sigma_win).std().shift(1)  # past-only vol estimate
    trigger = r1.abs() > z * sigma
    entry = pd.Series(np.nan, index=bars.index)
    entry[trigger] = -np.sign(r1[trigger])
    # hold for hold_h bars: entry at t occupies targets t .. t+hold_h-1
    tgt = entry.ffill(limit=hold_h - 1).fillna(0.0) if hold_h > 1 else entry.fillna(0.0)
    return tgt, int(trigger.sum())


def rsi_wilder(close, n=14):
    delta = close.diff()
    up = delta.clip(lower=0.0)
    dn = (-delta).clip(lower=0.0)
    # Wilder smoothing = EMA with alpha 1/n
    au = up.ewm(alpha=1 / n, min_periods=n, adjust=False).mean()
    ad = dn.ewm(alpha=1 / n, min_periods=n, adjust=False).mean()
    rs = au / ad
    return 100 - 100 / (1 + rs)


def rsi_target(bars, n=14, lo=30, hi=70):
    rsi = rsi_wilder(bars["close"], n)
    tgt = pd.Series(0.0, index=bars.index)
    tgt[rsi < lo] = 1.0
    tgt[rsi > hi] = -1.0
    return tgt


# ---------------- runner ----------------

def run_one(bars, tgt, fee, slip):
    res = engine.run(bars, tgt, funding=None, fee=fee, slip=slip)
    s = res.summary()
    r = res.equity.pct_change().dropna()
    n = len(r)
    t = float(r.mean() / r.std() * np.sqrt(n)) if r.std() > 0 else 0.0
    s["t_stat"] = round(t, 2)
    s["n_bars"] = n
    return s


def periods(bars):
    mid = bars.index[len(bars) // 2]
    return {"full": bars, "H1": bars.loc[:mid], "H2": bars.loc[mid:]}


def main():
    rows = []
    for sym in SYMS:
        m1 = load_1m(sym)
        h1 = resample(m1, "1h")
        d1 = resample(m1, "1D")
        print(sym, "1m bars:", len(m1), h1.index[0], "->", h1.index[-1], flush=True)

        specs = []
        for lb in (1, 4, 24):
            specs.append((h1, f"momentum_{lb}h", momentum_target(h1, lb), None))
        for hold in (1, 2, 4):
            tgt, n_ev = meanrev_target(h1, hold)
            specs.append((h1, f"meanrev_2sig_hold{hold}h", tgt, n_ev))
        specs.append((d1, "rsi14_daily_30_70", rsi_target(d1), None))

        for bars, name, tgt, n_ev in specs:
            for pname, b in periods(bars).items():
                tt = tgt.reindex(b.index)
                for costs, (fee, slip) in {"net": (engine.TAKER_FEE, engine.SLIPPAGE),
                                           "gross": (0.0, 0.0)}.items():
                    s = run_one(b, tt, fee, slip)
                    row = {"symbol": sym, "strategy": name, "period": pname,
                           "costs": costs, **s}
                    if n_ev is not None and pname == "full":
                        row["n_events"] = n_ev
                    rows.append(row)
                    if pname == "full":
                        print(f"  {name:24s} {pname:4s} {costs:5s} "
                              f"sharpe={s['sharpe']:6.2f} tot={s['total_return']:8.4f} "
                              f"trades={s['n_trades']:6d} t={s['t_stat']:6.2f}", flush=True)

    df = pd.DataFrame(rows)
    df.to_csv(os.path.join(OUT, "baselines.csv"), index=False)
    print("\nwrote reports/baselines.csv,", len(df), "rows")


if __name__ == "__main__":
    main()

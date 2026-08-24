"""Liquidation-cascade event study.

Binance discontinued public liquidation dumps, so we reconstruct forced-flow
events from what forced closures mechanically produce: a sharp price move
accompanied by a sharp DROP in open interest (positions being closed, not
opened). Control group: equally sharp price moves WITHOUT the OI drop.

Question: after a liquidation-flavored move, does price keep going
(continuation) or snap back (reversion) over the next 5-60 minutes — and is
either effect bigger than round-trip costs (~14 bps taker+slip)?

Method notes for honesty:
  * Events use only bar-close information; forward returns start at the next
    bar's close (conservative: you couldn't have traded the event bar).
  * Events within 30 min of a prior event are dropped (no double counting).
  * Vol threshold is a rolling *past* window — no future info in detection.
"""
import glob
import os
import sys

import numpy as np
import pandas as pd

RAW = os.path.join(os.path.dirname(__file__), "..", "data", "raw")
OUT = os.path.join(os.path.dirname(__file__), "..", "reports")
os.makedirs(OUT, exist_ok=True)

SYMS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "DOGEUSDT", "XRPUSDT"]
KCOLS = ["open_time", "open", "high", "low", "close", "volume", "close_time",
         "quote_volume", "count", "taker_buy_volume", "taker_buy_quote_volume", "ignore"]
COST_BPS = 14.0  # taker in + taker out + slippage, bps
HORIZONS = [5, 15, 30, 60]  # minutes


def read_klines(path: str) -> pd.DataFrame | None:
    try:
        d = pd.read_csv(path)
        if "open_time" not in d.columns:
            d = pd.read_csv(path, header=None, names=KCOLS)
        return d
    except Exception:
        return None


def load_1m(sym: str) -> pd.DataFrame:
    files = sorted(glob.glob(f"{RAW}/monthly/klines/{sym}/1m/*.zip")) + \
            sorted(glob.glob(f"{RAW}/daily/klines/{sym}/1m/*.zip"))
    parts = [d for f in files if (d := read_klines(f)) is not None]
    df = pd.concat(parts, ignore_index=True)
    df["ts"] = pd.to_datetime(df["open_time"], unit="ms")
    df = df.drop_duplicates("ts").set_index("ts").sort_index()
    return df[["open", "high", "low", "close", "volume", "quote_volume",
               "taker_buy_quote_volume"]].astype(float)


def load_oi(sym: str) -> pd.Series:
    files = sorted(glob.glob(f"{RAW}/daily/metrics/{sym}/*.zip"))
    parts = []
    for f in files:
        try:
            d = pd.read_csv(f, usecols=["create_time", "sum_open_interest"])
            parts.append(d)
        except Exception:
            pass
    df = pd.concat(parts, ignore_index=True)
    df["ts"] = pd.to_datetime(df["create_time"])
    s = df.drop_duplicates("ts").set_index("ts").sort_index()["sum_open_interest"].astype(float)
    return s


def study(sym: str) -> tuple[pd.DataFrame, dict]:
    k1 = load_1m(sym)
    oi = load_oi(sym)

    # 5-minute frame aligned to OI sampling
    close5 = k1["close"].resample("5min").last()
    ret5 = close5.pct_change()
    vol5 = ret5.rolling(288, min_periods=100).std().shift(1)  # past 24h, excl current
    oi5 = oi.resample("5min").last().ffill(limit=6)
    doi5 = oi5.pct_change()

    df = pd.DataFrame({"close": close5, "ret": ret5, "sigma": vol5, "doi": doi5}).dropna()

    sharp = df["ret"].abs() > 2.0 * df["sigma"]
    oidrop = df["doi"] < -0.005
    ev_liq = df.index[sharp & oidrop]
    ev_ctl = df.index[sharp & (df["doi"] > -0.001)]  # sharp move, OI flat/up

    def thin(idx):
        keep, last = [], None
        for t in idx:
            if last is None or (t - last) > pd.Timedelta(minutes=30):
                keep.append(t); last = t
        return keep

    ev_liq, ev_ctl = thin(ev_liq), thin(ev_ctl)

    c1 = k1["close"]

    def fwd(events):
        rows = []
        for t in events:
            d = np.sign(df.loc[t, "ret"])
            base_t = t + pd.Timedelta(minutes=5)   # next completed 5m bar close
            if base_t not in c1.index:
                continue
            p0 = c1.loc[base_t]
            row = {"t": t, "dir": d}
            for h in HORIZONS:
                th = base_t + pd.Timedelta(minutes=h)
                if th in c1.index:
                    row[f"f{h}"] = d * (c1.loc[th] / p0 - 1) * 1e4  # signed bps, + = continuation
            rows.append(row)
        return pd.DataFrame(rows)

    L, C = fwd(ev_liq), fwd(ev_ctl)

    def stats(d: pd.DataFrame, name: str):
        out = {"group": name, "n": len(d)}
        for h in HORIZONS:
            col = d.get(f"f{h}")
            col = col.dropna() if col is not None else pd.Series(dtype=float)
            if len(col) > 5:
                m, s = col.mean(), col.std()
                out[f"mean_bps_{h}m"] = round(m, 1)
                out[f"t_{h}m"] = round(m / (s / np.sqrt(len(col))), 2)
                out[f"hit_{h}m"] = round((col > 0).mean(), 2)
        return out

    res = pd.DataFrame([stats(L, "liq_flavored"), stats(C, "sharp_no_liq")])
    res.insert(0, "symbol", sym)
    detail = {"sym": sym, "L": L, "C": C}
    return res, detail


def main():
    all_res, pooled_L, pooled_C = [], [], []
    for s in SYMS:
        try:
            r, d = study(s)
            all_res.append(r)
            pooled_L.append(d["L"]); pooled_C.append(d["C"])
            print(f"done {s}", file=sys.stderr)
        except Exception as e:
            print(f"FAIL {s}: {type(e).__name__}: {e}", file=sys.stderr)
    res = pd.concat(all_res, ignore_index=True)

    PL, PC = pd.concat(pooled_L), pd.concat(pooled_C)
    pooled = []
    for name, P in [("liq_flavored", PL), ("sharp_no_liq", PC)]:
        row = {"symbol": "POOLED", "group": name, "n": len(P)}
        for h in HORIZONS:
            col = P[f"f{h}"].dropna()
            m, s = col.mean(), col.std()
            row[f"mean_bps_{h}m"] = round(m, 1)
            row[f"t_{h}m"] = round(m / (s / np.sqrt(len(col))), 2)
            row[f"hit_{h}m"] = round((col > 0).mean(), 2)
        pooled.append(row)
    res = pd.concat([res, pd.DataFrame(pooled)], ignore_index=True)

    res.to_csv(f"{OUT}/cascade_study.csv", index=False)
    with pd.option_context("display.width", 250, "display.max_columns", 30):
        print(res.to_string(index=False))
    print(f"\n(positive mean_bps = continuation in the direction of the move; "
          f"round-trip cost ≈ {COST_BPS} bps)")


if __name__ == "__main__":
    main()

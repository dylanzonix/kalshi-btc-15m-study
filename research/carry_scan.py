"""Funding-rate carry scan across the whole Binance USDT-perp universe.

For every symbol: how much has the market been paying (annualized) to whoever
takes the unpopular side of the perp, how persistent is it, and — the part that
matters — how many dollars/year could a small player realistically extract
given the market's size. Capacity heuristic is deliberately conservative:
deployable = min(1% of median daily volume, 2% of open interest value).
Net edge haircut: 2%/yr for hedge costs + basis friction.
"""
import glob
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

RAW = os.path.join(os.path.dirname(__file__), "..", "data", "raw")
OUT = os.path.join(os.path.dirname(__file__), "..", "reports")
os.makedirs(OUT, exist_ok=True)

HAIRCUT_ANN = 0.02
KLINE_1D_COLS = ["open_time", "open", "high", "low", "close", "volume", "close_time",
                 "quote_volume", "count", "taker_buy_volume", "taker_buy_quote_volume", "ignore"]


def load_funding(sym: str) -> pd.DataFrame | None:
    files = sorted(glob.glob(f"{RAW}/monthly/fundingRate/{sym}/*.zip"))
    if len(files) < 3:  # need >= ~3 months of history
        return None
    parts = []
    for f in files:
        try:
            parts.append(pd.read_csv(f))
        except Exception:
            pass
    if not parts:
        return None
    df = pd.concat(parts, ignore_index=True)
    if "last_funding_rate" not in df.columns:
        return None
    df["ts"] = pd.to_datetime(df["calc_time"], unit="ms")
    df = df.sort_values("ts").reset_index(drop=True)
    return df


def load_volume(sym: str) -> float | None:
    files = sorted(glob.glob(f"{RAW}/monthly/klines/{sym}/1d/*.zip"))
    if not files:
        return None
    parts = []
    for f in files:
        try:
            d = pd.read_csv(f)
            if list(d.columns[:2]) != ["open_time", "open"]:  # headerless variant
                d = pd.read_csv(f, header=None, names=KLINE_1D_COLS)
            parts.append(d)
        except Exception:
            pass
    if not parts:
        return None
    df = pd.concat(parts, ignore_index=True)
    return float(df["quote_volume"].median())


def load_oi_value(sym: str) -> float | None:
    files = sorted(glob.glob(f"{RAW}/daily/metrics/{sym}/*2026-08-20*.zip"))
    if not files:
        return None
    try:
        df = pd.read_csv(files[0])
        return float(df["sum_open_interest_value"].median())
    except Exception:
        return None


def scan_symbol(sym: str) -> dict | None:
    f = load_funding(sym)
    if f is None or len(f) < 90:
        return None
    interval = float(f["funding_interval_hours"].mode().iloc[0])
    events_per_year = 8760.0 / interval
    r = f["last_funding_rate"].astype(float)
    ann = r * events_per_year

    days_span = (f["ts"].iloc[-1] - f["ts"].iloc[0]).days
    mean_ann = float(ann.mean())
    last90 = f[f["ts"] >= f["ts"].iloc[-1] - pd.Timedelta(days=90)]
    mean_ann_90d = float((last90["last_funding_rate"].astype(float) * events_per_year).mean())
    sign_consistency = float((np.sign(r) == np.sign(r.mean())).mean())
    # t-stat of the mean funding rate (are payments persistently one-sided?)
    tstat = float(r.mean() / (r.std() / np.sqrt(len(r)))) if r.std() > 0 else 0.0

    vol = load_volume(sym)
    oi = load_oi_value(sym)

    row = {
        "symbol": sym,
        "months": round(days_span / 30.4, 1),
        "interval_h": interval,
        "ann_funding_all": round(mean_ann, 4),
        "ann_funding_90d": round(mean_ann_90d, 4),
        "sign_consistency": round(sign_consistency, 2),
        "tstat": round(tstat, 1),
        "med_daily_vol_usd": round(vol) if vol else None,
        "oi_usd": round(oi) if oi else None,
    }
    # capacity + extraction estimate uses the RECENT (90d) level, harvested side
    edge = max(abs(mean_ann_90d) - HAIRCUT_ANN, 0.0)
    if vol and oi and edge > 0:
        deployable = min(0.01 * vol, 0.02 * oi)
        row["deployable_usd"] = round(deployable)
        row["est_extract_usd_yr"] = round(deployable * edge)
    else:
        row["deployable_usd"] = None
        row["est_extract_usd_yr"] = 0
    return row


def main():
    syms = sorted(os.listdir(f"{RAW}/monthly/fundingRate"))
    rows = []
    for i, s in enumerate(syms):
        try:
            row = scan_symbol(s)
        except Exception as e:
            print(f"  {s}: {type(e).__name__}: {e}", file=sys.stderr)
            row = None
        if row:
            rows.append(row)
        if (i + 1) % 100 == 0:
            print(f"  scanned {i+1}/{len(syms)}", file=sys.stderr)
    df = pd.DataFrame(rows).sort_values("est_extract_usd_yr", ascending=False)
    df.to_csv(f"{OUT}/carry_scan.csv", index=False)
    print(f"\nScanned {len(df)} symbols with sufficient data")
    print(f"Symbols with est_extract > $10k/yr: {(df['est_extract_usd_yr'] > 10_000).sum()}")
    print(f"Symbols with est_extract > $50k/yr: {(df['est_extract_usd_yr'] > 50_000).sum()}")
    with pd.option_context("display.width", 250, "display.max_columns", 20):
        print("\nTop 30 by estimated extraction:")
        print(df.head(30).to_string(index=False))
        print("\nMost persistent (|tstat| desc, min $5k/yr):")
        p = df[df.est_extract_usd_yr > 5000].reindex(
            df[df.est_extract_usd_yr > 5000].tstat.abs().sort_values(ascending=False).index)
        print(p.head(15).to_string(index=False))


if __name__ == "__main__":
    main()

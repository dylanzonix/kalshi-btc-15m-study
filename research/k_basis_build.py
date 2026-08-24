"""k_basis study — step 5: assemble data/kalshi_corpus/btc_1s.parquet.

One row per UTC second over the Kalshi retention window, so gaps are explicit rather
than implied by missing rows.  Two tick-level sources are aligned onto that grid:

  bybit  BTCUSDT linear perpetual (public.bybit.com tick archive) — the deepest free
         tape; ~68% of seconds carry at least one print.
  kraken XBT/USD spot (api.kraken.com Trades) — an actual CF Benchmarks BRTI
         constituent quoted in USD, so it carries neither the USDT nor the perp basis.

Forward-filled companions (`*_close_ff`) and staleness counters (`*_stale_s`) are
included because BRTI is a 1-second-sampled index: a 60-print average needs a value in
every second, and forward-filling the last trade is the only look-ahead-free way to get
one.  `*_stale_s` = seconds since that source last actually printed (0 = fresh).

Usage: python research/k_basis_build.py
"""
import os, sys, glob, time, datetime as dt

import numpy as np
import pandas as pd

ROOT = "/home/user/quant"
SCRATCH = os.environ.get(
    "K_SCRATCH",
    "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad")
OUT = os.path.join(ROOT, "data", "kalshi_corpus", "btc_1s.parquet")

GRID_START = "2026-06-15"     # 2 days of lead-in before the first settled market
GRID_END = "2026-08-24"       # exclusive


def log(m):
    print(time.strftime("%H:%M:%S ") + m, flush=True)


def ffill_and_stale(vals):
    """Forward-fill `vals` and return (filled, seconds-since-last-real-print)."""
    idx = np.arange(len(vals))
    have = ~np.isnan(vals)
    last = np.maximum.accumulate(np.where(have, idx, -1))
    filled = np.where(last >= 0, vals[np.clip(last, 0, None)], np.nan)
    stale = np.where(last >= 0, idx - last, -1).astype("int32")
    return filled, stale


def main():
    t0 = int(dt.datetime.fromisoformat(GRID_START).replace(
        tzinfo=dt.timezone.utc).timestamp())
    t1 = int(dt.datetime.fromisoformat(GRID_END).replace(
        tzinfo=dt.timezone.utc).timestamp())
    grid = np.arange(t0, t1, dtype="int64")
    log("grid %d seconds  %s .. %s" % (len(grid), GRID_START, GRID_END))
    out = pd.DataFrame({"sec": grid})

    # ---- bybit -----------------------------------------------------------
    parts = sorted(glob.glob(os.path.join(SCRATCH, "bybit_1s", "*.parquet")))
    log("bybit: %d daily parts" % len(parts))
    by = pd.concat([pd.read_parquet(p) for p in parts], ignore_index=True)
    by = by.drop_duplicates("sec").sort_values("sec")
    by = by[(by["sec"] >= t0) & (by["sec"] < t1)]
    log("bybit: %d trade-seconds (%.1f%% of grid)"
        % (len(by), 100.0 * len(by) / len(grid)))
    out = out.merge(by, on="sec", how="left")

    # ---- kraken ----------------------------------------------------------
    kparts = sorted(glob.glob(os.path.join(SCRATCH, "kraken_parts", "*.parquet")))
    if kparts:
        kt = pd.concat([pd.read_parquet(p) for p in kparts], ignore_index=True)
        kt = kt.drop_duplicates(subset=["ts", "price", "volume", "side"])
        kt["sec"] = np.floor(kt["ts"].to_numpy()).astype("int64")
        kt["notional"] = kt["price"] * kt["volume"]
        kt = kt.sort_values("ts", kind="stable")
        kagg = kt.groupby("sec", sort=True).agg(
            kr_open=("price", "first"), kr_high=("price", "max"),
            kr_low=("price", "min"), kr_close=("price", "last"),
            kr_volume=("volume", "sum"), kr_quote_volume=("notional", "sum"),
            kr_trades=("price", "size")).reset_index()
        kagg["kr_vwap"] = kagg["kr_quote_volume"] / kagg["kr_volume"]
        kagg = kagg[(kagg["sec"] >= t0) & (kagg["sec"] < t1)]
        log("kraken: %d raw trades -> %d trade-seconds (%.1f%% of grid)"
            % (len(kt), len(kagg), 100.0 * len(kagg) / len(grid)))
        out = out.merge(kagg, on="sec", how="left")
    else:
        log("kraken: NO PARTS FOUND — bybit-only corpus")

    # ---- forward-fills ---------------------------------------------------
    for pfx, col in (("", "close"), ("kr_", "kr_close")):
        if col not in out.columns:
            continue
        f, s = ffill_and_stale(out[col].to_numpy(dtype="float64"))
        out[pfx + "close_ff"] = f
        out[pfx + "stale_s"] = s

    for c in ("trades", "kr_trades"):
        if c in out.columns:
            out[c] = out[c].fillna(0).astype("int32")

    order = ["sec", "open", "high", "low", "close", "vwap", "volume",
             "quote_volume", "trades", "close_ff", "stale_s"]
    order += [c for c in ("kr_open", "kr_high", "kr_low", "kr_close", "kr_vwap",
                          "kr_volume", "kr_quote_volume", "kr_trades",
                          "kr_close_ff", "kr_stale_s") if c in out.columns]
    out = out[order]

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    out.to_parquet(OUT, index=False, compression="zstd")
    log("wrote %s  rows=%d  size=%.1f MB"
        % (OUT, len(out), os.path.getsize(OUT) / 1e6))

    # ---- coverage report -------------------------------------------------
    for name, col, stcol in (("bybit", "close", "stale_s"),
                             ("kraken", "kr_close", "kr_stale_s")):
        if col not in out.columns:
            continue
        have = out[col].notna()
        st = out[stcol].to_numpy()
        st = st[st >= 0]
        log("coverage %-7s trade-seconds=%d (%.1f%%) mean_staleness=%.2fs max_gap=%ds"
            % (name, int(have.sum()), 100.0 * have.mean(),
               float(st.mean()), int(st.max())))


if __name__ == "__main__":
    main()

"""k_basis study — step 1: build 1-second BTC bars from the Bybit public tick archive.

Downloads public.bybit.com/trading/BTCUSDT/BTCUSDT<YYYY-MM-DD>.csv.gz for the Kalshi
retention window, aggregates every trade print into 1-second OHLCV bars (UTC), and
writes one parquet per day.  Re-uses any file already cached by prior studies
(data/bybit_ticks/, data/cancel_overlay/) instead of re-downloading it.

Usage:  python research/k_corpus_bybit.py <start YYYY-MM-DD> <end YYYY-MM-DD>
Output: <SCRATCH>/bybit_1s/<YYYY-MM-DD>.parquet  cols:
        sec(int64 epoch s) open high low close vwap volume quote_volume trades
"""
import os, sys, gzip, time, shutil, urllib.request, datetime as dt

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRATCH = os.environ.get(
    "K_SCRATCH",
    "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad")
RAW_DIR = os.path.join(SCRATCH, "bybit_raw")
OUT_DIR = os.path.join(SCRATCH, "bybit_1s")
CACHE_DIRS = [os.path.join(ROOT, "data", "bybit_ticks"),
              os.path.join(ROOT, "data", "cancel_overlay")]
URL = "https://public.bybit.com/trading/BTCUSDT/BTCUSDT{d}.csv.gz"
UA = "Mozilla/5.0 (X11; Linux x86_64) research-corpus/1.0"


def log(m):
    print(time.strftime("%H:%M:%S ") + m, flush=True)


def cached_path(day):
    for d in CACHE_DIRS:
        p = os.path.join(d, "BTCUSDT%s.csv.gz" % day)
        if os.path.exists(p) and os.path.getsize(p) > 1_000_000:
            return p
    return None


def fetch(day):
    """Return path to a local .csv.gz for `day` (cached elsewhere, or downloaded)."""
    c = cached_path(day)
    if c:
        return c, False
    os.makedirs(RAW_DIR, exist_ok=True)
    dst = os.path.join(RAW_DIR, "BTCUSDT%s.csv.gz" % day)
    if os.path.exists(dst) and os.path.getsize(dst) > 1_000_000:
        return dst, True
    req = urllib.request.Request(URL.format(d=day), headers={"User-Agent": UA})
    tmp = dst + ".part"
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=300) as r, open(tmp, "wb") as f:
                shutil.copyfileobj(r, f, 1 << 20)
            os.rename(tmp, dst)
            return dst, True
        except Exception as e:
            log("  download attempt %d failed for %s: %s" % (attempt + 1, day, e))
            time.sleep(2.0 * (attempt + 1))
    raise RuntimeError("could not download " + day)


def to_1s(path):
    """Aggregate a Bybit daily tick file to 1-second OHLCV bars."""
    df = pd.read_csv(path, usecols=["timestamp", "price", "size"],
                     dtype={"timestamp": "float64", "price": "float64", "size": "float64"},
                     engine="c")
    df = df.sort_values("timestamp", kind="stable")
    sec = np.floor(df["timestamp"].to_numpy()).astype("int64")
    px = df["price"].to_numpy()
    sz = df["size"].to_numpy()
    notional = px * sz
    g = pd.DataFrame({"sec": sec, "price": px, "size": sz, "notional": notional})
    agg = g.groupby("sec", sort=True).agg(
        open=("price", "first"), high=("price", "max"), low=("price", "min"),
        close=("price", "last"), volume=("size", "sum"),
        quote_volume=("notional", "sum"), trades=("price", "size"))
    agg["vwap"] = agg["quote_volume"] / agg["volume"]
    agg = agg.reset_index()
    return agg[["sec", "open", "high", "low", "close", "vwap",
                "volume", "quote_volume", "trades"]]


def main():
    start = dt.date.fromisoformat(sys.argv[1])
    end = dt.date.fromisoformat(sys.argv[2])
    os.makedirs(OUT_DIR, exist_ok=True)
    day = start
    while day <= end:
        ds = day.isoformat()
        outp = os.path.join(OUT_DIR, ds + ".parquet")
        if os.path.exists(outp):
            log("%s already built" % ds)
            day += dt.timedelta(days=1)
            continue
        t0 = time.time()
        try:
            path, downloaded = fetch(ds)
        except Exception as e:
            log("%s MISSING (%s)" % (ds, e))
            day += dt.timedelta(days=1)
            continue
        bars = to_1s(path)
        bars.to_parquet(outp, index=False, compression="zstd")
        log("%s bars=%d (%.1f%% of 86400) trades=%d %.1fs%s"
            % (ds, len(bars), 100.0 * len(bars) / 86400,
               int(bars["trades"].sum()), time.time() - t0,
               " [dl]" if downloaded else " [cached]"))
        # free disk: only delete files WE downloaded, never another study's cache
        if downloaded and os.path.dirname(path) == RAW_DIR:
            os.remove(path)
        day += dt.timedelta(days=1)
    log("DONE")


if __name__ == "__main__":
    main()

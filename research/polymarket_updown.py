#!/usr/bin/env python
"""Polymarket 5-min BTC up/down market efficiency study.

Subcommands:
  enumerate  — walk gamma-api events for series btc-up-or-down-5m (id 10684),
               closed events in a date range, save market metadata.
  prices     — pull clob prices-history (fidelity=1) for the Up token of each
               enumerated market, save one JSONL row per market.
  kalshi     — pull settled KXBTC15M markets + 1-min candlesticks sample.
  analyze    — calibration, Brier, favorite-longshot, spot-lag test vs Binance 1m.

Data dumps under data/raw/polymarket_updown/ (own study dir).
"""
import argparse, glob, gzip, json, os, sys, time, urllib.request, urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed

import numpy as np
import pandas as pd

ROOT = "/home/user/quant"
OUT = os.path.join(ROOT, "data", "raw", "polymarket_updown")
os.makedirs(OUT, exist_ok=True)
UA = {"User-Agent": "research-recon/0.1"}
GAMMA = "https://gamma-api.polymarket.com"
CLOB = "https://clob.polymarket.com"
KALSHI = "https://api.elections.kalshi.com/trade-api/v2"
SERIES_ID = 10684  # btc-up-or-down-5m


def get(url, timeout=25, retries=3):
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except Exception as e:
            if i == retries - 1:
                raise
            time.sleep(1.0 * (i + 1))


# ---------------------------------------------------------------- enumerate
def cmd_enumerate(args):
    """Enumerate closed events in [start_ts, end_ts) via end_date windows
    (offset capped ~2000-3000 server-side, so use 1-day windows)."""
    start_ts, end_ts = args.start_ts, args.end_ts
    rows = []
    day = 86400
    for w0 in range(start_ts, end_ts, day):
        w1 = min(w0 + day, end_ts)
        dmin = pd.Timestamp(w0, unit="s", tz="UTC").strftime("%Y-%m-%dT%H:%M:%SZ")
        dmax = pd.Timestamp(w1, unit="s", tz="UTC").strftime("%Y-%m-%dT%H:%M:%SZ")
        off = 0
        while True:
            url = (f"{GAMMA}/events?series_id={SERIES_ID}&closed=true&limit=100"
                   f"&order=id&ascending=true&offset={off}"
                   f"&end_date_min={dmin}&end_date_max={dmax}")
            page = get(url)
            for e in page:
                try:
                    m = e["markets"][0]
                    slug = e["slug"]
                    ts = int(slug.rsplit("-", 1)[1])
                    op = json.loads(m["outcomePrices"])
                    toks = json.loads(m["clobTokenIds"])
                    rows.append(dict(
                        ts=ts, slug=slug,
                        outcome_up=int(float(op[0]) > 0.5),
                        p_up_final=float(op[0]),
                        volume=float(m.get("volume") or 0),
                        token_up=toks[0], condition_id=m["conditionId"],
                        end_date=m.get("endDate"), closed_time=m.get("closedTime"),
                    ))
                except Exception as ex:
                    print("skip", e.get("slug"), ex, file=sys.stderr)
            if len(page) < 100:
                break
            off += 100
            time.sleep(0.15)
        print(f"{dmin} .. done, total rows {len(rows)}", flush=True)
        time.sleep(0.2)
    df = pd.DataFrame(rows).drop_duplicates("ts").sort_values("ts")
    df.to_csv(os.path.join(OUT, "markets.csv"), index=False)
    print("saved", len(df), "markets ->", os.path.join(OUT, "markets.csv"))


# ---------------------------------------------------------------- prices
def fetch_one(row):
    ts = int(row.ts)
    url = (f"{CLOB}/prices-history?market={row.token_up}"
           f"&startTs={ts - 60}&endTs={ts + 420}&fidelity=1")
    try:
        h = get(url)["history"]
        return dict(ts=ts, history=h)
    except Exception as e:
        return dict(ts=ts, error=str(e))


def cmd_prices(args):
    mk = pd.read_csv(os.path.join(OUT, "markets.csv"))
    mk = mk[(mk.ts >= args.start_ts) & (mk.ts < args.end_ts)]
    path = os.path.join(OUT, "prices.jsonl.gz")
    have = set()
    if os.path.exists(path):
        with gzip.open(path, "rt") as f:
            for line in f:
                have.add(json.loads(line)["ts"])
    todo = [r for r in mk.itertuples() if int(r.ts) not in have]
    print(f"{len(mk)} markets in range, {len(have)} already fetched, {len(todo)} to do")
    n_err = 0
    with gzip.open(path, "at") as fout:
        with ThreadPoolExecutor(max_workers=6) as ex:
            futs = [ex.submit(fetch_one, r) for r in todo]
            for i, fu in enumerate(as_completed(futs)):
                res = fu.result()
                if "error" in res:
                    n_err += 1
                fout.write(json.dumps(res) + "\n")
                if (i + 1) % 200 == 0:
                    print(f"{i+1}/{len(todo)} fetched, {n_err} errors", flush=True)
                    fout.flush()
    print("done,", n_err, "errors")


# ---------------------------------------------------------------- kalshi
def cmd_kalshi(args):
    # settled KXBTC15M markets, newest first
    mkts, cursor = [], None
    while len(mkts) < args.n:
        url = f"{KALSHI}/markets?series_ticker=KXBTC15M&status=settled&limit=200"
        if cursor:
            url += "&cursor=" + urllib.parse.quote(cursor)
        d = get(url)
        mkts += d["markets"]
        cursor = d.get("cursor")
        if not cursor:
            break
        time.sleep(0.15)
    mkts = mkts[: args.n]
    print("settled kalshi markets:", len(mkts))
    rows = []
    def fetch_k(m):
        t = m["ticker"]
        close_ts = int(pd.Timestamp(m["close_time"]).timestamp())
        url = (f"{KALSHI}/series/KXBTC15M/markets/{t}/candlesticks"
               f"?start_ts={close_ts - 16*60}&end_ts={close_ts}&period_interval=1")
        try:
            cs = get(url)["candlesticks"]
        except Exception as e:
            return dict(ticker=t, error=str(e))
        return dict(ticker=t, close_ts=close_ts, result=m["result"],
                    open_time=m.get("open_time"), volume=m.get("volume"),
                    candles=cs)
    path = os.path.join(OUT, "kalshi_15m.jsonl.gz")
    with gzip.open(path, "wt") as fout:
        with ThreadPoolExecutor(max_workers=6) as ex:
            futs = [ex.submit(fetch_k, m) for m in mkts]
            for i, fu in enumerate(as_completed(futs)):
                fout.write(json.dumps(fu.result()) + "\n")
                if (i + 1) % 100 == 0:
                    print(f"{i+1}/{len(mkts)}", flush=True)
    print("saved ->", path)


# ---------------------------------------------------------------- analyze
def load_binance_1m(t0, t1):
    """BTCUSDT 1m klines from local archive covering [t0, t1] (epoch s)."""
    frames = []
    cols = ["open_time", "open", "high", "low", "close", "volume", "close_time",
            "quote_volume", "count", "tbv", "tbqv", "ignore"]
    pats = [os.path.join(ROOT, "data/raw/monthly/klines/BTCUSDT/1m/*.zip"),
            os.path.join(ROOT, "data/raw/daily/klines/BTCUSDT/1m/*.zip")]
    for pat in pats:
        for f in sorted(glob.glob(pat)):
            df = pd.read_csv(f, header=None)
            if isinstance(df.iloc[0, 0], str) and not str(df.iloc[0, 0]).isdigit():
                df = pd.read_csv(f)
                df.columns = cols[: len(df.columns)]
            else:
                df.columns = cols[: len(df.columns)]
            df = df[["open_time", "open", "close"]].astype("int64", errors="ignore")
            ot = df["open_time"].astype("int64")
            ot = np.where(ot > 10**14, ot // 1000, ot)  # us -> ms
            df["t"] = ot // 1000
            df = df[(df.t >= t0 - 3600) & (df.t <= t1 + 3600)]
            if len(df):
                frames.append(df[["t", "open", "close"]])
    out = pd.concat(frames).drop_duplicates("t").sort_values("t")
    out["open"] = out["open"].astype(float)
    out["close"] = out["close"].astype(float)
    return out.set_index("t")


def brier_table(df, pcol, ycol, nb=10):
    """calibration buckets + brier."""
    p, y = df[pcol].values, df[ycol].values
    brier = float(np.mean((p - y) ** 2))
    edges = np.linspace(0, 1, nb + 1)
    rows = []
    for i in range(nb):
        m = (p >= edges[i]) & (p < edges[i + 1] + (1e-9 if i == nb - 1 else 0))
        if m.sum() == 0:
            continue
        rows.append(dict(bucket=f"{edges[i]:.1f}-{edges[i+1]:.1f}", n=int(m.sum()),
                         p_mean=float(p[m].mean()), y_freq=float(y[m].mean())))
    return brier, pd.DataFrame(rows)


def cmd_analyze(args):
    print("see analysis driven interactively / in findings")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["enumerate", "prices", "kalshi", "analyze"])
    ap.add_argument("--start-ts", type=int, default=0)
    ap.add_argument("--end-ts", type=int, default=0)
    ap.add_argument("--n", type=int, default=800)
    a = ap.parse_args()
    dict(enumerate=cmd_enumerate, prices=cmd_prices, kalshi=cmd_kalshi,
         analyze=cmd_analyze)[a.cmd](a)

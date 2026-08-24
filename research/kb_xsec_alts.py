#!/usr/bin/env python
"""kb-xsec : cross-ASSET structure across the five simultaneously-live Kalshi 15-minute
crypto series (KXBTC15M / KXETH15M / KXSOL15M / KXXRP15M / KXDOGE15M).

Each settled market publishes `floor_strike` (the previous quarter-hour index print) and
`expiration_value` (this quarter-hour's print), so the settled-market listing IS an exact,
free record of every asset's 15-minute realised move on a COMMON grid, measured by the
venue's own settlement index -- no proxy, no basis, no timing error.  That gives:
  (a) exact realised-vol ratios and their stability,
  (b) the exact joint (cross-asset) tail on the 15-minute grid, which is what any
      multi-series portfolio must be sized against,
  (c) with a candle sample, the implied-vol ratio to compare against (a).

Read-only signed GETs, 1 worker, >=0.60 s spacing, day-windowed listing (an unwindowed
cursor walk silently truncates -- the k-ladders trap).
"""
import os, sys, time, json, gzip, math, glob
import numpy as np, pandas as pd

sys.path.insert(0, "/home/user/quant/research")
from kalshi_client import KalshiClient

ROOT = "/home/user/quant"
SCRATCH = os.environ.get("KB_SCRATCH",
    "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad/kb_xsec")
ALT = f"{SCRATCH}/alts"; os.makedirs(ALT, exist_ok=True)
os.makedirs(f"{ALT}/candles", exist_ok=True)
SERIES = ["KXBTC15M", "KXETH15M", "KXSOL15M", "KXXRP15M", "KXDOGE15M"]
SPACING = 0.60
N_CANDLE = 120          # markets per series for the implied-vol sample (chronological stride)


def hb_ok():
    for p in (f"{ROOT}/data/recorder2/recorder2.log", f"{ROOT}/data/kalshi-fine/kalshi_fine.log"):
        try:
            if time.time() - os.path.getmtime(p) > 300:
                return False
        except Exception:
            pass
    return True


def markets():
    c = KalshiClient()
    t1 = int(pd.Timestamp("2026-08-24T01:00:00Z").timestamp())
    t0 = int(pd.Timestamp("2026-06-15T00:00:00Z").timestamp())
    for s in SERIES:
        out = f"{ALT}/{s}_markets.jsonl.gz"
        if os.path.exists(out):
            print(f"  {s}: cached"); continue
        rows = []
        for day in range(t0, t1, 86400):
            cur = None
            while True:
                p = {"series_ticker": s, "status": "settled", "limit": 1000,
                     "min_close_ts": day, "max_close_ts": min(day + 86400, t1)}
                if cur: p["cursor"] = cur
                try:
                    r = c.get("/markets", p)
                except Exception as e:
                    print("   err", s, day, e); time.sleep(2.0); break
                rows += r.get("markets") or []
                cur = r.get("cursor")
                time.sleep(SPACING)
                if not cur or not (r.get("markets")):
                    break
            if not hb_ok():
                time.sleep(10.0)
        with gzip.open(out, "wt") as f:
            for m in rows:
                f.write(json.dumps(m) + "\n")
        print(f"  {s}: {len(rows)} settled markets")


def norm_markets():
    frames = []
    for s in SERIES:
        fp = f"{ALT}/{s}_markets.jsonl.gz"
        if not os.path.exists(fp): continue
        rows = []
        with gzip.open(fp, "rt") as f:
            for line in f:
                m = json.loads(line)
                rows.append(dict(series=s, ticker=m["ticker"],
                                 close_ts=int(pd.Timestamp(m["close_time"]).timestamp()),
                                 strike=m.get("floor_strike"),
                                 settle=m.get("expiration_value"),
                                 result=m.get("result"),
                                 volume=m.get("volume_fp") or m.get("volume"),
                                 last_c=(m.get("last_price_dollars") and
                                         float(m["last_price_dollars"]) * 100)))
        frames.append(pd.DataFrame(rows))
    d = pd.concat(frames, ignore_index=True)
    d["settle"] = pd.to_numeric(d.settle, errors="coerce")
    d["strike"] = pd.to_numeric(d.strike, errors="coerce")
    d["volume"] = pd.to_numeric(d.volume, errors="coerce")
    d = d[d.strike.notna() & d.settle.notna() & (d.strike > 0) & (d.settle > 0)]
    d = d.drop_duplicates(subset=["ticker"])
    d["ret_bps"] = 1e4 * np.log(d.settle / d.strike)
    d.to_parquet(f"{ALT}/alt_markets.parquet", index=False)
    print(d.groupby("series").agg(n=("ticker", "size"), sd_bps=("ret_bps", "std"),
                                  med_vol=("volume", "median")).to_string())
    return d


def candles():
    d = pd.read_parquet(f"{ALT}/alt_markets.parquet")
    c = KalshiClient()
    todo = []
    for s in SERIES:
        g = d[d.series == s].sort_values("close_ts")
        stride = max(1, len(g) // N_CANDLE)
        todo += list(g.iloc[::stride].head(N_CANDLE).itertuples())
    print(f"candle sample: {len(todo)} markets")
    n = 0
    for r in todo:
        out = f"{ALT}/candles/{r.ticker}.json.gz"
        if os.path.exists(out): continue
        try:
            resp = c.get(f"/series/{r.series}/markets/{r.ticker}/candlesticks",
                         {"start_ts": r.close_ts - 960, "end_ts": r.close_ts,
                          "period_interval": 1})
        except Exception as e:
            print("  err", r.ticker, e); time.sleep(2.0); continue
        with gzip.open(out + ".tmp", "wt") as f:
            json.dump(resp, f)
        os.replace(out + ".tmp", out)
        n += 1; time.sleep(SPACING)
        if n % 50 == 0:
            print(f"  {n}/{len(todo)}")
            if not hb_ok(): time.sleep(10.0)
    print("candles done", n)


def norm_candles():
    d = pd.read_parquet(f"{ALT}/alt_markets.parquet").drop_duplicates("ticker").set_index("ticker")
    rows = []
    for fp in glob.glob(f"{ALT}/candles/*.json.gz"):
        tk = os.path.basename(fp)[:-8]
        if tk not in d.index: continue
        m = d.loc[tk]
        try:
            with gzip.open(fp, "rt") as f: j = json.load(f)
        except Exception: continue
        for k in j.get("candlesticks") or []:
            yb = (k.get("yes_bid") or {}).get("close_dollars")
            ya = (k.get("yes_ask") or {}).get("close_dollars")
            if yb is None or ya is None: continue
            rows.append((tk, m.series, int(m.close_ts), m.strike, m.settle,
                         int(k["end_period_ts"]), float(yb) * 100, float(ya) * 100,
                         float(k.get("volume_fp") or 0)))
    q = pd.DataFrame(rows, columns=["ticker", "series", "close_ts", "strike", "settle",
                                    "minute_ts", "bid_c", "ask_c", "vol"])
    q["tte_s"] = q.close_ts - q.minute_ts
    q.to_parquet(f"{ALT}/alt_candles.parquet", index=False)
    print(f"alt candles: {len(q):,} rows / {q.ticker.nunique()} markets")
    return q


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "all"
    if cmd in ("markets", "all"): markets()
    if cmd in ("norm", "all"): norm_markets()
    if cmd in ("candles", "all"): candles()
    if cmd in ("normc", "all"): norm_candles()

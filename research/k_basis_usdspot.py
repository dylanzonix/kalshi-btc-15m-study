"""k_basis study — step 4: 1-minute USD spot bars from CF Benchmarks BRTI constituents.

BRTI is computed from USD order books on Bitstamp, Coinbase, Gemini, itBit/Paxos,
Kraken and LMAX.  Bybit/Binance BTCUSDT carry both a USDT-vs-USD basis and (for perps)
a funding basis, so a USD-quoted constituent is the honest yardstick.  Coinbase and
Bitstamp both answer directly from this box (no proxy needed) and both cap out at
60-second granularity, which is exactly the averaging window Kalshi settles on.

Usage:  python research/k_corpus_usdspot.py <coinbase|bitstamp> <start> <end> <out.parquet>
Output cols: sec(int64 epoch s, bar open) open high low close volume
"""
import os, sys, time, json, urllib.request, urllib.error, datetime as dt

import pandas as pd

UA = "Mozilla/5.0 (compatible; quant-research-corpus/1.0)"


def log(m):
    print(time.strftime("%H:%M:%S ") + m, flush=True)


def http(url, spacing):
    for attempt in range(6):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA,
                                                       "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as r:
                out = json.loads(r.read())
            time.sleep(spacing)
            return out
        except urllib.error.HTTPError as e:
            if e.code in (429, 502, 503):
                log("  %d -> backoff" % e.code)
                time.sleep(3.0 * (attempt + 1))
                continue
            log("  HTTP %d" % e.code)
            time.sleep(2.0 * (attempt + 1))
        except Exception as e:
            log("  err %s" % e)
            time.sleep(2.0 * (attempt + 1))
    raise RuntimeError("failed: " + url)


def coinbase(t0, t1):
    """api.exchange.coinbase.com candles: [time, low, high, open, close, volume],
    granularity 60, max 300 bars per call."""
    rows, cur, n = [], t0, 0
    while cur < t1:
        end = min(cur + 300 * 60, t1)
        u = ("https://api.exchange.coinbase.com/products/BTC-USD/candles"
             "?granularity=60&start=%s&end=%s"
             % (dt.datetime.fromtimestamp(cur, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                dt.datetime.fromtimestamp(end, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")))
        j = http(u, 0.30)
        for c in j:
            rows.append((int(c[0]), float(c[3]), float(c[2]), float(c[1]),
                         float(c[4]), float(c[5])))
        n += 1
        if n % 40 == 0:
            log("  coinbase %d calls, %d bars, at %s"
                % (n, len(rows), dt.datetime.fromtimestamp(cur, dt.timezone.utc)))
        cur = end
    return rows


def bitstamp(t0, t1):
    """bitstamp ohlc: step=60, up to 1000 bars per call."""
    rows, cur, n = [], t0, 0
    while cur < t1:
        u = ("https://www.bitstamp.net/api/v2/ohlc/btcusd/?step=60&limit=1000"
             "&start=%d&end=%d" % (cur, min(cur + 1000 * 60, t1)))
        j = http(u, 0.35)
        oh = j["data"]["ohlc"]
        if not oh:
            cur += 1000 * 60
            continue
        for c in oh:
            rows.append((int(c["timestamp"]), float(c["open"]), float(c["high"]),
                         float(c["low"]), float(c["close"]), float(c["volume"])))
        n += 1
        if n % 20 == 0:
            log("  bitstamp %d calls, %d bars, at %s"
                % (n, len(rows), dt.datetime.fromtimestamp(cur, dt.timezone.utc)))
        cur = min(cur + 1000 * 60, t1)
    return rows


def main():
    venue, start, end, outp = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
    d0 = dt.date.fromisoformat(start)
    d1 = dt.date.fromisoformat(end)
    t0 = int(dt.datetime(d0.year, d0.month, d0.day, tzinfo=dt.timezone.utc).timestamp())
    t1 = int((dt.datetime(d1.year, d1.month, d1.day, tzinfo=dt.timezone.utc)
              + dt.timedelta(days=1)).timestamp())
    rows = {"coinbase": coinbase, "bitstamp": bitstamp}[venue](t0, t1)
    df = pd.DataFrame(rows, columns=["sec", "open", "high", "low", "close", "volume"])
    df = df.drop_duplicates("sec").sort_values("sec").reset_index(drop=True)
    df = df[(df["sec"] >= t0) & (df["sec"] < t1)]
    df.to_parquet(outp, index=False, compression="zstd")
    exp = (t1 - t0) // 60
    log("wrote %s rows=%d / %d expected (%.1f%% coverage) span %s .. %s"
        % (outp, len(df), exp, 100.0 * len(df) / exp,
           dt.datetime.fromtimestamp(df['sec'].min(), dt.timezone.utc),
           dt.datetime.fromtimestamp(df['sec'].max(), dt.timezone.utc)))


if __name__ == "__main__":
    main()

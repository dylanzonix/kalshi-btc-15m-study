"""k_basis study — step 2: pull Kraken XBT/USD tick trades for the Kalshi window.

Kraken is an actual CF Benchmarks BRTI constituent exchange and quotes in USD, so it
carries neither the USDT basis nor the perp basis that Bybit/Binance do.  Its public
`Trades?since=<ns>` endpoint paginates the full tick history for free.

Usage:  python research/k_corpus_kraken.py <start YYYY-MM-DD> <end YYYY-MM-DD>
Output: <SCRATCH>/kraken_ticks.parquet  cols: ts(float s) price volume side
        (appended incrementally so the job is restartable)
"""
import os, sys, time, json, urllib.request, urllib.error, datetime as dt

import pandas as pd

SCRATCH = os.environ.get(
    "K_SCRATCH",
    "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad")
OUT_DIR = os.path.join(SCRATCH, "kraken_parts")
URL = "https://api.kraken.com/0/public/Trades?pair=XBTUSD&since=%d"
SPACING = 1.15  # Kraken documents ~1 req/s per public endpoint


def log(m):
    print(time.strftime("%H:%M:%S ") + m, flush=True)


def get(since_ns):
    for attempt in range(6):
        try:
            with urllib.request.urlopen(URL % since_ns, timeout=30) as r:
                j = json.loads(r.read())
            if j.get("error"):
                log("  api error %s" % j["error"])
                time.sleep(3.0 * (attempt + 1))
                continue
            res = j["result"]
            key = [k for k in res if k != "last"][0]
            return res[key], int(res["last"])
        except Exception as e:
            log("  http error %s" % e)
            time.sleep(3.0 * (attempt + 1))
    raise RuntimeError("kraken fetch failed at %d" % since_ns)


def main():
    start = dt.date.fromisoformat(sys.argv[1])
    end = dt.date.fromisoformat(sys.argv[2])
    os.makedirs(OUT_DIR, exist_ok=True)
    t_start = int(dt.datetime(start.year, start.month, start.day,
                              tzinfo=dt.timezone.utc).timestamp())
    t_end = int((dt.datetime(end.year, end.month, end.day,
                             tzinfo=dt.timezone.utc) + dt.timedelta(days=1)).timestamp())

    # restart support: resume from the last part file written
    parts = sorted(f for f in os.listdir(OUT_DIR) if f.endswith(".parquet"))
    cursor = t_start * 10**9
    if parts:
        last_df = pd.read_parquet(os.path.join(OUT_DIR, parts[-1]))
        cursor = int(last_df["ts"].max() * 10**9)
        log("resuming from %s (%d parts on disk)"
            % (dt.datetime.fromtimestamp(cursor / 1e9, dt.timezone.utc), len(parts)))

    buf, nreq, ntr = [], 0, 0
    t_wall = time.time()
    while cursor < t_end * 10**9:
        trades, last = get(cursor)
        nreq += 1
        if not trades:
            log("empty page at %d — stopping" % cursor)
            break
        for t in trades:
            ts = float(t[2])
            if ts >= t_end:
                continue
            buf.append((ts, float(t[0]), float(t[1]), t[3]))
        ntr += len(trades)
        if last <= cursor:
            log("cursor stalled at %d — stopping" % cursor)
            break
        cursor = last
        if len(buf) >= 400_000:
            df = pd.DataFrame(buf, columns=["ts", "price", "volume", "side"])
            fn = os.path.join(OUT_DIR, "part_%013d.parquet" % int(df["ts"].iloc[0]))
            df.to_parquet(fn, index=False, compression="zstd")
            log("wrote %s rows=%d up to %s (%d reqs, %.1f req/s wall)"
                % (os.path.basename(fn), len(df),
                   dt.datetime.fromtimestamp(cursor / 1e9, dt.timezone.utc),
                   nreq, nreq / (time.time() - t_wall)))
            buf = []
        time.sleep(SPACING)
    if buf:
        df = pd.DataFrame(buf, columns=["ts", "price", "volume", "side"])
        fn = os.path.join(OUT_DIR, "part_%013d.parquet" % int(df["ts"].iloc[0]))
        df.to_parquet(fn, index=False, compression="zstd")
        log("wrote final %s rows=%d" % (os.path.basename(fn), len(df)))
    log("DONE reqs=%d trades=%d" % (nreq, ntr))


if __name__ == "__main__":
    main()

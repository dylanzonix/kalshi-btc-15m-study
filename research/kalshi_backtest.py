"""Kalshi BTC 15-min binary mispricing backtest (extends hypothesis 9).

Pipeline (subcommands):
  markets   - cursor-page ALL settled KXBTC15M markets -> scratch/markets.jsonl
  candles   - sample ~N markets spread over the period, fetch their 1-min
              candlesticks (price + yes_bid + yes_ask OHLC) -> scratch/candles.jsonl
  analyze   - build BTC 1m underlying (Binance archive), trailing-vol fair-value
              model, calibration + simulated policy backtest ->
              reports/kalshi_backtest.csv + printed tables

Honesty notes (stated everywhere they matter):
  * Underlying is Binance USDT-perp 1m klines as an RTI/BRTI proxy. Strike and
    settlement are BOTH mapped through the same proxy (strike := Binance vwap of
    the 60s bar ending at market open), so constant basis cancels; basis DRIFT
    over 15 min does not, and is measured explicitly vs the official
    expiration_value prints.
  * Vol is estimated from TRAILING Binance 1m log returns only (EWMA), computed
    on bars strictly before the decision minute. No future data touches sigma.
  * Settlement is the 60s average of RTI before close: for Brownian motion the
    variance of that average is sigma^2*(tau - 1 + 1/3) instead of sigma^2*tau.
    We use tau_eff = tau - 2/3 and never trade with tau < 2 minutes.
  * Fills cross the quoted yes_ask/yes_bid CLOSE of the decision minute — the
    quote standing at the same timestamp as the Binance close used for the
    signal. Taker fee 0.07*P*(1-P) per contract (un-ceiled; the ceil rounds UP
    to the next cent per order, negligible at size, stated in findings).
"""
import json
import os
import sys
import time
import urllib.request
import concurrent.futures as cf

SCRATCH = "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad"
BASE = "https://api.elections.kalshi.com/trade-api/v2"
UA = {"User-Agent": "research-recon/0.1"}
MARKETS_F = os.path.join(SCRATCH, "kxbtc15m_markets.jsonl")
CANDLES_F = os.path.join(SCRATCH, "kxbtc15m_candles.jsonl")


def get(url, timeout=25, tries=4):
    for a in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except Exception as e:
            if a == tries - 1:
                raise
            time.sleep(1.0 + a)


KEEP = ["ticker", "event_ticker", "open_time", "close_time", "floor_strike",
        "expiration_value", "result", "volume_fp", "open_interest_fp",
        "strike_type", "last_price_dollars"]


def dl_markets():
    os.makedirs(SCRATCH, exist_ok=True)
    cursor, n = "", 0
    with open(MARKETS_F, "w") as f:
        while True:
            url = f"{BASE}/markets?series_ticker=KXBTC15M&status=settled&limit=1000"
            if cursor:
                url += f"&cursor={cursor}"
            d = get(url)
            ms = d.get("markets", [])
            for m in ms:
                f.write(json.dumps({k: m.get(k) for k in KEEP}) + "\n")
            n += len(ms)
            cursor = d.get("cursor")
            print(f"page done, total {n}, cursor={bool(cursor)}", flush=True)
            if not cursor or not ms:
                break
            time.sleep(0.12)
    print(f"WROTE {n} markets -> {MARKETS_F}")


def _fetch_candles(m):
    import calendar
    def ts(s):
        return calendar.timegm(time.strptime(s, "%Y-%m-%dT%H:%M:%SZ"))
    t0, t1 = ts(m["open_time"]) - 120, ts(m["close_time"]) + 60
    url = (f"{BASE}/series/KXBTC15M/markets/{m['ticker']}/candlesticks"
           f"?start_ts={t0}&end_ts={t1}&period_interval=1")
    try:
        d = get(url)
        return {"ticker": m["ticker"], "candlesticks": d.get("candlesticks", [])}
    except Exception as e:
        return {"ticker": m["ticker"], "error": str(e)}


def dl_candles(target=2200):
    ms = [json.loads(l) for l in open(MARKETS_F)]
    ms = [m for m in ms if m["result"] in ("yes", "no") and m.get("floor_strike")]
    ms.sort(key=lambda m: m["close_time"])
    step = max(1, len(ms) // target)
    sample = ms[::step]
    done = set()
    if os.path.exists(CANDLES_F):
        done = {json.loads(l)["ticker"] for l in open(CANDLES_F)}
    todo = [m for m in sample if m["ticker"] not in done]
    print(f"{len(sample)} sampled, {len(todo)} to fetch")
    n_err = 0
    with open(CANDLES_F, "a") as f, cf.ThreadPoolExecutor(6) as ex:
        for i, res in enumerate(ex.map(_fetch_candles, todo)):
            if "error" in res:
                n_err += 1
            f.write(json.dumps(res) + "\n")
            if i % 100 == 0:
                print(f"{i}/{len(todo)} err={n_err}", flush=True)
    print(f"DONE candles: {len(todo)} fetched, {n_err} errors -> {CANDLES_F}")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "markets"
    if cmd == "markets":
        dl_markets()
    elif cmd == "candles":
        dl_candles(int(sys.argv[2]) if len(sys.argv) > 2 else 2200)
    elif cmd == "analyze":
        from kalshi_backtest_analyze import main  # noqa
        main()

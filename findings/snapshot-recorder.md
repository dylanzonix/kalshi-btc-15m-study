# snapshot-recorder — multi-venue options + prediction-market recorder

**Study type:** infrastructure (time-sensitive capture — none of these venues
offer free historical snapshots; every unrecorded hour is gone forever).

## Hypothesis / why record this

Several queued strategy ideas need joint history of (a) options-implied
distributions and (b) prediction-market prices on the *same* underlying at the
*same* moment:

- Kalshi KXBTCD hourly BTC ladders and KXBTC15M 15-min binaries are, in effect,
  ultra-short-dated digital options. Deribit's chain (mark_iv per strike) and
  DVOL give a no-arbitrage implied distribution to price them against.
  Mispricing between "options-implied P(BTC > K at hour end)" and the Kalshi
  ladder quote is a directly testable, capacity-constrained edge — but only
  testable with synchronized history, which nobody archives publicly.
- Polymarket's 5-min BTC up/down market is the same trade at even shorter
  horizon (vs. realized-vol scaling of DVOL / short-dated IV).
- OKX opt-summary (markVol + greeks per instrument) is a second options venue
  for cross-checking Deribit marks and measuring IV dislocations.

## What is captured

Recorder: `research/snapshot_recorder.py` (process #2, fully independent of
the Hyperliquid recorder in `research/recorder.py` / `data/recorder/`).
Output: gzip JSONL, one file per stream per hour, under
`data/recorder2/YYYY-MM-DD/<stream>_YYYYMMDD_HH.jsonl.gz`.
Record format: `{"t": <local unix ms>, <tags>, "d": <raw API payload>}`.

| stream | cadence | source (all DIRECT, no proxy) | payload |
|---|---|---|---|
| deribit_options | 60s | `GET /api/v2/public/get_book_summary_by_currency?currency={BTC,ETH}&kind=option` | full chain: mark_price, mark_iv, bid/ask, OI, volume, underlying_price per instrument (~1300 BTC + ~1100 ETH instruments); tag `ccy` |
| deribit_dvol | 60s | `GET /public/get_index_price?index_name={btcdvol_usdc,ethdvol_usdc}` | DVOL 30d implied-vol index level; tag `index` |
| okx_options | 5min | `GET /api/v5/public/opt-summary?instFamily={BTC-USD,ETH-USD}` | full chain: markVol, realVol, delta/gamma/theta/vega (BS + coin-margined) per instrument; tag `fam` |
| kalshi_15m | 60s | `GET /trade-api/v2/markets?series_ticker=KXBTC15M&status=open` + `GET /markets/{ticker}/orderbook` | open-market listing (kind=`markets`: strikes, close times, top-of-book) + full orderbooks (kind=`ob`) of the current and next 15-min market |
| kalshi_hourly | 60s | same endpoints, `series_ticker=KXBTCD` | the ACTIVE hourly event (earliest close_time): full ladder listing (kind=`markets`, tag `event`) + orderbook of every strike (~100-190 tickers, kind=`ob`) |
| polymarket | 60s | `gamma-api.polymarket.com/markets?slug=btc-updown-5m-<ts>` once per 5-min window (ts = floor(now/300)*300 = window start, unix s) then `clob.polymarket.com/book?token_id=` for both clobTokenIds | market metadata incl. conditionId/clobTokenIds (kind=`market`) + both outcome-token books (kind=`book`) |

Connectivity notes (verified 2026-08-23 from this box): Deribit, OKX, Kalshi
(api.elections.kalshi.com) and Polymarket (gamma-api + clob) all return 200
directly from this datacenter IP — no proxy used, consistent with the proxy
policy in CONTEXT.md.

## Engineering details

- One thread per venue (Deribit, OKX, Kalshi-15m, Kalshi-hourly, Polymarket)
  plus a heartbeat thread. Every sub-fetch is wrapped in `guarded()`: any
  exception is counted on that stream, logged, and the loop continues — one
  venue failing cannot stop the others.
- Pacing: fixed per-venue request spacers — Deribit 0.25s (4 req/min vs its
  ~20 req/s limit), OKX 0.25s (2 req/5min), Polymarket 0.2s. Kalshi uses a
  single spacer shared by both Kalshi threads, floor 0.2s, **adaptive**: at a
  flat 0.2s Kalshi returned scattered HTTP 429s (~5-8/min out of ~190 req/min),
  so a 429 grows the spacing 1.3x (cap 1.0s) and triggers one paced retry;
  successes decay spacing back toward 0.2s. After this change the steady state
  is ~0.25-0.31s spacing and ~0-2 lost requests/min.
- Gzip files are sync-flushed after every record: an open hour-file is
  readable mid-write (use `zlib.decompressobj(47)` over concatenated members,
  or just wait for the hour to close; `gzip.open` raises EOFError only on the
  unfinalized live tail).
- Heartbeat every 60s to `data/recorder2/recorder2.log`: per-stream records
  per minute, cumulative per-stream error counts, Kalshi 429 count + current
  spacing, compressed disk total, MB/h and projected GB/month.
- PID file `data/recorder2/recorder2.pid`; SIGTERM/SIGINT close all files and
  log STOP.

## Verified accrual (launch 2026-08-23 05:44:04Z, pid 386464)

Heartbeat lines from the live run (all six streams accruing):

```
2026-08-23T05:45:04Z HEARTBEAT recs/min deribit_options=2 deribit_dvol=2 okx_options=2 kalshi_15m=2 kalshi_hourly=189 polymarket=3 | errors_cum deribit_options=0 deribit_dvol=0 okx_options=0 kalshi_15m=0 kalshi_hourly=0 polymarket=0 | kalshi_429=11 kalshi_spacing=0.20s | disk_total=0.70MB rate=42.09MB/h (proj 30.31GB/mo)
2026-08-23T05:46:04Z HEARTBEAT recs/min deribit_options=2 deribit_dvol=2 okx_options=0 kalshi_15m=2 kalshi_hourly=188 polymarket=3 | errors_cum deribit_options=0 deribit_dvol=0 okx_options=0 kalshi_15m=0 kalshi_hourly=1 polymarket=0 | kalshi_429=23 kalshi_spacing=0.28s | disk_total=0.80MB rate=5.92MB/h (proj 4.26GB/mo)
2026-08-23T05:47:04Z HEARTBEAT recs/min deribit_options=2 deribit_dvol=2 okx_options=0 kalshi_15m=2 kalshi_hourly=188 polymarket=2 | errors_cum deribit_options=0 deribit_dvol=0 okx_options=0 kalshi_15m=0 kalshi_hourly=2 polymarket=0 | kalshi_429=36 kalshi_spacing=0.26s | disk_total=0.90MB rate=5.95MB/h (proj 4.28GB/mo)
2026-08-23T05:48:04Z HEARTBEAT recs/min deribit_options=2 deribit_dvol=2 okx_options=0 kalshi_15m=2 kalshi_hourly=188 polymarket=2 | errors_cum deribit_options=0 deribit_dvol=0 okx_options=0 kalshi_15m=0 kalshi_hourly=3 polymarket=0 | kalshi_429=47 kalshi_spacing=0.23s | disk_total=1.00MB rate=5.92MB/h (proj 4.26GB/mo)
```

(The 42MB/h in the first heartbeat is an artifact: hour-files carried bytes
from a 1-minute shakedown run before the restart, inflating the first delta.
okx_options shows 2 recs only once per 5 minutes — that is its cadence.
kalshi_hourly errors_cum=3 over 4 min: 429s that failed even after the paced
retry, ~1 lost strike-book per minute out of ~190. Every stream file was also
decode-checked: all lines parse, payloads full-size — e.g. one deribit_options
record carries a 449KB ETH chain, one KXBTCD strike book ~600B.)

Steady-state records/min: deribit_options=2, deribit_dvol=2, okx_options≈0.4
(2 per 5 min), kalshi_15m=3 (1 listing + 2 books), kalshi_hourly≈190
(1 ladder listing + ~189 strike books), polymarket≈2-3 (books + one metadata
record per 5-min window).

### Disk rate (compressed, gzip)

Measured 1.09 MB in 5.6 min of capture. Per stream, steady-state estimates
(from measured bytes/record x cadence — the naive file-size average over 5.6
min overweights OKX, which happened to snapshot twice in that window):

| stream | per record | records/h | MB/h | GB/mo |
|---|---|---|---|---|
| deribit_options | ~51 KB (BTC ~59KB, ETH ~43KB) | 120 | ~6.1 | ~4.4 |
| okx_options | ~103 KB | 24 | ~2.5 | ~1.8 |
| kalshi_hourly | ~65 B/book + ~7KB listing/min | ~11,300 | ~0.8 | ~0.6 |
| polymarket | ~0.7 KB | ~160 | ~0.11 | ~0.08 |
| kalshi_15m | ~0.4 KB | ~180 | ~0.08 | ~0.06 |
| deribit_dvol | ~80 B | 120 | ~0.01 | ~0.01 |
| **total** | | | **~9.6 MB/h** | **~6.9 GB/mo** |

Heartbeat-observed steady rate in minutes without an OKX snapshot: 5.9 MB/h,
consistent with the table (6.1+0.8+0.1+0.1 less gzip cross-record gains).
Disk has 1.4 TB free — months of headroom; deribit_options dominates and is
the lever if trimming is ever needed.

## Stop / start

```bash
# start (detached)
cd /home/user/quant && nohup .venv/bin/python research/snapshot_recorder.py \
    >> data/recorder2/recorder2.out 2>&1 &

# health
tail -f /home/user/quant/data/recorder2/recorder2.log   # heartbeats + errors

# stop (graceful: closes gzip files, removes PID file, logs STOP)
kill $(cat /home/user/quant/data/recorder2/recorder2.pid)
```

Do not touch `data/recorder/` — that is the separate Hyperliquid recorder.

VERDICT: DONE — recorder #2 live (pid file data/recorder2/recorder2.pid), all six streams verified accruing for 4+ minutes at ~9.6 MB/h compressed (~6.9 GB/month) with per-venue error isolation.

## Follow-ups

- After ~1 week of history: backtest options-implied digital price vs Kalshi
  KXBTCD ladder quotes (fit smile from deribit_options mark_iv, integrate to
  P(S_T > K), compare with ladder top-of-book net of Kalshi fees).
- Polymarket 5-min up/down vs realized 5-min vol from Binance 1m klines —
  is the up/down price systematically miscalibrated near 50/50?
- DVOL vs Kalshi ladder-implied variance at the hourly horizon (term-structure
  extrapolation check).
- Deribit vs OKX markVol spread per strike — persistent venue basis?
- If disk growth matters after weeks: deribit_options is the dominant stream;
  could thin far-OTM instruments (|delta|<0.01) or drop to 5-min cadence
  outside a window around Kalshi hour boundaries.

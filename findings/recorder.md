# Study: recorder — self-hosted Hyperliquid market-data recorder (hypothesis 11)

**Hypothesis**: we can stand up our own tick-ish book/mids/funding history recorder
against the free Hyperliquid public API instead of buying history later, at
negligible disk cost, from a plain datacenter box.

**Status**: RUNNING since 2026-08-23 05:32 UTC (final process 05:39 UTC).

## What is captured

All data comes from POSTs to `https://api.hyperliquid.xyz/info` (public, no auth).
Four streams, each written as gzip JSONL, one file per stream per hour, under
`data/recorder/YYYY-MM-DD/` (UTC dates/hours):

| stream file | request | cadence | content |
|---|---|---|---|
| `allmids_YYYYMMDD_HH.jsonl.gz` | `{"type":"allMids"}` | every 2s | mid price for all ~950 Hyperliquid markets (perps + spot + builder dexes) |
| `l2book_YYYYMMDD_HH.jsonl.gz` | `{"type":"l2Book","coin":C}` | full pass every ~7s | 20 levels/side (px, sz, n orders) per coin, server timestamp included |
| `fundings_YYYYMMDD_HH.jsonl.gz` | `{"type":"predictedFundings"}` | every 60s | predicted funding + next funding time per perp on HlPerp AND BinPerp/BybitPerp — cross-venue funding comparison for free |
| `assetctxs_YYYYMMDD_HH.jsonl.gz` | `{"type":"metaAndAssetCtxs"}` | every 60s | per-perp mark/oracle px, open interest, day notional volume, current funding, impact pxs + full universe meta |

Line format: `{"t": <local receive unix ms>, "d": <raw API payload>}` — payloads
are stored verbatim, no lossy parsing.

**Book universe**: top 15 perps by `dayNtlVlm` plus BTC/ETH/SOL (dedup; currently
all three are in the top 15). At launch:
`BTC ETH HYPE ZEC XRP SOL PUMP TRUMP FARTCOIN DOGE ENA LIT NEAR XMR SUI`.
Re-selected every 6h from live volumes; changes are logged as `UNIVERSE-UPDATE`.

## Method / engineering notes

- `research/recorder.py`, stdlib only (threads + urllib + gzip). Four writer
  streams, three poll threads, one heartbeat thread.
- **Rate limits are the real constraint, not disk.** Naive polling (15 books in
  6-way parallel bursts every 5s + allMids every 2s ≈ 3.5 req/s) drew a storm of
  HTTP 429s (~35% of requests rejected). Fix: all requests flow through one
  global adaptive spacer — min gap between requests, ×1.5 on each 429 (capped
  8s), −3% per success plus −1%/s wall-time relaxation, floor 0.35s. At the
  0.35s floor (~2.7 req/s sequential, no bursts) we observe **zero 429s** over
  the verification window. First attempt at the limiter had too-slow recovery
  (2%/success only) and got stuck at 5-7s spacing after a 429 burst — the
  wall-time relaxation term fixed that trap.
- Effective cadences at the floor: allMids every 2s as targeted; the 15-coin
  book pass is spacing-limited to ~6-7s per full cycle (vs ~5s targeted). Good
  enough for funding/carry and cascade work; not for microstructure at 1s scale.
- Files are sync-flushed (zlib Z_SYNC_FLUSH) after every record: a kill -9 loses
  nothing already flushed. A file being written lacks the gzip trailer, so
  `gzip.open()` on the *live* hour raises EOFError at stream end — read live
  files with `zlib.decompressobj(16+zlib.MAX_WBITS)` looping over
  `unused_data` (restarts append additional gzip members; Python's gzip module
  reads closed multi-member files fine).
- Every API/write error is caught, counted, and retried next cycle; 429s are
  counted silently (not spammed to the log). Verified: process survived two
  deliberate kill/restart cycles and a 429 storm without data corruption —
  all files decode cleanly, 0 malformed lines out of ~1700 records checked.

## Numbers (observed, steady state)

- Record rates: allMids ~30/min, l2Book ~100-130/min (15 coins), fundings 1/min,
  assetctxs 1/min. Errors after limiter fix: 0.
- **Disk: ~3-4 MB/hour compressed** (heartbeat-measured 2.9-3.9 MB/h across 9
  healthy minutes; first-minute readings are inflated by fresh-file overhead).
- **Projected ~85 MB/day ≈ 2.2-2.9 GB/month** — call it **~2.5 GB/month**.
  Disk has 1.4 TB free; storage is a non-issue for years.
- Compression ratio ~6-10x (l2book hour file: ~160KB raw JSON per 105 records).

## Operations

Heartbeat every 60s in `data/recorder/recorder.log`:
`HEARTBEAT recs/min allmids=30 l2book=128 fundings=1 assetctxs=1 errors_total=0
http429_total=0 req_spacing=0.35s disk_total=0.86MB rate=3.36MB/h (proj 2.42GB/mo)`

Launch (already running, PID in `data/recorder/recorder.pid`):

    cd /home/user/quant && setsid nohup .venv/bin/python research/recorder.py \
        >> data/recorder/recorder.out 2>&1 < /dev/null &

`setsid` puts it in its own session (survives terminal/session teardown; verified
session-leader status, no controlling TTY). Stop:

    kill $(cat /home/user/quant/data/recorder/recorder.pid)

Clean shutdown closes gzip files, removes the PID file, logs `STOP pid=N`.
If the box reboots, the recorder does NOT auto-restart (no cron/systemd — add a
`@reboot` cron entry if this becomes long-lived infrastructure). Check liveness:
`ps -p $(cat data/recorder/recorder.pid)` or just tail the heartbeats.

## Caveats (honesty)

- This is *poll-based snapshots*, not a websocket tick feed: 20-level books at
  ~6-7s cadence for 15 coins, mids at 2s. Fine for funding-carry entry/exit
  cost measurement, spread/depth monitoring, and 5s+ event studies; NOT
  adequate for queue-position or sub-second microstructure work. A websocket
  (`wss://api.hyperliquid.xyz/ws`, l2Book + trades subscriptions) would give
  true tick data at similar cost — natural v2 if a study needs it.
- History starts 2026-08-23; every study on this data has a hard left edge.
- The 6h universe refresh means book coverage follows volume; a coin that pumps
  into the top 15 is only picked up at the next refresh.
- Single point of failure: no supervisor, no reboot persistence, one box.

VERDICT: ALIVE — recorder is live and detached, capturing 4 Hyperliquid streams at ~3.5 MB/h (~2.5 GB/month) with zero errors after adaptive rate-limiting; book+mids+cross-venue-funding history accrues from tonight at $0.

## Follow-ups

- Add `@reboot` cron (or systemd user unit) for restart persistence.
- v2: websocket recorder for true tick trades + book deltas on 3-5 majors.
- After ~2 weeks of data: measure realized entry/exit spread costs on the
  funding-carry basket coins that have Hyperliquid perps/spot (links to the
  carry_portfolio finding's hedge-execution question).
- predictedFundings captures Binance+Bybit predicted funding from a US box —
  worth a dedicated cross-venue funding-divergence study once 30+ days accrue.

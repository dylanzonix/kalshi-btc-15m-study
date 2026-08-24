# kc-brti-recorder — forward capture of the CF Benchmarks BRTI settlement feed

**Date:** 2026-08-24. **Study type:** live data infrastructure (URGENT, non-backfillable).
**Code:** `research/kc_brti_recorder.py` (daemon), `research/kc_brti_verify.py` (verification).
**Data:** `data/brti/YYYY-MM-DD/{ws,rest}_HH.jsonl.gz`, `data/brti/brti.log`, `data/brti/state.json`.
**Report:** `reports/kc_brti_verify.csv` (per-market feed-vs-official reconciliation).
**Watchdog:** merged config staged at `data/brti/watchdog_config.json` (operator command in §6).

Read-only by construction: the WS writer (`_send_subscribe`) refuses any frame whose
`cmd` is not `subscribe`; REST goes through the GET-only `KalshiClient`. No order path
exists in either file.

---

## 0. Why this exists

KXBTC15M settles on the **simple mean of the sixty 1-second CF Benchmarks BRTI prints**
in `[T-60s, T)` at each quarter hour (§3 proves the "simple mean of the 1s prints" part
exactly). Every prior study approximated that with an exchange-tape proxy, costing
`findings/k-basis.md` σ_d = 0.74 bps and a ~2% ATM label-noise floor.

Wave B found Kalshi passes CF Benchmarks through on our own read key:
* **WS** channel `cfbenchmarks_value` — ~1 msg/s/index carrying the raw 1s tick, a
  trailing-60s average, and `last_60s_windowed_average_15min` (the settlement average).
* **REST** `GET /cfbenchmarks/values?id=BRTI` — a rolling **one-hour** window of 3,600
  1-second prints.

`/cfbenchmarks/history/values` 400s (needs a `STREAM_HISTORICAL_VALUES` entitlement we
do not hold), so **only forward capture is possible** — every unrecorded hour is lost.

## 1. What the recorder does

`research/kc_brti_recorder.py`, three isolated threads (an exception in any one is
logged and never propagates):
* **ws_loop** — signed read-only WS, subscribes `cfbenchmarks_value` for `BRTI` and
  `ETHUSD_RTI`. Reconnect with capped exponential backoff (1→60s). Two gap detectors:
  `seq` monotonicity across the subscription, and **data-second** gaps (missing 1s
  prints per index) — the metric that actually matters, logged with the missing span.
* **rest_loop** — polls `/cfbenchmarks/values` for each id every 300s (12× overlap of
  the 1h window ⇒ fully backfills any WS outage < ~55 min). 429 → 30s backoff; ≥1s
  spacing (house rule ≥300ms).
* **hb_loop** — 60s heartbeat to `data/brti/brti.log` + machine-readable
  `data/brti/state.json`: msg counts by id, seq/sec gaps, reconnects, errors, REST
  points, disk bytes and B/s, last-rx age, last values.
* Hourly-rotated gzip JSONL, append-only; a mid-hour restart appends a fresh gzip
  *member* (read transparently) so a restart never orphans an hour. Every line carries
  `rx` (epoch) and `rxm` (monotonic) receive timestamps. PID file, clean SIGTERM drain.

## 2. Live capture verified (≫ the 5-minute / one-rotation requirement)

Running **~3 hours** at write time (started 2026-08-24T04:38:53Z), spanning **12**
completed 15-minute market rotations, perfectly clean:

| metric | value |
|---|---|
| WS messages | 120/min steady (BRTI 60 + ETHUSD_RTI 60) |
| **seq gaps** | **0** |
| **data-second gaps** | **0** (0 s missing) over the whole run |
| reconnects / WS errors | 0 / 0 |
| REST polls | 3,600-point 1h window each, error-free |
| BRTI 1-second prints captured | 10,615 |
| disk rate | ~85 B/s idle, ~745 B/s during REST polls |

**REST ↔ WS cross-check:** on **106,374** overlapping second-comparisons (each second
appears in ~12 REST polls) the two independent capture paths agree **100.0000%**, max
abs diff **$0.00**. The fallback is not just a backstop — it independently confirms the
primary feed to the penny.

## 3. The settlement quantity IS captured, and it is EXACT

`kc_brti_verify.py` reconstructs each settled market's official BRTI print from the
captured 1s stream (mean of the `data.value` prints in `[T-60s, T)`) and compares to
Kalshi's published `expiration_value` (ground truth). All 12 markets, 60/60 seconds
present each:

| estimator | n | mean err | std | **max \|err\|** |
|---|---|---|---|---|
| **feed recon = mean of captured 1s prints in [T-60,T)** | 12 | +0.0001 bps | 0.0004 | **0.0006 bps** |
| feed's own `last_60s_windowed_average_15min` at boundary | 12 | +0.027 bps | 0.10 | 0.26 bps |

Two things fall out:

1. **The settlement value is the simple arithmetic mean of the 60 published 1-second
   BRTI `value` prints.** Reconstructing it that way reproduces `expiration_value` to
   **0.0006 bps** — i.e. exactly, to the last cent of the official 2-decimal rounding
   ($0.005 at $77k ≈ 0.0006 bps). Confirmed over all 12 markets.
2. `last_60s_windowed_average_15min` is a **~0.1 bps** real-time *preview* of that value,
   not bit-exact (CF computes it on finer internal data). For an exact settlement number
   use the 1s prints; for a live decision inside the final minute the `..._15min` field
   is the accumulating estimate (§4), good to ~0.1 bps.

## 4. Final-minute accumulation — CONFIRMED ticking up second by second

The critical requirement. `last_60s_windowed_average_15min` congeals across a boundary,
its `window_start_ts_ms` fixed at `T-60s` and `window_end_ts_exclusive` advancing one
second per message. Excerpt for the **07:30:00Z** boundary (full dump in the run log):

```
sec->T   brti_1s    avg_60s_data    settle15_accum   window_covered
  -60s   77541.91   77554.086667    nan
  -59s   77540.37   77553.547333    77540.370000     [29:00,29:01)   <- window opens, 1 s in
  -58s   77539.96   77552.984000    77540.165000     [29:00,29:02)
  -45s   77559.47   77549.459500    77552.912667     [29:00,29:15)
  -30s   77583.20   77554.983333    77565.805333     [29:00,29:30)   <- half the window filled
  -15s   77581.05   77563.871333    77572.169778     [29:00,29:45)
   -1s   77583.90   77572.531500    77573.737288     [29:00,29:59)   <- 59 s in
   +0s   77583.13   77573.206833    77573.893833     [29:00,30:00)   <- T: window closed, 60 s
   +1s   77584.21   77573.893833    nan                              <- resets for next quarter
```

At `T` the `..._15min` value (77573.89) equals `avg_60s_data` one message later
(77573.89) — the settlement window has fully closed. The window grows exactly one second
per second from `[29:00,29:01)` to `[29:00,30:00)`, so an observer watching this field
sees the KXBTC15M outcome congeal in real time. This is the live counterpart of
`k-basis` §9 (information saturates ~20 s before expiry), now measured on the **true**
index instead of a proxy tape.

## 5. Payoff — how much proxy error this removes

`k-basis` established the proxy floor over its 6,332-market sample:

| construction | settle-level basis | differenced σ_d | ATM prob err τ=10 |
|---|---|---|---|
| any 1-min-close / last-trade proxy | ±(1–4.6) bps, drifting | 3.29 bps | 8.2 pp |
| Bybit 60s-avg (the best proxy) | +4.24 bps (swings +1.4→+8.1 wk/wk) | **0.74 bps** | 1.8 pp |
| USD-spot 60s (Kraken/Coinbase/Bitstamp) | ~-1 bps | 1.1–1.4 bps | 2.6–3.5 pp |
| **captured BRTI feed (this study)** | **0 (it IS BRTI)** | **0.0006 bps** | **~0 pp** |

The feed removes **essentially all** of k-basis's 0.74 bps proxy error and the entire
2% ATM label-noise floor — **for forward-captured data only**. Concretely, going
forward:

* **Labels / settlement level:** exact (0.0006 bps) instead of a proxy. The 2% of
  markets that finished within 2 bps of strike and carried the whole label-noise floor
  are now called with certainty from the 1s prints (Kalshi also publishes
  `expiration_value` after settlement — the feed's added value there is the *live*
  and *intra-window* number, not the post-hoc label).
* **Real-time endgame:** the accumulating `..._15min` gives the settlement estimate to
  ~0.1 bps at each second of the final minute, on the true index — replacing the
  proxy-tape martingale of k-basis §9 with a direct measurement of adverse selection.
* **Intra-market pricing:** a licensed-quality 1s BRTI index for every second between
  settlements, removing the trade-tape vs book-based-index construction gap that
  k-basis §10.2 called irreducible without licensed data. We now have it.

**Honest limitation on the head-to-head.** A same-market Bybit-proxy comparison is *not*
possible right now: the Bybit tick archive publishes T+1 (corpus `btc_1s.parquet` ends
2026-08-24T00:00Z with Bybit already 24 h stale) and the corpus `basis.parquet` ends
00:30Z, both before this feed's first capture (04:45Z). So the proxy column above is
k-basis's *published* σ, not a fresh same-market recomputation; the feed side is the 12
markets measured here. Once Bybit's 08-24 archive publishes, `kc_brti_verify.py` will
join the two on `basis.parquet` for a direct same-market contrast — but the outcome is
not in doubt: the feed reproduces the official print exactly, so any nonzero proxy error
is pure improvement.

## 6. Watchdog adoption (operator action required — I did NOT restart it)

The recorder is already running under PID in `data/brti/brti.pid` (started manually,
clean for ~3 h). To bring it under the watchdog, a merged config extending the current
newest (`data/live/watchdog_config.json`, 6 entries) with a 7th `brti` entry is staged
at **`data/brti/watchdog_config.json`**. It adds:

```json
{"name":"brti","dir":"/home/user/quant/data/brti",
 "log":"/home/user/quant/data/brti/brti.log","pid":"/home/user/quant/data/brti/brti.pid",
 "findings":"/home/user/quant/findings/kc-brti-recorder.md",
 "start":"cd /home/user/quant && setsid nohup .venv/bin/python research/kc_brti_recorder.py >> data/brti/brti.out 2>&1 < /dev/null &",
 "stale":300}
```

**One operator command** to adopt it (review, install, let the watchdog pick it up on
its next cycle):

```
cp /home/user/quant/data/brti/watchdog_config.json /home/user/quant/data/live/watchdog_config.json
```

The recorder self-guards against double-start (PID-file liveness check exits 1), so if
the watchdog races the running process no duplicate is spawned. I did not touch the
watchdog or any other daemon; all six existing recorders' heartbeats were confirmed
fresh before, during, and after this work.

## 7. Honesty / caveats

1. **Non-backfillable.** History passthrough 400s; the corpus begins at first capture
   (04:38Z, 2026-08-24). Value compounds only with uptime — watchdog adoption matters.
2. The 0.0006 bps residual is the official value's 2-decimal rounding, not feed error.
3. `..._15min` ≠ the exact settlement to ~0.1 bps; it is the live *preview*. Exact
   settlement = simple mean of the 1s `data.value` prints (§3).
4. n=12 markets verified so far — sufficient to prove exactness (12/12 at <0.001 bps)
   but the sample grows with uptime; `kc_brti_verify.py <date>` re-runs it any time.
5. ETHUSD_RTI is captured too (for KXETH15M work); not verified against ETH settlements
   here — same code path, same result expected.
6. Timezone trap recorded for reuse: this box's local TZ is EST/EDT, so
   `mktime()-timezone` mis-dates UTC strings by an hour under DST — use
   `calendar.timegm` on Kalshi's `...Z` timestamps (fixed in `kc_brti_verify.py`).

## VERDICT: DONE (infrastructure delivered, non-backfillable capture live) — the BRTI settlement feed recorder is running clean for ~3 h (0 seq gaps, 0 second-gaps, 0 reconnects across 12 market rotations; REST and WS agree to the penny on 106,374 overlapping seconds). The captured 1s stream reproduces Kalshi's official `expiration_value` to 0.0006 bps over 12 settled markets (the settlement value IS the simple mean of the 60 published 1-second prints), and the accumulating `last_60s_windowed_average_15min` is confirmed ticking up second-by-second through the final minute. This removes essentially all of k-basis's 0.74 bps proxy error and the entire 2% ATM label-noise floor for forward data. Operator action: `cp data/brti/watchdog_config.json data/live/watchdog_config.json` to adopt it under the watchdog.

## Follow-ups (ranked)

1. **Adopt under the watchdog** (§6) — the single highest-value action; uptime is the
   whole point.
2. **Daily append to the corpus.** Once Bybit's 08-24 archive publishes, join feed vs
   proxy on `basis.parquet` for a direct same-market σ contrast (expected: feed ≈ 0 vs
   Bybit 0.74 bps), and start a `brti_1s.parquet` that supersedes the proxy tape.
3. **Re-run the endgame model (k-basis §9) on the true index.** The `..._15min`
   accumulation is a direct, no-proxy measurement of how informed taker flow can be at
   each τ — feed it to the flagship maker study's cancel-race assumption.
4. **Verify ETHUSD_RTI** against KXETH15M settlements (one-line change to the verifier).

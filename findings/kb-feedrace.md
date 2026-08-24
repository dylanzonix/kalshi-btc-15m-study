# kb-feedrace — Kalshi's data channels: what is fastest, what is stale, by how much

**Angle:** Wave-B B3 — information asymmetry *between Kalshi's own data channels*, and
the venue's technical seams (WS vs REST, CDN edge staleness, endpoint lag, cache headers).

**Date:** 2026-08-24 UTC. **Study type:** measurement / venue recon. This is not a P&L
hypothesis; it produces the map that every other KXBTC15M study needs, and it kills or
confirms several assumptions the campaign has been making.

**Code (all owned by this study):**
`research/kb_feedrace.py` — probes + recorders (`cachemap`, `cachekey`, `clock`,
`ws_probe`, `race`, `edge`, `lifecycle`, `strikerace`);
`research/kb_feedrace_analyze.py` — WS book reconstruction + exchange-time dating of REST;
`research/kb_feedrace_edge.py` — CDN PoP analysis;
`research/kb_feedrace_wsmicro.py` — per-channel latency + periodicity;
`research/kb_feedrace_period.py` — split-half surrogate test;
`research/kb_feedrace_heartbeat.py` — intensity vs price displacement by phase;
`research/kb_feedrace_summary.py` — summary-cache refresh cadence;
`research/kb_feedrace_quoters.py` — quoter cadence / clip-size fingerprints;
`research/kb_feedrace_worth.py` — what the lead is worth;
`research/kb_feedrace_candles.py` — candlestick-vs-live-book cross-check;
`research/kb_feedrace_lifecycle_ws.py` — `market_lifecycle_v2` firehose capture.
**Data:** `data/kb_feedrace/` (`ws_*.jsonl` 0.4 GB, `rest_*.jsonl`, `edge.jsonl`,
`strikerace.jsonl`, `lifecycle_ws.jsonl`, `cachemap.jsonl`).
**Reports:** `reports/kb_feedrace.csv` (distributions), `reports/kb_feedrace_map.csv`
(the endpoint map), `reports/kb_feedrace_micro.csv` (every microstructure number here).

**Read-only discipline.** Every REST call is a GET. The websocket is used only to send
`{"cmd":"subscribe"}` for market-data channels — there is no order/cancel code path in
this module. `recorder2` and `kalshi-fine` heartbeats were checked before, during and
after; neither process was touched.

---

## 0. The one-paragraph answer

Kalshi does **not** have a fast channel and a slow channel — it has a fast *layer* and a
slow *layer*, and the split is not where you would guess. The websocket
`orderbook_delta`/`trade` channels and the REST `/markets/{t}/orderbook`,
`/markets/trades` and `/candlesticks` endpoints all carry **live** state; the socket beats
REST by a median of **27 ms**, real but worth 0 cents at the median. The
**market-summary object** — `yes_bid`, `yes_ask`, `last_price`, `volume`, `open_interest`
as returned by `/markets` and `/markets/{ticker}` — is served from a Kalshi
application-level cache that refreshes only about every **10 seconds**, with another
**15 s** of CloudFront on top for the list form. A random read of it is a **median 5.8 s**
old (`/markets/{ticker}`) or **12.8 s** old (`/markets`), leaving its quoted top-of-book a
median **1–3 cents** and p90 **5–8 cents** from the live book on a $1 binary. The WS `ticker`
channel is a third tier: coalesced to roughly 1 Hz and published ~41 ms behind the book
channel. There is no geographic arbitrage — the real-time endpoints are uncached at every
CloudFront PoP tested.

**None of it is an edge**, and the two tests that establish that are the point of this
write-up: the resting liquidity is *not* posted by anyone reading the stale summary (§8.3),
and the striking 1-second heartbeat in the quote layer (§8) turns out to move **size, not
price** (§8.2). What the study delivers is the map, plus one practice change the campaign
has to adopt: **never read a quote from `/markets` or `/markets/{ticker}`.**

---

## 1. Setup

- Venue: `api.elections.kalshi.com`, CloudFront-fronted (`108.139.47.{10,68,71,114}`),
  our box always lands on PoP **JFK50-P1**. TLS 1.3, **ALPN negotiates h2**.
- Network from this box: TCP RTT **≈48 ms**, TLS handshake ≈49 ms (1 RTT). A keep-alive
  `GET /markets/{t}/orderbook` returns in **74 ms median** (p90 79); a *fresh-connection*
  GET costs **~215 ms**, so ~140 ms of the naive REST number is self-inflicted handshake.
  All REST measurements below use one keep-alive connection.
- Websocket: `wss://api.elections.kalshi.com/trade-api/ws/v2`, RSA-PSS signed handshake
  over path `/trade-api/ws/v2` (auth is required even for public market data).
- **Main run ("race")**: 50 min, 2026-08-24 03:26–04:16 UTC, spanning **4 market
  rotations** (03:30, 03:45, 04:00, 04:15). One WS connection carrying
  `orderbook_delta` + `ticker` + `trade` for the live KXBTC15M market, and one keep-alive
  REST poller round-robining `/markets/{t}/orderbook` ×3, `/markets/{t}`, `/markets/trades`,
  `/markets?tickers=` at 0.35 s.

### 1.1 The measurement trick (no clock sync needed)

Every `orderbook_delta` and `trade` message carries the exchange's own `ts_ms`. So both
feeds can be dated in **exchange time**:

```
info_time(REST response) = ts_ms of the newest delta reflected in its book
info_time(WS at time t)  = ts_ms of the newest delta received on the socket by t
ws_lead(response)        = info_time(WS at t1) - info_time(response)
```

where `t1` is the instant the last byte of the REST response lands locally — the earliest
moment a REST-only trader could act. Both terms are exchange timestamps, so any local
clock offset cancels exactly. The REST book is matched to a WS book state by an
incremental 64-bit XOR hash of the full book; **3,495 of 3,495** REST orderbook responses
matched a reconstructed WS state exactly, which simultaneously validates the
reconstruction and the comparison.

---

## 2. Result A — websocket vs the real-time REST book

`/markets/{t}/orderbook`, **n = 3,495 polls** over the full 50-minute race (5 markets,
4 rotations), **0 unmatched**:

| metric (exchange-ms) | p10 | median | mean | p90 | p99 | max |
|---|---|---|---|---|---|---|
| **WS lead over REST** | 0 | **27** | 27 | 55 | 102 | 211 |
| REST payload age on arrival | 52 | 77 | — | 116 | — | — |
| WS payload age, same instant | 37 | 43 | — | 82 | — | — |
| REST RTT (keep-alive) | 72 | 74 | 76 | 78 | 116 | 346 |
| book updates REST was behind | 0 | 6 | 14 | 37 | 108 | 256 |

(The long tails in the *age* rows are quiet dead markets after close, where nothing updates
on either feed; they cancel out of the lead, which is the metric that matters.)

- Top-of-book differed from the socket's view in **8.1 %** of REST polls, but by ≥1 cent
  in only **2.1 %** (max 4 c) — a REST reader is usually wrong about *size*, rarely about
  *price*.
- The lead is flat across the market's life: median 30 ms at 420–900 s, 27 ms at
  180–420 s, 28 ms at 60–180 s, and *falls* to 6 ms in the final minute (the book is
  pinned and barely updating). **The socket's advantage does not widen when it matters.**

**Trade tape.** For each `/markets/trades` response, the newest trade in it arrived on the
socket a median **113 ms** earlier (p10 60, p90 301; n = 1,159 responses; REST was ahead
in 5/1,159). Same order of magnitude as the book. (This is per-response, so it is independent
of how fast you poll — unlike a naive "when did I first see trade X" measure, whose floor
is your own poll interval.)

**What is a 27 ms lead actually worth?** The top of book is *busy* — it changes 13.2–43.8 times
per second (median gap between top-of-book changes **6 ms**, p10 1 ms, p90 48–129 ms), so
a 27 ms window contains at least one change **85–89 %** of the time on an active market.
But the changes are tiny: `|change in best yes bid|` when it moves is **median 0.10 c**,
mean 0.36 c, p90 1.00 c, and only **21.3 %** of moves are ≥1 cent (n = 15,693). Measured
directly rather than inferred, the price difference between the REST reader's view and the
socket's view at the instant the REST bytes land is **median 0.0 c, p90 0.0 c, ≥1 c in
2.1 % of polls, max 4 c**.

**Verdict on the classic "WS leads REST" story: real, and it is real information — you are
6 book updates behind at the median — but it is worth zero cents at the median and one
cent 2.1 % of the time.** 27 ms does not buy a tick you could act on. Use the socket
because it is cheaper, rate-limit free and complete, not because it is a source of edge.

### 2.1 The socket does not degrade under load

Wire latency (local receipt − exchange `ts_ms`) for `orderbook_delta`, n = 532,521:

| instantaneous message rate | median | p90 | p99 |
|---|---|---|---|
| <50 /s | 39.4 | 45.9 | 90.5 |
| 50–200 /s | 39.0 | 42.5 | 65.8 |
| 200–600 /s | 39.1 | 42.4 | 80.3 |
| >600 /s | 39.2 | 42.6 | 86.8 |

Message rate reached **2,249 msg/s** on a single market and latency did not move. Same
flatness by time-to-expiry (39.6 ms median in the final 30 s). **Zero sequence gaps**
across the whole run. There is no queueing seam to exploit and none to fear.

---

## 3. Result B — the market-summary object is ~10 seconds stale (the real finding)

`yes_bid`, `yes_ask`, `last_price`, `volume_fp`, `open_interest_fp` are **not** live
anywhere they appear.

**Direct evidence.** Back-to-back on one keep-alive connection, ~75 ms apart,
`/markets/{t}` then `/markets/{t}/orderbook`, on an active market:

```
single  57.0/ 58.0   book  55.0/ 56.0   d_bid= +2.0    vol 251521.44
single  57.0/ 58.0   book  54.0/ 55.0   d_bid= +3.0    vol 251521.44   <- frozen
single  57.0/ 58.0   book  55.0/ 56.0   d_bid= +2.0    vol 251521.44
single  55.0/ 56.0   book  55.0/ 56.0   d_bid= +0.0    vol 281894.98   <- step
single  55.0/ 56.0   book  57.0/ 58.0   d_bid= -2.0    vol 281894.98
single  55.0/ 56.0   book  59.0/ 60.0   d_bid= -4.0    vol 281894.98
```

`|summary.yes_bid − book.best_bid|`: n=24, median **1.0 c**, p90 **4.0 c**, max 4.0 c,
**75 %** of polls off by ≥1 cent. That sample is small and autocorrelated; the
load-bearing version is the whole race window against the WS-reconstructed book:
`/markets/{ticker}` **n=1,067**, median **1 c**, p90 **5 c**, max 16 c, **64.7 %** ≥1 c;
`/markets` list **n=1,037**, median **2 c**, p90 **7 c**, max 21 c, **75.7 %** ≥1 c.

**The mechanism is a Kalshi application cache, not CloudFront.** The response header
`x-kalshi-cache-hits: 1` is present on `/markets` and `/markets/{ticker}` and **absent on
`/markets/{t}/orderbook`**. CloudFront reports `X-Cache: Miss` for `/markets/{ticker}` —
the request really does reach the origin — and the origin serves a cached summary anyway.
**A `Miss from cloudfront` is not a promise of freshness on this API.**

**Refresh cadence**, measured from the step times of the monotone `volume_fp` in the race
log — zero extra API calls, 2.54 s poll resolution, **all 4 markets of the run**, 12–78
steps each:

| endpoint | market | gap p10 | **gap median** | gap p90 | hold median | hold p90 |
|---|---|---|---|---|---|---|
| `/markets/{ticker}` | …2330-30 | 10.1 | **10.3** | 12.8 | 10.3 | 20.3 |
| | …2345-45 | 10.1 | **10.2** | 12.8 | 10.3 | 20.2 |
| | …0000-00 | 10.1 | **10.2** | 12.8 | 10.2 | 20.2 |
| | …0015-15 | 10.1 | **10.2** | 12.7 | 10.3 | 12.8 |
| `/markets?tickers=` | …2330-30 | 15.2 | **17.8** | 23.1 | 17.9 | 63.0 |
| | …2345-45 | 15.2 | **15.3** | 18.0 | 15.4 | 31.4 |
| | …0000-00 | 15.3 | **17.8** | 18.1 | 17.9 | 33.5 |
| | …0015-15 | 15.2 | **17.7** | 17.9 | 18.0 | 18.2 |

(Observed gaps quantise to multiples of the 2.54 s poll interval; p10 = 10.1 s and 15.2 s
are the tightest bounds available and are stable across all four markets.)

So: an **~10 s** application cache on the summary, with an additional **15 s** CloudFront
TTL stacked on the list form, giving the list a p90 hold of 18–63 s. Step phases are
uniform within a 15 s wall-clock block, so these are per-key TTLs started by whoever
requested first — not a global refresh clock. **You cannot predict, and cannot control,
when your copy will refresh.**

**And how stale is a *random* read?** The refresh interval is the TTL; what a caller
actually experiences is roughly half of it. Dated in exchange time by inverting the
cumulative WS trade tape against each response's `volume_fp` (see below for why this is a
conservative **under**-estimate):

| endpoint | n | p10 | **median staleness** | p90 | p99 | max |
|---|---|---|---|---|---|---|
| `/markets/{ticker}` | 1,146 | 1.3 s | **5.8 s** | 10.4 s | 29.7 s | 52.1 s |
| `/markets?tickers=` | 1,102 | 5.2 s | **12.8 s** | 20.9 s | 31.1 s | 53.8 s |

Exactly what a ~10 s TTL (mean age ≈5 s) and a 10 s + 15 s stack (mean age ≈12.5 s)
predict, from a completely independent measurement.

*Method note (honesty).* Our WS subscription starts a few seconds after each market opens,
so the tape misses an unknown head volume. It is recovered as a per-ticker offset
`max_i (REST_vol_i − cum_tape(t_i))`, which is a **lower bound** on the true offset because
every REST reading is itself stale; using it therefore **under**-states every staleness
figure above. 1,146/1,163 and 1,102/1,129 responses were datable.

**The `Age` header understates the truth by a median 6 seconds.** Comparing measured
staleness against the CloudFront `Age` on the same response (n = 938):
`measured − Age` = p10 **+2 s**, median **+6 s**, p90 **+10 s**, max +39 s. `Age` counts
only the CDN layer; the application cache underneath is invisible to it. So even a careful
client that reads `Age` and discards anything older than N seconds is still wrong by ~6 s.

**Economic size, conditioned on time-to-expiry.** `|summary yes_bid − live book best bid|`
in cents, race window, with the live orderbook endpoint as a control:

| time to expiry | `/markets` list (n) | `/markets/{ticker}` (n) | `/orderbook` control (n) |
|---|---|---|---|
| 420–900 s | med **3.0**, p90 7.0, max 21, **89 %** ≥1 c, 52 % ≥3 c (523) | med **1.0**, p90 5.0, max 12, **79 %** ≥1 c, 30 % ≥3 c (541) | med 0.0, p90 0.0, max 2.0, 3 % ≥1 c (1,629) |
| 180–420 s | med **2.8**, p90 8.0, max 21, **82 %** ≥1 c, 50 % ≥3 c (284) | med **2.0**, p90 7.0, max 16, **71 %** ≥1 c, 38 % ≥3 c (291) | med 0.0, p90 0.0, max 4.0, 3 % ≥1 c (870) |
| 60–180 s | med 0.9, p90 6.0, max 13, 49 % ≥1 c (178) | med 0.3, p90 3.1, max 10, 32 % ≥1 c (187) | med 0.0, p90 0.1, max 1.2, 2 % ≥1 c (560) |
| 0–60 s | med 0.1, max 0.7, 0 % ≥1 c (52) | med 0.0, max 0.4, 0 % ≥1 c (48) | med 0.0, max 0.1, 0 % ≥1 c (279) |

The error is worst **early** in a market's life, where the price sits near 50 c and moves
fastest — exactly where a strategy would want to quote — and vanishes in the final minute
only because the book pins to 0/100, where a lag cannot produce a price error. A median
1–3 cent error on a $1 binary is 1–3 %, comparable to or larger than the 1.75 c ATM taker
fee; a p90 of 5–8 cents dwarfs it, and the control column shows the live endpoint is
essentially exact over the same windows. **Any strategy reading a quote from the market
object is pricing off a book that no longer exists, and it is worst where it hurts most.**

---

## 4. Result C — a third tier: the WS `ticker` channel

Using each message's own exchange `ts_ms` (a constant clock offset is common to all
channels on the same socket, so these are directly comparable):

| WS channel | n | median wire latency | p90 | p99 |
|---|---|---|---|---|
| `orderbook_delta` | 295,086 | **39 ms** | 42 | 69 |
| `trade` | 27,493 | **40 ms** | 44 | 73 |
| `ticker` | 559 | **80 ms** | 137 | 627 |

The `ticker` channel is published **~41 ms after** the event it describes, on top of being
coalesced to roughly 1 Hz (559 messages against 295,086 book deltas on the same market).
Matching the same best-quote change on both channels, `ticker` arrived a median **202 ms**
later (mean 402 ms, p90 1,484 ms), and later in **82.3 %** of matched changes.

Channel inventory (probed by subscribing; error replies identify what does not exist):
`orderbook_delta` (**requires** explicit `market_tickers` — `series_tickers` is rejected
with "Params required"), `ticker`, `trade` (**accepts `series_tickers`** — a whole-series
firehose), `market_lifecycle_v2` (**paramless, exchange-wide**). Rejected as unknown:
`ticker_v2`, `market_lifecycle`, `orderbook_snapshot`, `event_lifecycle`,
`multivariate_lookup`.

### 4.1 `market_lifecycle_v2` announces markets before they exist on REST

A 16-minute paramless capture (`research/kb_feedrace_lifecycle_ws.py`, zero REST load)
took 215 announcements across 27 series. Each carries `open_ts`, `close_ts`,
`price_level_structure`, `price_ranges` and the full rules metadata, and **`open_ts` is in
the future**: 235–879 s ahead of the announcement. The whole 15-minute crypto/commodity
family arrived together, **879 s (≈15 min) before opening**. `/markets?status=open` cannot
show these markets until they open, and is then 15 s stale on top. Since KXBTC15M tickers
are arithmetically predictable this buys metadata rather than timing — but for *newly
listed* series it is a strictly better discovery channel than polling.

Incidental but campaign-relevant: the firehose enumerated **twelve** 15-minute series in
one 16-minute window — `KXBTC15M, KXETH15M, KXSOL15M, KXBNB15M, KXHYPE15M, KXXRP15M,
KXDOGE15M, KXNEAR15M, KXZEC15M, KXSILVER15M, KXGOLD15M, KXWTI15M`. Angle P5 tested only
ETH/SOL/XRP/DOGE. **KXGOLD15M, KXSILVER15M and KXWTI15M are 15-minute binaries on
non-crypto underlyings** and have never been looked at.

---

## 5. Result D — CDN / geographic staleness: DEAD as an arbitrage

**40 rounds** of **simultaneous** (threaded, same instant) requests through Bright Data
datacenter exits in 12 countries plus direct, all on the same URLs, landing on **34
distinct CloudFront PoPs**.

- `/markets/{t}/orderbook`: **504/504 responses were `X-Cache: Miss`, from every one of
  the 34 PoPs**. The real-time endpoint is uncached everywhere on the planet. Regions
  differ only by latency — direct/JFK50 median **217 ms** (min 171), US proxy 401, GB 789,
  DE 867, NL 880, BR 1,031, JP 1,283, AU 1,608, IN 1,726. There is nothing to arbitrage:
  orders go to the origin, not to the edge, so a "fresher" edge would not even help.
- `/markets?tickers=` (the cached form): at a given instant, edges served a **median of 2
  distinct snapshots** (max 3), differing by a median **21,947** and max **51,952**
  contracts of traded volume, with an `Age` spread of median 7 s and max 13 s. That is the
  15 s TTL doing exactly what it says, sampled at independent phases — not a persistent
  regional lag. **No PoP was systematically fresher**, so there is no edge to prefer.
- An earlier *sequential* version of this probe appeared to show large regional
  disagreement; that was an artifact of ~20 s of probe time inside one "round". Corrected
  by firing all regions concurrently. **Recorded here because the wrong version is the
  intuitive one to run.**

---

## 6. Result E — the full endpoint / cache map

| endpoint | CloudFront | `Cache-Control` | `x-kalshi-cache-hits` | live? |
|---|---|---|---|---|
| `GET /markets` (list, any filter) | **Hit**, `Age` 0–14 | `public, max-age=15` | yes | **NO** — 15 s CDN over a 10 s app cache |
| `GET /markets/{ticker}` | Miss | none | **yes** | **NO** — summary frozen ~10 s |
| `GET /markets/{ticker}/orderbook` | Miss | none | **no** | **YES** |
| `GET /markets/{ticker}/orderbook?depth=N` | Miss | none | no | YES |
| `GET /markets/trades` | Miss | none | no | YES |
| `GET /series/{s}/markets/{t}/candlesticks` | Miss | none | no | **YES — exact** (§7) |
| `GET /events/{event}` | Miss | none | no | live |
| `GET /series/{s}` | Hit | `public, max-age=15` | no | static anyway |
| `GET /exchange/status` | Hit | `public, max-age=1` | no | 1 s |
| WS `orderbook_delta` / `trade` | — | — | — | **YES, 39 ms** |
| WS `ticker` | — | — | — | ~1 Hz, +41 ms |
| WS `market_lifecycle_v2` | — | — | — | live, paramless firehose |

**`x-kalshi-cache-hits` is a perfect discriminator.** Across a 10-endpoint × 6-repeat
sweep (`cachemap`), the header is present on exactly and only the three market-summary
forms — `/markets`, `/markets?tickers=`, `/markets/{ticker}` — 6/6 each, and absent 6/6 on
`orderbook`, `orderbook?depth=`, `trades`, `candlesticks`, `events`, `series`,
`exchange/status`. **If the response carries that header, its quote fields are up to ~10 s
old, regardless of what `X-Cache` says.** That single rule is the most useful thing in this
document.

**Cache-key behaviour.** The CloudFront cache key includes the full query string: a
*fresh* random parameter forces `Miss`, but the same parameter re-used gets its own 15 s
cached copy (observed `Age` 6 then 12 on repeats of one buster value). Auth headers are
**not** in the cache key — a signed `/markets` request hits the same public cached object
(`Age: 10` on a signed call). `Cache-Control: no-cache`/`Pragma` request headers are
ignored. **Busting the CDN does not help**: it only exposes the 10 s application cache
underneath, which no client-side header can bypass.

**Rate limits.** No `x-ratelimit-*` headers, no `Retry-After`. A 429 returns
`{"error":{"code":"too_many_requests"}}` with `Cache-Control: no-store` and
`X-Cache: Error from cloudfront` — CloudFront relays it, so the **origin** generated it and
the request was a cache miss. At ~2.4 req/s from this box on top of two pre-existing
daemons, over the whole 50-minute race:

| endpoint | 200 | 429 | 429 rate |
|---|---|---|---|
| `/markets` (list) | 1,129 | 48 | **4.1 %** |
| `/markets/trades` | 1,159 | 18 | 1.5 % |
| `/markets/{t}` | 1,164 | 13 | 1.1 % |
| `/markets/{t}/orderbook` | 3,497 | 35 | 1.0 % |

The list endpoint is throttled ~4× harder than the per-market endpoints even though only
~15 % of its requests reach the origin at all. It is simultaneously **the most cached, the
most stale, and the most rate-limited endpoint on the venue** — wrong for every purpose.

**Clock.** The `Date` header has 1 s resolution, so it bounds the local-vs-origin offset
only to ±0.5 s and is useless for latency work. Use the in-band `ts_ms` on WS messages.

**Alternate hosts — both closed.** `api.kalshi.com` and `api.elections.kalshi.co` do not
resolve. `trading-api.kalshi.com` resolves to **direct AWS ELB IPs (18.226.31.12,
3.150.45.185, `Server: awselb/2.0`) with no CloudFront in front** — a genuine non-CDN
origin path — but it returns **401 to both unauthenticated and RSA-PSS-signed requests**,
so it is not usable with our credentials. `demo-api.kalshi.co` serves the same tickers but
its own sandbox books (volume 19.00 vs 1,757,649.32 on the same market at the same
instant) — not a mirror of production, not a seam.

**No discrete matching cycle.** If the engine ran on a fixed tick, order arrival timing
inside the cycle would be free optionality. It does not: over 851,083 deltas (419,987
distinct `ts_ms`) and 71,540 trades, the millisecond phase is flat — mod 2 ms {0.999,
1.001}, mod 5 ms all within 1.006, mod 10 ms all within 1.007. Gaps between consecutive
distinct delta timestamps decay smoothly (1 ms 51 %, 2 ms 15 %, 3 ms 9 %…). The engine is
continuous and stamps to the millisecond.

---

## 7. Cross-study check — the candlestick corpus is CLEAN

Every prior KXBTC15M study here (`kalshi-backtest`, `kalshi-flb-maker`, the
`data/kalshi_corpus` candles) used `yes_bid`/`yes_ask` OHLC from `/candlesticks`. Given §3,
that is a live threat: if candles were built from the 10 s-stale summary, every spread
number in the campaign would be wrong.

Test: take a market whose entire life is inside the WS capture, rebuild the true best
bid/ask per second from `orderbook_delta`, and compare to the candlestick endpoint's own
`yes_bid` OHLC for the same minutes.

| | |
|---|---|
| minutes compared | 15 |
| median \|candle yes_bid close − true book bid at minute end\| | **0.00 c** |
| mean / p90 / max | 0.01 / 0.00 / **0.10 c** (one deci-cent rounding) |
| minutes off by ≥1 c | **0 %** |
| candle [low,high] contained in the true book's [low,high] | 12/15 |

**The candlesticks come from the live book, not the summary.** The corpus is safe, and
this doubles as an independent confirmation that the WS book reconstruction used
throughout this study is correct.

### 7.1 …but the live recorders mix the two, and downstream studies must know which

`data/recorder2` writes two record kinds per series (read-only inspection of one hour):

| series | `kind:"markets"` records/h | `kind:"ob"` records/h | distinct ob tickers |
|---|---|---|---|
| `kalshi_hourly` (KXBTCD ladders) | 60 | 11,280 | 376 |
| `kalshi_15m` (KXBTC15M) | 60 | 60 | — |

`kind:"markets"` is the **summary object** (`yes_bid_dollars`, `yes_ask_dollars`,
`open_interest_fp`, …) — i.e. ~10 s stale. `kind:"ob"` is the **live book**. Consequences
for the studies that consume these files:

- **Cross-strike no-arb tests (A2)** run on one `kind:"markets"` snapshot are *internally
  consistent* — every strike in a single `/markets?event_ticker=` response shares one
  cache epoch — so a monotonicity or butterfly violation found there is a real violation
  **as it stood up to ~10 s ago**. It cannot be claimed as tradeable: the violation had up
  to 10 s of live trading to be arbitraged before you could have seen it. Re-run any
  surviving violation against the `kind:"ob"` records before believing it.
- **Never mix the two kinds in one comparison.** Pricing some strikes from `markets` and
  others from `ob` manufactures violations out of pure cache lag.
- **Kalshi-vs-options comparisons (A4)** that align a `kind:"markets"` quote to a Deribit/
  OKX chain snapshot "at the same timestamp" are comparing a ~10 s-old Kalshi price to a
  live options price. Over a 15-minute contract that is 1.1 % of the remaining life at the
  open and far more near expiry. Use `kind:"ob"`, the candlesticks, or the socket.
- **`data/kalshi-fine` is clean.** Every record there is `kind:"ob"` with a full
  `orderbook_fp` payload (596/596, 591/591, 609/609 over three sampled hours) — the
  shadow-ladder live test of P3 is fed from live books, not summaries, so its −$73/market
  result is not a staleness artifact.

---

## 8. Result F — a 1-second heartbeat in the quote layer (new, unexpected)

Testing exchange-side event timestamps for periodicity. **Null model:** shuffle the
inter-arrival gaps (preserves burstiness, destroys absolute phase), 200 surrogates,
statistic = max/mean over 20 bins of 50 ms. A naive chi-square is invalid here because
events are heavily clustered, so it is not used.

**Pre-registered split-half: 3 markets × {full, first half, second half} = 9 subsamples,
each with its own surrogate null, plus the trade tape as a control.**

| market | subsample | n | peak/mean | peak bin | null med | null p95 | p |
|---|---|---|---|---|---|---|---|
| …2330-30 | full | 127,460 | 1.204 | 2 | 1.071 | 1.106 | **0.000** |
| …2330-30 | h1 | 63,730 | 1.260 | 2 | 1.078 | 1.124 | **0.000** |
| …2330-30 | h2 | 63,730 | 1.269 | **0** | 1.107 | 1.151 | **0.000** |
| …2345-45 | full | 417,479 | 1.201 | **0** | 1.034 | 1.049 | **0.000** |
| …2345-45 | h1 | 208,739 | 1.179 | 1 | 1.042 | 1.066 | **0.000** |
| …2345-45 | h2 | 208,740 | 1.263 | **0** | 1.052 | 1.080 | **0.000** |
| …0000-00 | full | 494,254 | 1.196 | 1 | 1.031 | 1.047 | **0.000** |
| …0000-00 | h1 | 247,127 | 1.209 | **0** | 1.040 | 1.062 | **0.000** |
| …0000-00 | h2 | 247,127 | 1.187 | 1 | 1.046 | 1.072 | **0.000** |
| …2330-30 | **trade (control)** | 13,034 | 1.234 | 4 | 1.171 | 1.267 | 0.125 |
| …2345-45 | **trade (control)** | 35,148 | 1.077 | 6 | 1.081 | 1.128 | 0.570 |
| …0000-00 | **trade (control)** | 38,085 | 1.083 | 12 | 1.075 | 1.116 | 0.370 |

**9 of 9 quote subsamples significant at p<0.005; 3 of 3 trade controls null.** The peak
bin is 0, 1 or 2 in every subsample — always within **0–150 ms of the wall-clock second** —
while the control peaks scatter (bins 4, 6, 12). Phase profiles (density vs uniform, 50 ms
bins) are near-identical across markets:

```
…2330-30  1.20 1.18 1.20 1.05 1.08 1.01 0.94 0.92 0.93 1.03 0.97 0.95 0.94 0.95 0.92 …
…2345-45  1.20 1.17 1.02 1.03 1.01 0.95 0.92 1.01 1.00 1.09 1.01 0.96 0.97 0.97 0.98 …
…0000-00  1.16 1.20 1.06 1.12 1.10 1.02 0.96 1.02 0.90 0.94 0.89 0.94 0.98 0.96 0.94 …
```

**~20 % excess quote-update intensity in the first 100 ms after each wall-clock second,
decaying to a ~0.90–0.95 trough mid-second.** Trades show no such structure through the
same matching engine and the same timestamping path, so this is not a timestamping
artifact — it is participant behaviour. (Weaker but also significant clustering appears at
mod 15 s and mod 60 s; the 1 s effect is the clean one.)

The tempting story: Kalshi settles on CF Benchmarks **BRTI, which prints once per
second**, so this would be the book re-pricing to each new index print, leaving a ~50 ms
window each second in which the book is behind the index. **That story is wrong, and the
test that kills it is the one worth reading.**

### 8.2 The heartbeat moves size, not price — so there is no window

Splitting each 50 ms phase bin into update *intensity* versus actual *price displacement*
of the best yes bid (n = 1.16 M deltas, 15,693 best-bid moves):

| bin | ms | updates / mean | best-bid moves / mean | Σ\|displacement\| / mean | cents per move |
|---|---|---|---|---|---|
| 0 | 0–50 | **1.169** | 0.966 | 0.976 | 0.370 |
| 1 | 50–100 | **1.181** | 0.957 | 0.913 | 0.350 |
| 2 | 100–150 | 1.060 | 1.025 | 1.025 | 0.367 |
| 3 | 150–200 | 1.069 | 1.047 | 1.088 | 0.381 |
| … | … | 0.93–1.01 | 0.80–1.12 | 0.75–1.12 | 0.34–0.41 |

**The first 100 ms of each second carries 117.5 % of average update intensity but only
94.4 % of average price displacement**, and the number of best-bid *changes* there is
*below* average (0.96). Cents-per-move is flat at 0.34–0.41 in every bin.

So the 1 Hz rhythm is **quote maintenance — algos cancelling and re-posting resting size
at unchanged prices on a one-second timer — not repricing.** The price process has no
1-second structure. There is no "book hasn't caught up to the index yet" window, and the
obvious taker strategy built on §8 would be trading noise.

What survives is a maker-side observation, not a taker one: **queue position churns
17.5 % faster in the first 100 ms of each second while prices do not move**, so a resting
order that does *not* refresh there gains relative queue priority for free. That is a
hypothesis for the maker studies (P3/A9/C9), not an edge established here.

---

### 8.3 …and the stale summary readers are not the ones quoting either

The natural exploit from §3 would be "the resting liquidity is posted by people reading
the 10 s summary, so pick it off after a move." **It is not.** Taking every
`orderbook_delta` and measuring the gap between consecutive updates *at the same price
level* (n = 680,702; large deltas ≥500 contracts n = 157,370), the distribution is
monotone-decaying with a median of **0.01 s** and p90 0.37 s — no mode anywhere near 10 s
or 15 s. Relative density by whole second (1 = flat): 1 s 5.50, 2 s 1.35, 5 s 0.33,
10 s 0.10, 15 s 0.04. For large deltas there is a barely-visible local maximum at
9–10 s (0.15, 0.16 vs 0.09 at 11 s), which is suggestive but nothing like a population.

The book is quoted continuously by fast participants. Clip sizes confirm it: **11.4 % of
all deltas are exactly 500.00 contracts**, 25.5 % are exact multiples of 100, and a
distinctive 3,075.00 clip recurs 6,858 times — algorithmic ladders, not humans refreshing
a web page. **So the 10 s summary staleness is a trap for the naive, not a supply of
pickable quotes.** Together with §8.2 this is what makes the verdict DEAD rather than
ALIVE: every seam is real, and every seam has its own reason it cannot become a trade.

## 9. The rotation instant — who learns the new strike first

The quarter-hour boundary is the most information-dense instant in this series: the
expiring market's settlement print (`expiration_value`, the 60-second BRTI average) **is**
the next market's `floor_strike`, and the new market opens the same second with an empty
book. Whoever learns that number first sets the first quotes.

`research/kb_feedrace.py strikerace` polls, from 40 s before to 60 s after the boundary on
one keep-alive connection: the expiring market's `/markets/{t}` and cached `/markets?tickers=`
for `expiration_value`, the new market's `/markets/{t}` for `floor_strike` and
`/markets/{t}/orderbook` for its first book, while holding a WS `orderbook_delta`+`trade`
subscription to the new ticker **opened before the market exists** (tickers are
arithmetically predictable, so this is possible).

Two rotations, **04:15:00** (new market `…240030-30`) and **04:30:00** (`…240045-45`),
offsets from the boundary:

| channel | 04:15 | 04:30 | note |
|---|---|---|---|
| WS `orderbook_snapshot` | **−39,661 ms** | **−39,649 ms** | you can subscribe *before the market exists* |
| WS `orderbook_delta` (first live quote) | **+45 ms** | **+51 ms** | someone is quoting ~50 ms after the open |
| WS `trade` (first print) | +777 ms | +704 ms | |
| REST `/markets/{new}/orderbook` (first non-empty) | +1,304 ms | +162 ms | poll-phase bounded (~1.2 s cycle), so an upper bound |
| REST `/markets/{new}` → `floor_strike`, `status=active` | **+6,123 ms** | **+10,817 ms** | the summary cache |
| REST `/markets/{expiring}` → `expiration_value`, `finalized`, `result` | **+13,828 ms** | **+8,643 ms** | 77,026.31 / 77,219.50 |
| REST `/markets?tickers={expiring}` → `expiration_value` | **+26,078 ms** | **+21,339 ms** | `Age: 11` CF Hit / CF Miss |

In both rotations the settlement print and the new market's `floor_strike` are **the same
number** (77,026.31; 77,219.50), as the chaining rule says. This is the whole layered-cache
picture in one cascade — socket → uncached book → summary → cached summary — spanning
**21–26 seconds** for a single value. Note the two summary fields refresh in *either*
order across rotations (strike first at 04:15, settlement first at 04:30): independent
per-key TTLs, no global clock, nothing to phase-lock onto.

Three things follow.

1. **The strike is on the socket long before it is on REST.** The book channel carried
   live quotes at **+45 / +51 ms**; `/markets/{new}` did not publish the strike for
   **6.1 / 10.8 s**, and `/markets/{expiring}` did not publish the settlement print for
   **13.8 / 8.6 s**. The ~10 s application cache hits at the single worst moment in the
   contract's life. A participant reading the strike from the summary object starts 6–11
   seconds and hundreds of prints behind.
2. **The cached list form trails the uncached single form for the same field by
   12.3 s / 12.7 s** (26.1 vs 13.8; 21.3 vs 8.6).
3. **Nobody is quoting at +50 ms because Kalshi told them the strike.** Kalshi's own
   fastest publication of that number is 6–11 s. The participants live at +45 ms are
   computing the 60-second BRTI average themselves from an index feed. **That — an
   independent BRTI feed, not a venue seam — is the actual barrier to entry at the
   rotation.** Subscribing to a market that does not yet exist works (the snapshot arrived
   39.65 s early in both rotations) and is the right way to be present at the open, but it does not tell you
   the strike.

**n = 2 rotations.** This is a method and a first observation, not a finding; it wants
n ≥ 50 rotations before anything is claimed from it. `research/kb_feedrace.py strikerace N`
collects them unattended, one per quarter hour.

## 10. Verdict

`VERDICT: DEAD — the seams are real and now precisely mapped, and every one of them fails
to be an edge. (1) The websocket leads the real-time REST book by a median 27 ms and 6 book
updates (n=3,495, 0 unmatched), but that is worth 0 c at the median and >=1 c in only 2.1%
of polls. (2) The
market-SUMMARY object on /markets and /markets/{ticker} really is stale behind a Kalshi app
cache that CloudFront reports as a "Miss" and that the Age header under-reports by a median
6 s: a random read is 5.8 s (single) / 12.8 s (list) old, leaving its quoted top-of-book a
median 1-3 c and p90 5-8 c from the live book — but the level-update-gap distribution
(median 0.01 s, no mode near 10-15 s) proves the resting liquidity is NOT posted by anyone
reading it, so it is a trap for us, not a supply of pickable quotes. (3) CDN/edge
arbitrage: dead — the real-time endpoints returned X-Cache: Miss on 504/504 requests
across 34 PoPs, so the edges differ only in latency. (4) The one novel effect, a 1 Hz
wall-clock heartbeat in the quote layer (9/9 split-half subsamples p<0.005, 3/3 trade
controls null), carries 117.5% of average update intensity but only 94.4% of average price
displacement — it is size churn, not repricing, so the window it seemed to open does not
exist. The deliverable that does survive is the map itself, and it invalidates a data
practice: never read a quote from /markets or /markets/{ticker}.`

### Operational rules this establishes (use these everywhere in the campaign)

1. **Never read a quote from `/markets` or `/markets/{ticker}`.** Use
   `/markets/{t}/orderbook`, `/candlesticks`, or the socket.
2. `X-Cache: Miss from cloudfront` does **not** mean fresh. Check for
   `x-kalshi-cache-hits`; if present, the payload is up to ~10 s old.
3. `/markets?status=open` is the worst endpoint on the venue — a median 12.8 s stale *and* a 4.1 %
   429 rate. KXBTC15M tickers are fully predictable (`KXBTC15M-<YYMONDDHHMM>-<MM>`,
   US/Eastern, **named for the close, not the open** — the market trading now is named for
   the *next* quarter hour), so enumerate them arithmetically and never poll the list in a
   hot loop. Two of this study's own runs were wasted on that naming trap; it is also why
   `_open_markets()` at a rotation instant hands you the market that just died.
4. Subscribe to `orderbook_delta`, not `ticker`. The `ticker` channel is ~1 Hz and 200 ms
   (p90 1.5 s) behind.
5. Use one keep-alive HTTPS connection (h2 is available): 74 ms vs 215 ms per REST call.
6. For latency work, use the in-band `ts_ms`, never the `Date` header.
7. Discover markets with the paramless `market_lifecycle_v2` firehose — it names them
   ~4–15 minutes before they open, with full metadata, and costs nothing.
8. In `data/recorder2`, `kind:"ob"` is live and `kind:"markets"` is ~10 s stale. Any study
   reading the latter for quotes must say so and must not mix the two (§7.1).

### What was NOT tested (state honestly)

- **Order-entry latency and the order gateway's view of the book.** This study is
  read-only; whether the matching engine accepts an order faster than it publishes the
  resulting delta cannot be measured without sending orders. Everything above is
  market-data only.
- **Whether a colocated client sees a different picture.** Our 39 ms WS wire latency
  contains ~24 ms of one-way network from this box. A us-east-1 VM would cut absolute
  reaction time roughly in half; it would **not** change the 27 ms WS-over-REST lead,
  which is a server-side property, nor the 10 s summary cache.
- **Whether the 429 limit is per-IP or per-API-key.** All measurements here mix an
  unauthenticated poller with two other daemons on the same IP; the split was not isolated.
- **Longer horizons.** Everything is one 50-minute window (4 rotations) on one series,
  plus 40 edge rounds. Cache TTLs and channel behaviour could change with venue
  deployments; the `cachemap` / `race` commands are re-runnable to check.
- The single-market back-to-back comparison in §3 is n = 24 and autocorrelated; it is
  presented as an illustration, and the load-bearing numbers are the n = 636–729
  race-window figures against the WS book.

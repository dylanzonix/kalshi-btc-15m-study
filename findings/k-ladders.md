# k-ladders — KXBTCD/KXBTC hourly-ladder corpus + census of every BTC series on Kalshi

**Study type:** infrastructure / data. No edge is claimed here. The deliverable is
a corpus that lets the *downstream* no-arb, calibration and cross-series studies
run without touching the API, plus the venue-structure facts and traps those
studies would otherwise rediscover the hard way (some of them silently, i.e.
by building a wrong answer).

**Code:** `research/k_ladders.py` (one module, subcommands
`series | markets | normalize | candles | trades | topup | pack | coverage |
status | run`).
**Data:** `data/kalshi_corpus/ladders_*.parquet`, `ladder_snapshots.parquet`,
`data/kalshi_corpus/_raw_ladders/` (raw + resume state).
**Docs:** appended as **Part II** of `data/kalshi_corpus/README.md` — the
`k-corpus` study's Part I (KXBTC15M) was left untouched.
**Reports:** `reports/k_ladders_series.csv`, `reports/k_ladders_coverage.csv`.

Read-only public market data throughout: signed **GET-only** requests via
`research/kalshi_client.py` (a module with no non-GET code path). No orders, no
portfolio writes, research/simulation only.

---

## 1. Hypothesis

The 15-minute study (`findings/kalshi-backtest.md`, `kalshi-flb-maker.md`) is
one instrument. The hourly **ladder** is a different object: ~188 simultaneous
strikes on one settlement print, so it supports tests the single-strike series
cannot — strike-monotonicity/no-arb, implied-density shape vs. an options-implied
density, and a *hard* cross-series identity against `KXBTC` range buckets.
Hypothesis to enable: **a complete, honest ladder corpus exists and can be
built from free public endpoints inside the venue's retention window.**

## 2. What was built

| table | grain | rows |
|---|---|---|
| `ladders_markets.parquet` | one settled market | **584,298** (KXBTCD 292,270 + KXBTC 292,028) |
| `ladders_candles.parquet` | market × minute (price + yes_bid + yes_ask OHLC) | 1.31M candles / 13,446 tickers / **352 complete events** and growing |
| `ladders_trades.parquet` | one print | 45,414 / 65 tickers (validation sample; the tape stage runs last) |
| `ladder_snapshots.parquet` | **(event_id, minute) × strike → bid/ask/mid** | 809,425 rows / **21,177 (event, minute) curves** and growing |

The markets table is **complete**. The three quote/tape tables come from a
resumable background job (pid in `_raw_ladders/k_ladders.pid`, ~270-330
events/h, stage order candles KXBTCD → candles KXBTC → trades KXBTCD → trades
KXBTC). Because events are visited in a fixed-seed shuffled order, whatever
fraction is done is an **unbiased random sample of all 1,593 expiries across
the whole window** — a study can start on it today rather than waiting, and
must read `k_ladders.py status` for the live number rather than the figures
above.

`event_id` groups all strikes of one hourly expiry; `expiry_key` joins the same
expiry across the two series; `strike` is numeric everywhere.

Window: **2026-06-17 00:00 → 2026-08-24 00:00 UTC**, 1,593 hourly KXBTCD events
(the full hourly grid minus 40 genuine maintenance hours), 45,342 KXBTCD
strikes with a print, 2.91e9 contracts (~$1.8M notional per event).

`ladder_snapshots` is the table the brief called critical: at any minute you get
the whole strike→(bid, ask, mid) curve, with `stale_s` (how old the carried
quote is), `curve_n`, and the two curve-completeness flags described in §5.

## 3. Structural facts, verified not assumed

| check | n | result |
|---|---|---|
| KXBTCD `result == (BRTI print > floor_strike)` | 292,270 | **100.0000 %**, 0 exceptions |
| KXBTC `between` `result == (floor < BRTI ≤ cap)` | 288,840 | **100 %**, 0 exceptions |
| **same BRTI print on KXBTC and KXBTCD for a shared expiry** | 1,593 expiries | **exact float equality, 1,593/1,593** |
| hourly grid complete outside maintenance | 1,633 hours | 1,593 present + 40 maintenance, 0 unexplained holes |
| numeric strike parsed | 584,298 | 100 % |
| settlement print null after event-level backfill | 584,298 | 0 |
| tape volume == market's reported `volume` | 65 tickers / 45,414 prints | **exact on 65/65** |
| candle `yes_bid_c`/`yes_ask_c` at bar close == live top-of-book at that instant (independent source: `data/recorder2` KXBTCD orderbook snapshots, read-only) | **n=9** pairs with a book snapshot ≤15 s before the bar end and a fresh bar | **100 % exact on both sides**; widening to ≤30 s lag gives 77 % exact / 88 % within 1c on n=100 — the residual is the quote moving between snapshot and bar close, not a semantics mismatch |
| `trade_id` unique / prints inside `[open, close]` / `yes+no == 100c` | 45,414 | 100 % / 100 % / 100 % |

The third row is the important one. A `KXBTC` bucket `[A, B]` and the pair of
`KXBTCD` strikes `A`, `B` settle off the **same number**, so
`KXBTC[A,B] ≡ KXBTCD(A) − KXBTCD(B)` is a venue-guaranteed identity with **no
basis, no timing and no settlement-source risk** — the cleanest no-arb test
available anywhere in this project. It is now directly testable offline.

Contract mechanics that differ from KXBTC15M and matter for P&L math:
`price_level_structure = linear_cent` (1c ticks everywhere — **no** 0.1c taper
in the tails, unlike KXBTC15M), `fee_type = quadratic`, `fee_multiplier = 1`.

## 4. Traps found (each one silently produces a wrong corpus)

1. **`/markets` cursor pagination truncates without saying so.** An unfiltered
   `?series_ticker=KXBTCD&status=settled` walk returns 222,000 rows and then
   **no cursor** — looking complete while having dropped the oldest 24 % of the
   retention window (2026-06-17 → 07-03, 367 events). Only a
   `min_close_ts`/`max_close_ts` windowed walk gets everything: 292,270 rows.
   Anyone re-pulling a large Kalshi series must window, or they will silently
   backtest on a truncated, recency-biased sample.
2. **Ticker date codes are US/Eastern wall-clock, not UTC.** `KXBTCD-26JUN1820`
   closes 2026-06-19 **00:00Z**. A UTC-derived candle window returns
   `{"candlesticks": []}` with **HTTP 200** — no error, just silence. This cost
   me a false "candle retention is shorter than market retention" conclusion
   until I re-probed 67 dates and got 61 candles on every one back to 06-17.
3. **The candlestick endpoint 400s past ~5,000 one-minute periods.** Harmless
   for the modal 1-hour market, but 5,140 far-tail strikes per corpus are listed
   **25 h or 169 h** before their close (they are the $250/$500-spaced wings),
   so a naive `open_time → close_time` window fails on exactly those.
4. **Candles are sparse and event-driven.** Kalshi emits a 1-minute bar only
   when something moved: a quiet deep-OTM strike gets ~7 bars an hour, the ATM
   strike gets 60. A join that assumes a dense minute grid silently drops most
   of the ladder. Hence the forward-fill + `stale_s` design in
   `ladder_snapshots`.
5. **Strike spacing is not constant.** $100 on 285,595 of 290,677 intra-event
   gaps, then $250 (4,592) and $500 (490) in the wings.
6. **Weekly venue maintenance, Thursdays 05:00–10:00 UTC** — 10 occurrences,
   40 missing hourly events. Real downtime, not a pull gap; must be excluded
   from "hours per day" denominators.
7. **38 KXBTCD markets return a null `expiration_value`.** Backfilling the
   print from event siblings (`event_settle`) takes the settlement-rule check
   from 99.987 % to exactly 100 %.
8. **`/markets/trades` returns the size as `count_fp`, not `count`.** A
   `t.get("count")` yields `None` for every print — an all-null volume column
   that a downstream sum turns into a silent zero rather than an error. Caught
   by reconciling tape volume against the market's reported `volume` (which
   then matched exactly, 65/65).
9. **A trap of my own making, caught and fixed — worth recording because it is
   the failure mode every resumable downloader has.** The first version marked
   a ticker "done" the moment its rows entered the in-memory write buffer.
   Restarting the daemon (I restarted it three times while tuning the pacer)
   dropped up to one buffer of rows whose tickers were already marked done:
   **943 of 5,474 tickers (17 %) were recorded as fetched with no data on
   disk**, and the resulting ladder curves looked like a *band* problem
   (2.4 % of curves with an unpinned low edge) rather than a *data* problem.
   Fixed by deriving the done-set from the durable parquet parts themselves
   (plus an explicit `zero.txt` of tickers confirmed to have no candles), so a
   `kill -9` can only cost one unflushed batch and can never silently drop a
   market. After the fix and re-fetch: **0 incomplete events**, and the
   low-edge failure vanished entirely (see §5). A resume marker written before
   the data is durable is not a resume marker.

## 5. The coverage compromise, stated plainly

Candles for **all** 584,298 markets is ~584k API calls — days of polite
pulling. Candles/trades are therefore pulled for a band fixed **before any data
was inspected**:

> every strike with `volume > 0`, **union** every strike within **±$1,500** of
> that event's settlement print — ≈38 strikes/event, 59.7k KXBTCD markets.

- Every strike that ever traded is inside the band **by construction**.
- Out-of-band strikes sit >15 grid steps from settlement. That they are pinned
  is *measured, not assumed*: every `(event, minute)` curve carries
  `edge_pinned_lo` (lowest strike has `yes_bid ≥ 99`) and `edge_pinned_hi`
  (highest has `yes_ask ≤ 1`). **Any downstream no-arb test must drop or censor
  curves where these are false** — that is the honest flag for "the band bound
  here", and it is the one place this corpus could mislead.
- **Measured.** On the first complete 152 events the low edge was pinned on
  100.00 % of curves and the high edge on 98.00 %; where the high edge was not
  pinned, the top strike's ask was a median 3c (mean 5c, p95 9c) — an upper
  bound on the probability mass the band failed to bracket — concentrated in
  fast-trending hours (the 2026-08-20/21 rally, 2026-06-20). **One `topup`
  round then lifted those to 99.99 % / 99.15 % over 352 events / 21,177
  curves**, confirming the repair converges.
- `k_ladders.py topup` closes exactly this gap: it re-reads the snapshots,
  finds every event with an unpinned edge, and additively fetches ±$1,000
  beyond the observed curve extremes. Run it after the main pass and re-`pack`
  until `coverage` reports both edges at ~100 %.
- Events are pulled in a **fixed-seed shuffled order**, so a partial pull is an
  unbiased random subsample of events across the whole window, never the last
  N days. Widening `BAND_USD` later is purely additive (done-sets).

## 5b. The liquidity reality of the ladder (measured, and the single easiest way
to fabricate a false ALIVE here)

Kalshi reports a missing offer as `yes_ask = 100` and a missing bid as
`yes_bid = 0`. Measured over **809,425 snapshot cells / 21,177 curves on the
first 352 complete events** (a fixed-seed random subsample of the 1,593):

| | share of (event, minute, strike) cells |
|---|---|
| **two-sided** (`0 < bid`, `ask < 100`) | **20.0 %** |
| no offer (`ask = 100`) | 42.8 % |
| no bid (`bid = 0`) | 37.2 % |

**Median two-sided strikes per curve: 7** (mean 7.7) out of ~36 fetched and 188
listed. The tradeable hourly ladder is a ~7-strike-wide object that slides with
spot, not a 188-strike surface. Where a two-sided quote exists it is tight:
spread median **1c**, mean 1.09c, p90 1c (1c is the tick — `linear_cent`).
Quote freshness: `stale_s` is 0 on 73.6 % of cells, p90 = 240 s.

Consequence, and the reason this is in the findings and not just the README:
`mid_c = (yes_bid_c + yes_ask_c)/2` on a one-sided cell is **50c for a strike
worth 1c**. Any calibration, density-fitting or no-arb screen that consumes
`mid_c` without filtering `two_sided` will manufacture enormous fake
mispricings out of empty books. `ladder_snapshots` therefore carries a
**`two_sided`** boolean per cell and **`curve_n_two_sided`** per curve; use
them.

Data-integrity smoke test (**not** an edge claim — no fees, no depth, no
event-clustered statistics, and it is the downstream study's job to do this
properly): the no-arb constraint on a ladder is that `YES(K)` is non-increasing
in `K`, so a violation is `bid(K_hi) > ask(K_lo)` for `K_hi > K_lo`. On
two-sided quotes only, **16 of 19,881 curves (0.080 %)** are gross-crossed,
15 of them by exactly 1c (one tick, i.e. inside the discretisation) and one by
31c on a wing strike whose 87c bid sat against a 100 (= absent) offer. That is
what a *healthy* corpus should look like: it says the data is not garbage, and
it says nothing yet about tradeability.

## 6. Census: every BTC-related series on Kalshi → `reports/k_ladders_series.csv`

**13,389** series exist; **82** are BTC-related; only **8** have any settled
market in the retention window:

| series | freq | volume (contracts, sampled) | note |
|---|---|---|---|
| `KXBTC15M` | 15-min | 9.51e9 | the flagship — Part I of the corpus |
| **`KXBTCD`** | hourly | 1.38e8 / 3 days | **above/below ladder — this study** |
| **`KXBTC`** | hourly | 3.21e6 / 3 days | **range buckets, same expiry — this study** |
| `KXBTCMAXMON` | monthly | 9.19e6 | one-touch max |
| `KXBTCMINMON` | monthly | 2.67e6 | one-touch min |
| `KXBTCMAX100` | annual | 3.42e6 | "when will BTC hit $100k" |
| `KXBTCMAX150` | custom | 1.31e6 | **`fee_type = quadratic_with_maker_fees`** |
| `KXBTCPRICE` | one-off | 5.81e4 | price target by date |

The other 74 (`KXBTCMAXY`, `KXBTCY`, `KXBTCATH`, `KXBTCVSETH`, reserve /
legalisation / election novelties, legacy pre-2026 `BTC*` tickers) have **zero**
settled markets in the window. **Nothing outside this table can interact with an
intraday BTC strategy at tradeable size** — the interaction surface is
`KXBTC15M` ↔ `KXBTCD` ↔ `KXBTC`, plus the two monthly one-touch series as a
much weaker, longer-horizon link.

`KXBTCMAX150` carrying a *maker-fee* schedule is worth a standing watch: it is
proof the venue does ship maker fees on some crypto series, and the whole
`kalshi-flb-maker.md` edge dies the day `KXBTC15M`/`KXBTCD` switch to it.

Identical-mechanics siblings on other assets exist for out-of-sample
replication of anything found here: `KXETHD`, `KXSOLD`, `KXXRPD`, `KXDOGED`,
`KXBCHD` (+ their `…15M` counterparts) — all confirmed present.

## 7. Politeness

Signed GET-only requests (metered against the API key rather than the anonymous
per-IP bucket the live daemons share), one global adaptive pacer across all
worker threads, and a **neighbour watchdog**: every 10 events the downloader
reads `data/recorder2/recorder2.log` and `data/kalshi-fine/kalshi_fine.log`
(mtime + their own 429 counters) and raises its own *floor* 1.5× whenever either
heartbeat is >300 s stale or their 429 rate exceeds 1.5/min, recovering 0.85×
per clean check. It never touches their processes or files. Observed: both
daemons kept full throughput (`kalshi_hourly` 189-190 recs/min, `book` 12/min)
throughout; the watchdog did fire and lift the floor when recorder2's 429 rate
rose, which is exactly its job.

Resumability: the done-set is **derived from the durable parquet parts** (plus
`zero.txt` for tickers confirmed to have no data), never from a marker written
ahead of the data — see §4.8. Parts are written `.tmp` then `os.replace`d so a
concurrent `pack` never sees a half file; a live pid in
`_raw_ladders/k_ladders.pid` makes a second launch refuse. Because the done-set
is derived, re-running is idempotent *and* self-healing: any event missing a
band ticker is simply re-fetched.

## 8. Honesty / caveats

1. **This study claims no edge.** Any number here is a data property, not a
   P&L. The corpus is the deliverable. The §5b smoke test in particular is a
   sanity check on the data, not a result: it has no fee model, no depth, and
   no event-clustered statistics.
2. The candle-vs-book cross-check above has **n=9** at the tight lag and covers
   **one** event (recorder2 only holds ~1 day of hourly books and the shuffled
   pull had reached only one of those hours). It is a spot check consistent with
   the intended semantics, **not** a proof; it strengthens automatically as the
   pull covers more recent events, and `data/recorder2/2026-*/kalshi_hourly_*`
   (full 188-strike KXBTCD orderbooks, ~11k snapshots/hour) is also the depth
   source any tradeability test will need — this corpus has quotes, not size.
3. Candle/trade coverage was still accruing when this was written — read
   `k_ladders.py status` / `reports/k_ladders_coverage.csv`, never a number
   copied from this file, for what is actually on disk.
4. The ±$1,500 band (§5) is the one deliberate incompleteness. It is
   pre-registered, it provably contains every traded strike, and its
   sufficiency is flagged per curve rather than argued.
5. `stale_s` is the honest cost of using 1-minute candles as a book proxy: a
   carried quote is a real last-known quote, not a guarantee the quote is still
   there. Nothing is filled backwards from the future; `stale_s ≥ 0` always.
6. OHLC `high`/`low` are within-minute envelopes with no timestamp — only
   `*_c` (close) is touchable at a known instant. Any fill model must use
   `*_c`, exactly as in `k-corpus` Part I.
7. Retention is a hard rolling ~68-day window and markets that age out are gone
   permanently, candles included. This corpus must be re-pulled weekly to keep
   extending, and nothing before 2026-06-17 will ever exist.

## VERDICT: DONE — hourly-ladder corpus built and documented: 584,298 settled KXBTCD+KXBTC markets over 1,593 hourly expiries (2026-06-17 → 2026-08-24 UTC) normalized with numeric strikes and an event_id/expiry_key that links all strikes of an expiry and both series; 1-min bid/ask candles, trade tapes and the derived (event, minute) × strike quote-curve table `ladder_snapshots.parquet` accruing from a resumable, neighbour-aware signed pull; settlement rules verified at 100.0000 % on 292,270 markets and the KXBTC/KXBTCD BRTI print proven identical on all 1,593 shared expiries — a venue-guaranteed no-arb identity now testable offline; census of all 82 BTC series shows only 8 are live and only 3 are intraday-relevant.

## Follow-ups (ranked)

1. **Cross-series no-arb (the reason KXBTC is here):** for every
   `(expiry, minute)`, test `KXBTC[A,B]` against
   `KXBTCD(A) − KXBTCD(B)`, executable side-by-side (buy the bucket's ask vs.
   sell the ladder's spread bid), net of `ceil(0.07·C·P·(1−P))` per leg.
   Cluster t-stats by expiry, not by market-minute. KXBTC is 43× thinner, so
   depth, not signal, will decide it.
2. **Within-ladder monotonicity:** `bid(K_hi) > ask(K_lo)` for `K_hi > K_lo` is
   a free spread. The §5b smoke test puts the gross rate at 0.100 % of curves
   on two-sided quotes, essentially all of it one tick wide — do it properly
   with the taker fee on both legs, the resting depth from
   `data/recorder2`/`data/kalshi-fine` books, `edge_pinned_*` respected and
   t-stats clustered by expiry. Prior: dead on fees alone.
3. **Ladder-implied density vs. Deribit/OKX implied digitals** at matched
   timestamps (`findings/venue-recon.md` already has the
   Breeden–Litzenberger pricer). The ladder gives the whole risk-neutral CDF at
   1-minute resolution — the calibration test the 15-min series cannot support.
4. **Consistency of the hourly ladder with the four 15-min markets inside it**
   (`KXBTCD` hour ↔ the `KXBTC15M` chain): another same-print identity, on the
   most liquid series on the venue.
5. Run `k_ladders.py topup` after the main pass (and re-`pack`) until both edge
   flags sit at ~100 %; then re-pull weekly (`run` is idempotent and
   self-healing) to keep extending the window forward before retention eats it.
6. Watch `KXBTCMAX150`'s `quadratic_with_maker_fees` schedule as the leading
   indicator of a maker fee arriving on KXBTC15M/KXBTCD.

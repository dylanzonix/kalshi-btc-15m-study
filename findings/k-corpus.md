# k-corpus — exhaustive KXBTC15M corpus (settlements + candles + full trade tape)

**Study type:** infrastructure/data. No trading claim is made here. This is the
substrate every other KXBTC15M study should now backtest on, plus an audit of
how trustworthy that substrate is.

**Code:** `research/k_corpus.py` (subcommands `markets | candles | trades | all |
normalize | validate | audit | progress`).
**Data:** `data/kalshi_corpus/` — schemas, coverage and gaps documented in
`data/kalshi_corpus/README.md` (Part I).
**Per-market coverage table:** `reports/k_corpus.csv`.

## Objective

Pull EVERY settled KXBTC15M market in the venue's retention window and, for each,
(a) the settlement record, (b) the full 1-minute candlesticks (price + yes_bid +
yes_ask OHLC), (c) the complete trade tape — then prove the result is complete
and correct rather than asserting it.

## What was built

| file | rows | content |
|---|---|---|
| `markets.parquet` | **6,534** | one row per market: strike, official BRTI settlement print, result, volume, OI, open/close, venue rules text |
| `candles.parquet` | **103,673** | market × minute; price/yes_bid/yes_ask OHLC, volume, OI, `min_to_close` |
| `trades.parquet` | **127,423,354** | every print: ts (µs), yes/no price in cents, count, taker side, taker book side, `sec_to_close`, `trade_id` |

Window **2026-06-16 00:00 → 2026-08-24 00:30 UTC**, 70 UTC days, 96 markets/day,
9.50e9 contracts ($1 notional each) of traded volume. `raw/` keeps the untouched
API objects; the parquets are a typed projection rebuildable with
`k_corpus.py normalize`.

## Coverage

| | |
|---|---|
| settled markets returned by the API | 6,438 — **all** pulled |
| + rescued from an earlier study's cache after they aged out of retention overnight | 96 (metadata only; tapes gone) |
| candle coverage, of markets that ever traded | **6,432 / 6,432 = 100 %** |
| trade-tape coverage, of markets that ever traded | **6,431 / 6,431 = 100 %** |
| markets that never traded (venue outage 2026-07-30) | 7 — present as settlement observations, empty tape by fact not by omission |
| trades/market | mean 19,814, median 18,828, max 49,846 |

## Validation — the part that matters

| check | result |
|---|---|
| **tape volume == venue-reported volume, exactly to the cent** | **6,431 / 6,431 (100.00 %)**; ratio q01/q50/q99 = 1.00000/1.00000/1.00000 |
| duplicate `trade_id` | **0** of 127,423,354 |
| prints outside `[open_time, close_time]` | **0** — `sec_to_close` ∈ [0, 900] exactly |
| `result` == (`expiration_value >= strike`) | **6,526 / 6,526 (100.0000 %)** |
| `floor_strike` == strike parsed independently from `yes_sub_title` | 0 mismatches |
| **timezone**: ET wall-clock named in the venue's own `rules_primary` == our `close_time` converted to ET | **6,438 / 6,438 ok, 0 bad, 0 unparsed** |
| trading window == 15 min | 6,534 / 6,534 |
| candle volume vs reported volume (1 %) | 6,480 / 6,480 (100 %) |
| candle quote coverage (non-null bid AND ask close) | 100.0 % of rows |
| chain identity `strike[t] == expiration_value[t−1]` | 6,419 / 6,427 contiguous pairs; all 8 exceptions are API-omitted fields, not broken chains |

The volume reconciliation is the strong one: `sum(count_fp)` over a tape has to
equal `volume_fp` from the market object to the cent, and it does on every
single market. The timezone check is the second strong one — it validates our
UTC handling against the venue's own English rules text, not against our own
parsing.

## Provenance caveat (stated because it affects trust, not because it broke anything)

The tape was fetched by two converging processes. Mine (1,765 markets, oldest
first) used **signed read-only GETs over verified TLS**, ≤3 workers at ≥0.30 s
spacing. A peer study's `research/k_corpus_turbo.py` (4,673 markets, newest
first) used 16 Bright Data datacenter-proxy sessions and sets
`ssl.CERT_NONE`/`check_hostname=False`, i.e. an **unverified TLS channel**.

I did not take that on trust:

- every one of those tapes still reconciles exactly to a `volume_fp` that was
  itself fetched over verified TLS with signed requests;
- `k_corpus.py audit` re-pulled **35 whole tapes** (20 uniform at random, 15 from
  the newest 2,000 = proxy territory) directly over verified TLS and diffed
  them: **35/35 identical `trade_id` sets and identical contract sums**, on tapes
  up to 38,090 prints.

Two cost/policy notes for the owner: the proxied half moved roughly 1.6 GB of
billed datacenter-proxy traffic (~$1) against CONTEXT.md's "never route bulk
downloads through proxies" line, and 16 proxy sessions is a materially higher
request rate against Kalshi than the polite budget this box uses. Neither
damaged the data; both are the owner's call, not mine, so they are on the record
here and in the corpus README.

## Operational findings worth reusing

1. **Signing removes 429s from the puller — but NOT from the neighbours.**
   Measured back-to-back on this box while the live daemons ran: unauthenticated
   3 workers → **11 % HTTP 429** on our own requests; signed 3 workers →
   **0/60**, then 5.7 req/s sustained for hours with zero 429s. I initially
   concluded from that the pull could not starve the live recorders. **That was
   wrong, and the data says so:** `data/recorder2/`'s cumulative `kalshi_429`
   sat at 194 unchanged for 3+ hours before the pull, rose to 246 during the
   45 minutes when my *signed* pull was the only added load (+50), reached 420
   with a peer's direct pull also running, and went flat (+3 in 30 min) the
   moment my pull ended. Signed traffic still consumes the shared per-IP budget.
   The cost was latency, not data: recorder2 held 189 recs/min (188 before), its
   error counter moved 7→8, its adaptive spacing never left its 0.20 s floor,
   and `data/kalshi-fine/` held 12 book + 12 trade recs/min with 429s at 4→31.
   Next bulk pull: still sign (it is strictly better for the puller), but also
   schedule it off-peak or throttle harder rather than assuming it is free.
2. **Retention is a hard rolling ~68-69 day window and it bites.** 96 markets
   (2026-06-16) aged out between the previous study's pull and mine; they now
   404 on `/markets/{ticker}`, `/markets/trades` and `/candlesticks` alike.
   ~96 markets/day fall off. Re-run `k_corpus.py all` at least weekly or the
   corpus silently loses its tail.
3. `/markets/trades` caps `limit` at 1,000 (1,001+ → HTTP 400); ~20 pages/market,
   ~130k requests for the full corpus.
4. **Known venue gaps** (documented in the corpus README §7): weekly maintenance
   Thursdays 07:00-09:00 UTC costs 9 slots every week; 2026-06-18 lost 12; a
   2026-07-30 09:09-10:45 UTC outage left 7 markets with zero or truncated
   trading but valid settlements. Any liquidity study must exclude those 7.

## Shape of the data (for whoever sizes the next strategy)

- Print size: mean 74.6, median 19.2, p99 800, max 532,371 contracts. **Zero**
  block trades in 127.4 M prints.
- Taker bought YES on 50.88 % of prints — the tape is close to side-balanced.
- **32.0 % of volume trades outside 10-90c**, i.e. in the 0.1c tapered-tick zone,
  and **27.5 % of volume prints at a non-whole-cent price**. Any model that
  assumes a 1c grid is mispricing a third of the flow.
- Volume vs minute-to-close is U-shaped: 7.2 % in the first minute, trough 5.4 %
  at t−10, 9.1 % in the minute before last, 7.1 % in the final minute — which
  carries only 3.8 % of *prints*, so clip size roughly doubles into expiry.
- Outcomes are a coin: 3,261 yes / 3,273 no = **49.91 % yes** over 6,534 markets.
  (Under a fair coin, s.e. = 0.62 pp, so this is 0.15 s.e. from 50 % — no
  detectable directional bias at the settlement level. This is a property of the
  corpus, not a tested trading claim.)

## VERDICT

**VERDICT: DONE** — the exhaustive KXBTC15M corpus exists, is complete over the
entire retention window (100 % of markets that ever traded, for both candles and
tapes), and passes every integrity check attempted, including an exact
volume reconciliation on all 6,431 tapes and an independent verified-TLS
re-fetch audit of 35 of them. No edge is claimed or refuted here.

## Follow-ups

1. **Cron the pull** — `k_corpus.py all` weekly (it is resumable and idempotent);
   retention drops ~96 markets/day and they are unrecoverable.
2. The 32 %-of-volume deci-cent tail and the doubling of clip size into expiry
   are the two facts most likely to change the `kalshi-flb-maker` ladder's
   economics; re-run that study's fills against `trades.parquet` rather than
   against candle OHLC.
3. `trades.parquet` carries `trade_id`, which is also the dedupe key for
   `data/kalshi-fine/`'s live 5 s tape — the two can be stitched into a
   continuous record across the 2026-08-23 boundary.
4. Nothing here tests a signal. The corpus is now the place to do that with
   event-clustered errors (cluster unit = market, n = 6,431).

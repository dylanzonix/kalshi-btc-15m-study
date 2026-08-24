# Time-of-day / day-of-week / funding-timestamp seasonality on majors (hypothesis 5)

## Hypothesis
Calendar seasonality (UTC hour, day-of-week, weekend) and the documented
"drift into funding" effect around 00/08/16 UTC funding timestamps produce
returns above 14 bps round-trip costs on BTC/ETH/SOL/DOGE/XRP perps.

## Method
- Local Binance UM 1m klines, all 5 majors, 2024-09-01 .. 2026-08-21 (1,036,800
  bars/symbol, no gaps). Close-to-close log returns.
- Funding: local monthly files, 2025-09 .. 2026-07, all 8h interval, events at
  00/08/16 UTC exactly (5,010 events across 5 symbols).
- (a) hourly return/vol/volume by UTC hour and daily return by DOW;
  (b) 60 min pre vs post each funding timestamp, conditioned on the event's
  funding sign AND (tradable variant) the previous event's sign;
  (c) weekend vs weekday daily return and realized vol (from 1m bars).
- Split halves: klines Sep24–Aug25 vs Sep25–Aug26; funding window split at its
  midpoint (2026-02-14) since funding files cover only 11 months.
- Honesty guards: the naive "pooled" t (5 symbols stacked, n=3600) is inflated
  by ~0.8 cross-symbol correlation, so all headline tests below use the
  cross-symbol AVERAGE return (one obs per calendar hour/day, n≈720/103).
  24 hour bins → ~1.2 bins with |t|>2 expected by pure chance.
- Full per-symbol/per-bucket table: `reports/seasonality.csv` (792 rows).
  Code: `research/seasonality.py`, `research/seasonality_check.py`.

## (a) Hour-of-day — DEAD
Cross-symbol-average hourly return by UTC hour (bps), full / H1 / H2:

| hour | full | t | H1 | t1 | H2 | t2 |
|---|---|---|---|---|---|---|
| 06 | -4.65 | -2.06 | -5.66 | -1.61 | -3.62 | -1.28 |
| 13 | -4.90 | -1.56 | -7.36 | -1.49 | -2.38 | -0.62 |
| 21 | +3.77 | +1.48 | +2.94 | +0.75 | +4.63 | +1.45 |
| 23 | -4.43 | -2.29 | -0.41 | -0.15 | -8.55 | -3.19 |

- Only hours 06 and 23 hit |t|>2 full-period — exactly the chance expectation
  for 24 bins. Hour 23 is entirely an H2 artifact (H1 t=-0.15): noise.
  Hour 06 is same-sign both halves but sub-2 in each, and its magnitude
  (4.7 bps) is **3x below** 14 bps costs: net -9.4 bps/trade.
- Best construction tried: hold basket long 21:00–23:00 daily = +7.0 bps gross
  (t=2.0), **net -7.0 bps/trade (~ -26%/yr)**. Nothing is close to costs.
- Volume/vol seasonality by hour is real (US-afternoon peak, ~2x the Asian
  lull) but is a liquidity fact, not alpha.

## (b) Drift into funding — DEAD (sign flips between halves)
Pooled 60-min windows around funding (bps, cross-symbol events stacked;
per-symbol rows in CSV agree):

| conditioning | window | full | t | H1 | t1 | H2 | t2 |
|---|---|---|---|---|---|---|---|
| unconditional | pre  | -2.87 | -2.68 | -8.13 | -4.65 | +2.40 | +1.96 |
| unconditional | post | -1.00 | -1.06 | -2.74 | -1.78 | +0.74 | +0.69 |
| funding>0 | pre  | -1.83 | -1.44 | -5.75 | -3.01 | +3.13 | +2.02 |
| funding<0 | pre  | -4.62 | -2.42 | -13.75 | -3.65 | +1.48 | +0.76 |
| prev>0 (tradable) | pre | -3.64 | -2.83 | -7.19 | -3.66 | +0.88 | +0.58 |
| prev<0 (tradable) | pre | -1.30 | -0.69 | -9.71 | -2.69 | +4.27 | +2.15 |

- H1 (Sep25–Feb26) shows a genuine-looking pre-funding down-drift, strongest
  when funding is negative (-13.7 bps, t=-3.7) — the direction the literature
  describes. **H2 flips positive across every conditioning.** By the study's
  own rule this is noise / a regime that already decayed.
- Even taking H1 at face value, the best cell (13.7 bps gross) is at/below the
  14 bps cost bar: net ≈ -0.3 bps before any adverse selection. Post-funding
  windows are all < |3| bps. No trade.

## (c) Weekend — vol effect REAL, drift DEAD
- Weekend daily RV 285 bps vs weekday 385 bps (pooled): **-99 bps, t=-13.4,
  identical in both halves (-101/-99) and in all 5 symbols individually**
  (per-symbol t from -4.8 to -13.0). Rock solid — but it is a volatility
  seasonality, not a return edge: nothing on this box to monetize it
  (no options venue; realized-vs-implied trade untestable here).
- Weekend drift: +11 bps vs -1 bps weekday, t=1.0. Nothing.
- DOW: basket Thursday -72 bps (t=-2.03) but H1 t=-0.36 vs H2 t=-2.59 —
  one-half artifact. DOGE-Thursday (-112 bps, full t=-2.52, naive +51%/yr if
  shorted weekly) fails the same way: H1 t=-1.29, and it is the single most
  extreme of 35 sym x dow buckets. Classic multiple-comparisons bait; not
  tradable on this evidence.

## VERDICT: DEAD — no calendar or funding-timestamp effect on the majors clears 14 bps costs with split-half consistency; the only robust finding is ~26% lower weekend realized vol (t=13), which is a sizing fact, not an edge.

## Follow-ups
- Weekend vol compression is strong enough to be a *risk input* for any other
  strategy here (e.g. carry basket sizing, cascade thresholds by session).
- The H1 pre-funding down-drift (t=-4.65) decaying to zero in H2 is itself
  informative: if it was ever an edge, it's arbitraged out on majors. Small
  alts with 1h/4h funding intervals (data on disk covers ~830 perps daily
  klines only; 1m would need downloading) are the only place it could survive.
- Do NOT revisit hour-of-day on majors without an independent venue/period.

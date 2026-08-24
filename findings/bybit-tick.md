# Seconds-scale sharp-move dynamics — Bybit BTCUSDT tick archive

**Hypothesis** (partial unblock of Q10; motivated by the DEAD 5-60min cascade
study): if liquidation/sharp-move effects exist, they should live at seconds
scale. Measure post-event drift at +5s..+300s after sharp 10-second moves, plus
the time-profile of the move itself (is there anything left for a non-colocated
reactor?) and trade-size signatures.

**Data**: public.bybit.com/trading/BTCUSDT daily tick files (reachable direct,
no proxy). 12 days from Jun–Aug 2026 selected on *local Binance 1d/1m* daily
range (no look-ahead into Bybit ticks): 9 volatile (06-02, 06-05, 06-24, 07-01,
07-14, 07-31, 08-19, 08-20, 08-21; ranges 4.4–9.9%) + 3 calm controls (07-12,
07-19, 07-25; ranges ≤1.1%). ~1.03M seconds, ~66M trades → 1-second bars.

**Event definition (fixed a priori, not tuned)**: |10s return| > 4× trailing
10-min stdev of 10s returns (stdev strictly past via shift(1), ≥300 obs warmup),
min 5-min separation, ≥300s from day end. Direction = sign of the move.
**n = 900 events** (603 volatile-day, 297 calm-day; 450 up / 450 down).
Median trigger |r10|: ~9.0bps volatile days, ~3.0bps calm days (threshold is
adaptive, so calm days still fire, on tiny moves). Median z ≈ 4.4.

## Results

### Forward drift in the move's direction (pooled, n=900)

Entry at trigger-second close ("instant") and at +1s close ("lat1s" = 1-second
reaction latency). Costs: 14bps taker round trip (5+2/side), 4bps maker-ish.

| horizon | entry | gross bps | t | net taker | net maker |
|---|---|---|---|---|---|
| +5s | instant | +0.26 | 1.79 | −13.74 | −3.74 |
| +5s | lat1s | +0.21 | 1.66 | −13.79 | −3.79 |
| +15s | lat1s | −0.21 | −1.07 | −14.21 | −4.21 |
| +30s | lat1s | −0.25 | −1.01 | −14.25 | −4.25 |
| +60s | lat1s | −0.11 | −0.34 | −14.11 | −4.11 |
| +300s | lat1s | +0.09 | 0.14 | −13.91 | −3.91 |

Gross drift is **fractions of one basis point** at every horizon — vs 14bps
taker or even 4bps maker costs, this is dead by 15–50×. Full table incl.
regime/direction/signature splits: `reports/bybit_tick.csv`; per-event data:
`reports/bybit_tick_events.csv`.

### Time-profile: nothing left for a slow reactor

Median fraction of the eventual move (peak within +60s, measured from the
pre-move price 10s before trigger) already completed:

| at trigger | +1s | +5s | +15s | +30s |
|---|---|---|---|---|
| **74.8%** | 74.3% | 73.6% | 70.1% | 68.6% |

By the second the threshold trips, ~3/4 of the move is done, and the median
completion *declines* afterward — price on average sits slightly below its
eventual-peak fraction, i.e. the post-trigger path is flat-to-mean-reverting
noise, not continuation. A non-colocated reactor (even 1s latency) is buying
the top of a completed move.

### Severity tail (pre-specified slices, not tuned)

- z≥6 (n=95): +300s gross −2.5bps (t=−1.9) — mild *reversal*, under costs.
- |r10|≥25bps (n=33, the true cascade-like prints): reversal at every horizon,
  −2 to −9bps gross, t≈−0.5 to −1.0. Direction says *fade*, not chase, but
  n=33 is an anecdote and still < costs.

### Direction and signature splits

- **Down-moves mildly bounce**: −0.56bps gross at +30s in move direction
  (t=−2.24), i.e. +0.56bps for a fader — 25× under taker costs, 7× under maker.
- **Up-moves** drift +1.4bps by +300s (t=1.3) — n.s.
- **Burst-of-small-prints** (liquidation-like: median 1035 trades/window, max
  single trade 9% of window volume) vs **whale-print** (349 trades, single
  trade dominates): bursts show slight reversal (−0.6bps @30s, t=−1.4), whales
  slight continuation (+0.1bps, n.s.). Qualitatively matches the liquidation-
  absorption story, quantitatively worthless.
- **Split-half**: half_A slightly negative everywhere, half_B slightly positive
  at +5s only — no consistent sign across halves at any horizon. Calm-day and
  volatile-day events both ~0.

## VERDICT: DEAD — sharp 10s moves on Bybit BTCUSDT complete ~75% of themselves before the trigger and drift <0.6bps gross at all horizons from +5s to +300s (n=900), 7–50× below even maker costs, with no split-half consistency.

Combined with the 5-60min cascade kill, sharp-move reaction on BTC-scale
liquidity is now dead at every horizon we can measure without colocation.
The residual is inside the spread; whatever HFT edge exists here is not
harvestable by this operation.

## Follow-ups

1. **Fade-the-tail on small alts**: the |r10|≥25bps slice reverts −2 to −9bps
   (n=33, n.s.). On illiquid alt perps sharp moves are 10× larger; passive
   maker-side fade (limit orders resting into the move, ~4bps cost, no need to
   race) could clear costs there. Bybit archive has all symbols.
2. **Maker-side liquidity provision after bursts**: burst-of-small-prints events
   revert; measure fill-probability-adjusted returns of resting quotes 5-10bps
   behind the move using tick data (fills inferable from prints crossing the
   quote).
3. The 900-event sample confirms the 1s-bar pipeline works; reusable loader in
   `research/bybit_tick.py` (duckdb reads the .gz directly, ~1M rows/s).

*Files: research/bybit_tick.py, reports/bybit_tick.csv,
reports/bybit_tick_events.csv, ticks cached in data/bybit_ticks/ (1.2GB).*

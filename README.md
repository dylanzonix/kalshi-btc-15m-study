# Kalshi BTC 15-minute market: an efficiency study

Kalshi lists a binary option on Bitcoin's price every 15 minutes, roughly 96 per
day. It settles on CF Benchmarks' BRTI index — specifically the arithmetic mean
of the 60 one-second prints in the final minute before close.

This repo is the record of a search for a tradeable edge in that market. About
thirty distinct hypotheses were tested. All of them failed. The market is
efficient at every horizon and price level measured, and the reasons why are
specific and quantifiable rather than hand-wavy.

The work was done with a multi-agent research setup: study agents proposing and
testing angles in parallel, adversarial verification agents whose job was to
refute anything that looked alive, and a shared corpus and honesty protocol so
results were comparable across studies. Two findings were retracted by that
process after the fact — those retractions are in here too, unedited.

## What was measured

The corpus covers 23,834 settled markets back to series inception (2025-12-10),
514M contracts of trade tape, per-minute bid/ask candles, hourly strike ladders
(584k markets across 1,593 expiries), and a one-second BTC reference series.
Most of it is reconstructible from public endpoints; `research/k_corpus.py` and
`research/hist_tapes.py` do the pulls.

**Calibration.** Quoted prices are close to unbiased at every horizon. Bucketed
by price at five minutes to expiry, contracts trading at 2.8c settled yes 2.8%
of the time, 22c → 21%, 52c → 51%, 72.6c → 74.8%, 97.2c → 97.1%. Brier score
improves 0.186 → 0.118 → 0.096 from ten to two minutes out, which is
uncertainty resolving as the settlement average fills in, not forecasting skill
improving.

**Prediction.** Nothing beat the quoted mid. Eight model families were tried
including gradient boosting on a 118-feature panel with walk-forward splits, an
embargo, and market-level purging; seven lost out of sample and the best was
+0.00019 nats (t=0.56). Binary-price momentum is absent: 1-minute
autocorrelation is -0.0006 over 68,797 observations.

**Fee geometry.** The taker fee is `ceil(0.07 * contracts * P * (1-P))` cents, a
parabola maximised at 50c and ~5x cheaper at the wings, where ticks are also 10x
finer. Re-running the dead taker strategies in the cheap wings does not revive
them: the fee-plus-spread moat falls 4.8x into the wings but the mispricing
falls with it, and 0 of 48 test cells survive Benjamini-Hochberg.

**Internal consistency.** The hourly strike ladders are arbitrage-clean. Of
87,625 event-minute curves and 3.64M strike cells, 13 showed a net-positive
crossable monotonicity violation — 1.5 in 10,000, maximum +1.18c, none
persisting beyond a minute. The 15-minute and hourly series agree to 0.13
percentage points where they settle on the same print.

**Settlement mechanics.** The 60-second averaging window is priced correctly at
second resolution. The market's Brier beats an exact averaging-aware model at
every horizon from 300s down to 5s. An apparent +2-5c edge in this study turned
out to be fill-timing leakage; conceding strictly-after-decision fills reduced
it to +0.13c (t=0.97).

**Microstructure.** Top-of-book imbalance does predict the binary's own next
move (t=7.30) after controlling for the concurrent BTC move, but the signal's
half-life is under six seconds and its extreme deciles carry median touch sizes
of 10-14 contracts against a 2,700-contract median. It lives where there is no
size.

**Counterparty.** Kalshi discloses one Designated Liquidity Provider on this
series. It holds a one-tick spread in 95.8% of book snapshots and does not
withdraw. Its pricing model was recovered by fitting quotes across 102,777
market-minutes: a Gaussian on log-moneyness with sigma = 1.07x trailing
15-minute realized volatility and a settlement-average-aware effective time of
tau - 52s (R^2 = 0.994). A pre-registered sweep of 28 conditional-calibration
cells found one surviving blind spot after correction, and it was not tradeable.

**Capacity.** Reported volume is real — the tape reconciles to the cent on
6,431 of 6,431 markets with no wash signatures — but it overstates tradeable
size by roughly 500x. Median depth at the touch is ~1,000-2,750 contracts, and
about $3,600 of notional moves the price one cent.

## The one thing that looked alive

Selling longshots as a maker, resting asks at 11-17c and cancelling four
minutes before expiry, backtested at +3.0c/contract on a 953-market sample.
It did not survive:

- The full 24,000-market panel put the honest policy at **-$82/market (t=-7.81)**,
  positive only in June and July 2026.
- A live shadow simulator running the same policy against real books measured
  **-$73/market** with a fill-weighted win rate of 20.9% against the 10.4% the
  backtest assumed. Queue position was the difference.
- An independent academic sample (GWU CER 2026-001, 313,972 disjoint Kalshi
  contracts) found the same favourite-longshot effect decaying 0.048 → 0.021
  year over year.

## Two retractions

Both are left in the repo with the original text intact.

`findings/DECAY-VERIFIED.md` claimed the longshot edge was decaying at
-0.064c/day (t=-2.78) with volatility ruled out as the cause. The computation
was right and the interpretation was wrong: the window started at a local peak.
Extending to series inception gives no significant trend at all (-0.005c/day,
t=-0.64, n=19,354). The correction is at the top of that file.

The same study attributed the decay to the Designated Liquidity Provider's
arrival. That is also falsified — the DLP arrived Dec 2025-Feb 2026 (datable
from the spread compressing 16c to 1c) and the effect peaked five months later.

## Why the market is hard, concretely

1. The fee is `0.07 * P * (1-P)` per contract, ~1.75c at the money. Every
   measured effect is smaller than that.
2. The resting side is one subsidised market maker that never leaves, so queue
   position for a newcomer is behind it.
3. Automated scanning is commoditised — free tooling covers the obvious ground.
4. Real capacity is ~500x below headline volume.
5. Adverse selection concentrates in the final four minutes, where
   fill-conditioned win rates invert.

## Method notes

Every study had to meet the same bar: no look-ahead, fills achievable at quoted
prices (resting orders concede full fills on adverse cross-through), gross and
net of the correct fee, market-clustered t-statistics, walk-forward or
split-half validation, pre-registered grids reported in full rather than best
cell only, and multiplicity correction.

Two failure modes showed up repeatedly and are worth naming because both
produced significant-looking results that were not real:

- **Directional contamination.** Buying 90c favourites showed +2.70c/contract
  (t=2.00) that survived day-clustering. Buying the mirror — down-favourites —
  showed -2.76c. BTC rose 17.3% over the sample. The "edge" was the drift.
  Testing the mirror is the cheapest way to catch this.
- **Window selection.** Measuring a trend from the window where an effect was
  discovered anchors on a peak by construction. See the retraction above.

## Layout

```
findings/    per-study writeups, one per hypothesis, with verdicts
research/    study code, one or more files per study
src/engine.py   backtest engine: next-bar fills, fees, funding
reports/     result tables
RESEARCH_LOG.md, KALSHI_ANGLES.md   the hypothesis ledgers
```

`findings/KALSHI-15M-TEARDOWN.md` is the summary document if you only read one.

Data is not included — it is ~11GB and reconstructible from public endpoints
with the pull scripts in `research/`.

## Scope and limits

One venue, one underlying, ~9 months of history, and a single volatility regime
for most of it. Order-book depth history exists only from the point recording
started, so queue-position conclusions rest on a few weeks of live observation
rather than the full panel. Several studies are powered to detect effects of
roughly 1c/contract and no smaller; absence of evidence at that scale is not
evidence of absence below it.

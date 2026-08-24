# ⚠️ SUPERSEDED — SEE CORRECTION AT TOP

**CORRECTION (2026-08-24, findings/kd-catalyst.md):** the decay trend reported
below is a WINDOW ARTIFACT. This analysis started 2026-06-15, which is a local
PEAK of the series. Extending to KXBTC15M inception (2025-12-10, n=19,354
markets) shows NO significant time trend: -0.005 c/day, t=-0.64. The live-period
numbers below reproduce exactly (+/-0.01c) — the computation was right, the
INTERPRETATION was wrong. What looked like structural decay is regression from a
Jun-Jul local peak toward the long-run baseline.

Corrected picture:
  * Jun-Jul: +2.21 c/ct (t=3.72)  <- the peak this file anchored on
  * Feb-May baseline: +0.55 c/ct (t=1.08)
  * Aug: +0.44 c/ct (t=0.44)  <- matches baseline, NOT a collapse
  * 6 of 29 reliable weeks were negative historically; recent negatives are
    within that noise.
  * The causal story below ("competed away") is also falsified: the DLP arrived
    Dec-25..Feb-26 (ATM spread 16c->1c, datable from candles) and the edge did
    not die then — it PEAKED five months into the mature single-DLP regime.

The honest verdict on the flagship is therefore NOT "a real edge that died" but
"a small, noisy, mostly-positive edge (~+0.5 c/ct baseline) that had a good
two months and is currently back at baseline" — which is still not deployable,
because +0.5 c/ct does not survive the queue reality the live shadow measured
(-$73/market) or the ~500x capacity haircut (kd-volume: real touch depth is
~1,000-2,750 contracts, not the $2M headline volume).

LESSON: never anchor a trend test on the window where the effect was
discovered. The discovery window is, by selection, a peak.

---

# The flagship edge: real, decaying, and not a volatility artifact

Computed directly (not by subagent) on the full corpus during the 2026-08-24
API outage. Independent verification of the claim four agents made separately.

## Method
Full KXBTC15M tape: `data/kalshi_corpus/trades.parquet` joined to
`markets.parquet` on official `result`. Maker P&L is derived mechanically from
the taker side of every print — a taker buying YES at p means the resting maker
SOLD yes at p, so maker P&L per contract = `p - 100*[result=yes]` (and the
mirror for NO). Restricted to the flagship's band: price 11-17c, 240-900
seconds to close. n = 5,583 markets, 372,130,636 contracts.

Volatility control: BTC realized sigma per 15-minute window from
`btc_1s.parquet` (`close_ff`), aggregated daily and weekly.

Inference: contract-weighted least squares, MARKET as the cluster unit.

## Weekly series
| week | maker c/ct | buyer win % | BTC 15m sigma (bps) |
|---|---|---|---|
| 2026-06-15 | +1.49 | 12.53 | 18.6 |
| 2026-06-22 | +2.97 | 11.04 | 25.4 |
| 2026-06-29 | +1.95 | 12.09 | 21.1 |
| 2026-07-06 | +2.83 | 11.26 | 19.1 |
| 2026-07-13 | +1.90 | 12.19 | 15.9 |
| 2026-07-20 | +2.77 | 11.29 | 13.6 |
| 2026-07-27 | +0.74 | 13.30 | 15.3 |
| 2026-08-03 | +2.21 | 11.83 | 12.2 |
| 2026-08-10 | **-0.08** | 14.12 | 10.3 |
| 2026-08-17 | **-1.70** | 15.81 | 24.5 |
| POOLED | +1.36 | 12.69 | — |

## Results
1. **The edge was real.** Before 2026-08-10: **+2.029 c/ct, market-clustered
   t = +4.18** (4,476 markets). The original kalshi-flb-maker finding was not a
   fluke of its 953-market sample.
2. **It is decaying.** Time trend **-0.0562 c/day (t = -2.55)**; controlling for
   realized vol it strengthens to **-0.0638 c/day (t = -2.78)**.
3. **Volatility does not explain it.** Vol alone: -0.0218 (t = -0.39). With
   time: -0.0677 (t = -1.16), insignificant. Decisively, mean vol was 17.1 bps
   in the profitable era vs 15.4 bps in the dead era — *lower* vol while the
   edge died — and near-identical vol weeks produced +2.97 (Jun 22, 25.4 bps)
   and -1.70 (Aug 17, 24.5 bps).
4. **Current state: indistinguishable from zero.** Aug 10 onward: -0.763 c/ct,
   t = -0.73. The honest statement is NOT "proven negative" but "decayed from
   significantly positive to statistically zero, point estimate negative."
5. Linear extrapolation of the -0.0638/day trend from its +4.822 intercept puts
   the zero-crossing near **2026-08-29** — two days before the disclosed
   Designated Liquidity Provider contract termination (2026-08-31). Almost
   certainly coincidence; noted because it is checkable.

## VERDICT: DEAD as a deployable strategy — but for an instructive reason
This is not "the backtest was wrong." The backtest was right about the past.
The edge existed at +2c/ct for eight weeks and then was competed away, exactly
as the campaign's own theory predicted for any edge without a moat. It is the
cleanest observed example in this project of an inefficiency being consumed in
real time.

## Corroboration (independent, disjoint)
- Full-tape passive census (wave B): +0.187 c/ct overall, halved since June,
  negative for two weeks.
- 6.9x-sample panel (wave B): -0.053 c/week (t = -3.7), -1.51c most recent week.
- GWU CER 2026-001 on 313,972 disjoint Kalshi contracts: favourite-longshot
  coefficient 0.048 (2024) -> 0.021 (2025).
- Live shadow simulator (`data/kalshi-fine/SHADOW_STATUS.md`): -$73/market,
  fill-weighted win 20.9% vs 10.4% modelled.

## Caveats
- 10 weeks is a short panel for a trend test; t = -2.55 is real but not
  overwhelming, and a single structural break would look similar to a linear
  decay. The break-vs-trend distinction is not resolved here.
- The band and tau window are the flagship's pre-registered ones, not fitted
  here, so this is a confirmatory rather than exploratory test.
- Maker P&L is derived from the taker side of prints, i.e. it measures what the
  *aggregate* resting side earned. An individual quoter's realisation depends on
  queue position, which the live shadow shows is materially worse (that is a
  separate, additive problem).

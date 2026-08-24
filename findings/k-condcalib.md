# k-condcalib — conditional calibration of KXBTC15M binaries

**Date:** 2026-08-24. Code: `research/k_condcalib_features.py` (feature build) +
`research/k_condcalib.py` (pre-registered grid + FDR) + `research/k_condcalib_clean.py`
(clean-dims FDR, shrink-to-50 slope, split-half) + `research/k_condcalib_trade.py`
(walk-forward taker + unconditional band rule). Reports: `reports/k_condcalib_*.csv`,
`reports/k_condcalib_features.parquet`.

## Hypothesis
The market is calibrated ON AVERAGE (Brier 0.185, established in
`findings/kalshi-backtest.md`). Is it calibrated in every **regime**? Bucket markets
by pre-registered dimensions and look for a stable regime where the candle-mid quote
systematically misprices the settlement outcome, beyond the known unconditional
favorite-longshot tilt.

## Method (honesty controls)
- **Quote = candle MID at fixed time-to-expiry** `mid = (yes_bid_close+yes_ask_close)/2`
  at `min_to_close ∈ {10,5,2}`, NOT last trade (last-trade selection is biased). One
  observation per market per τ ⇒ **markets are the cluster unit**; a fixed-τ per-cell
  mean has independent obs so SE = std/√n, no extra clustering needed (consecutive
  15-min markets are non-overlapping windows).
- **No look-ahead:** BTC features (preceding-hour realized vol `rv_1h`, preceding-hour
  signed move `trend_1h_bps`) use `btc_1s` strictly before `open_time` with a
  staleness gate (≤300 s). Trailing volume = candle volume in buckets
  min_to_close ≥ 10 (first 5 min, all ≤ the τ=10 decision instant).
- **Pre-registered dimensions:** (a) rv_1h quintiles, (b) session (us/asia/other/
  weekend) + hour-of-day 4h blocks, (c) volume quintiles, (d) moneyness = the
  price-band axis of the calibration curve, (e) preceding-hour move (|move| and
  signed, quintiles), (f) macro — not separately identifiable in this corpus, noted
  not tested.
- **Signed mispricing** per (regime × price-band) cell = mean(outcome − mid_prob)·100
  cents (>0 YES underpriced). **Multiplicity:** Benjamini-Hochberg FDR q=0.10 across
  the whole cell grid. Split-half (by close_ts median) on every survivor.
- n = **6,421 markets** (api_full, has_candles, volume>0, valid strike/result, BTC
  coverage), 2026-06-17 → 2026-08-24.

## Result 1 — the market is calibrated in every CLEAN regime (the DEAD)
Overall Brier at τ=10 = **0.1855** (reproduces prior 0.185). Per-regime **aggregate**
residual (τ=10), every clean subgroup:

| dim | worst |t| across subgroups |
|---|---|
| rv_1h quintiles | 1.12 |
| trailing-volume quintiles | 0.66 |
| \|preceding move\| quintiles | 1.10 |
| signed preceding move quintiles | 1.19 |
| session (us/asia/other/weekend) | 1.31 |
| hour-of-day 4h blocks | 1.66 |

No clean regime has a significant aggregate calibration tilt. On the full
(regime × price-band) grid, **only 2 of 246 clean cells survive BH-FDR q=0.10**
(`trailvol tv_Q3 10-20c`, `trailvol tv_Q5 90-95c`) — and both are just the price-tail
manifestation of the single global tilt in Result 2, not a stable regime: the
trailing-volume slicing is non-monotone (tv_Q3 strong, tv_Q2/Q4 ≈ 0) and no regime's
conditioning is stable across split-halves (e.g. session:us longshot band H1 −6.5c /
H2 +1.9c — sign flips). **Conditioning on regime adds noise, not signal.**

## Result 2 — the one robust defect: a mild global "shrink-to-50" tilt
Regress `outcome ~ a + b·(mid/100)` (HC0 SE):

| sample | slope b | t(b−1) |
|---|---|---|
| all (n=6421) | **1.074** | **3.99** |
| H1 | 1.066 | 2.59 |
| H2 | 1.082 | 3.05 |

Slope > 1 ⇒ quotes are ~7% too timid; true probabilities are slightly MORE extreme
than quoted. Concentrated at the extremes (τ=10 calibration curve): longshots 10-20c
win 12.2% vs mid 15.5% (**−3.3c, t=−2.5**); favorites 80-90c win 87.8% vs 84.9%
(**+2.9c, t=2.1**); 90-95c +2.5c (t=1.6). Mid-bands (40-60c) ≈ 0. Deep tail (5-10c)
fairly priced. **This is exactly the favorite-longshot bias already found ALIVE on the
maker side in `findings/kalshi-flb-maker.md` (+3c/ct) — not a new effect.** (Note:
buying a favorite YES at 85c ≡ selling a NO longshot at 15c = the FLB ladder trade.)

## Result 3 — tradeable as a taker: marginal, decays into the endgame
Fee = 7·P·(1−P) cents/ct (amortized; the per-order ceiling is ≤1c ⇒ negligible at size).

- **Walk-forward taker** (fair value = shrink-to-50 model fit on the other half, trade
  when |mid−fair| clears a margin): pooled OOS **+0.97c (t=1.46)** at margin 1c,
  **+1.08c (t=1.26)** at 2c — model selection adds noise, never significant. Consistent
  with the prior "taker DEAD" from `findings/kalshi-backtest.md`.
- **Unconditional band rule** (no model: sell YES 10-20c at bid, buy YES 80-95c at ask,
  hold to settlement), **τ=10**: combined **+1.72c/ct, t=2.06, n=1402**, sign stable
  split-half (H1 +1.74c t=1.51; H2 +1.69c t=1.40). This is the cleaner statement of the
  taker edge — but each half alone is only t≈1.5, and it is the SAME tilt as FLB with
  worse execution (taker pays the spread + fee the maker earns).
- **Decays into expiry:** at **τ=5** the combined rule nets ≈0 (−0.08c); the
  longshot-sell side flips to **−4.0c (t=−2.6)** while favorite-buy holds +2.1c (t=2.6)
  — the FLB endgame adverse-selection reproduced. The taker edge lives only at τ≳10.

## Result 4 — a look-ahead trap worth flagging (would have been a false ALIVE)
Bucketing by **TOTAL market volume** (a natural "liquidity regime" axis) fabricates
enormous calibration gaps: low-total-volume × mid-30-40c wins 16% vs mid 35c
(**−18.9c, t=−5.9**); the grid is littered with |t| up to 12–47. **Total volume
includes trading AFTER the τ=10 decision** — a quiet market is one where BTC did not
move, so its outcome stays where it already was while the mid (correctly) still prices
a chance of crossing back. Conditioning on it peeks at the future. Spreads are tight
(median 1c) in every volume quintile, so this is NOT a wide-book artifact — it is pure
conditioning look-ahead. Switching to **trailing** volume (known at τ=10) collapses
every one of these cells to the unconditional level (Result 1). Reported here because
this is precisely the shape of a spurious "regime edge" that could produce a false
ALIVE.

## Honesty / caveats
1. Outcome = official Kalshi settlement (no proxy). Mid/spread from candle `*_close`
   (the only unambiguously-timestamped field). Fills assumed at the candle bid/ask
   close (delay=0); prior work shows delay=1 differs by ≈0.2c, so conclusions hold.
2. τ=5,2 slope regressions omitted (mid saturates at 0/100 near expiry); band rule
   run directly instead.
3. The +1.7c taker net assumes amortized fee (order-ceiling negligible at size) and
   that crossing the observed 1c spread fills — realistic for small taker size, not a
   capacity claim.
4. No queue/fill/adverse-selection modeling is needed for the taker rule (it crosses),
   unlike the FLB maker ladder — but the taker edge is smaller and timing-sensitive.
5. 10-week window, one underlying, one venue. The tilt is stable across the two halves
   but this is a single vol epoch.

## VERDICT: MIXED — the conditional-calibration hypothesis is DEAD: KXBTC15M is well calibrated (Brier 0.185) in EVERY clean, no-look-ahead regime (rv, trailing-volume, momentum, session, hour: all aggregate |t|<1.7; only 2/246 grid cells survive FDR, both mere tails of one global tilt with unstable regime-conditioning). The single robust defect is a mild global shrink-to-50 tilt (slope 1.074, t=4.0, stable split-half) = the already-known favorite-longshot bias, which survives as a marginal TAKER edge (buy 80-95c / sell 10-20c at τ=10: +1.72c/ct net, t=2.06, sign stable across halves) but decays to ~0 by τ=5 — no NEW regime edge, and the dramatic "low-volume regime" (up to −19c, t=−12) is a pure total-volume look-ahead artifact that trailing volume erases.

## Follow-ups
1. The favorite-longshot tilt is best harvested on the MAKER side (FLB, +3c) not the
   taker side (+1.7c). This study confirms the bias is real enough to survive crossing
   the spread — a robustness win for the FLB ALIVE, not a separate edge.
2. Replicate the shrink-to-50 slope on KXBTCD hourly ladders and same-underlying
   siblings (KXETHD etc.) for out-of-sample confirmation of the tilt.
3. Any future "regime"/"liquidity" study on this corpus MUST use trailing (decision-
   time) volume — total volume is post-decision and manufactures signal.

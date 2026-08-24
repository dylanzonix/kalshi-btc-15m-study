# k-verify-calibration-regimes — adversarial verification of k-condcalib

**Date:** 2026-08-24. Verifier study. Target: `findings/k-condcalib.md`
(conditional calibration of KXBTC15M; claim = market calibrated in every clean
regime, only defect = FLB shrink-to-50 tilt, marginal taker edge +1.72c/ct at τ=10).
Attack code: scratchpad `attack.py`, `attack2.py`, `attack3.py`, `depth.py`,
`stab.py`. Reproduced the author's `research/k_condcalib_trade.py` exactly.

## Verdict: MIXED — study's core conclusions CONFIRMED; the one taker number is WEAKENED

The study's central claims survive every attack. The single overstatement is
labeling the taker band trade a "tradeable edge (+1.72c, t=2.06, stable
split-half)": that t is naive, month-carried, fee-ceiling-fragile, and the
pre-registered OOS version is insignificant. It is a real but marginal, and
economically dominated, echo of the maker FLB — exactly as the study itself
concludes in prose. Nothing here is a false ALIVE.

## What I reproduced (bit-for-bit)
- Combined band rule τ=10: **+1.719c, naive t=2.06, n=1402**, H1 +1.744/t1.51,
  H2 +1.691/t1.40 — matches the findings file.
- Walk-forward model taker: best **+0.97c t=1.46** (m=0.01), **→ −0.03c t=−0.05**
  with the +1c per-order fee ceiling — matches ("taker DEAD" prior).

## Attack 1 — LOOK-AHEAD: clean, verified at the source
- **Candle timing.** README §4: `min_to_close` = `(close_ts − end_period_ts)/60`,
  bucket = `[end−60, end]`, `*_close` = value at bucket end. So `mid_10`/`bid_10`/
  `ask_10` are the top-of-book quote at **exactly** the 10-min-to-close instant —
  a legitimate decision-time quote, no future info.
- **Trailing volume.** `trail_vol_10 = Σ volume over min_to_close ≥ 10` = buckets
  ending at or before the decision instant. Clean.
- **Total-volume trap.** The study's Result 4 (total-volume conditioning fabricates
  −19c/t−12 gaps) is a **correct** self-catch: total volume includes post-τ trading.
  It is quarantined (`tvol_q` is labeled `_LOOKAHEAD` and excluded from the clean
  FDR grid). No look-ahead leaks into any headline number.
- **BTC features** use `btc_1s` strictly before `open_time` with a ≤300s staleness
  gate. Outcome = official settlement, no proxy. **No look-ahead found.**

## Attack 2 — FILL REALISM & FEE: correct, and depth supports it
- The +1.72c is already net of **crossing the actual 1c spread** (fills at the
  observed `bid_10`/`ask_10`, not mid) and the amortized taker fee
  `0.07·P(1−P)·100 ≈ 0.9c`. Fee formula verified against `ceil(0.07·C·P(1−P))`:
  amortized is exact at size; the per-order ceiling only bites at tiny size.
- **Small-size reality:** applying the +1c per-order ceiling (i.e. <~15 ct/market)
  drops the band rule to **+0.72c, t=0.86** — insignificant. The edge *requires*
  ≥~15 contracts/market.
- **Depth check (live L2 book, `data/kalshi-fine/`, near τ=10):** touch size in
  the traded bands is **median ~4,000 contracts** (LS 10-20: med 4087, p10 2327;
  FAV 80-95: med 4420, p10 844). So ≥15 ct is trivially available; the amortized
  fee is the right one, and top-of-book depth easily covers modest size. **Fills
  and fee are honest; capacity per market is ~$1–4k at the touch.**

## Attack 3 — MULTIPLICITY & the true significance of +1.72c
- **Band boundaries are post-hoc** (read off the calibration curve). Sensitivity
  grid of 7×7 = 49 configs: 18/49 give t>1.96, max t=3.36 (10-15/90-100), and the
  effect is broadly positive across nearby bands — consistent with a genuine broad
  tilt, but the specific 10-20/80-95 is a favourable pick within the family.
- **Correct-null significance (respects the fat-tailed payoff).** Under a
  *calibrated* market the band trade has **negative** EV (you pay spread+fee):
  Bernoulli(mid) null mean = **−1.28c**. Real +1.72c beats it at **p=0.0002** —
  so the tilt genuinely exceeds spread+fee. **BUT** a market-bootstrap of the
  actual P&L gives 95% CI **[+0.07c, +3.31c], P(≤0)=0.020** — the lower bound is
  essentially zero, and the naive t=2.06 rides a skewed payoff (rare 85c losses).
  Each side alone: LS bootstrap P(≤0)=0.075, FAV P(≤0)=0.074 — **neither side is
  individually significant.**

## Attack 4 — STABILITY: the significance is month-carried (the strongest hit)
- **Split-halves both insignificant:** H1 t=1.51, H2 t=1.40 (sign stable, as the
  author states — but "stable split-half" oversells a t that only reaches 2 by
  pooling two insignificant halves).
- **Month-by-month:** Jun t=0.59, **Jul t=2.12**, Aug t=0.65.
- **Leave-one-month-out:** excluding July → **+1.03c, t=0.88** (dead); excluding
  June or August → t~2.0. So the significance leans on mid-summer.
- **Weekly:** 9/11 weeks positive (direction robust) but only 2 weeks individually
  significant (both t~2.4). The *sign* is stable; the *significance* is fragile.

## Attack 5 — ECONOMICS / DECAY: real bias, wrong side of it
- **Who loses:** the favorite-longshot retail bettor (overpays longshots 10-20c by
  ~3.3c, underpays favorites 80-90c by ~2.9c) — a durable behavioral bias, and the
  same one harvested ALIVE on the **maker** side (`findings/kalshi-flb-maker.md`,
  +3c/ct).
- **The taker version is strictly dominated.** As a taker you pay the spread+fee to
  the FLB *maker* who is resting there to earn +3c; your +1.72c is what's left of
  the ~3-4c mispricing after handing the maker the spread. There is no reason to
  cross for +1.72c (marginal, month-carried) when resting captures +3c. The taker
  rule is a **robustness confirmation** of the tilt, not an independent edge.
- **Decay into expiry** (τ=5 ≈ 0, longshot side flips to −4c) reproduces the FLB
  endgame adverse-selection — the taker edge lives only in a narrow τ≳10 window.

## Bottom line
- **CONFIRMED:** no-look-ahead methodology; market calibrated in every clean regime
  (the conditional-calibration hypothesis is DEAD); the total-volume "regime edge"
  is a correctly-flagged look-ahead artifact; the FLB shrink-to-50 tilt (slope
  1.074) is robustly real and is the only defect; depth/fee treatment is honest.
- **WEAKENED:** the "tradeable taker edge +1.72c/ct, t=2.06, stable split-half."
  Honest reading: net EV +1.72c with bootstrap 95% CI **[+0.07, +3.31]**, both
  halves and both sides individually insignificant, significance evaporates without
  July (t=0.88), and it dies at small size (+0.72c/t=0.86 under the per-order fee
  ceiling). It is a marginal, fragile, and **economically dominated** re-statement
  of the maker FLB, not a standalone taker opportunity.
- **No false ALIVE.** The owner should treat KXBTC15M as calibrated; harvest the
  FLB on the maker side only; never trade the taker band rule as a primary edge.

## Follow-ups
1. If the FLB maker ladder is pursued, the taker band trade is a live *monitor*:
   if its net EV goes deeply negative, the maker edge is being competed away.
2. Re-check the tilt on a second vol epoch / KXBTCD ladders (author's follow-up 2)
   — the single 10-week window is the largest remaining unknown.

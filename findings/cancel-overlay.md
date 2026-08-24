# Cancel-on-spot-move overlay for the KXBTC15M maker ladder (FLB follow-up #3)

**Date:** 2026-08-23. Code: `research/cancel_overlay.py` (spot cache + warning
analysis + overlay sim). Report: `reports/cancel_overlay.csv` (sections:
`alignment`, `base`, `warning`, `sweep`, `regime`). Data: the FLB study's
952-market trade-tape cache (scratchpad) + Bybit BTCUSDT perp tick archives —
12 days from `data/bybit_ticks/` (bybit-tick study, read-only) + 5 more days
downloaded to `data/cancel_overlay/` (06-25, 07-02, 07-13, 07-26, 08-22) +
`data/cancel_overlay/spot_1s.parquet` (1s bars, 1.11M seconds). Fully offline —
zero Kalshi API calls (recorder2 heartbeat verified healthy before/after).

## Hypothesis
The base ladder abandons the final 4 minutes (hard cutoff at T-4) because fills
there lose −8.4c/ct to informed takers. If "informed" mostly means "watching
BTC move faster than resting makers cancel", canceling the threatened side
within 1–5s of an adverse spot move should recover part of that band — and
would justify a low-latency VM. If instead the flow *anticipates* the move,
no cancel latency helps and the T-4 cutoff is already tight.

## Setup
- **Subset:** 211 tape markets whose full life (+400s sigma warmup) falls on a
  downloaded tick day. **Regime-biased by construction**: the bybit-tick days
  were selected 9-volatile/3-calm, so 153/211 are volatile-day markets. Base
  ladder (11-17c, S=1000, pro-rata, tau_stop=4) on this subset: **−$78/mkt**
  (vs +$64 on the full 952) — the subset over-samples exactly the days where
  cancels have the most loss to avoid, i.e. the deck is stacked *for* the
  overlay.
- Raw-print maker EV on the subset (11-17c): 2-4m band **−14.4c/ct** (vs −8.4
  full sample), 0-2m −4.8c/ct. Same phenomenon, amplified.
- **Spot proxy:** Bybit linear perp ticks (public archive; the venue is
  geo-blocked live but the archive is unrestricted — no proxy used). Alignment
  vs Kalshi settlement: median |basis| 4.2bps, p90 9.5bps, and sign(spot−strike)
  at close matches the official result on only **87.7%** of markets — these are
  15-min windows whose strike = open price, so settlements cluster within a few
  bps of the strike. Fine for measuring *moves*; itself evidence of how razor-
  thin the endgame is.
- **Signals** (computed each second, past-only; sigma = 300s rolling std of 1s
  log returns, lagged 61s so the move never inflates its own normalizer):
  - `move`: adverse z of the trailing w-second spot move toward the longshot
    side, w ∈ {10,30,60}, threshold z ∈ {1.5,2,2.5,3,4}.
  - `dist` (moneyness, added after diagnostics — see honesty #2): cancel side s
    when its distance-to-strike < k·σ·√τ_remaining, k ∈ {0.75,1,1.5,2,2.5}.
  - Latency ∈ {0,1,3,5}s from end of signal second to cancel effective.
- **Overlay sim:** identical fill model to the base study (activation below
  p−1c, bucket prints pro-rata vs recorder2 median depth, full fill on any
  cross-through). Base fills to T-4 unchanged; instead of canceling at T-4 the
  remaining size rests to expiry, with the trigger monitored from T-4 and the
  threatened side canceled at trigger+latency. Fills and crossings printing
  before the effective cancel still hit us (we never win a race we didn't
  start early). Extension P&L is compared to $0 (the hard cutoff).

## Result 1 — the "cancelable warning" mostly isn't there
Ct-weighted stats on final-4-min 11-17c prints (`warning` section):

| | losing fills (maker +14c) | winning fills (maker −86c) |
|---|---|---|
| median adverse z10 just before print | −0.02 | **0.00–0.03** |
| share printed with z10 ≥ 2 | 3% | **4–16%** |
| had a z10≥2 trigger ≥3s earlier (within 120s) | 47% | 52–65% |
| mean adverse move −30s→print | −1.1bp | **+0.9bp** |
| mean adverse move print→+60s | −1.3bp | **+4.6bp** |

Roughly **5/6 of the adverse drift around a winning fill accrues *after* the
fill**. The trigger frequencies barely separate winners from losers (65% vs
47%), so any move-based cancel fires on half of all volume. The catastrophe
anatomy (29 markets carry the win-side loss): slow grinds that settle a few
bps past the strike — e.g. KXBTC15M-26AUG221830-30 drifted −11bps over 5
minutes through the strike with max adverse z10 ≈ 1.6, while NO-longshot
takers accumulated 165k contracts. There is no jump to react to.

## Result 2 — move-trigger sweep: negative in all 60 cells
Extension P&L $/mkt (vs $0 for the hard T-4 cutoff), pro-rata, S=1000
(`sweep` section, family=move): **every cell −$63 to −$156/mkt**, including
latency 0. Best avoided loss $63/mkt (z10>1.5, lat 0) costs $148/mkt in
forgone winners. Moving latency 5s→0s changes any cell by <$5/mkt —
**the latency dimension is flat, so a near-exchange VM buys nothing**: the
race being lost is signal-vs-anticipation, not wire-vs-wire.

## Result 3 — moneyness trigger: dodges the catastrophes, gives it all back
`dist` k=1.5 (cancel when the longshot is within 1.5σ√τ of the strike) avoids
**91%** of the win-side extension loss ($301 of $332/mkt) — the defensive half
works. But it forgoes $231/mkt of winning fills, and the surviving extension
volume is small (294 ct/mkt at +1.2c/ct): net **+$3.6/mkt at 1s latency,
t = 0.17** (k=2.0: −$0.3; k=1.0: −$71). Point estimate ≈ +$10k/mo at full
scale but statistically zero, ~5% of the base ladder's $/mkt, and it needs a
whole real-time spot pipeline to earn it.

## Result 4 — regime split (hypothesis only, n_days = 4)
Calm days (07-12/19/25/26): dist-k1.5 extension **+$99/mkt, t=3.0** across 58
markets — but that t treats markets as independent while all four calm *days*
are positive ($23/59/136/181), so effective n≈4. Volatile days: −$33/mkt
(t=−1.3). Plausible mechanism (calm ⇒ moneyness threshold is precise, takers'
anticipation edge has nothing to anticipate) but this is a post-hoc slice —
recorded as a follow-up, not a claim.

## Honesty / caveats
1. Subset is volatile-biased, which *favors* the overlay — the kill is
   conservative. But 9.5-week window, one underlying, 29 catastrophe markets
   carrying the loss side.
2. The `move` family and grid were pre-specified; the `dist` family was added
   after diagnosing the slow-drift mechanism (one forking path on family
   choice). Its full grid is reported and its best cell is still ≈ 0.
3. Cancel is binary and permanent per side from T-4; no re-entry, no
   re-quoting at model price. Repricing (sell the same side at 25-40c once it's
   live) is NOT tested and is where remaining value would live.
4. Bybit perp as spot proxy (4.2bps median basis vs Kalshi settle, clocks
   assumed aligned to ~1s); Kalshi settles on its own index. A basis this size
   cannot rescue a signal that fails at zero latency.
5. Fill model inherits all base-study assumptions (pro-rata vs 3h-median
   depth, cross-through fills booked at p, S=1000/level).

## VERDICT: DEAD — the final-4-minute adverse selection is not a latency problem: winning longshot fills carry no prior spot-move signature (median adverse z10 ≈ 0; ~5/6 of the move comes after the fill), a cancel-on-|z-move| overlay loses money in all 60 threshold×window×latency cells even at zero latency, and a moneyness (dist<k·σ√τ) cancel avoids 91% of the catastrophe loss only to give it back in forgone winners (net +$3.6/mkt, t=0.17) — so the base ladder's hard T-4 cutoff is confirmed near-optimal, and a co-located VM adds nothing (<$5/mkt across the latency sweep).

## Follow-ups (ranked)
1. **Reprice, don't cancel:** once moneyness kills the 11-17c ask, the same
   inventory could be re-offered at the model's fair value (25-40c) — the
   defensive half already works (91% of loss dodged); the offensive half is
   untested and needs the live book recording (FLB follow-up #1) anyway.
2. **Calm-day extension gate** (trailing realized vol at T-4): +$99/mkt
   (t=3.0 market-level) on only 4 calm days — re-test on the full tape panel
   once more spot days are downloaded (archive is free; ~50 more days cover
   the whole 952-market sample).
3. The deployment gate from the base study is unchanged and unblocked by this
   study: record real depth/queue turnover (recorder2), then paper-trade.

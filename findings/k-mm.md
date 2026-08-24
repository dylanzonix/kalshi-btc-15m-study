# k-mm — symmetric two-sided market-making on KXBTC15M (spread capture)

**Date:** 2026-08-24. Code: `research/k_mm.py`. Report: `reports/k_mm.csv`
(24-cell grid). Data: `data/kalshi_corpus/` (candles = quotes, trades tape = fills,
markets = settlement), depth anchored to `data/kalshi-fine/` books. Full corpus,
**n=6,431 markets**, whole 70-day retention window. No API calls.

## Hypothesis (distinct from the FLB longshot study)
Forget the longshot tilt. Quote a **symmetric** two-sided book at/inside the touch,
capture the bid-ask spread, stay inventory-neutral, collect the ~1c spread × ~$2M/day
of flow at maker fee 0. Question: does spread captured beat inventory/adverse-selection
paid, and at what queue share?

## The prize pool is real and large
9.59e9 contracts traded over 70 days = **1.37e8 contracts/day** (~$1.4M notional ×
96 markets). If a maker captured the full ~0.73c average spread on all of it that is
**~$1.0M/day** of gross spread to compete for. The pool is not the problem.

## Spread structure (candles, n=6,431, 100% quote coverage)
| min-to-close | median spread | median \|mid move\|/min |
|---|---|---|
| 10-14 | 1.0c | 6.0-7.0c |
| 5-9 | 1.0c | 5.0-6.4c |
| 2-4 | 0.1-0.4c | 2.4-4.3c |
| 0-1 | 0.1c | 0.1-1.2c |

The killer is right here: the spread is ~1c but the **mid moves 5-7c every single
minute** (5-6× the spread). Spread by price level is flat at 1.0c for mids 10-90c,
0.1c in the tapered <10c/>90c zones.

## Honest two-sided sim
Quote for minute m placed at the **start** of minute m from the candle close of
minute m+1 (no look-ahead). `ask = ask0 + k` ticks, `bid = bid0 − k` ticks (k≥0 =
wider/safer). Fills from that minute's per-cent trade histogram: at-level prints →
`queue_share × vol` (capped by size Q=1000 & inventory limit L); **cross-through**
(any print above our ask / below our bid) → filled in full at our price — this is
mechanically forced by price-time priority (you cannot trade through a resting offer
without lifting it first), not a pessimistic assumption. Maker fee 0. Mark to
settlement. Exact P&L decomposition:
`spread_pnl = Σ dq·(mid0−price)`, `adverse_pnl = Σ dq·(settle−mid0)`.

Depth anchor: `data/kalshi-fine` books show median touch depth ~2,900/side, so Q=1000
≈ 13-30% queue share — the swept range brackets reality.

## Result — DEAD in all 24 cells, by a mile
| k (tick) | queue share | EV/ct (net) | spread/ct | adverse/ct | $/market | t | worst market | worst day |
|---|---|---|---|---|---|---|---|---|
| 0 | 1% | −2.09c | +0.45 | −2.55 | −$33,225 | −34.5 | −$365k | −$4.5M |
| 0 | 13% | −1.45c | +0.45 | −1.90 | −$24,758 | −30.3 | −$332k | −$3.6M |
| 0 | 30% | −1.03c | +0.45 | −1.48 | −$18,281 | −25.3 | −$285k | −$3.0M |
| 1 | 13% | −1.92c | +1.46 | −3.38 | −$27,839 | −26.0 | −$361k | −$4.1M |
| 2 | 13% | −2.16c | +2.47 | −4.63 | −$27,030 | −23.2 | −$356k | −$5.4M |

(mstop=4; mstop=0 i.e. quoting to expiry is uniformly worse. Full grid in the CSV.)

The decomposition is unambiguous: you **do** capture the half-spread (~0.45c at the
touch, rising to +1.46/+2.47c as you widen), but adverse selection is **always 3-5×
larger and always wins**. Net EV/ct is negative in every one of the 24 cells,
t between −21 and −44. Widening (k=1,2) captures more spread but eats even more
adverse selection (you only fill when the price is running through you) → net worse.

- **Split-half:** H1 −1.56c/ct (t=−22.4), H2 −1.34c/ct (t=−20.4). Dead in both halves.
- **Inventory limits** (L=1,000/3,000/10,000): shrink volume and the worst-market tail
  (−$149k vs −$332k at L=1k) but leave EV/ct at −1.41c — you cannot fix a per-contract
  sign problem by trading less of it.
- **Break-even queue share: none exists.** Raising queue share *reduces* the loss per
  contract (benign at-level fills dilute the toxic cross-throughs) but never reaches
  zero; at the physical ceiling qs=100% (all at-level, no cross) it is still −1.0 to
  −1.5c/ct in the real sim.

## The ceiling nails the coffin
A maker who is **never run over** (cross-through fills forced to zero — only at-level
fills, which requires cancelling faster than the market moves) nets just **+0.18 to
+0.32c/ct (+$2.8-3.1k/market, t≈5)**, and even that residue still pays −0.09 to −0.26c
adverse selection among its at-level fills and eats a −$338k worst market. So the
entire gap from that thin +0.3c fantasy down to the real −1.45c is **pure
cross-through catastrophe (−1.77c/ct) — the losses from being run over** — and
`findings/cancel-overlay.md` already proved (DEAD, all 60 latency×threshold cells,
flat in latency) that a passive maker **cannot** win that race: the adverse moves
carry no pre-print signature and ~5/6 of the drift accrues after the fill. The one
scenario that is positive is precisely the one the venue's price-time mechanics and
the cancel study make unreachable.

## Why this market is un-make-able
KXBTC15M is a 15-minute coin-flip on BTC. Near 50/50 the binary's fair value swings
5-7c/minute on ordinary BTC noise while the book is only 1c wide. Any resting quote
is an option the takers exercise for free the instant the coin tips their way. The
market is well-calibrated (`kalshi-backtest.md`: OOS Brier 0.185) precisely *because*
this flow keeps the mid honest — there is no stale-quote spread to harvest.

## Honesty / caveats
1. Cross-through fills are booked at our price and (conservatively) sized to the
   above-print volume rather than our full resting Q — a real sweep clears our whole
   level, so **true losses are worse** than reported. The DEAD is conservative.
2. Fills use 1-min candle quotes as the start-of-minute reference and the full
   sub-minute tape for fills; intra-minute quote path unobserved, but delay-0/delay-1
   made no difference in `kalshi-backtest.md`, and the effect size here (−1.5c vs a
   +0.45c ceiling on spread) is far outside any 1-minute-quote uncertainty.
3. Queue share swept 1-30% and bracketed by the impossible 100% at-level ceiling;
   depth anchored to live `data/kalshi-fine` books (median ~2,900/side).
4. Maker fee 0 verified in `kalshi-flb-maker.md` (`/series/KXBTC15M` fee_type
   quadratic, no maker fees). A maker-fee introduction would only deepen the loss.
5. One underlying, one venue, 70 days, one vol regime — but the sign is enormous and
   stable across both halves and every parameter cell, and the mechanism (spread ≪
   per-minute vol) is structural, not regime-specific.

## VERDICT: DEAD — symmetric two-sided market-making on KXBTC15M loses −1.0c to −2.7c/contract net (maker fee 0) in all 24 pre-registered cells (queue share 1-30% × width 0-2 ticks × cutoff), market-clustered t = −21 to −44, stable across both halves; the ~0.45c half-spread you capture is swamped 3-5× by unavoidable cross-through adverse selection because the binary's mid swings 5-7c/minute against a 1c book. A maker who could never be run over would net only +0.3c/ct, and `cancel-overlay.md` already proved that race is unwinnable — so there is no break-even queue share and no viable passive MM business here for a small (or any) player.

## Follow-ups (ranked)
1. **KXBTCD hourly ladder MM** — spreads are also ~1c (median, `ladder_snapshots`)
   but the underlying moves less per minute over a 1h horizon; the spread/vol ratio
   might be less lethal on deep-OTM strikes. Only ~7 two-sided strikes/curve though,
   and depth is thin — likely capacity-dead even if sign-positive. Same treatment.
2. The one-sided FLB longshot ladder is the only positive-sign idea in the series and
   it is **decaying live** (`data/kalshi-fine/SHADOW_STATUS.md`: −$54 to −$219/market
   over 92 markets, fill-win 18.7% vs the 10.4% backtest benchmark) — worth a note
   that even that edge is not surviving out of sample.
3. Nothing here is rescuable by co-location, faster cancels, or inventory control —
   do not spend engineering on a passive MM stack for this series.

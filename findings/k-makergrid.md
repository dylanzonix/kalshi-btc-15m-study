# KXBTC15M exhaustive maker-side policy grid — is the 11-17c edge real?

**Date:** 2026-08-24. Code: `research/k_makergrid.py` (owned by study `k-makergrid`).
Reports: `reports/k_makergrid.csv` (full 2,048-cell grid, Tables A & B),
`reports/k_makergrid_ladders.csv` (named-policy replication).
Follow-up to `findings/kalshi-flb-maker.md` (single 11-17c ladder, +3.0c/ct,
+$90/mkt, t≈2.0 on a **953-market sample**). This study re-runs the whole idea on
the **FULL corpus (6,431 markets with tapes, 127.4M prints)** and pre-registers the
complete policy grid to find the maker edge's true shape or prove it was cherry-picked.

## Fee re-verified (load-bearing; maker fee = 0)
Live signed GET `/series/KXBTC15M` → `fee_type: "quadratic"`, `fee_multiplier: 1`
— **not** `quadratic_with_maker_fees`. Maker fee 0 confirmed, so on this side
**NET == GROSS**. (No settlement fee on the standard schedule.)

## Pre-registered grid (fixed before any result was inspected)
- **side** ∈ {yes, no} — a resting ASK selling side s at price p.
- **level** p = every integer cent 2..97; pooled into **32 three-cent bands**
  (2-4, 5-7, …, 95-97) — the multiple-comparisons unit.
- **start** ∈ {15,12,10,8,6} min — order eligible to rest once tau ≤ start.
- **stop** ∈ {8,6,5,4,3,2,0} min — cancel survivors at T−stop (0 = hold to settle).
- **fill variant**: pro-rata vs displayed depth D (primary); opt/pess robustness.
- Grid = 2 × 32 × 5 × 7 = **2,240 cells** (2,048 populated with ≥1e5 contracts).

**Duality note (this single ASK sweep IS "both sides, asks AND bids").** On
Kalshi's combined book "sell YES at p" is the *same book entry* as "buy NO at 100−p".
So sweeping asks on both sides across the full 2..97c range = {asks both sides} ∪
{bids both sides}, with no double-count. Low p = harvesting an over-priced longshot;
high p = the "buy the cheap other side where the tilt might reverse" leg. The task's
"bids too" is therefore covered by the high-price cells of the opposite side.

## Honest fill model (identical mechanics to `kalshi_flb.py`, re-derived)
- **Activation** a_idx(p) = first print where side-s price < p−1 (so a sell-limit
  at p would *rest*, not cross). Fills additionally gated to tau ≤ start.
- **Queue fill**: a later taker BUY of side s at our exact cent [p, p+1) lifts our
  ask, capped by queue: pro-rata = min(S, Qtot·S/(S+D)), D=1,700 (recorder2 median).
- **Cross-through (the adverse path)**: if side-s price ever prints ≥ p+1 while the
  order rests, the full S fills regardless of queue, booked AT p. Modelling this is
  what kills the naive version. We concede every cancel race (consistent with
  `findings/cancel-overlay.md`: latency does not help).
- **Cancel** at stop drops fills with tau ≤ stop. Maker fee 0.
- P&L/contract = p − 100·won(s). Within one (market,side,level) every fill settles
  on the same won(s); crossing/S/D change only the *weighting* — and that weighting
  IS the adverse selection.

Two tables: **A** = queue-only, S/D-free, "does the bias exist" (optimistic, never
run over). **B** = crossing-aware policy sim (S=250, D=1,700 primary; S=1,000
cross-check) — realistic, drives the verdict.

## Result 1 — the realistic grid (Table B): ZERO tradeable cells
Over all 2,048 populated cells, market-clustered t on per-market total $ P&L
(0 for unfilled markets, n=6,431):

| | |
|---|---|
| cells with **t > +1.96** (positive-significant) | **0 of 2,048 (0.0%)** |
| cells with t < −1.96 (negative-significant) | 1,346 (65.7%) |
| best positive cell | `no 92-94, start15, stop6`: +1.23c/ct, +$5.0k/mo, **t=1.65** (H1 t=+0.44, H2 t=+1.87 — unstable) |
| Bonferroni (α=0.05/2048): cells passing | 1,046 — **all negative** |
| Benjamini-Hochberg FDR q=0.05: discoveries | 1,311 — **all negative** |

**Not one cell — no side, no price band, no activation window, no cancel time —
produces a positive edge that survives even the loosest multiplicity control.**
The entire discovered mass is *losing*.

## Result 2 — the prior 11-17c flagship does NOT replicate
Prior study's exact headline policy (levels 11-17c, **both** sides, S=1,000, hold to
settle after cancel), on the FULL corpus with correct per-market clustering
(`reports/k_makergrid_ladders.csv`):

| policy (S=1000) | cancel | contracts | c/ct | $/mkt | $/mo | t_clus | t_H1 | t_H2 |
|---|---|---|---|---|---|---|---|---|
| **11-17c both** (the flagship) | T−6 | 22.7M | **−0.01** | **−$0.24** | −$0.7k | **−0.01** | −0.50 | +0.49 |
| 11-17c both | T−4 | 30.3M | −0.12 | −$5.86 | −$17k | −0.26 | −0.63 | +0.26 |
| 11-17c both | hold | 43.1M | −0.35 | −$23.8 | −$68k | −0.97 | −0.97 | −0.41 |
| no 11-19c only | T−4 | 20.1M | +0.50 | +$15.6 | +$45k | +0.74 | +0.10 | +0.95 |
| yes 11-19c only | T−4 | 20.5M | −0.72 | −$22.8 | −$66k | −1.03 | −1.01 | −0.44 |
| both 2-49c (all longshots) | T−6 | 270M | −1.11 | −$467 | −$1.3M | **−3.93** | −3.67 | −1.92 |
| both 51-97c (all favorites) | hold | 418M | −0.47 | −$307 | −$885k | −2.45 | −2.14 | −1.34 |

The flagship goes from the prior **+$90/mkt, t≈2.0** to **−$0.24/mkt, t=−0.01**.

**Bootstrap (why the prior number appeared):** the per-market P&L of this policy has
std **$1,544** (crossing catastrophes; worst market −$6,020 — *exactly* the prior
study's reported min, so the fill model matches theirs). Resampling 953-market
subsamples (the prior n) from the full data:

- full-sample mean = **−$0.24/mkt**; a 953-subsample 95% band is **[−$101, +$96]/mkt**.
- P(a 953-subsample mean ≥ +$90/mkt) = **3.3%**; P(subsample t ≥ +2.0) = **3.1%**.

The prior study's +$90/t=2.0 was a ~2σ upward sampling fluctuation on 1/6.7 of the
data (its own caveat #4 flagged the tau_stop tuning; split-half H1 was never
significant). It is not a real edge.

## Result 3 — a tiny bias IS statistically detectable, but is un-harvestable
Table A (queue-only, **optimistic — assumes you are never run over**) does show
real structure:
- 13.6% of cells have t>1.96 (vs 5% null); **0 survive Bonferroni**; **14 survive
  BH-FDR q=0.05, all positive, all on the "no" side**, concentrated at **no 92-97c**
  (≡ *buying yes longshots at 3-8c*): win 92.4-95.9% vs price 92-97 → +0.18 to
  +0.67c/ct. The 11-16c longshot cells reach t≈2-2.6 individually but do not survive.
- Clear **side asymmetry**: no-longshot (8-25c) mean +1.94c/ct (t̄=1.23) vs
  yes-longshot +0.20c/ct (t̄=0.08). Yes tends to be under-priced / no over-priced
  across the tail — the prior study's "pool both sides" masked this by averaging a
  positive side with a ~zero side.

But Table A is the impossibly-favorable world (all queue fills, no cross-through).
The exact same cells in the realistic Table B are the −0.7/+5.0k-but-t=1.65 cells:
adverse selection (getting filled in full precisely when price runs through your
level) erases the ≤0.7c/ct bias. **Detectable ≠ tradeable.**

## Robustness
- **S**: primary grid S=250, ladder cross-check S=1,000 — sign and (non)significance
  identical. EV/ct is S-robust; crossing fills S regardless of size.
- **D / queue variant**: crossing fills S independent of D and of opt/pess/pro-rata,
  and crossings dominate the P&L variance (prior study, reproduced). Table A is the
  D→favorable / no-crossing upper bound and *it too* fails Bonferroni + the crossing
  test, so no depth assumption rescues the edge.
- **Time exits swept**: cancelling earlier (stop=6/8) is less-bad than holding but
  plateaus at ~0, never positive, at every band.
- **Split-half**: the flagship and the best Table-B cell are H1/H2 sign-unstable.

## Honesty / caveats
1. Crossing fills booked at p (real remainder fills ≥ p → mildly conservative) and
   we concede every cancel race (conservative). Both biases make the result *less*
   negative than reality, strengthening the DEAD.
2. Displayed depth D=1,700 from recorder2 (3h/7 markets) is still the weakest input,
   but the verdict does not depend on it (see Robustness).
3. One underlying, one venue, ~10-week window (Jun 16 – Aug 24 2026). The no-side
   tail bias in Table A may be partly a period artifact (settlement is 49.9% yes, so
   not pure drift, but a single vol regime).
4. We model our size as not moving taker behaviour (fills = observed prints).

## VERDICT: DEAD — the KXBTC15M maker edge does not exist in tradeable form.
Across 2,048 pre-registered (side × 3c-band × activation-window × cancel-time) cells
on the full 6,431-market corpus, **zero** are positive-significant under honest
crossing-aware fills, while 65.7% are significantly negative (Bonferroni and FDR
discover only losers). The prior study's flagship 11-17c ladder replicates to
**−$0.24/market (t=−0.01)** on the full data; its +$90/market, t≈2.0 was a ~3%
sampling fluctuation on a 953-market slice (confirmed by bootstrap; the $1,544/market
crossing-catastrophe variance makes ±$100/market swings routine at that n). A small
~0.2-2c/ct pricing bias in the no-longshot / cheap-yes tail is *statistically
detectable* in the impossibly-optimistic queue-only world but is annihilated by
adverse selection and survives no multiplicity correction. Findings-so-far
recommended recording live books before deploying; this result says do not — there is
no maker edge to harvest, and the earlier ALIVE was a false positive.

## Follow-ups (ranked)
1. **Retract the ALIVE in `findings/kalshi-flb-maker.md`** in the ledger: the full
   corpus overturns it. The 953-sample was too small vs the $1,544/mkt tail variance.
2. If any maker idea is revisited, the only non-negative slice was **no-longshot /
   buy-cheap-yes (≤0.7c/ct)** — but it needs a mechanism that avoids cross-through
   fills (true price-time queue priority modelling on live books), and even then the
   ceiling is sub-1c/ct, below any realistic operational cost. Low priority.
3. Same exhaustive grid on **KXBTCD/KXBTC hourly ladders** (thinner, but different
   flow) only if a specific new hypothesis motivates it — the 15M maker side is closed.

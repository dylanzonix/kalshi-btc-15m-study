# kc-surprise-drift — does the FLB longshot edge depend on HOW the price got to 11-17c?

**Date:** 2026-08-24. **Study type:** conditional-regime split of the maker
favorite-longshot edge (Wave C, angle "surprise-vs-drift conditioning").
**Code:** `research/kc_surprise_drift.py` (core regimes), `kc_surprise_drift2.py`
(contrast + continuous curve + multiplicity + economics), `kc_surprise_drift3.py`
(binary-own-move and signed-surprise robustness). **Report:**
`reports/kc_surprise_drift.csv`. Read-only over the on-disk corpus; no API calls.

## Hypothesis (from the in-play Betfair literature, kb-literature §1.3 / Angelini
et al. 2022)
A contract that reached the 11-17c band via a **sharp** recent move (surprise)
should behave differently from one that **drifted** there. Mechanism: after a
surprise the market may underreact, so the longshot is genuinely cheap and *bad*
to sell; after a slow drift the price is well-digested and *good* to sell. Wave B
established the overall band is now decaying to negative; this study asks whether
the negativity is **concentrated in one regime**, leaving the other as a live
"free filter" on an otherwise-dead strategy.

## Method
- **Maker P&L convention** (identical to `findings/DECAY-VERIFIED.md`): a taker
  buying the longshot side at price p ⇒ a resting maker SOLD it at p ⇒
  maker pnl/ct = `p − 100·[longshot side wins]`, maker fee 0. Fill-weighted by
  contracts actually lifted (achievable fills only — this uses realized prints and
  realized outcomes, so adverse selection is already baked in).
- **Universe:** every print where a taker BOUGHT the longshot side at 11-17c.
  6.94M prints / 492M contracts / 6,420 markets; after the BTC-staleness gate
  (`stale_s≤30`, valid z at all windows) 6.78M prints / 481M contracts / 6,322 mkts.
- **Surprise metric:** trailing BTC move over w∈{60,120,300}s from
  `btc_1s.parquet` (Bybit `close_ff`), scaled by trailing realized vol
  (RMS of 1-s log returns over the prior 600 s): `z_w = r_w / (σ₁·√w)`.
- **Pre-registered split (fixed before any outcome was inspected):**
  `|z|>2 = SURPRISE`, `|z|<0.5 = DRIFT`, `0.5≤|z|≤2 = MID (excluded)`.
- **Inference:** market-clustered bootstrap over tickers (B=4,000, shared
  resample indices), for every cell AND for the paired drift−surprise contrast.
- Cross-cuts: era (pre/post 2026-08-10, the decay break from DECAY-VERIFIED),
  time-to-expiry bands, continuous |z| curve, split-half, and TWO orthogonal
  classifiers (the binary's own mid-move; the *signed* surprise).
- **Multiplicity:** Benjamini-Hochberg FDR across all 48 pre-registered
  surprise/drift cells.

## Result 1 — over the FULL corpus the edge declines with |z| but is positive
**everywhere** (not the hypothesized concentration)
Core band (tte 240-900s), continuous |z60| curve, fill-weighted c/ct:

| \|z60\| bin | maker c/ct | p (mkt-clustered) | contracts |
|---|---|---|---|
| [0,0.25) | **+2.75** | 0.000 | 60M |
| [0.25,0.5) | +1.85 | 0.009 | 47M |
| [0.5,0.75) | +1.61 | 0.024 | 43M |
| [0.75,1) | +1.38 | 0.049 | 38M |
| [1,1.5) | +0.47 | 0.502 | 60M |
| [1.5,2) | +1.67 | 0.025 | 41M |
| [2,3) | +0.88 | 0.322 | 45M |
| [3,∞) | +0.87 | 0.518 | 31M |

Drift (|z60|<0.5) = **+2.35c/ct (t=3.55)**; surprise (|z60|>2) = +0.87 (t=0.99).
So over the whole panel the drift regime is genuinely better, but the surprise
regime is still **mildly positive**, not negative — the negativity is not
"concentrated in surprise" over the full sample. The decline is also **not
monotone** (dip at [1,1.5), rebound at [1.5,2)).

## Result 2 — the split is NOT robust to the lookback window (the killer)
Direct drift−surprise contrast (paired market bootstrap):

| block | w | drift | surprise | drift−surprise | p | BH |
|---|---|---|---|---|---|---|
| CORE_full | 60 | +2.35 | +0.87 | **+1.48** | 0.095 | — |
| CORE_full | 300 | +1.04 | +2.19 | **−1.15** | 0.381 | — |
| CORE_preAug10 | 60 | +2.43 | +1.82 | +0.61 | 0.503 | — |
| CORE_preAug10 | **300** | +0.70 | **+3.84** | **−3.14** | **0.017** | **survives q=0.006** |
| CORE_postAug10 | 60 | +2.10 | −2.51 | **+4.61** | 0.047 | fails |
| CORE_postAug10 | 300 | +2.15 | −3.05 | +5.20 | 0.112 | fails |

At the 60-s window drift beats surprise; at the 300-s window the sign **flips** and
in the profitable era the **surprise** regime is *significantly the best cell in
the whole study* (+3.84c/ct, survives BH). A real mechanism does not reverse sign
with the choice of lookback. This is the signature of a grid artifact, not a filter.

## Result 3 — in the dead era the point estimates DO match the hypothesis, but
nothing survives the bar
Post-Aug10 (the only era relevant to a live edge), core band, by regime:

| w | surprise | drift | mid |
|---|---|---|---|
| 60 | −2.51 (t=−1.07) | **+2.10** (t=1.38) | −1.10 |
| 120 | −2.92 (t=−1.16) | +1.06 (t=0.63) | −0.13 |
| 300 | −3.05 (t=−1.02) | +2.15 (t=1.12) | −0.40 |

The shape is exactly the free-filter prediction — surprise deeply negative, drift
still positive at all three windows. **But:** (a) no post-Aug10 cell is
individually significant (all p_boot > 0.10); (b) **no post-Aug10 cell survives
BH** across the 48-cell grid (the 9 survivors are all pre-decay drift cells plus
the wrong-signed pre-Aug10 w300 surprise cell); (c) the one raw-significant piece,
the w60 contrast (p=0.047), has a CI of [+0.06, +9.29] that barely clears zero;
(d) it rests on 13 days / ~800 markets. Split-half of the full-corpus w60 contrast
is also unstable: H1 +2.05 (p=0.065) → H2 +0.87 (p=0.545).

## Result 4 — the mechanistically-correct cut isolates a real but tiny toxic sliver
The unsigned |z| split conflates two opposite things. The **signed** surprise
(BTC z60 in the longshot's *favor* direction) is cleaner:

| regime | CORE_full | CORE_postAug10 | contracts (post) |
|---|---|---|---|
| BTC surged **toward** the longshot (favz>2) | −2.91 | **−8.14** | 0.93M (2%) |
| drift (\|z\|<0.5) | +2.35 (p=0.002) | +2.10 (p=0.168) | 24M |
| BTC surged **away** (favz<−2) | +1.12 | −2.18 | 16M |

The toxicity is concentrated where BTC just surged **toward** the longshot winning
— exactly the underreaction case the literature predicts (the longshot is about to
win more than its price). That subset is genuinely bad (−8c post-Aug10) but is only
~2% of band volume and **not significant** (p=0.20). The unsigned "surprise>2" cell
looks positive at w=300 only because it is dominated by *away*-surges (longshots
correctly cheap because BTC moved away from them). This is why the unsigned split
is window/era-unstable. A second, orthogonal classifier — the binary's **own**
mid-move over the last minute (`|Δmid|`, from candles) — reproduces the same
direction (quiet +2.40 / jump +1.40 full corpus; quiet +1.85 / jump −1.27
post-Aug10) and the same failure to reach significance in the dead era.

## Economic sizing
The drift subsample is **not** the binding constraint: |z60|<0.5 is ~29% of band
volume (~1.8M contracts/day post-Aug10) in every era — plenty of size if it worked.
The binding constraint is statistical: the drift edge in the live-relevant era is a
+2c/ct point estimate with a t of 1.4 on two weeks of data, inside a grid where the
opposite-signed cell is the one that survives multiplicity.

## VERDICT: DEAD — the surprise-vs-drift split is not a deployable free filter.
Over the full corpus the maker edge does decline with the size of the trailing BTC
move (drift +2.35c/ct vs surprise +0.87, contrast p=0.095) and the direction is
mechanistically coherent — the toxic sliver is precisely longshots into which BTC
just surged (signed favz>2: −2.9c full, −8.1c post-Aug10, ~2% of volume). BUT the
split fails every part of the pre-registered standard as a *live filter*: it is
sign-unstable across the pre-registered windows (at 300 s in the profitable era the
**surprise** regime is significantly the *best* cell, +3.84c/ct, the only
surprise cell to survive BH), split-half unstable (contrast +2.05→+0.87), and in
the post-Aug10 era where the base strategy is already dead **no regime cell
survives BH multiplicity** — the drift cells are positive point estimates (+1 to
+2c) with t≈0.6-1.4 on 13 days. There is no regime in which an otherwise-dead
strategy is revived to significance. Consistent with the campaign's conclusion:
the flagship edge was competed away, and conditioning on path does not recover it.

## Follow-ups
1. If a forward recorder ever accumulates more post-decay data, the single cell
   worth re-checking is the **signed** surge-toward-longshot sliver (favz>2) as a
   pure *cancel* trigger (don't rest / pull quotes when BTC has just surged toward
   the strike) rather than a standalone edge — it is the only mechanistically
   clean, correctly-signed effect, even though it is currently too small/noisy.
2. The pre-Aug10 w300 surprise result (+3.84c, survives BH) is the away-surge
   effect and is only interesting as the explanation for why the unsigned split is
   unreliable — not as a tradeable claim (it lives in the dead pre-decay era).

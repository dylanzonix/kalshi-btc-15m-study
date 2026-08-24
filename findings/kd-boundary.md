# kd-boundary — structural boundary effects in KXBTC15M

**Date:** 2026-08-24. **Study type:** three mechanical-seam tests, RDD / calibration /
edge-case, on the full 127.4M-print corpus. Read-only GETs already done by the corpus
build; this study only reads parquet. **Code:** `research/kd_boundary.py` (+ stage
scripts). **Report:** `reports/kd_boundary.csv`.

Honesty: gross AND net of the correct taker fee `ceil(0.07·C·P·(1−P))`; market-clustered
inference; split-half by date; placebo/multiplicity control on the strike test; a
harvestable-fill test that uses only fills that actually happened on the tape.

Three seams tested, none previously in the ledger:
**(1) tick taper** (1c mid, 0.1c below 10c / above 90c), **(2) round-number strikes**,
**(3) settlement ties + venue edge cases.**

---

## 1. Tick taper at 10c and 90c

### 1a. The spread cliff is real, mechanical, and 10x — but it is the tick rule, not an inefficiency
From candle top-of-book (`yes_bid_close`/`yes_ask_close`), median quoted spread by zone:

| zone | median spread | mean | frac sub-cent | n |
|---|---|---|---|---|
| low taper (<10c) | **0.1c** | 0.16c | 99.6% | 17,523 |
| middle (10–90c) | **1.0c** | — | 0.0% | 68,885 |
| high taper (>90c) | **0.1c** | 0.15c | 99.7% | 17,265 |

The disclosed single DLP quotes exactly **one tick** on both sides of the book
everywhere. Because the tick is 0.1c in the taper and 1.0c in the middle, the cost of
crossing the book **quintuples/decuples the instant the mid crosses 10c or 90c**: at
mid 9.9c the effective half-spread is 0.05c; at mid 10.5c (bid 10 / ask 11) it is 0.5c.
This is a genuine transaction-cost discontinuity, but it is forced by
`price_level_structure = tapered_deci_cent`, not a mispricing — there is no free spread
to capture that the DLP has left on the table.

### 1b. Whole-cent price clustering — a NEW, real, drift-robust calibration artifact (but sub-fee)
Inside the 0.1c-tick zones, prices cluster hard at whole cents: whole-cent bins carry
**1.5–3x the print count** of adjacent deci-cent bins, and contracts that trade at a
whole cent settle differently than the smooth price curve predicts. Cubic-controlled,
market-clustered OLS of settlement on price + `is_whole`:

| zone | excess win-prob at whole cents | t |
|---|---|---|
| low taper (YES longshot) | **+0.352 pp** | **2.86** |
| high taper (YES favorite) | **−0.272 pp** | **−2.60** |

Symmetric: the **longshot side is more underpriced at whole cents** on both wings
(YES-longshot wins more; YES-favorite wins less ⇒ its NO-longshot wins more).
Neighbor-matched, the excess is concentrated at 6–8c (+0.85 to +1.07c vs immediate
0.1c neighbors) and ~0 at 1–5c and 9c. This differences out the BTC bull drift because
neighbors sit at the same price on the same markets.

**Not harvestable.** Direct test on fills that actually occurred (taker-buy prints at
whole-cent longshot prices ≤10c, both sides, net of the fee):

| slice | ct | gross | **net** |
|---|---|---|---|
| whole-cent, both sides pooled (drift-neutral) | 216M | +0.246c | **−0.052c** |
| whole-cent, taker bought YES | 110M | +0.756c | +0.457c |
| whole-cent, taker bought NO | 106M | −0.282c | −0.580c |

The pooled drift-neutral net is **negative** even at the generous large-order fee limit
(the real `ceil()` fee is worse). The only positive slice (buy YES) is the pure bull
drift documented in wave B (up-favorites win, down-favorites lose) and it exactly
cancels against the NO side. No stable per-price or per-half pattern survives.

**Verdict 1: DEAD (tradeable). The spread cliff is mechanical; whole-cent clustering is
a genuine detectable calibration artifact (~0.3c, t≈2.7) but sits below the fee and is
the wrong sign to help the (already-dead) maker ladder — a maker should simply avoid
resting at whole cents in the taper.** No calibration discontinuity *at* the 10c/90c
boundary itself beyond the whole-cent 10.0/90.0 points.

---

## 2. Round-number strikes

KXBTC15M strikes are prior-period BRTI prints, so round strikes are rare: only 1.3% of
strikes fall within $5 of a $1,000 multiple, 2.5% within $10.

- **No attention/volume effect.** Round-thousand markets (within $10) have median volume
  1,415,872 vs 1,392,984 for the rest — identical (log-volume t=0.87, ns). This kills the
  behavioural premise that round strikes attract more (mispriced) flow.
- **Apparent up-rate dip is noise.** Round-thousand markets showed up-rate 43.4% vs 50.1%
  (t=−1.72, p=0.087) → an apparent −7c edge vs an early mid quoted at ~50c. But a
  **placebo test over 2,000 random phase offsets** puts the true round-thousand
  deviation (−6.56pp) at the **7.1st percentile** of arbitrary-phase slices,
  two-sided **p≈0.14**. The higher-power position-within-$1000 decile scan is flat
  (up-rate 46.0%–52.1%, no monotone resistance), so BTC shows no round-number magnet.

**Verdict 2: DEAD. No volume/attention effect, no underlying round-number resistance,
the one popped slice fails a multiplicity-corrected placebo.** The strike being random
BRTI prints leaves too few round strikes for power anyway.

---

## 3. Settlement ties and venue edge cases

- **The tie rule is a non-event.** `strike_type = greater_or_equal` gives an exact tie to
  YES, but across **6,526 markets there are ZERO exact ties** (strike and
  `expiration_value` are both 2-decimal USD; they never coincided). The rule holds 100%.
- **No near-tie bias.** Within 1bps yes-rate is 54.25% (n=553, binom p=0.025) but it is
  **non-monotone toward the boundary** (within 0.5bps 50.6%, within 0.1bps 48.8%) and
  consistent with the known mild bull drift, not the tie rule. Nothing exploitable — a
  near-tie cannot be identified ex ante and is ~50/50 at the finest resolution.
- **Edge cases all benign.** Every trading window is **exactly 900s** (no early close or
  extension, 6,534/6,534). The 6 zero-volume markets from the 2026-07-30 outage
  **settled correctly** (rule holds) — untradeable, not mis-settled. The 10 weekly
  Thursday maintenance gaps (~150 min, 06:45→09:15 UTC) simply **list no markets**;
  nothing settles across them, so there is no stale-strike or fallback-source exposure.

**Verdict 3: DEAD. The tie rule never fires, near-ties carry no exploitable asymmetry,
and every venue edge case (outage, maintenance, early close, settlement fallback)
produces untradeable-but-correct markets, not an anomaly.**

---

## VERDICT: DEAD — all three structural seams are detectable but untradeable.
The 10c/90c tick taper creates a mechanical 10x spread cliff and a real, drift-robust
whole-cent clustering artifact (+0.35pp/−0.27pp win-prob, t≈2.7–2.9), but the artifact
is ~0.3c — below the taker fee and the wrong sign for makers — and a direct fill-level
harvest test nets −0.05c drift-neutral. Round strikes show no attention, no resistance,
and fail a placebo. The settlement tie rule never triggers (0/6,526 exact ties), and all
outage/maintenance edge cases settle correctly with zero tradeable slack. Adds one new
practice note (whole-cent quotes in the taper are systematically longshot-underpriced)
and closes C2 (round strikes) as DEAD.

## Follow-ups
1. Fold the whole-cent-avoidance note into any future maker sim as a resting-price rule,
   though the maker ladder is itself DEAD.
2. The whole-cent excess is strongest at 6–8c — the same band as the dying FLB ladder;
   if the FLB is ever revisited on the 3.7x historical corpus, test whether the
   whole-cent tilt is a (small) component of the decaying psi.

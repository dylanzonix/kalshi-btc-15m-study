# k-verify-combos-structures — adversarial verification of `k-structures.md`

**Date:** 2026-08-24. **Verifier:** independent agent. **Target:** the claim that the
KXBTCD ladder is arbitrage-free to the tick and that no tradeable structural/combo/
cross-asset edge exists. **Method:** re-ran both tests in `research/k_structures.py`,
audited the schema-level claims, cross-checked crossing dates vs live-book coverage,
and characterized every crossing. Read-only throughout.

## Verdict: CONFIRMED (no tradeable edge) — with two supporting arguments overstated

There is no tradeable structural edge. The bottom line stands and is, if anything,
reinforced by my checks. But the study's framing overstates the *proof*: the
"live-book acid test" does not actually cover the regime that produced the crossings,
and one secondary argument ("zero realized bucket payoff") does not say what it is
used to say. Neither overstatement resurrects an edge — the economics are trivial
even under maximally generous assumptions — so the DEAD holds.

## What reproduced cleanly

- **Snapshot screen:** re-ran → 43 crossed curves / 89,770, 16/1,591 events, 81.4%
  exactly 1 tick, mean credit 1.91c, max 31c, realized bucket payoff 0.000. Freshness
  filter (stale≤0) leaves all 43 → not stale-carry artifacts. Matches
  `reports/k_structures_snapshot.csv` exactly.
- **Live-book test:** re-ran → **0 crossings in 1,510 depth-bearing sweeps** across 27
  events (paper says 1,492; the ~1% difference is dict-iteration nondeterminism in
  sweep grouping — immaterial). Parser logic (YES ask = 100 − best NO bid, two-sided
  filter, i<j free-spread condition) is correct; a real crossing would be found.
- **§2 blocker verified:** `ladders_markets.final_yes_bid_c/ask_c` are **100%
  degenerate for BOTH KXBTC and KXBTCD** (bid==0, ask==100 on all 292k rows — these
  are settlement snapshots with pulled quotes). `ladders_candles`/`ladder_snapshots`
  are **KXBTCD-only** (verified). So the bucket-vs-ladder quote arb genuinely cannot
  be tested offline. Honest BLOCKED, not a dodge.
- **No look-ahead:** `expiration_value` (settlement) is used only for the descriptive
  bucket-payoff column, never in trade selection. Live-book test is pure book data.
- **No multiplicity problem:** this is a structural no-arb test, not a signal search;
  the 3 freshness strata are all reported. Nothing to FDR-correct.

## Overstatement #1 (the important one): the acid test misses the crossing regime

The "live-book acid test" is presented as the decisive refutation of the phantom
crossings. It is not — its window has **zero date overlap** with the crossings:

| | dates |
|---|---|
| 43 snapshot crossings | 2026-06-23 → **2026-08-22** (28 of 43 on the 08-19/08-21 rally: 08-21 alone = 20) |
| recorder2 live-book coverage | **only 2026-08-23 and 2026-08-24** |

The live book was clean on two *calm* days that produced **no snapshot crossings to
begin with**. It therefore corroborates "book is arb-free in normal conditions" but
does **not** directly prove the 08-21 rally crossings were non-executable. The only
direct evidence on the crossing dates is the snapshot data itself (non-simultaneous
1-min candle closes) plus the structural timing argument. Those crossings remain
*book-unverified*, i.e. BLOCKED — not affirmatively proven dead. The paper's caveat #1
acknowledges the 1-day coverage but does not acknowledge the **zero-overlap with the
crossing regime**, which is the sharper point.

## Overstatement #2 (minor): "zero realized bucket payoff" proves nothing against the arb

The credit trade (buy YES(K_lo), sell YES(K_hi)) has payoff YES(K_lo)−YES(K_hi) ∈
{0,1} ≥ 0 **by construction**. A zero realized bucket payoff just means it earned the
credit and no bonus — it does *not* argue the crossing wasn't an arb. If a crossing
were real and executable you would still pocket the credit for free. The argument that
actually kills it is the structural/timing one, not the payoff column.

## Why the crossings are still not an edge (the checks that matter)

I characterized all 43 crossings:
- **100% sit on an `edge_pinned` band boundary** (low leg pinned on every one). They
  occur at the censored edge of the traded ladder, not the liquid interior. The study
  says it would "require band edges pinned for robustness" but never filters on it —
  and it turns out *all* crossings are pinned-edge artifacts anyway.
- The **31c max crossing has open_interest = 0 on the far leg** — an untraded wing
  strike with a nominal bid. Not executable at any size.
- All are **mid-life** (tte ≥ 900s), on volatile days — exactly when quotes are
  stalest/most-likely-pulled between two different strikes' minute-close prints.
- Even under a maximally generous "all 43 were real and fillable" world: **16 events
  in 68 days** (~1 per 4 days), ~1c credit (81% one-tick), at pinned wing strikes with
  dubious resting depth during rallies. That is on the order of a few dollars per
  event a handful of times — not a business, and almost certainly zero after realistic
  fills (you would be lifting an ask that has already moved in a fast tape).

So the economic verdict is unchanged: **no tradeable structural edge.** The "+0.96c/ct
net if real" figure is a correct hypothetical arithmetic (fee ≈ 0.0175c/ct/leg at
P=0.5, verified) but "if real" never fires.

## §3 combo / §4 cross-asset

Both are honestly labeled untested/blocked with no P&L claimed. §3's core capacity
blocker (combined-market volume/OI 0, empty combo books) is a live-recon observation I
could not re-verify offline, but the Fréchet-bound logic is sound and the "no resting
combo bid to sell into" gate is the right kill condition. §4 needs a data pull that
doesn't exist on disk. No overreach in either; nothing to confirm or refute.

## Bottom line for the owner

No false ALIVE anywhere in this study — the risk the mission cares about is absent.
The KXBTCD ladder is arbitrage-free in practice; the handful of snapshot crossings are
pinned-edge / thin-wing / candle-close-timing artifacts with trivial and almost
certainly unfillable economics. Two supporting arguments are stated more strongly than
the evidence warrants (the acid test doesn't cover the crossing regime; the
bucket-payoff column is a non-argument), so the precise status of §1 is "arb-free in
the liquid interior and on all live-book days; crossings confined to pinned band edges
and never proven executable" rather than "proven dead in the book on the crossing
dates." The distinction changes the certainty language, not the trade decision.

**VERDICT: CONFIRMED — no tradeable structural/combo/cross-asset edge; DEAD/BLOCKED
stands, with the acid-test framing corrected (zero overlap with the crossing regime)
and the crossings shown to be 100% pinned-edge artifacts.**

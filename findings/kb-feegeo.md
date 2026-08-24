# kb-feegeo — attacking the Kalshi taker fee itself: the geometry of `0.07·C·P·(1−P)`

**Date:** 2026-08-24. **Code:** `research/kb_feegeo.py` (subcommands `tapecal | feemap |
quotecal | model | tick | wingtaker | deepwing | multileg | mirror | favgrid | final | all`).
**Report:** `reports/kb_feegeo.csv` — 2,368 rows, 29 sections, long format.
**Data:** `data/kalshi_corpus/` only (markets/candles/trades/ladder_snapshots/btc_1s),
plus 8 complete hours of `data/kalshi-fine/` books read-only for one depth number.
**Zero Kalshi API calls.** Two non-API doc fetches (`docs.kalshi.com`, `help.kalshi.com`).
No orders, no trading — simulation and measurement only.

Follows up `findings/kalshi-backtest.md` (taker DEAD), `findings/kalshi-flb-maker.md`
(maker ALIVE), `findings/k-basis.md` (settlement calibration), `findings/cancel-overlay.md`.

## Hypothesis

The taker fee `ceil(0.07·C·P·(1−P))` is a parabola: ~1.75c/contract at 50c, ~0.33c at
5c/95c, ~0.007c at 0.1c/99.9c. Maker fee is 0. The fee is what killed every taker result
in this series. So: (1) map the curvature exactly in every normalisation that matters;
(2) re-run the dead taker policies **restricted to the low-fee wings** with the
averaging-aware fair value from k-basis; (3) quantify the joint effect of the 0.1c tick
taper below 10c / above 90c with the cheaper fee there; (4) test whether any multi-leg
structure buys an ATM exposure at wing fees.

---

## Result 0 — the fee mechanics this campaign has been assuming are WRONG (correction)

`docs.kalshi.com/getting_started/fee_rounding` (fetched 2026-08-24) states the rounding
explicitly. Two things every prior study here got wrong:

| | assumed by `kalshi-backtest.md` / corpus README | venue documentation |
|---|---|---|
| trade-fee rounding | **up to the next whole cent** | **up to the next $0.0001 (centi-cent)**, "per order across all fills" |
| balance rounding | not modelled | balance change floored to member precision ($0.01 non-direct); shortfall accumulates **per order** and rebates a whole cent once it exceeds $0.01 |

Consequences:

- A 1-contract order at 0.1c pays **0.01c**, not 1c. The whole-cent assumption
  overstates the fee on a 1-contract deep-wing order by **143×**.
- Because the accumulator is per order, the *un-rebated* balance residue is ≤ $0.0099
  per **order** (expect ~0.5c), independent of size. This — not the fee grain — is the
  binding small-order tax.
- Everything downstream in this study uses the un-ceiled formula, which is now within
  0.01c of the truth (it was within 1c before). `kalshi-backtest.md` caveat 5
  ("per-order ceil adds ≤1c") should be replaced by "≤0.01c of fee grain plus ≤1c of
  per-order balance residue that mostly rebates".

## Result 1 — the map: one parabola, three completely different pictures

`reports/kb_feegeo.csv` section `feemap`. Fee per contract is symmetric in P; fee as a
share of the **capital you must post** is *not* — it is exactly `7%·(1−P)`, monotone
decreasing. The two wings are not equivalent.

| price | fee c/ct | fee, bps of $1 notional | fee, **bps of capital at risk** | tick (15M) | fee/tick | breakeven edge (fee+½ tick) | breakeven as % of price |
|---|---|---|---|---|---|---|---|
| 0.1c | 0.0070 | 0.70 | **699** | 0.1c | 0.07 | 0.057c | **57.0 %** |
| 1c | 0.069 | 6.9 | **693** | 0.1c | 0.69 | 0.119c | 11.9 % |
| 5c | 0.333 | 33 | **665** | 0.1c | 3.3 | 0.383c | 7.7 % |
| 9.9c | 0.624 | 62 | 631 | 0.1c | 6.2 | 0.674c | 6.8 % |
| **10c** | 0.630 | 63 | 630 | **1c** | 0.63 | **1.130c** | **11.3 %** |
| 50c | 1.750 | 175 | 350 | 1c | 1.75 | 2.250c | 4.5 % |
| 90c | 0.630 | 63 | 70 | 1c | 0.63 | 1.130c | 1.26 % |
| **90.1c** | 0.624 | 62 | 69 | **0.1c** | 6.2 | **0.674c** | **0.75 %** |
| 95c | 0.333 | 33 | 35 | 0.1c | 3.3 | 0.383c | 0.40 % |
| 99.9c | 0.0070 | 0.70 | **0.7** | 0.1c | 0.07 | 0.057c | **0.057 %** |

Three facts that follow:

1. **"The wings are 5× cheaper" is only true per contract.** Per dollar of capital
   posted, the deep longshot is the single most expensive place on the board (699 bps)
   and the deep favourite the cheapest (0.7 bps) — a **1,000× spread**, monotone, no
   parabola at all.
2. **Where the fee is smaller than one tick:** `p < 1.43c` or `10c ≤ p ≤ 16.9c` (and
   mirrors) on the 15-minute series; `p < 7.8c` or `p > 92.2c` on the 1c-tick hourly
   ladder. **Where the fee is smaller than *half* a tick** — the threshold for
   harvesting a half-tick structural mispricing — only `p < 0.72c` / `p > 99.28c` (15M)
   and `p < 7.8c` / `p > 92.2c` (hourly).
3. **Exiting early costs the fee twice.** Round-trip breakeven `2·fee + tick` is 4.5c at
   50c, 0.77c at 5c, 0.16c at 99c. Hold-to-settlement is not a modelling convenience in
   this venue, it is forced by the fee schedule.

## Result 2 — who actually pays it (9.5 billion contracts of KXBTC15M tape)

Section `fee_burden`. Applying the formula to every one of the 127.4 M prints:

| zone | share of volume | share of fees | avg fee c/contract |
|---|---|---|---|
| wings (<10c or ≥90c) | **32.7 %** | **7.1 %** | 0.226 |
| middle (10–90c) | 67.3 % | 92.9 % | 1.435 |
| **total, 69 days** | 9.50e9 contracts | **$98.8 M** | 1.040 |

Kalshi collects roughly **1.04 % of traded notional** on this one series (~$1.4 M/day).
The wings carry a third of the flow at a sixth of the rate.

## Result 3 — realized taker P&L by traded price: the fee *is* the whole story

Section `tape_px`. Every print, priced at what the **aggressor** paid, market-clustered
and day-clustered. Maker P&L is exactly the negative of taker gross (maker fee 0).

| taker paid | contracts | win rate | **gross edge (pp)** | fee c | **net c** | t (mkt) | t (day) |
|---|---|---|---|---|---|---|---|
| 0.1c | 273 M | 0.070 % | −0.030 | 0.007 | −0.037 | −0.5 | −0.5 |
| 1–1.5c | 203 M | 0.96 % | −0.142 | 0.076 | −0.218 | −1.4 | −1.4 |
| 5–7c | 212 M | 5.68 % | −0.198 | 0.387 | −0.585 | −1.6 | −1.6 |
| 13–17c | 281 M | 13.5 % | **−0.997** | 0.868 | −1.864 | −3.6 | −3.4 |
| 40–50c | 1,039 M | 43.9 % | −0.668 | 1.724 | −2.392 | −8.4 | −7.6 |
| 83–87c | 241 M | 85.0 % | **+0.432** | 0.915 | −0.483 | −1.0 | −1.0 |
| 95–96.5c | 163 M | 95.4 % | −0.272 | 0.290 | −0.562 | −1.7 | −1.7 |
| 99.65–99.85c | 72 M | 99.81 % | +0.050 | 0.017 | +0.033 | +0.6 | +0.7 |
| 99.85–100c | 154 M | 99.947 % | +0.047 | 0.007 | **+0.040** | +1.8 | +1.9 |

The gross taker edge never exceeds ±1.0 pp anywhere on the price axis — real fills are
close to fair — and **net is negative in 28 of 30 buckets, tracking the fee parabola
almost exactly.** The only non-negative corner is the last 0.15c of the favourite wing,
where the fee has essentially vanished (0.007c). That is the fee geometry in one table.

Directional structure worth naming: takers who buy the **longshot** side lose gross
(−0.6 to −1.0 pp at 13–50c); takers who buy the **favourite** side win gross (+0.32 to
+0.43 pp at 50–87c). The classic favourite-longshot bias, measured on real fills. The
fee is 1.0–1.7c there and the gross edge is 0.4c, so it is unharvestable by takers.

## Result 4 — why the wings do NOT rescue the taker: the edge shrinks as fast as the fee

This is the core kill. Section `moat`. On the **same quote panel**, for the same
market-minutes, compare the maker who sells the longshot at the quoted ask (fee 0) with
the taker who takes the identical economic position by lifting the favourite (pays the
spread and the fee). The difference is exactly `fee + spread` — the "moat" that must be
crossed before a mispricing is arbitrageable.

| longshot ask | spread | maker gross c (t) | taker gross c | fee c | **moat = fee+spread** | **maker edge / moat** | taker net c (t) |
|---|---|---|---|---|---|---|---|
| 3–9c | 0.21 | +0.216 (0.42) | +0.003 | 0.362 | **0.575** | 0.375 | −0.360 (−0.70) |
| 11–17c | 1.04 | +1.169 (1.50) | +0.128 | 0.790 | **1.830** | **0.638** | −0.662 (−0.85) |
| 18–25c | 1.04 | +0.925 (1.05) | −0.114 | 1.137 | 2.177 | 0.425 | −1.252 (−1.41) |
| 30–45c | 1.04 | +1.499 (1.83) | +0.457 | 1.613 | 2.655 | 0.565 | −1.156 (−1.41) |
| 45–55c | 1.04 | +0.649 (0.74) | −0.390 | 1.742 | 2.781 | 0.233 | −2.132 (−2.42) |

**The moat falls 4.8× from ATM to the 3–9c wing (2.78c → 0.58c) — and the mispricing
falls with it (1.17c → 0.22c).** The ratio never exceeds 0.64. There is no price on the
board where the market's error is larger than the cost of correcting it, which is why
the taker net column is negative everywhere and why the flagship harvest is maker-only.
It also explains the apparent tension with `kalshi-flb-maker.md`'s +3.01c: that number
is fill-weighted and tau-restricted; the quote-conditioned, all-tau maker edge on the
same band is +1.17c, comfortably inside its own 1.83c moat — an equilibrium, not an
anomaly.

## Result 5 — model-vs-quote, better fair value, wing-restricted: still dead

Rebuilt `kalshi-backtest.md`'s policy on k-basis-grade inputs: the **published**
`floor_strike` leg, a 60-second Bybit average from `btc_1s.parquet` as the spot proxy
(σ_d = 0.74 bps, ~1.8 pp ATM probability error vs the 3.5 pp the original used),
τ_eff = τ − 2/3 for the averaging mechanic, EWMA halflife and vol multiplier fitted on
the **train half only** over a pre-registered 6×10 grid.

- Fit picked halflife 0.5 h, k = 0.8. **Brier: model 0.15383 train / 0.15896 test vs
  market mid 0.15322 / 0.15558.** The better proxy roughly halves the model's deficit to
  the market (0.0056 → 0.0034 pooled) but does **not** close it. The market still wins at
  every horizon.
- Policy grid: margin {1,2,3,5,8,12}c × zone {ALL, ATM, WING(<10 or >90), DEEPWING(<3 or
  >97)} × delay {0,1}, one position per market, train/test split. Section `policy`.
  Test-half net: ALL −1.93 to +0.75c; ATM −1.96 to +0.80c; **WING −0.82 to +0.43c, negative
  at every margin at delay 0 and delay 1**; DEEPWING +0.21 to +7.9c but n = 20–195 markets
  carried by 9–16 winning lottery tickets, and delay 1 removes ~40 % of it (the quote
  catches the model within a minute).
- **Benjamini–Hochberg over all 48 test-half cells: 0 survive at q = 0.05. 0 survive
  Bonferroni. Best p = 0.030.**

The wings do not revive the model policy.

## Result 6 — the tick taper: a razor-sharp discontinuity, and a real sweet spot

Section `tick_spread`. KXBTC15M is `tapered_deci_cent` (0.1c ticks below 10c / above
90c); KXBTCD hourly is `linear_cent` (1c everywhere) on the **same underlying, the same
BRTI print and the same fee schedule** — a clean natural experiment.

| KXBTC15M mid | mean spread | frac quotes off the whole-cent grid | breakeven edge |
|---|---|---|---|
| 8.5–9.5c | **0.218c** | 90.0 % | 0.622c |
| 9.5–10.5c | 0.306c | 58.4 % | 0.670c |
| **10.5–11.5c** | **1.042c** | **0.0 %** | **1.159c** |
| 88.5–89.5c | 1.067c | 0.2 % | 1.211c |
| 89.5–90.5c | 0.731c | 39.1 % | 1.144c |
| **90.5–91.5c** | **0.209c** | 85.7 % | **0.624c** |

The spread jumps **4.8×** across a 1c change in price, and the fraction of quotes on the
0.1c sub-grid goes 86–90 % → 0 %. The market uses the finer grid wherever it exists.
KXBTCD, with no taper, sits at a 1.00c median spread across the entire price range.

**Where is directional exposure actually cheapest?** Cost per unit of delta =
`(fee + ½ spread) / (∂p/∂σ)`, using observed spreads (section `delta_cost_emp`; the
minimum-tick theoretical version is `delta_cost`):

| mid | |z| (σ) | fee/delta | spread/delta | **total/delta** |
|---|---|---|---|---|
| 50c | 0.0 | 0.0438 | 0.0131 | **0.0569** |
| 15.5c | 1.01 | 0.0385 | 0.0218 | 0.0603 |
| 10.5c | 1.25 | 0.0362 | 0.0286 | 0.0648 (worst) |
| 8.5c | 1.34 | 0.0353 | 0.0067 | 0.0420 |
| **93.0c** | **1.47** | 0.0339 | 0.0072 | **0.0412 (best)** |
| 98.0c | 2.06 | 0.0283 | 0.0186 | 0.0469 |
| 99.85c | 2.97 | 0.0215 | 0.1025 | 0.1240 |

The fee term alone is monotone decreasing in |z| (0.0438 → 0.0215) exactly as the
concavity predicts; the spread term is what creates the U, and the taper collapses it
10× at the boundary. Net: **buying directional exposure at 5–9c or 91–95c costs 27 %
less per unit of delta than ATM, and the sweet spot exists only because of the taper** —
under a uniform 1c tick the cost curve is monotone increasing away from ATM
(0.0564 → 0.0723 at 1.5σ → 0.121 at 2σ), i.e. **KXBTCD has no wing sweet spot at all.**

## Result 7 — multi-leg: the fee is super-additive, so decomposition can never be cheaper

For a binary, `p(1−p) = Var(payoff)`, so the fee is `0.07 × C × Var`. For a portfolio the
venue charges `0.07 · Σ|c_i|·Var(leg_i)` — **gross leg variance, never net portfolio
variance.** Decompose one digital worth P into disjoint ladder buckets with probabilities
`q_j` summing to P:

> `fee_repl − fee_direct = 0.07·(P² − Σ q_j²) ≥ 0`, with equality only when one bucket
> carries all the probability. **Replication is never cheaper. Ever.**

Numerically (section `multileg_decomp`, `multileg_2leg`):

| target P | direct fee | 2 legs | 5 legs | 20 legs | + extra half-spreads (1c ticks) |
|---|---|---|---|---|---|
| 0.50 | 1.750c | 2.625c (1.50×) | 3.150c (1.80×) | 3.413c (1.95×) | +9.5c at 20 legs |
| 0.90 | 0.630c | 3.465c (5.50×) | 5.166c (8.20×) | 6.017c (9.55×) | +9.5c at 20 legs |

The best possible 2-leg replication of any digital has fee ratio exactly **1.000**,
attained only in the degenerate corner where the second leg is worthless. So the
"synthesize an ATM position from two wing positions" idea is **exactly backwards**: it
costs up to 2× the fee for an ATM target and up to 9.8× for a favourite, plus n−1 extra
spreads. Empirically on the real KXBTCD ladder (section `multileg_ladder`, 130k
two-sided strike pairs), a 2-leg vertical spread costs **1.36× to 5.29× the fee** of the
single instrument with the same payoff, plus ~1.06c of extra half-spreads; total cost is
152 % of the bucket's own price for sub-1c buckets and 21 % for 12–20c buckets.

Corollary that kills a whole family of ideas pre-emptively: the venue-guaranteed
`KXBTC bucket [A,B] ≡ KXBTCD(A) − KXBTCD(B)` identity cannot be arbitraged. The 3-leg
fee alone is 1.9–4.3c plus ~1.5c of spreads — **29 % to 256 % of the bucket's price**
(section `multileg_xseries`). And more generally: **the fee schedule taxes gross
variance, so it is maximally hostile to spread/relative-value structures and maximally
friendly to a single outright deep-wing contract.**

## Result 8 — minimum efficient order size (the wing discount is only available at size)

Section `ordersize`, using the corrected rounding. The fee grain (0.01c) is nearly
irrelevant; the binding tax is the ~0.5c expected un-rebated balance residue **per order**:

| price | fee c/ct | contracts for grain ≤5 % of fee | **contracts for balance residue ≤10 % of fee** | fee for a 1-contract order (real / old assumption) |
|---|---|---|---|---|
| 0.1c / 99.9c | 0.0070 | 29 | **716** | 0.01c / 1.00c (143×) |
| 1c / 99c | 0.0693 | 3 | **73** | 0.07c / 1.00c (14.4×) |
| 5c / 95c | 0.3325 | 1 | **16** | 0.34c / 1.00c (3.0×) |
| 50c | 1.7500 | 1 | **3** | 1.76c / 2.00c (1.1×) |

Minimum efficient size scales as `1/(p(1−p))` — **~250× larger in the deep wing than
ATM**. A strategy that trades small clips forfeits the wing fee discount entirely.

## Result 9 — the wings' only positive cells, and why they are not a finding

**(a) The whole buy-the-favourite grid, both directions pooled so BTC's drift cancels**
(section `fav_grid`, 9 longshot-price bands × 6 tau bands = 50 cells, split halves, plus
an ATM-fee counterfactual). 37/50 cells are gross-positive (the FLB is pervasive); **the
fee flips 20 of those 37 to net-negative.** Top of the grid:

| longshot band | tau | n / mkts | favourite px | gross c | fee c | net c | t | H1 / H2 net | net if fee were ATM |
|---|---|---|---|---|---|---|---|---|---|
| 6–9c | 4–6 min | 1,884 / 1,603 | 92.8c | +2.14 | 0.47 | **+1.68** | **3.06** | +1.17 / +2.19 | +0.39 |
| 13–17c | 9–12 min | 1,625 / 1,257 | 86.5c | +3.13 | 0.82 | **+2.31** | **2.57** | +1.54 / +3.09 | +1.38 |
| 13–17c | 6–9 min | 2,424 / 1,915 | 86.6c | +2.12 | 0.81 | +1.31 | 1.69 | +1.29 / +1.33 | +0.37 |
| 6–9c | 6–9 min | 2,105 / 1,614 | 92.8c | +1.49 | 0.47 | +1.03 | 1.65 | +1.23 / +0.80 | −0.26 |

**BH over the 50 cells: 0 survive at q = 0.05 (top cell p = 0.0011 vs threshold 0.0010).
Bonferroni: 0.** The top cell misses by a hair. It is the right cell for the hypothesis —
92.8c is in the 0.1c-tick zone, so the taker pays a 0.47c fee and a 0.21c spread instead
of 1.75c and 1.04c; **the joint tick+fee saving is ~1.70c/contract, which is the entire
difference between that cell being +1.68c and being zero.** But it is one cell out of 50,
its tau band was not pre-registered, and the phenomenon it rests on (favourite-longshot
bias) is already banked as a maker edge in `kalshi-flb-maker.md`.

**(b) The deep-favourite / minimum-tick-longshot corner.** The cheapest lottery ticket a
tick grid allows is systematically overpriced by a fraction of a tick — measured in both
series, in both directions, so it is not drift:

| | KXBTC15M (0.1c tick) | KXBTCD hourly (1c tick) |
|---|---|---|
| buy the cheapest side **at its own ask** | ask ≤ 0.5c: net **−0.128c** (yes) / **−0.175c** (no), boot CI excludes 0 on the no side | ask ≤ 2c: net **−1.08c** (yes) / **−1.56c** (no), both CIs entirely negative |
| buy the favourite at the ask, **drift-neutral basket** | ≥99.5c: **+0.061c**, boot CI [−0.064, +0.163], p(≤0)=0.15 | ≥99c: **+0.035c**, boot CI [−0.46, +0.45], p(≤0)=0.42 |

The 1c-tick ladder's deep longshot is worth ~0.9c and quoted 1c bid / 2c ask; the 0.1c
ladder's is worth ~0.07c and quoted at 0.1c. Taking the other side captures ≈ half the
residual, and the fee (0.007–0.069c) is genuinely negligible there — but so is the
residual. **Neither drift-neutral basket is distinguishable from zero.** The raw KXBTCD
"+0.53c at 99c" that first appeared is 3/4 BTC's uptrend over the sample (deep-ITM YES
+0.44c vs deep-ITM NO −0.10c) plus the corpus's settlement-defined ±$1,500 strike band,
which drops the safest favourites; the causal `cum_volume > 0` universe halves it again.

Capacity, for the record, from 8 complete hours of `data/kalshi-fine/` books (32 markets,
4,599 snapshots): conditional on the favourite's ask being ≥ 99.5c (1.6 % of snapshots),
median depth **at** that ask is ~127,000 contracts. The state is deep but rare, and the
point estimate × depth has a bootstrap CI that spans ±$1M/yr. Not investable.

---

## Honesty / caveats

1. **No proxy label noise anywhere in Results 1–4, 6, 7, 9.** Every outcome is Kalshi's
   own `expiration_value`/`result`. k-basis's 2 % proxy-error floor applies only to
   Result 5's moneyness input.
2. Quote-based taker EV assumes the candle-close quote is fillable at that instant for
   the size you want. Candles carry no depth. The delay-1 variant (fill at the next
   minute's quote) bounds it from the conservative side and is reported everywhere; it
   makes the model policy strictly worse and leaves the fav_grid conclusions unchanged.
3. **Forking paths, stated:** the model grid (Result 5) and the fav_grid (Result 9a) were
   pre-registered and are reported whole with BH and Bonferroni. The tau refinement
   *within* the FLB band that produces the 9–12 min cell was chosen after inspection —
   that is why the whole 50-cell grid is reported and why the cell is called a near-miss,
   not a result. The `symmetric`/`antisymmetric` split (Result 9b) was added after
   diagnosing that the raw KXBTCD favourite result was directional.
4. **Rare-event statistics.** Deep-wing cells are decided by 2–16 losing markets/events.
   Cluster-robust t-stats are meaningless there (they reach |t| > 10 mechanically), so
   every deep-wing number is reported with an exact binomial loss-rate CI and a 2,000-draw
   cluster bootstrap instead. The absurd t-values that survive in `reports/kb_feegeo.csv`
   for those rows are an artefact and must not be quoted.
5. KXBTCD ladder work uses the 352 complete events currently in `ladder_snapshots.parquet`
   (an unbiased fixed-seed random 22 % of 1,593), two-sided cells only, stale ≤ 60–600 s,
   and — where it matters — the causal `cum_volume > 0` universe. The `±$1,500`
   settlement-defined band is a look-ahead selection on the corpus's strike universe and
   is quantified in Result 9b rather than assumed away.
6. Fee formula verified as `fee_type: quadratic, fee_multiplier: 1` on both series by
   `kalshi-flb-maker.md`; the rounding is now venue-documented (Result 0). The
   **coefficient** 0.07 itself remains from the published schedule, not from a fill
   receipt — nobody here has an account.
7. 69 days, one underlying, one venue, one vol regime (BTC $58k–$79k, trending up ~36 %
   over the sample — which is exactly why every deep-wing result is reported
   drift-neutral).
8. The live-book depth number is 8 hours of one day, 32 markets — the same weakness
   `kalshi-flb-maker.md` flags for its own depth input.

## VERDICT: DEAD (for P&L) — the fee geometry is real, large, and exactly quantified, but it revives nothing: the moat (fee + spread) falls 4.8× from ATM to the 3–9c wing and the market's mispricing falls with it, so maker-edge/moat never exceeds 0.64 anywhere on the price axis; the taker's realized net is negative in 28 of 30 price buckets across 9.5e9 contracts, the wing-restricted model policy is negative at every margin out of sample (0 of 48 cells survive BH), and 0 of 50 cells in the buy-the-favourite grid survive multiplicity correction (top cell p=0.0011 vs threshold 0.0010). Multi-leg fee reduction is impossible by construction — the fee is 0.07×Var(payoff), concave, hence strictly super-additive under decomposition, so replication costs 1.0–9.8× the direct fee and the KXBTC/KXBTCD bucket identity cannot be arbitraged at 29–256 % of the bucket price. Three things the campaign should adopt regardless: the trade fee rounds up to a **centi-cent**, not a cent (prior studies overstate small-order fees up to 143×); the binding small-order tax is instead a ~0.5c per-**order** balance residue, making minimum efficient size scale as 1/(p(1−p)) and ~250× larger in the deep wing than ATM; and the 0.1c tick taper — not the fee — creates a genuine 27 %-cheaper corner for directional exposure at 5–9c / 91–95c that does not exist on the 1c-tick hourly ladder.

## Follow-ups (ranked)

1. **Pre-register and re-test the one near-miss cell forward.** Buy the favourite side
   (≈92–93c, i.e. longshot quoted 6–9c) with 4–6 minutes left: +1.68c/ct, t=3.06, both
   halves positive (+1.17 / +2.19), p=0.0011 against a BH threshold of 0.0010. Fee 0.47c
   and spread 0.21c because it sits in the 0.1c-tick zone; the same gross edge nets +0.39c
   at an ATM fee and ≈0 once the ATM spread is added. It needs a clean out-of-sample
   window (the corpus rolls forward daily) and a depth measurement at 91–95c from
   `data/kalshi-fine/`, not a re-slice of this sample.
2. **Hand Result 4's moat table to the flagship maker study as a risk model.** The
   flagship's edge sits at 0.64 of its moat — the highest ratio on the board, which is
   *why* 11–17c is the right band. It also implies a hard ceiling: if Kalshi ever tapers
   ticks into 10–90c, or cuts the fee multiplier, the moat at 11–17c drops from 1.83c
   toward ~0.8c and the edge compresses with it. `/series/fee_changes` and
   `price_level_structure` are both worth monitoring, not just the maker-fee flag.
3. **Cross-venue fee geometry.** Deribit charges roughly min(0.03 % of underlying,
   12.5 % of option premium) — flat in moneyness — while Kalshi's is a parabola in
   probability. That implies a clean division of labour: ATM views belong on Deribit,
   deep-wing views on Kalshi. Price the same digital on both (the `recorder2` chain
   snapshots exist) and measure the fee-adjusted cross-venue edge directly.
4. **Same test on the sibling ladders** (`KXETHD`, `KXSOLD`, `KXXRPD`, `KXDOGED`, and the
   `…15M` series). If the tick-taper sweet spot and the minimum-tick-longshot overpricing
   reproduce there, that is a genuine out-of-sample replication of a *structural* result;
   the census in `reports/k_ladders_series.csv` lists them and the fee schedule is shared.
5. **Finish the `KXBTC` bucket-series candle pull** so the cross-series no-arb identity can
   be tested on quotes rather than only bounded by the fee arithmetic in Result 7. The
   arithmetic says it is hopeless, which is exactly why measuring the residual is cheap
   insurance — a violation larger than 5c on a 5c bucket would be a venue bug worth knowing.
6. **Re-derive `kalshi-flb-maker.md`'s Kelly bankroll with the corrected fee rounding.**
   Its ladder is maker-side so the trade fee is 0, but any taker leg (cancel-and-cross,
   early exit, hedging) it might add is now 100× cheaper to model at small size than the
   whole-cent assumption implied.

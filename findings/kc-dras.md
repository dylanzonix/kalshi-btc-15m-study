# kc-dras — the DR-AS `s²·√V` cancel-trigger family (third family, book-only)

**Date:** 2026-08-24. **Study type:** predictive regression + pre-registered
cancel-overlay sweep + toxicity-gate concentration test. **Code:**
`research/kc_dras.py` (`fit` and `cancel` subcommands; read-only on all
corpus/other-study files; **zero API calls** — pure offline analysis of on-disk
parquets). **Reports:** `reports/kc_dras_fit.csv`, `reports/kc_dras_cancel.csv`.

## Hypothesis (from wave B / arXiv 2607.08199)

"Volatility in Prediction Markets: A Structural Approach" fits **880k hourly**
Kalshi observations to a two-channel conditional variance

    h² = p(1−p)/τ  +  K·ν(V)·s²/4

a Wright-Fisher **deadline-resolution (DR)** term plus a Glosten-Milgrom
**adverse-selection / order-flow (AS)** term in quoted spread `s` and activity
`ν(V) ≈ √V`, and reports that the AS channel — **`s²·√V`** — predicts jumps
*independently of the deadline clock*. `findings/cancel-overlay.md` killed two
cancel-trigger families for the flagship maker ladder (spot-move: 60 cells all
negative even at 0 latency; moneyness: +$3.6/mkt, t=0.17). This is the third,
orthogonal family: it needs **no spot feed, no external data, no latency** —
only the market's own book (`candles.parquet`) and tape (`trades.parquet`),
which we hold in full for **6,480 markets / 90,714 market-minutes**.

Four questions, pre-registered: (1) does the functional form replicate on 15-min
crypto? (2) as a cancel trigger on the maker ladder, evaluated exactly as
cancel-overlay did? (3) as a standalone toxicity gate for a two-sided LIP
quoter? (4) all cells, multiplicity-corrected, split-half stable?

---

## Part 1 — the functional form does NOT replicate as an incremental predictor

Panel: one row per (market, minute t), regressors measured **at t**, target =
realized **next-minute** mid jump `J = mid_{t+1} − mid_t` (cents). Look-ahead
free. Predictive regression of `J²`, standardized betas, **market-clustered**
(by ticker) t-stats.

| spec | AS `s²√V` β_std | t | model R² |
|---|---|---|---|
| M1 `J² ~ DR` | — | — | **0.1918** |
| M2 `J² ~ DR + s²√V` | −0.001 | −0.10 | 0.1918 (**ΔR²=+0.0000**) |
| M4 `J² ~ DR + √V` | (√V) +0.015, t=3.9 | | 0.1920 |
| M3 `J² ~ DR + √V + s²` | (s²) −0.008, t=−0.84 | | 0.1921 |

- **The deadline term `p(1−p)/τ` dominates** (β_std 0.44, t=56, R²=0.19). The
  binary's own price variance is governed by moneyness × time-to-expiry — a
  mechanical fact, not an edge.
- **`s²·√V` adds exactly zero incremental R²** after the DR term (t=−0.10). The
  paper's headline order-flow term does not replicate on this instrument in the
  natural predictive spec. Lookback L∈{1,2,3}min: AS t = −0.10 / −0.29 / −0.31.
- Decomposed, **spread² carries the *wrong* sign** — wider spread predicts
  *smaller* jumps (t=−0.84 to −2.92 across specs). The paper's mechanism needs
  wide spread to signal adverse selection / impending jumps; here wide spread =
  tapered-tick pinned wings = *quiet*.

**The one thing that is real but useless.** Under flexible τ fixed-effects +
`p(1−p)` control, targeting `|J|` (less tail-dominated than `J²`), the AS term
*is* a small, split-half-stable positive predictor: β_std ≈ +0.066, **t=+5.5**
(H1 t=4.27 / H2 t=5.27). So the signal is **detectable**. But (a) its
incremental R² over the deadline+moneyness structure is ≈0, and (b) as a
*ranker* it is dominated by trivial alternatives — mean within-τ-bin Spearman vs
`|J|`:

| ranker | Spearman |
|---|---|
| moneyness `p(1−p)/τ` | **0.529** |
| spread² alone | 0.404 |
| **`s²·√V`** | 0.366 |
| √V / linear V | 0.125 |

Moneyness — which the maker already knows for free — out-ranks `s²·√V`, and even
spread-squared alone beats it. **Detectable ≠ useful.**

---

## Part 2 — cancel rule on the maker ladder: dead in all 48 cells

Identical fill model, depth input, levels and S to `cancel-overlay.md` (11-17c
both sides, S=1000/level, pro-rata vs the FLB study's per-level median depth,
full fill on any cross-through, base window unchanged to T-4). Instead of the
hard T-4 cutoff, rest past T-4 and pull the threatened side when `s²·√V` exceeds
its cross-market quantile at a monitoring boundary. **Pre-registered grid** (48
cells): side-rule {both, toward} × quantile {.50,.70,.80,.90} × lookback
{1,2,3}min × latency {0,5}s. Reported vs **$0** (the hard cutoff), so directly
comparable to the two dead families.

Full-corpus context (6,430 markets, not the volatile-biased 211 subset
cancel-overlay used): base ladder (hard T-4) **−$5.9/mkt, t=−0.26**; resting to
expiry with NO gate **−$17.8/mkt, t=−1.34** (the T-4 cutoff is protective, as
established). The base number's collapse from flb-maker's +$64 is itself the
wave-B decay showing on the full sample.

| statistic | value |
|---|---|
| cells with **positive** extension P&L | **0 / 48** |
| cells surviving **Benjamini-Hochberg q<0.05** | **0 / 48** |
| best cell | **−$8.0/mkt**, t=−0.97, BH q=0.35 (both, q.80, L2, lat5) |
| worst cell | −$27.0/mkt, t=−2.37 (toward, q.70, L1, lat0) |
| split-half of best cell | H1 −$5.6 (t=−0.45), H2 −$10.5 (t=−0.95) |

The only cells with |t|>2 are significantly **negative** (both, q.50: t=−2.5 to
−2.8 — a gate that fires on the top 50% just cancels a lot and loses). Every
cell shows **avoided-loss ≈ forgone-winners** (e.g. $230 vs $222/mkt) — the
exact signature of the two dead families: the trigger cannot separate the
winners from the losers, so it gives back everything it saves. Latency is flat
(0s vs 5s moves cells <$2/mkt), reconfirming no co-location value.

---

## Part 3 — LIP toxicity gate: barely above random, dominated by moneyness

The cross-application wave B flagged as possibly more valuable: a two-sided LIP
quoter (paid to rest size on KXGOLD15M/KXWTI15M/KXSILVER15M) whose main cost is
adverse selection. Model a resting two-sided quote's adverse-selection cost per
minute as `|next jump|`; a gate that skips high-`s²√V` minutes trades forgone
quoting-minutes for avoided adverse selection. Restrict to the near-ATM band
(20-80c mid) where a two-sided book — the LIP eligibility condition — actually
exists. Concentration curve = **share of total Σ|next jump| avoided** by
skipping the top-q% flagged minutes:

| gate ranker | skip 5% | skip 10% | skip 20% | skip 30% |
|---|---|---|---|---|
| **moneyness `p(1−p)/τ`** | **0.129** | **0.207** | **0.335** | **0.442** |
| abs recent move | 0.073 | 0.132 | 0.240 | 0.340 |
| **`s²·√V`** | 0.077 | 0.150 | 0.259 | 0.358 |
| spread² | 0.061 | 0.112 | 0.205 | 0.295 |
| random (diagonal) | 0.050 | 0.100 | 0.202 | 0.301 |

`s²·√V` sits only marginally above the random diagonal (skip 10% → avoid 15%)
and is **dominated by plain moneyness** (skip 10% → avoid 21%), which the quoter
already knows for free from the deadline clock. As a toxicity gate the
order-flow statistic adds nothing over "quote wider / pull near the money as
expiry approaches."

---

## Why it fails — the mechanism

The paper's AS channel requires spread variation driven by *competing informed
and uninformed order flow* — spread widens when adverse selection rises. On
KXBTC15M the book is held by **one disclosed, subsidised Designated Liquidity
Provider** (wave B / B4: Provider Count 1, one-tick spread on 95.8% of
snapshots, never withdraws). In the minute candles the spread is exactly 1 tick
**66%** of the time; the remaining variation is the *tapered-tick / moneyness*
structure (0.1c at the wings, where jumps are small — hence the wrong-signed
spread coefficient), not order-flow-driven widening. **The DLP never widens, so
there is no adverse-selection spread signal to read.** `s²·√V` collapses to a
moneyness proxy plus noise — which is why moneyness out-ranks it everywhere.

## Honesty / caveats

1. Minute-resolution book: `candles.parquet` gives spread only at each minute
   close (the only field with an unambiguous timestamp). A finer book might
   carry intra-minute spread bursts; but the DLP's 95.8%-of-snapshots 1-tick
   pinning (B4, second-resolution) says there is little to find, and the tape's
   own volume is used at native resolution for V.
2. Fill model, depth ($1,700-ish/level from 3h of one day), S=1000 and the
   11-17c band are inherited unchanged from `kalshi-flb-maker.md` /
   `cancel-overlay.md` so the numbers are directly comparable; all its caveats
   carry (pro-rata stand-in for price-time, cross-through booked at p).
3. The grid (side × quantile × lookback × latency = 48 cells) was fixed before
   any P&L was computed; all cells are reported and BH-corrected. The `|J|`
   tau-FE spec in Part 1 that shows a *detectable* AS effect is reported for
   completeness — it does not translate into any positive P&L or gate value.
4. LIP toxicity modeled on KXBTC15M itself (the flagship), not on the commodity
   siblings that actually carry the LIP subsidy — the sibling books are 20-80×
   thinner. The concentration result (gate no better than moneyness) is a
   property of `s²·√V`'s poor jump-ranking, which Part 1 establishes directly.

## VERDICT: DEAD — the DR-AS `s²·√V` order-flow term does not replicate as a useful signal on 15-minute crypto. The deadline-resolution term `p(1−p)/τ` dominates jump variance (R²=0.19); `s²·√V` adds exactly zero incremental R² after it (t=−0.10) and its spread component carries the wrong sign, because the single subsidised DLP pins a one-tick spread ~66% of minutes and never widens, so there is no adverse-selection spread signal to detect. As a maker-ladder cancel trigger it is negative in all 48 pre-registered cells (best −$8/mkt, t=−0.97, 0/48 survive BH, split-half both negative), failing the identical way the spot-move and moneyness families failed — avoided-loss ≈ forgone-winners. As a LIP toxicity gate it sits barely above a random gate and is dominated by trivial moneyness. It IS weakly detectable (|J|, τ-FE spec, split-half-stable t≈5) but detectable ≠ tradeable: nothing keys off it profitably.

## Follow-ups
1. The third cancel-trigger family is now closed; combined with cancel-overlay's
   two, **no cancel/repricing overlay salvages the T-4 cutoff** using spot,
   moneyness, or the book's own order-flow state. The hard T-4 cutoff is
   confirmed near-optimal against all three orthogonal signal families.
2. The genuinely open follow-up from cancel-overlay (#1: *reprice*, don't
   cancel — re-offer the killed inventory at model fair value 25-40c) is
   untouched by any of the three families and remains the only place overlay
   value could live; it needs the live book recorder, not this signal.
3. The DLP-pinning mechanism explains the failure and is a general prior: any
   Kalshi study importing a spread-based microstructure signal from a
   competitively-quoted venue should expect it to collapse to a moneyness proxy
   on single-DLP crypto series.

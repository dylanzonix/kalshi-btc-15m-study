# kb-ml — one rigorous machine-learning attempt on KXBTC15M

**Date:** 2026-08-24. **Study type:** predictive modelling, walk-forward.
**Code:** `research/kb_ml_trades.py` (127 M-print tape → market×minute),
`kb_ml_build.py` (feature matrix), `kb_ml_ladder.py` (hourly-ladder implied
distribution), `kb_ml_fit.py` (models, folds, clustered statistics),
`kb_ml_run.py` (`main|grid|slices|pnl|fwd|ladder|power|null`),
`kb_ml_power_ref.py` (detectability ceiling), `kb_ml_book.py` (live resting depth),
`kb_ml_endgame.py` (the final 60 seconds).
**Reports:** `reports/kb_ml.csv` (scores, per-tau, per-fold, importances, feature
groups) plus `kb_ml_{grid,slices,pnl,fwd,ladder,null,power,power_ref,book,endgame,
endgame_endanchor,multiplicity}.csv`.
**Zero API calls.** Everything runs off the existing corpus and the two live
recorders' files, which were read, never written, and whose daemons were untouched.

---

## 0. The question, and the bar

`findings/kalshi-backtest.md` killed one hand-built vol model. The owner asked
whether ML does better. The honest form of the question is not "can a model predict
the outcome" — of course it can, the outcome is mostly distance-to-strike — it is:

> **can any model beat the market's own quoted mid, out of sample, after fees?**

Everything below is scored as a difference against `p_mid = yes_mid/100` on the
*same* rows. A model that is merely good is worthless here.

(The mid is also the *right* baseline: it beats the last traded price by
9.3e-5 nats, market-clustered t = 2.06, on the same 60,013 OOS rows.)

## 1. Data and the feature matrix

| | |
|---|---|
| unit | (market, decision minute), tau = `min_to_close` ∈ 1…14 |
| rows | **90,015** over **6,430** settled markets (2026-06-17 → 2026-08-24) |
| label | official settlement outcome — one label per **market**, shared by its 14 rows |
| decision instant | `t = close_ts − 60·tau`, the candle-bucket end (the only instant whose Kalshi quote has an unambiguous timestamp) |
| information rule | Kalshi state at `t`; BTC 1-second bars only for seconds `s` with `s+1 ≤ t` |

**118 features in 4 groups** (verbatim list in `reports/kb_ml.csv`, section
`feature_groups`):

- **BTC (38)** — from `btc_1s.parquet` (Bybit 1 s, staleness-gated at 300 s): log
  returns over 10/30/60/120/300/600/900/1800/3600 s; realized vol over
  60/300/900/3600/14400 s; vol-of-vol; BTC trade count and volume over 60/300 s;
  **moneyness** `1e4·ln(avg_W(t) / avg60(open))` for W ∈ {5,10,30,60} s and last — the
  *ratio* construction from `findings/k-basis.md`, which cancels the level basis that
  swings +1.4…+8.1 bps week to week; **z-scores** `moneyness/(σ√τ_eff)` for five σ
  windows with the **averaging-aware** `τ_eff = τ − 2/3 min`; and `Φ(z/0.75)`, the
  closed form of the model `kalshi-backtest.md` fitted.
- **Kalshi quote (33)** — bid/ask/mid/spread/last, intra-minute OHLC of the price and
  of both quote sides, mid lags 1/2/3/5 and their differences, mid vs the market's
  opening mid, minute volume, cumulative volume, open interest, ΔOI.
- **Tape (31)** — the full 127,423,354-print tape aggregated to market×minute:
  prints, contracts, taker-YES share, VWAP vs mid, print-size mean/median/p90/max,
  ≥1,000-contract (institutional-clip) imbalance, share of volume hitting the ask,
  share of the minute's volume falling in its last 10 s, plus cumulative versions.
- **Context (17)** — tau, hour, day of week, quarter-of-hour, the previous 1–4
  markets' outcomes and signed moves, trailing mean |move| over 4 and 96 markets,
  trailing volume.
- **Ladder (17, subsample)** — §6.

Deliberately **excluded**: absolute BTC price and strike levels, `mkt_volume` /
`mkt_oi` (those are *end-of-market* totals = pure look-ahead), the Kraken basis (its
coverage is a strict calendar block, so its missingness is a fold indicator), and
every forward column. Pre-model sanity checks that passed: the reconstructed strike
proxy is bit-identical to `basis.parquet`'s (max rel. diff 0.0), and the tau=0 proxy
calls 97.85 % of outcomes correctly, matching `k-basis.md`'s 97.836 %.

## 2. Protocol

- **6 chronological walk-forward folds**, expanding training window, contiguous test
  blocks covering the last two thirds of the sample (714–715 markets each).
- **Embargo 1 day** of markets dropped from the end of every training window (the
  longest feature window is 4 h, so this is >6× the overlap).
- **Purge by construction** — grouping is by market, so no row of a test market is
  ever in training and the shared label cannot leak across the split.
- **Inner validation** = the last 15 % of *training* markets, chronologically, for
  early stopping. No test-fold number was used to choose anything.
- **Models**, fixed before any result was seen:
  `A` GBM **residual**, `init_score = logit(mid)` — the honest test;
  `B` GBM with `logit(mid)` as a plain feature; `C` GBM with **no** Kalshi
  information; `D` L2 logistic on mid + features; `E` L2 logistic on features only;
  `F` per-tau-band Platt **recalibration of the mid alone**; `G` per-tau-band
  **isotonic** recalibration; `H` L2 logistic **offset** by `logit(mid)`.
- **Statistics**: market-clustered and day-clustered t on the per-observation
  log-loss difference. n = 60,013 observations, but **G = 4,287 markets** is the
  honest sample size.

---

## 3. Result 1 — nothing beats the mid

Pooled OOS, all folds, tau 1–14 (`reports/kb_ml.csv`, `main_scores`):

| model | log-loss | Brier | Δ log-loss vs mid | t (market) | t (day) |
|---|---|---|---|---|---|
| **quoted mid (baseline)** | **0.441161** | **0.146680** | — | — | — |
| A GBM residual on logit(mid) | 0.442796 | 0.147428 | **−0.00164** | −1.91 | −1.94 |
| B GBM, mid as a feature | 0.448105 | 0.148920 | −0.00694 | −5.56 | −5.27 |
| C GBM, no Kalshi information | 0.466143 | 0.155886 | −0.02498 | −10.31 | −2.68 |
| D L2 logistic, mid + features | 0.445043 | 0.147848 | −0.00388 | −2.93 | −2.71 |
| E L2 logistic, features only | 0.446274 | 0.147954 | −0.00511 | −3.52 | −3.13 |
| **F Platt recalibration of the mid** | **0.440975** | **0.146588** | **+0.00019** | **+0.56** | +0.50 |
| G isotonic recalibration | 0.441986 | 0.146880 | −0.00083 | −1.84 | −1.68 |
| H L2 logistic offset by logit(mid) | 0.443594 | 0.147623 | −0.00243 | −2.17 | −2.16 |

**Seven of eight models lose.** The only one that does not uses no information except
the mid itself plus a per-tau-band Platt slope, and wins by 0.00019 nats at t = +0.56
— i.e. nothing.

The residual GBM's own early stopping is the most eloquent number in the study: in
folds 3, 4 and 5 it stopped at **1–3 boosting rounds**. Handed `logit(mid)` as an
offset, its inner validation set told it that adding trees makes things worse.

## 4. Result 2 — it is not a hyper-parameter problem

Pre-registered 24-cell grid on model A (lr ∈ {0.01, 0.03, 0.10} × leaves ∈ {7, 31} ×
min-leaf ∈ {200, 1000} × L2 ∈ {1, 100}), **whole grid reported**
(`reports/kb_ml_grid.csv`):

| statistic | value |
|---|---|
| cells with Δ log-loss > 0 | **2 / 24** |
| best cell | +0.00027 (lr 0.10, 31 leaves, min-leaf 1000, L2 100), **t = +0.67** |
| worst cell | −0.00181, t = −2.25 |
| median cell | −0.00042 |
| expected max t under the null with 24 cells | ≈ +2.04 |

There is no corner of the hyper-parameter space where this works.

## 5. Result 3 — where it loses, and what the models actually use

**By tau** (`reports/kb_ml.csv`, `by_tau`): model A is negative at every single tau
(−0.0002 at tau 1 to −0.0025 at tau 14). The recalibration `F` is positive at tau
4–12 and negative at 1–3 and 13–14, peaking at tau 8 with **+0.00118, t = +2.15** —
one cell of 112 (14 tau × 8 models), which Holm annihilates. That band (5–12 min to
expiry) is exactly where `findings/kalshi-flb-maker.md` located its longshot
overpricing, so the *sign* is consistent with the flagship while being individually
worthless.

**By quoted-mid bucket** (`reports/kb_ml_slices.csv`) the OOS calibration of the mid
shows the familiar favourite-longshot tilt — monotone, small, and exactly the
`kalshi-flb-maker.md` story:

| mid bucket | n | mean mid | realized win | tilt |
|---|---|---|---|---|
| 0.00–0.05 | 6,431 | 0.0168 | 0.0145 | −0.2 pp |
| 0.10–0.20 | 4,246 | 0.1504 | 0.1477 | −0.3 pp |
| 0.20–0.35 | 7,429 | 0.2779 | 0.2640 | **−1.4 pp** |
| 0.35–0.50 | 9,467 | 0.4269 | 0.4197 | −0.7 pp |
| 0.50–0.65 | 9,489 | 0.5725 | 0.5863 | **+1.4 pp** |
| 0.65–0.80 | 7,069 | 0.7217 | 0.7468 | **+2.5 pp** |
| 0.80–0.90 | 4,024 | 0.8505 | 0.8725 | **+2.2 pp** |
| 0.90–0.95 | 2,647 | 0.9262 | 0.9452 | **+1.9 pp** |
| 0.95–1.00 | 6,609 | 0.9835 | 0.9862 | +0.3 pp |

Across 80 model×bucket cells the largest t is +1.75.

**Feature importances** (mean gain share across folds) are themselves diagnostic:

- Model **C** (no Kalshi information) is dominated by exactly the physics one would
  write down by hand: `z900` 0.185, `mny_last_bps` 0.172, `fv_model` 0.117,
  `mny5_bps` 0.089, `fv_model_rv300` 0.084, `z3600` 0.081 — distance-to-strike in vol
  units. The GBM rediscovers the digital-option formula and lands 0.025 nats *worse*
  than the quote.
- Model **B** leans on `logit_mid` (0.184), the last traded price (0.162) and the two
  quote sides (0.248 combined): it is trying to reconstruct the mid and doing it
  imperfectly, which is why it scores worse than using the mid directly.
- Model **A** (residual) spends its few splits on regime context — `prev_move4`
  0.143, `prev_logvol4` 0.131, `prev_absmove_mean96` 0.099, `hour_utc` 0.040 — not on
  anything that moves an individual market. And it loses.
- The tape features never rise above `tr_imb_cum` at 0.015 in any model.
  **127 million prints add nothing the quote has not already absorbed.**

## 6. Result 4 — the hourly ladder adds nothing either

`ladder_snapshots.parquet` (348 complete hourly KXBTCD events, a fixed-seed shuffled
and therefore time-unbiased subsample) was reduced to a per-(event, minute) implied
distribution by fitting `P(settle > K) = Φ((M−K)/S)` to the two-sided part of each
curve — median R² **0.997** over 16,886 curves (median 5 usable strikes). `M` is
quoted in **BRTI dollars**, so `M − floor_strike` is a **basis-free** moneyness, the
only one available anywhere in this corpus.

On the ladder subsample (863 test markets, `reports/kb_ml_ladder.csv`):

| forecast | Δ log-loss vs the 15-minute mid | t (market) |
|---|---|---|
| A GBM residual **with** ladder features | +0.00027 | +0.40 |
| ladder-implied probability alone | −0.00871 | −2.51 |
| 50/50 blend of mid and ladder | −0.00153 | −0.89 |

And the sharpest version — **180 markets whose 15-minute close *is* an hourly close**,
so KXBTCD and KXBTC15M settle on the *identical* BRTI print:

| forecast | log-loss | Δ vs mid | t |
|---|---|---|---|
| KXBTC15M mid | 0.484684 | — | — |
| hourly-ladder implied probability at the same strike | 0.484644 | **+0.00004** | **+0.01** |
| 50/50 blend | 0.484128 | +0.00056 | +0.38 |

Two separately-quoted Kalshi series pricing the *same event* disagree by a mean of
**2.19 pp** (p90 4.92 pp, part of which is the normal-fit approximation) and are
statistically indistinguishable in accuracy. No cross-series arbitrage is visible at
1-minute quote resolution.

## 7. Result 5 — economics: no configuration pays the fee

OOS predictions converted to trades: at the first minute where the model clears the
quoted **ask** (buy YES) or **bid** (buy NO) by a margin, cross the real quoted side,
pay `7·P·(1−P)` cents per contract (the published quadratic taker schedule, un-ceiled
— the per-order ceiling amortises at size), hold to settlement. 88 cells = 8 models ×
6 margins (2–15 c) × {one trade per market, every triggering minute}
(`reports/kb_ml_pnl.csv`):

| statistic | value |
|---|---|
| cells with **net > 0** | 21 / 88 |
| largest net cell by size | +3.78 c/contract — but on **n = 30 markets**, t = +0.40 (model A, margin 15 c) |
| largest net cell with n > 500 markets | +0.80 c/contract (model E, margin 10 c, one per market, n = 851), t = +0.52 |
| **largest t on net, anywhere in the grid** | **+0.62** (model E, margin 5 c, n = 11,749 obs / 3,033 markets, net +0.59 c) |
| most negative t on net | −2.66 |
| largest gross | +3.00 c against a 1.47 c fee at that price (n = 516 obs / 238 markets, t(gross) = 0.81, net +1.53 c, t = 0.41) |

Same shape as `kalshi-backtest.md`: gross tops out around +2–3 c, the ATM taker fee
is ~1.75 c, and what survives is statistically zero.

**Power of this test** (`se = net/t` per cell): in the widest cells (n ≈ 4,000–4,300
markets, one trade each) the standard error is 0.68–0.78 c/contract, so the
**minimum detectable per-contract edge at t = 2 is ≈ 1.45 c** — *below* the ATM taker
fee. A taker edge large enough to be worth trading would have been seen. It was not.

## 8. Result 6 — the second target: the binary's own next-minute price

| statistic | value |
|---|---|
| OOS R² vs the martingale (predict 0) | **−0.00087** (worse than predicting nothing) |
| information coefficient | **+0.0089** |
| corr(Δmid_t, Δmid_{t+1}) | **+0.0057** (n = 55,725) |
| mean \|Δmid\| per minute | 8.01 c |
| best trading cell, mid-to-mid, zero cost | +0.68 c, t = 0.67 (n = 593) |
| every taker cell, net of spread + 2 fees | **−2.0 to −3.0 c/contract** |

**The Kalshi binary's mid is a martingale at 1-minute resolution to three decimal
places.**

## 9. Result 7 — the endgame, where information provably accumulates

`k-basis.md` §9 established that a BTC-tape observer who has seen the first (60−s)
seconds of the settlement-averaging window can form the martingale estimate
`est(s) = [Σ prices already inside the window + s·P(T−s)]/60`, calling 95.4 % of
outcomes at T−60 s and 97.8 % at T−20 s — a *mechanical* edge needing no ML. Does the
Kalshi price already reflect it? Using the contract-weighted VWAP of every print in
five 10-second windows, with σ fitted on the **first half** of markets and applied
unchanged to the second (test half only, `reports/kb_ml_endgame.csv`):

| window (sec to close) | markets | log-loss Kalshi | log-loss tape | **accuracy Kalshi** | accuracy tape | t on Δ |
|---|---|---|---|---|---|---|
| [40, 50) | 3,061 | 0.0554 | 0.1061 | **98.07 %** | 96.01 % | −12.0 |
| [30, 40) | 3,049 | 0.0371 | 0.0876 | **98.82 %** | 96.69 % | −11.8 |
| [20, 30) | 3,020 | 0.0265 | 0.0739 | **99.01 %** | 97.15 % | −10.4 |
| [10, 20) | 2,994 | 0.0143 | 0.0661 | **99.80 %** | 97.36 % | −13.0 |
| [0, 10) | 2,960 | 0.0065 | 0.0627 | **100.00 %** | 97.47 % | −13.9 |

**Kalshi's traded price is strictly more informed than the best public-tape estimator
at every second of the endgame**, and in the final ten seconds it sits on the correct
side of 50 c in *every one of 2,960 markets*. Trading against it nets −0.44 to
+0.05 c/contract; the margin sweep is negative in the two widest windows (t = −1.9 to
−2.4) and zero elsewhere. The plausible mechanism: active participants consume the
licensed CF Benchmarks BRTI feed, which *is* the settlement input, while every proxy
we can build carries 0.7–1.5 bps of noise.

### 9b. The one leak this study found — in its own first draft

The first version anchored the tape estimate at the **end** of each 10-second window,
i.e. *after* the Kalshi prints it was compared against. That 0–10 second look-ahead
manufactured a clean-looking result:

| cell (window, margin) | end-anchored (leaky) | start-anchored (honest) |
|---|---|---|
| [40,50) s, 10 pp | **+2.92 c/ct, t = +2.10** | **−2.42 c/ct, t = −2.10** |
| [40,50) s, 5 pp | +1.25 c, t = +1.07 | −2.01 c, t = −2.18 |
| [30,40) s, 20 pp | +1.54 c, t = +0.83 | −1.89 c, t = −1.33 |

A sub-ten-second timing convention was worth ~5 c/contract of fictional edge. Both
variants are kept on disk (`kb_ml_endgame.csv` and `..._endanchor.csv`) as a
standing warning: **any KXBTC15M study comparing a tape signal to a Kalshi price
aggregated over a window must anchor the tape at the window's START.**

## 10. Result 8 — resting depth, the one feature class the corpus lacks

`data/kalshi-fine/` (another study's live recorder, read-only) supplied **11,362 full
order-book snapshots at ~6 s cadence over 79 markets / 19.6 hours**. Two questions,
two different answers (`reports/kb_ml_book.csv`):

**Q1 — does book imbalance predict the binary's own short-horizon mid?** Yes, clearly.
Imbalance of resting size within 1 c of each best quote, traded in its direction
(gross cents/contract, mid-to-mid, market-clustered t over 66 markets):

| horizon | \|imb\| > 0.2 | > 0.5 | > 0.8 | mean spread |
|---|---|---|---|---|
| 30 s | +0.50 c (t = **5.61**) | +0.62 c (t = 3.79) | +0.64 c (t = 2.43) | 0.72–0.80 c |
| 60 s | +0.56 c (t = 3.50) | +0.69 c (t = 3.14) | **+1.02 c** (t = 2.75) | 0.75–0.81 c |
| 120 s | +0.55 c (t = 2.30) | +0.87 c (t = 2.58) | +0.82 c (t = 1.61) | 0.81–0.84 c |

and the size-weighted **microprice** beats the mid as a forecast of the mid itself:
+0.40 c at 30 s (t = 4.71), +0.43 c at 60 s (t = 3.02), +0.44 c at 120 s (t = 2.09).
Deeper imbalance (±3 c, ±5 c, whole book) is much weaker — the signal lives entirely
at the top of the book. Median resting size at the best ±1 c: **6,500 / 7,000
contracts** per side. (Cells with fewer than 50 markets are excluded from the
multiplicity family in §12; the whole-book, |imb| > 0.8 cells collapse to 6–13
markets and their t's are not meaningful.)

This is **not** tradeable as a taker (0.5–1.0 c of drift against a 0.79 c spread plus
~2.8 c of round-trip ATM fees). It matters because it is precisely the adverse
selection a *resting* maker eats, and the flagship maker ladder currently has no
book-state input at all.

**Q2 — does the microprice beat the mid at predicting settlement?** No: Δ log-loss
= **+0.000003, t = +0.04** pooled, and −0.00008 … +0.00016 (t −0.67 … +1.10) across
four time-to-close bands. The microprice's advantage is about the mid's path inside
the spread, not about the terminal outcome. 66 markets is thin; this is a bound, not
a refutation.

## 11. Null and power — what "nothing" means here

### 11a. The null (`reports/kb_ml_null.csv`)

A market-level **label** shuffle is *not* a valid null for this study: it destroys the
baseline as well as the signal, so every model "beats" a now-meaningless mid by
shrinking to the base rate. The correct null permutes the **feature matrix** across
markets (preserving each market's own 14-minute feature path and the tau alignment)
while leaving (quoted mid, settlement outcome) exactly as they are. 8 replications:

| model | null mean Δ log-loss | null sd | null max | **observed (real)** |
|---|---|---|---|---|
| A GBM residual | −0.00051 | 0.00045 | +0.00004 | **−0.00164** |
| B GBM w/ mid | −0.00962 | 0.00141 | −0.00778 | −0.00694 |
| C GBM, no Kalshi | −0.25275 | 0.00025 | −0.25249 | −0.02498 |
| D logistic w/ mid | −0.00404 | 0.00083 | −0.00256 | −0.00388 |
| E logistic, features only | −0.25709 | 0.00136 | −0.25555 | −0.00511 |
| H offset logistic | −0.00376 | 0.00076 | −0.00236 | −0.00243 |

Two readings, both worth stating:

1. **Under the null the residual GBM never once produced a positive result** across 8
   replications (max +0.00004, mean t = −1.47). So a positive Δ log-loss from this
   pipeline would have been meaningful. None appeared.
2. **The real feature set makes model A *worse* than random features**
   (−0.00164 vs −0.00051, i.e. ~2.5 null sd below the null mean). The real features
   contain in-sample-fittable structure — regime variables, hour of day, trailing
   move — that does not persist out of sample. That is over-fitting on genuinely
   correlated but non-predictive inputs, and it is the opposite of a hidden edge.
   (`C` and `E`, which have no access to the mid, are hugely better on real data than
   on shuffled — confirming the permutation really did destroy the information.)

### 11b. The power curve (`reports/kb_ml_power.csv`, `kb_ml_power_ref.csv`)

A null result is only meaningful next to a demonstration of power. A synthetic
informative feature `X = a·(y − p_mid) + N(0,1)` (one draw per **market**) was
injected into the identical pipeline. Because the market is calibrated, the exact
Bayes posterior is `logit(p*) = logit(p_mid) + a·X + (μ₀² − μ₁²)/2`, which gives the
*attainable* Δ log-loss for each `a`:

| a | mean \|edge\| | attainable Δ ll | **oracle-support detector** (1 feature) | **full 118-feature GBM search** |
|---|---|---|---|---|
| 0.02 | 0.24 pp | +0.00008 | −0.00032 (t = −0.70) | — |
| 0.05 | 0.60 pp | +0.00032 | −0.00030 (t = −0.98) | −0.00050 (t = −0.92) |
| 0.10 | 1.20 pp | +0.00130 | **+0.00121 (t = +2.28)** | −0.00076 (t = −1.14) |
| 0.15 | 1.78 pp | +0.00174 | +0.00153 (t = +1.71) | −0.00007 (t = −0.07) |
| 0.20 | 2.42 pp | +0.00265 | **+0.00242 (t = +2.64)** | +0.00052 (t = +0.59) |
| 0.30 | 3.66 pp | +0.00780 | **+0.00733 (t = +4.87)** | +0.00174 (t = +1.56) |
| 0.50 | 6.01 pp | +0.01786 | **+0.01697 (t = +6.77)** | **+0.01215 (t = +5.40)** |
| 0.80 | 9.42 pp | +0.04615 | +0.04366 (t = +12.23) | — |

A second, independent injection run (different draw) added the **regularised linear**
detector on the same 118+1 features, and reproduces the GBM column:

| a | mean \|edge\| | attainable | GBM (118 feat) | L2 logistic (118 feat) |
|---|---|---|---|---|
| 0.10 | 1.19 pp | +0.00101 | −0.00079 (t = −1.05) | −0.00158 (t = −1.15) |
| 0.20 | 2.38 pp | +0.00143 | +0.00007 (t = +0.08) | −0.00120 (t = −0.76) |
| 0.50 | 5.81 pp | +0.02093 | +0.01467 (**t = +6.37**) | +0.01854 (**t = +6.95**) |

Read honestly, this says three things:

- A **targeted** test (one known feature, same folds, same clustering) detects a
  pervasive mispricing of **~1.2 pp** at t ≈ 2.3 and recovers 87–95 % of the
  attainable gain. That is the hard detection floor of this data set.
- **Searching 118 features costs a factor of ~3 in detectable effect size**: neither
  the GBM nor the regularised linear model sees 1.2 pp or 2.4 pp, and both see 5.8 pp
  at t ≈ 6.4–7.0 (recovering 70–89 % of it). So this study **cannot** rule out a
  pervasive 1–3 pp mispricing that no feature in the matrix happens to isolate — and
  the fact that the linear model fails at exactly the same effect sizes as the GBM
  says this is a sample-size limit, not a "wrong model class" limit.
- The direct P&L test (§7) covers exactly that gap from the other side: its minimum
  detectable per-contract edge is **≈1.45 c**, *below* the ~1.75 c ATM taker fee. So
  the combined statement is bounded and specific: **a taker-tradeable edge would have
  been detected; a sub-fee mispricing might not have been, and is not tradeable as a
  taker anyway.**

## 12. Multiplicity (`reports/kb_ml_multiplicity.csv`)

Every family of tests reported here, with the largest positive t it produced:

| family | cells | max t | one-sided p | Holm p | E[max t] under null |
|---|---|---|---|---|---|
| primary: 8 pooled model tests | 8 | +0.56 | 0.286 | 1.000 | 1.53 |
| GBM hyper-parameter grid | 24 | +0.67 | 0.253 | 1.000 | 2.04 |
| tau × model | 112 | +2.15 | 0.016 | 1.000 | 2.61 |
| mid-bucket × model | 80 | +1.75 | 0.040 | 1.000 | 2.50 |
| P&L cells (net) | 88 | +0.62 | 0.266 | 1.000 | 2.53 |
| ladder model tests | 20 | +0.40 | 0.345 | 1.000 | 1.96 |
| forward-mid trade cells | 6 | +1.90 | 0.029 | 0.174 | 1.38 |
| endgame margin cells | 20 | +0.59 | 0.279 | 1.000 | 1.96 |
| **book-imbalance cells** (≥50 markets) | 28 | **+5.61** | 1.0e-8 | **2.8e-7** | 2.10 |

**One family out of nine survives correction, and it is the microstructure one, not
the settlement one.**

## 13. Honesty / caveats

1. **The underlying is a proxy.** BRTI is not free from this box. Every moneyness
   feature is a Bybit-tick construction carrying σ_d = 0.74 bps and a ~2 % label-noise
   floor concentrated in the 16 % of markets finishing within 2 bps of strike
   (`k-basis.md` §6). §9 shows this handicap is material: the market beats our best
   tape estimator in the endgame, and part of that gap is our measurement noise rather
   than their skill. **A licensed BRTI feed is the one input that could change a
   conclusion here, and we cannot test it.**
2. **Fills.** Taker fills cross the quoted close of the decision minute; the
   intra-minute quote path is unobserved. `kalshi-backtest.md` showed a one-minute
   delay changes net by only 0.1–0.4 c, so this is not load-bearing. **Maker fills are
   not simulated** — `kalshi_flb.py` owns that machinery; the gross columns in §7 are
   reported precisely so they can be read against a zero maker fee.
3. **Fee formula** `ceil(0.07·C·P·(1−P))` dollars is the published standard, verified
   as `fee_type: quadratic, fee_multiplier: 1` on the series but not re-derived from a
   filled order. Applied un-ceiled per contract.
4. **The ladder subsample is 22 % of hourly events** (348 of 1,593) because the
   `k-ladders` pull is still running. It is fixed-seed shuffled, so unbiased in time,
   but the same-settlement-print test rests on only **180 markets**.
5. **The depth study is 79 markets over 19.6 hours** of a single day-and-a-bit.
   t-statistics are market-clustered (66 clusters), but that is one regime, and the
   30/60/120 s windows overlap at 6 s cadence (clustering absorbs this within a
   market, not across).
6. **Selection.** Model families, feature groups, fold structure, embargo, the
   hyper-parameter grid and the P&L margin grid were fixed before any test-fold number
   was inspected. The only post-hoc additions were models F/G/H (recalibration
   baselines) — and they are the ones that came *closest* to working, which cuts
   against this study rather than flattering it. The one genuine forking path is
   §9's anchor choice, and both anchors are reported with the leaky one labelled.
7. **One underlying, one venue, 69 days, one vol regime** (BTC $58k–$79k).
8. Deep learning was not tried. On 4,287 effectively-independent labels with 118
   tabular features, gradient boosting is the stronger family, and the residual GBM
   already declines to add trees; a neural net would have less power, not more. This
   is a stated choice, not an untested assumption.

## VERDICT: DEAD — machine learning does not beat the KXBTC15M quoted mid. Across 8 model families, a 24-cell pre-registered hyper-parameter grid, 6 embargoed walk-forward folds and 4,287 out-of-sample markets, the best model is 0.00019 nats better than the mid (t = +0.56) and 7 of 8 are worse; the residual GBM stops itself at 1–3 boosting rounds and lands 2.5 null-sd *below* a random-feature null, i.e. the real features over-fit rather than predict; 127 M tape prints, the hourly-ladder implied distribution (indistinguishable from the 15-minute mid at t = +0.01 on 180 same-settlement-print markets) and the binary's own 1-minute price path (OOS R² −0.0009, mid-change autocorrelation +0.006) all add nothing; every one of 88 P&L cells is statistically zero (max t = +0.62) against a test whose minimum detectable edge, ≈1.45 c/contract, is *below* the ~1.75 c ATM taker fee; and in the final 60 seconds the Kalshi traded price is *more* informed than the best public-tape estimator (98.1 % → 100.0 % accuracy vs 96.0 % → 97.5 %), which is also where the study's only leak lived — a 0–10 s anchoring convention worth +2.92 c/contract of fiction that inverted to −2.42 c once fixed. The single result that survives multiplicity correction is not a settlement edge at all: **top-of-book imbalance predicts the binary's own mid by +0.50 to +1.02 c over 30–120 s (t up to 5.6, 66 markets, Holm p = 2.8e-7 over its 28-cell family)** — untradeable as a taker against a 0.79 c spread and ~2.8 c of round-trip fees, but exactly the adverse-selection signal the flagship maker ladder is currently blind to.

## Follow-ups (ranked)

1. **Book-imbalance overlay for the flagship maker ladder.** §10 is the only surviving
   signal and it is precisely a maker's problem: the mid drifts 0.5–1.0 c *toward* the
   thin side over 30–120 s. `cancel-overlay.md` killed spot-move triggers ("the race
   is signal-vs-anticipation, not wire-vs-wire") — but a *book-state* trigger is
   information spot cannot see, and that study never had book data. Re-run
   `kalshi_flb.py`'s ladder with "cancel/skew side s when `imb1` against s exceeds z",
   on `data/kalshi-fine/` as it accumulates. **Gate: 2–4 weeks of recorder data**
   (79 markets today, need ≥800). This is the highest-value item in the list.
2. **Quote around the microprice, not the mid.** The microprice beats the mid at
   forecasting the mid (t = 4.87 at 30 s). A maker resting at `microprice ± k` instead
   of `mid ± k` captures that drift at zero fee. Cheap to simulate on the same
   recorder data, and it composes with #1.
3. **Same-settlement-print relative value, KXBTCD vs KXBTC15M.** §6's 180-market test
   says the mean disagreement is zero, but the *dispersion* is p90 4.9 pp on two
   markets settling on the identical BRTI print, both maker-fee-free. With the full
   1,593-event ladder pull this becomes an n≈1,600 test of a genuinely riskless
   relative value (no basis, no timing, no settlement-source risk). Needs
   `ladder_snapshots` completed and a proper two-sided-only interpolation instead of
   the normal fit.
4. **Rebuild the whole panel at 10-second resolution.** Every result here is at
   1-minute granularity because that is what the candle corpus offers. The martingale
   result (autocorrelation +0.006) is a 1-minute statement; §10 shows real structure
   at 30 s. Once the fine recorder has 2–4 weeks, re-run this exact pipeline on a
   10-second grid with book features included from the start.
5. **Feed model F's recalibration into the maker sim, not the taker sim.** F is
   positive exactly at tau 5–12 (peak t = 2.15 at tau 8) — the flagship's harvest
   band. As a taker it dies on the fee; as a *quote adjustment* for a zero-fee maker
   it is free to apply. Test: does resting at `F(p_mid)` instead of `p_mid` improve
   `kalshi_flb.py`'s per-market P&L?
6. **Price the licensed BRTI feed.** §9 says the market beats every public proxy in
   the endgame and §13.1 says our proxy noise is a real handicap. Get a quote for
   CF Benchmarks BRTI (or find whether Kalshi/CME republish a delayed-but-exact
   series) and measure how much of the 96.0 % → 98.1 % gap it closes. This is the one
   input that could re-open the whole question.
7. **Hourly-ladder variance risk premium.** The fitted `lad_S` implies a per-√s vol
   whose ratio to trailing realized vol has median 1.05 and mean 1.13
   (`lad_ivrv` in the panel). If the ladder systematically over-prices vol, selling
   the wings on KXBTCD is a direct, maker-fee-free trade. Testable today on
   `ladder_snapshots` + `event_settle`, no new data needed.
8. **Audit prior KXBTC15M studies for the §9b anchoring bug.** Any comparison of a
   tape-derived signal against a Kalshi price aggregated over a window (VWAP, candle
   mean, "the price around T−x") is exposed. The bug is worth ~5 c/contract here.
9. **Institutional-clip event study.** `tr_ct_big` (≥1,000-contract prints) never
   exceeded 1.5 % gain share, but the panel averages over minutes. A targeted event
   study around single prints ≥50,000 contracts (max observed 532,371) asks a
   different question the panel cannot: does one whale print move settlement odds?
10. **Cross-asset replication of the calibration question.** `flb-multicoin.md` showed
    the maker ladder does not generalize to ETH/SOL/XRP/DOGE, but *calibration* is a
    separate question: thinner books may be less efficient. Run this exact pipeline
    on `KXETHD`/`KXSOLD` 15-minute siblings — the code is series-agnostic.

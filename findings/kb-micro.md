# kb-micro — the Kalshi KXBTC15M binary as an asset in its own right

**Date:** 2026-08-24 UTC. **Angle:** standard microstructure analysis of the
*contract*, ignoring BTC except as a control. Autocorrelation / mean reversion,
order-book imbalance, impulse response to BTC shocks, effective-vs-quoted spread,
trade-size and clustering effects, intraday seasonality.

**Code:** `research/kb_micro_panel.py` (panel build), `kb_micro_ac.py`
(autocorrelation), `kb_micro_pnl.py` (tradeability), `kb_micro_ir.py` (impulse
response + seasonality), `kb_micro_book.py` (order-book imbalance),
`kb_micro_tape.py` (tape aggregates + effective spread), `kb_micro_fine.py`
(6-second scale, flicker, realised-spread grid, Roll), `kb_micro_maker.py`
(full-corpus fill-weighted maker P&L), `kb_micro_final.py` (6-s tradeability,
clip effects, decay), `kb_micro_endgame.py` + `kb_micro_endgame2.py` (final-minute
settlement-averaging mechanic, print-selected then quote-entered).
**Report:** `reports/kb_micro.csv` (all 45 sections of all 10 parts concatenated,
1,357 rows) plus the ten per-part CSVs `reports/kb_micro_*.csv`. Intermediates in `data/kb_micro/`.

**Data.** `data/kalshi_corpus/` as supplied — 103,641 market-minutes over 6,432
markets with two-sided quotes, the full 127,423,354-print tape, and `btc_1s`.
`data/kalshi-fine/` book snapshots (read-only; the live recorder's current file
is read to its last complete frame and the process is never touched) →
**9,282 full-depth books at ~6 s cadence over 64 markets**, 2026-08-23 08:00 UTC
onward. One new download: the Bybit public tick archive for 2026-08-23
(`data/kb_micro/BTCUSDT2026-08-23.csv.gz`, 1.95 M prints) because `btc_1s.parquet`
stops at 2026-08-22 and the fine books are all after it. No Kalshi API calls were
made by this study at all.

---

## 0. A methodological trap that has to be recorded first

The obvious BTC control for this series is the **60-second trailing average**,
because that is the settlement construction. Used as a *contemporaneous* control
in a 1-minute regression it is catastrophic: a 60-s average lags instantaneous
BTC by ~30 s, so anything that tracks BTC mechanically "predicts" the next change
in the average.

| BTC reference used as the concurrent control | b1 on `dmid_{t-1}` | "binary leads BTC" |
|---|---|---|
| 60-second trailing average (`avg60`) | **−0.674** (t = −94.5) | b = 0.150, **t = 68.6** |
| 10-second trailing average (`avg10`) | −0.273 (t = −41.7) | b = 0.017, t = 5.8 |

Both headline numbers in the first row are artefacts of a 30-second phase lag.
Everything below uses `avg10`, de-biased against the official BRTI print with a
trailing 4-market median (the `k-basis` recipe); adding the *next* minute's BTC
move as an extra control moves b1 by 0.002, so the residual phase leakage is gone.
The `avg60` construction remains correct for settlement moneyness — just never for
a contemporaneous control.

---

## 1. Autocorrelation / mean reversion — detectable at 6 s, worthless to trade

Pre-registered spec: `dmid_t = a + b1·dmid_{t-1} + b2·dmid_{t-2} + BTC controls`,
market-clustered SEs, per-tau and pooled, split-half.

| scale | spec | b1 | t | n | n_mkt |
|---|---|---|---|---|---|
| 1 min | raw (no BTC control) | **−0.001** | −0.14 | 67,259 | 6,381 |
| 1 min | + BTC controls (contemporaneous) | −0.273 | −41.7 | 67,248 | 6,380 |
| 1 min | + BTC + error-correction | −0.178 | −29.3 | 67,248 | 6,380 |
| 1 min | **honestly predictive** (info known at t only) | −0.0043 | −0.87 | 73,640 | 6,381 |
| 1 min | honestly predictive + BTC + err | −0.0265 | −2.76 | 67,248 | 6,380 |
| 6 s | raw | −0.064 | −3.00 | 9,154 | 64 |
| 6 s | + **past-only** BTC controls | −0.201 | −6.35 | 8,909 | 62 |
| 6 s | + past BTC, tte ≥ 300 s | **−0.299** | −8.60 | 7,033 | 62 |

Two components cancel at 1 minute and separate at 6 seconds: the BTC-driven part
of a mid move *continues* (the binary lags spot, fitted γ = 0.567), while the
BTC-orthogonal part *reverts*. Raw autocorrelation is therefore ~0 while the
residual reverts at −0.20 to −0.30 per 6-second step.

Split-half is clean: 1-min pooled b1 (BTC-controlled) = −0.290 (H1) / −0.260 (H2);
the 6-s decile P&L below is +0.836 (H1) / +0.855 (H2).

### Tradeability — the decisive test

Top-minus-bottom decile of each signal, entered and exited at the **real quoted
bid/ask** in the panel, cents per contract, market-clustered t:

| scale | signal | horizon | gross (mid→mid) | net, taker both legs | net, free passive entry + taker exit |
|---|---|---|---|---|---|
| 6 s | fade BTC-orthogonal move | 6 s | **+0.853** (t=7.26) | **−2.788** (t=−22.8) | −0.473 (t=−4.0) |
| 6 s | fade raw move | 6 s | +0.392 (t=4.52) | −3.326 | −0.968 |
| 6 s | touch imbalance `I1` | 6 s | +0.612 (t=7.11) | −2.145 | −0.422 |
| 1 min | fade BTC-orthogonal move | 1 min | +0.430 (t=3.78) | −2.596 | −0.548 |
| 1 min | fade raw move | 1 min | +0.133 (t=1.07) | −3.249 | −0.971 |
| 1 min | fade (mid − model fair) | 1 min | +0.153 (t=1.32) | −3.231 | −0.944 |

Mean quoted spread is **0.793 c** (modal 1 c; 1.045 c at τ=14 min falling to
0.37 c at τ=0) and the ATM taker fee is ~1.75 c a side. The entire predictable
move is smaller than the spread that must be crossed to capture it.

**Verdict on Q1: statistically real (t up to 7 on the gross decile spread, stable
across halves), economically dead as a directional trade.** It matters only as a
quote-skew input for someone already resting — see §7 and follow-up 2.

---

## 2. Order-book imbalance — real, and unusable

64 markets, 9,282 full-depth books. Kalshi publishes two lists of resting *bids*
(`yes_dollars`, `no_dollars`); best YES ask = 100 − max NO bid. Four pre-registered
imbalances: touch (`I1`), best-3 (`I3`), within-5c (`I5`), distance-weighted (`Iw`).

| signal | horizon | β (c per unit) | t | n_mkt | pred. move at 1 sd | β with concurrent BTC removed |
|---|---|---|---|---|---|---|
| **I1** | 6 s | 0.538 | **7.30** | 62 | **+0.357 c** | 0.472 (t=8.09) |
| I1 | 30 s | 0.706 | 5.77 | 62 | +0.467 c | 0.538 (t=8.12) |
| I1 | 60 s | 0.912 | 5.05 | 62 | +0.602 c | 0.570 (t=6.81) |
| I3 | 6 s | 0.863 | 7.25 | 62 | +0.362 c | 0.715 (t=7.55) |
| I5 | 6 s | 0.532 | 3.87 | 62 | +0.180 c | 0.489 (t=4.16) |
| Iw | 6 s | 0.518 | 3.84 | 62 | +0.202 c | 0.467 (t=4.39) |

It survives removing the concurrent BTC move, so it is genuine microstructure and
not a repackaged BTC signal. `I1`/`I3` are sign-stable across halves
(I1 h=6: H1 0.723 t=6.55, H2 0.362 t=4.18); `I5`/`Iw` flip sign in H2 and are
discarded. Strongest when the spread is a full cent (0.411 c at 1 sd) and at
τ = 300–600 s.

Then two things kill it:

**(a) The half-life is under six seconds.** Acting `L` seconds after seeing the
book:

| signal / horizon | L = 0 | L = 6 s | L = 12 s | L = 30 s |
|---|---|---|---|---|
| I1, next 6 s | 0.538 (t=7.3) | **0.068 (t=1.09)** | 0.037 (t=1.03) | −0.029 |
| I1, next 60 s | 0.912 (t=5.0) | 0.417 (t=2.11) | 0.304 (t=1.65) | 0.279 |
| I3, next 6 s | 0.863 (t=7.3) | 0.160 (t=2.18) | 0.015 (t=0.26) | 0.030 |

**(b) The predictive extremes are stub quotes.** Decile table of `I1`
(913 observations per decile, medians):

| decile | mean I1 | median bid size | median ask size | Δbid (6 s) | Δask (6 s) | Δmid (6 s) |
|---|---|---|---|---|---|---|
| 0 | −0.985 | **14** | 4,521 | −0.536 | −0.524 | −0.530 |
| 1 | −0.847 | 310 | 4,625 | −0.405 | −0.417 | −0.411 |
| 5 | +0.117 | 4,117 | 3,274 | +0.076 | +0.055 | +0.065 |
| 8 | +0.874 | 4,436 | 249 | +0.524 | +0.515 | +0.520 |
| 9 | +0.988 | 4,366 | **10** | +0.630 | +0.641 | +0.636 |

The top decile "predicts" +0.64 c because the ask is a 10-contract stub about to
be cleared. Median touch size overall is 2,734 (bid) / 2,624 (ask) contracts, so
the signal is *most* informative exactly where there is nothing to lift. Decile
long-short P&L at real quotes: gross +0.61 c, **net taker −2.15 c**, free-passive-
entry −0.42 c.

**Verdict on Q2: the single most reliable microstructure signal in most markets
is present here and statistically strong, and it is dead — sub-6-second half-life
and ~10 contracts of size at the signal extremes.**

---

## 3. Impulse response to a BTC shock — no overshoot, so nothing to fade

`(mid_{t+k} − mid_{t−1})` regressed on the delta-predicted contemporaneous move:

| band | shock | k=0 | k=1 | k=2 | k=3 | k=4 | k=5 |
|---|---|---|---|---|---|---|---|
| τ 6–13 min | all | 0.739 | 0.732 | 0.721 | 0.737 | 0.739 | 0.746 |
| τ 6–13 min | top-decile \|shock\| | 0.658 | 0.658 | 0.650 | 0.661 | 0.659 | 0.673 |
| τ 2–5 min | all | 0.689 | 0.709 | 0.696 | 0.704 | 0.645 | — |
| τ 2–5 min | top-decile \|shock\| | 0.623 | 0.644 | 0.636 | 0.642 | 0.608 | — |

**Flat at every k, for ordinary and for large shocks.** With the subsequent BTC
moves controlled the profile *rises* slightly (0.739 → 0.914 over five minutes) —
a trace of continued adjustment, i.e. mild **under**-reaction, never overshoot.
β₀ ≈ 0.66–0.74 rather than 1 says our model delta is ~35 % too large at the
fitted vol multiplier (k=0.75), not that the binary under-responds by 30 %; the
flatness is the assumption-free part.

The 6-second panel says the same thing from the other side: the BTC-driven
component of a mid move *continues* (γ = 0.567 per 6-s step) while the orthogonal
component reverts. There is no overshoot to fade.

**Verdict on Q3: DEAD — the binary does not overreact to BTC.**

---

## 4. Effective vs quoted spread, and who pays for this market

### 4a. Exact effective spread (1,483,798 prints matched to the prevailing 6-s book)

| quantity | unweighted | **volume-weighted** | median |
|---|---|---|---|
| effective half-spread | 0.225 c | **0.369 c** | 0.50 |
| quoted half-spread | 0.372 c | 0.355 c | 0.50 |
| realised half-spread, 30 s | 0.048 c | **−0.008 c** | 0.15 |
| realised half-spread, 60 s | 0.074 c | **−0.083 c** | 0.25 |
| price impact, 30 s | 0.185 c | 0.402 c | 0.00 |
| price impact, 60 s | 0.173 c | 0.488 c | 0.00 |

Effective ≈ quoted volume-weighted, and *better* than quoted per print (deci-cent
price improvement in the <10 c / >90 c tapered zone, 27.5 % of volume). But on a
60-second horizon the **entire** effective spread is adverse selection: the
volume-weighted realised spread is slightly negative. A maker who flattens within
a minute earns nothing.

### 4b. Roll's implied spread on the full 127.4 M-print tape

| window | cov(Δp, Δp₋₁) | var(Δp) | Roll spread |
|---|---|---|---|
| τ 120–840 s | −0.2189 | 0.5260 | **0.936 c** |
| τ 0–120 s | −0.6905 | 1.6398 | 1.662 c |

Roll ≈ the quoted spread away from expiry (0.94 vs 0.79–0.82 c), i.e. the tape is
bounce-dominated; in the final two minutes Roll (1.66 c) is 4× the *actual* quoted
spread there (0.42 c) because Roll's no-information assumption fails exactly when
information arrives. Print-to-print price-change autocorrelation is **−0.416**
(n = 104.4 M) against the −0.5 pure-bounce benchmark.

### 4c. What the passive side actually earns — full corpus, held to settlement

For every print we know price, size, aggressor side and the official settlement,
so the passive counterparty's P&L per contract is exact:
`−side × (settle_c − px_c)`. This is FLB's "raw print maker EV" computed on all
6,431 tape markets and 9.50 e9 contracts instead of a 953-market sample.

| time to expiry | contracts | maker c/contract | t (mkt-clustered) | H1 | H2 |
|---|---|---|---|---|---|
| 540–900 s | 3.50 e9 | **+0.475** | **5.01** | +0.702 | +0.310 |
| 300–540 s | 2.27 e9 | +0.106 | 1.44 | +0.241 | +0.007 |
| 240–300 s | 6.82 e8 | −0.021 | −0.22 | +0.156 | −0.150 |
| 120–240 s | 1.51 e9 | −0.026 | −0.35 | −0.012 | −0.035 |
| 0–120 s | 1.54 e9 | −0.047 | −0.89 | −0.224 | +0.063 |
| **all, τ ≥ 300 s** | **5.77 e9** | **+0.329** | **5.56** | +0.520 | +0.191 |
| all, everything | 9.50 e9 | +0.187 | 5.06 | +0.298 | +0.109 |

Robust to the tapered tails (10–90 c only: +0.368 c, t = 5.73; 3–97 c: +0.336;
ATM 45–55 c alone: +0.367, t = 2.95) and positive in 22 of 24 UTC hours (max
|t| = 2.61, below the 24-test Bonferroni threshold of 2.94 — **no intraday
seasonality**).

### 4d. The fee pool

Volume-weighted traded price 49.25 c; volume-weighted taker fee
0.0104 $/contract (quadratic schedule, so the tails are cheap). Over the 70-day
corpus takers paid **$98.8 M ≈ $1.41 M/day** in fees while losing **$254 k/day**
to the passive side. *Fees are 5.6× the entire adverse-selection transfer.* (Fee
formula is the published standard; `fee_type=quadratic, fee_multiplier=1` was
verified from the API by the FLB study, the schedule page itself has never loaded
from this box.)

---

## 5. Trade size and clustering

| statistic | value |
|---|---|
| prints / contracts | 127,423,354 / 9.50 e9 |
| mean / median / p90 / p99 / max clip | 74.6 / 19.2 / 180 / 800 / 532,371 |
| integer-sized prints | 39.2 % |
| prints at a round lot (1, 5, 10, 25, 50, 100, …) | **15.4 %** |
| volume at a whole cent | 72.5 % |
| taker bought YES | 50.88 % |
| active seconds / mean prints per active second / max | 5.52 M / 23.1 / 1,192 |
| **taker-side autocorrelation, print to print** | **+0.537** |
| price-change autocorrelation, print to print | −0.416 |

Only 15 % round lots and 61 % fractional sizes: the flow is algorithmic, not
human round-lot. Taker side is strongly serially correlated (order splitting or
herding) — but that clustering carries no *usable* direction:

| signal (per minute) | β on next-minute Δmid | t | move at 1 sd |
|---|---|---|---|
| big-clip (≥1,000) share, signed | −0.701 | −2.15 | −0.103 c |
| big-clip share, unsigned | +1.006 | 1.98 | +0.088 c |
| log max clip | +0.018 | 0.23 | +0.011 c |
| distinct price levels traded | +0.0008 | 0.31 | +0.016 c |
| **signed order-flow imbalance (contracts)** | −0.361 | −1.90 | **−0.087 c** |
| signed order-flow imbalance (prints) | −0.552 | −1.97 | −0.091 c |

Order-flow imbalance is *contrarian* and tiny; its decile long-short is
+0.017 c gross (t = 0.19), −2.74 c net taker. It only becomes large once the
concurrent BTC move is held fixed (β = −2.15, t = −17.8), which is not tradeable.
Big clips predict **lower** subsequent absolute movement (t = −4.29) — they are
liquidity, not information. The number of distinct price levels traded in a
minute is a strong *volatility* predictor (t = 8.20, +0.41 c of |move| at 1 sd)
but carries no sign.

**Quote flicker** (6-s books): the bid moves in 80.3 % of intervals, the ask in
80.3 %, the mid in 80.8 %; 6.75 distinct bid prices per market-minute out of 9.9
observations. Bid moves reverse next interval 40.7 % of the time (magnitude-weighted
ρ₁ = −0.068), i.e. small changes continue and large ones revert. The touch is in
constant motion, which is why queue position is worth so little here.

---

## 6. Intraday seasonality — none in the microstructure, all of it in τ

| UTC hour | mean volume / market-minute | mean spread | residual b1 | t |
|---|---|---|---|---|
| 02–05 (peak) | 117–122 k | 0.81–0.82 c | −0.11 … +0.02 | −2.67 … 0.37 |
| 09–11 (trough) | 57–60 k | 0.76–0.78 c | −0.07 … 0.00 | −1.81 … 0.02 |
| 14–17 (US) | 92–107 k | 0.78–0.80 c | −0.10 … +0.04 | −2.86 … 0.93 |

Volume is strongly U-shaped in UTC (peak 02–05 Z = US evening, trough 09–11 Z),
BTC vol peaks 14–17 Z, but **the quoted spread is flat (0.75–0.84 c) and no
microstructure coefficient survives a 24-test Bonferroni correction** (largest
|t| = 2.86 for the residual autocorrelation, 2.61 for the maker edge; threshold
2.94). The real "seasonality" is time to expiry:

| τ (min) | mean spread | prints / min | median clip | distinct levels traded |
|---|---|---|---|---|
| 14 | 1.045 c | 1,446 | 21.0 | 19.8 |
| 10 | 0.973 c | 1,202 | 18.0 | 18.4 |
| 5 | 0.649 c | 1,389 | 18.6 | 32.5 |
| 2 | 0.419 c | 1,549 | 21.6 | 42.0 |
| 0 | 0.370 c | 2,085 | 38.7 | 88.7 |

---

## 7. What this says about the flagship (`findings/kalshi-flb-maker.md`)

The maker P&L machinery above reproduces FLB's core quantity on 6.9× the
contracts. FLB's exact policy cell — rest **sells at 11–17 c on both sides**,
τ 4–15 min — is `(yes_px 11–17 & taker bought YES) ∪ (yes_px 83–89 & taker sold YES)`:

| | FLB (`kalshi-flb-maker.md`) | this study, full corpus |
|---|---|---|
| contracts | 54.1 M | **372.3 M** |
| markets | 833 | **5,585** |
| raw-print maker EV | **+3.01 c/ct** | **+1.361 c/ct** |
| market-clustered t | 1.99 | **2.43** |
| first half / second half | +0.3–0.8 / +1.2–2.3 (t) | +2.411 (t=3.44) / **+0.578 (t=0.70)** |

Same sign, still significant, **less than half the magnitude at 6.9× the sample**.
The endgame flip FLB identified is confirmed and sharpened: τ 120–240 s is
−1.870 c (t = −1.99) and τ 0–120 s is −0.373 c, against +2.325 c (t = 2.71) at
τ 540–900 s.

But the longshot band is **not special**. A symmetric maker taking the passive
side of *every* print at τ ≥ 300 s earns +0.329 c (t = 5.56) — a far more robust
t than the longshot cell — and the 11–17 c band's advantage over that baseline is
+1.03 c against a standard error of ≈0.56, i.e. t ≈ 1.8 (the samples overlap, so
that is indicative, not a clean test). Per-cent-level P&L for a maker selling YES
at τ ≥ 300 s, across levels 1–99 c, has **max |t| = 2.39** (level 49 c) out of 99
tests — nothing survives multiplicity. (The only larger t in the curve is the
sub-1-cent bucket: +0.704 c, t = 34, on 106 markets — a naked short-tail position
that simply never lost in this sample, so its t measures the *absence* of an
observed tail, not an edge.) **The edge is effective-spread capture, not a
favourite-longshot anomaly.**

### The decay is the real finding

Weekly OLS trend over the 10 complete weeks (weeks treated as independent):

| cell | c/week | t | + BTC-vol control | first 5 wk | last 5 wk | corr w/ weekly volume |
|---|---|---|---|---|---|---|
| symmetric, all prices, τ≥300 s | **−0.053** | **−3.71** | −0.043 (t=−2.88) | +0.525 | +0.198 | **−0.76** |
| FLB exact cell, τ≥240 s | **−0.333** | **−2.66** | −0.413 (t=−3.06) | +2.375 | +0.663 | −0.61 |
| symmetric, all prices, all τ | −0.029 | −2.57 | −0.019 (t=−1.78) | +0.307 | +0.107 | −0.68 |

The FLB cell by week: 1.36, 3.24, 1.76, 2.69, 2.82, 2.48, 0.49, 1.79, 0.07,
**−1.51** (2026-08-17 → 08-23, the most recent complete week, and the
*highest*-vol week of the sample at σ₁ₘ = 5.07 bps — so this is not a low-vol
artefact). The trend survives controlling for weekly realised vol, and weekly
edge correlates −0.76 with weekly Kalshi volume, which is the signature of
competition arriving rather than of a vol regime.

Ten weekly observations and three cells tested — not conclusive, but it is a
serious flag on a strategy whose deployment case rests on 9.5 weeks of history.

---

## 8. The final-minute settlement-averaging mechanic — and a fill-model trap

KXBTC15M settles on the mean of the sixty 1-second BRTI prints in `[T−60, T)`, so
inside the final minute part of the answer is **already determined**: after `e`
seconds with partial mean `A` and current price `X`,

> `S_hat = (e·A + (60−e)·X)/60`,  `Var(S) = ((60−e)/60)² · σ² · (60−e)/3`

The remaining uncertainty collapses as `(60−e)^{3/2}`, far faster than the
`√τ` any ordinary option model uses. `findings/kalshi-backtest.md` explicitly
never traded τ < 2 min ("final-minute mechanics not modeled"), so this region was
untested. It is also where the passive side stops making money (§4c).

**First pass (`kb_micro_endgame.py`) looked spectacular — and was wrong.**
Fill model: take every print that the exact-averaging model liked by ≥ margin, on
the same side as the observed aggressor (a print at `p` proves `p` was available).
2.88 M print-groups, 1.49 e9 contracts, 6,330 markets:

| τ band | margin | contracts | gross c/ct | net c/ct | t |
|---|---|---|---|---|---|
| 60–120 s | 20 c | 27.7 M | +8.65 | **+7.63** | **3.83** |
| 60–120 s | 10 c | 89.7 M | +4.52 | +3.53 | 3.02 |
| 30–60 s | 15 c | 29.7 M | +5.38 | +4.45 | 2.53 |
| 15–30 s | 20 c | 11.2 M | +6.59 | +5.84 | 2.41 |

**The flaw: taking the same side as an observed print is not a fill model, it is
a selection on informed flow.** Prints happen when someone chooses to be
aggressive; conditioning on "our model agreed with that aggressor's direction"
measures *their* skill, not ours. (For contrast, `kalshi-flb-maker.md`'s fill
model is not exposed to this — it concedes fills rather than selecting them.)

**Second pass (`kb_micro_endgame2.py`) removes the endogeneity.** Entry at the
venue's own quoted bid/ask at two fixed instants where the corpus has quotes for
every market — τ = 60 s and τ = 120 s, the closes of the `min_to_close` 1 and 2
candles. The trade set is now chosen by the model alone. Buy YES at the ask if
`p_model ≥ ask + margin`, sell YES at the bid if `p_model ≤ bid − margin`, taker
fee paid, hold to settlement. 9,850 quote observations, 5,976 markets:

| τ | margin | n | hit | gross c | **net c** | **t** | net H1 (t) | net H2 (t) |
|---|---|---|---|---|---|---|---|---|
| 60 s | 4 | 1,156 | 0.298 | +2.19 | +1.374 | 1.38 | +3.04 (2.02) | +0.05 (0.04) |
| 60 s | 10 | 661 | 0.268 | +2.22 | +1.321 | 0.92 | +3.18 (1.36) | +0.13 (0.07) |
| 60 s | 20 | 255 | 0.247 | +2.95 | +2.034 | 0.78 | +10.20 (1.96) | −1.37 (−0.46) |
| 120 s | 4 | 1,893 | 0.249 | +1.40 | +0.565 | 0.69 | +1.66 (1.39) | −0.37 (−0.34) |
| 120 s | 10 | 792 | 0.232 | +2.10 | +1.185 | 0.89 | +3.35 (1.60) | −0.31 (−0.18) |
| 120 s | 20 | 179 | 0.240 | +2.78 | +1.804 | 0.64 | −0.43 (−0.09) | +2.85 (0.81) |

**Nothing in the 12-cell pre-registered grid clears t = 1.4, and every cell is
positive in the first half and ~zero-or-negative in the second.** And the model
loses the calibration contest outright at both instants:

| instant | Brier(market mid) | Brier(exact-averaging model) | n |
|---|---|---|---|
| τ = 60 s | **0.0440** | 0.0529 | 3,891 |
| τ = 120 s | **0.0614** | 0.0660 | 5,959 |

The market already prices the averaging collapse better than a model that knows
the exact mechanic. The reason is measurable: at τ = 15 s the model's own
remaining uncertainty is σ_S ≈ 0.27 bps while the Bybit-proxy differenced basis
is σ_d = 0.74 bps (`k-basis`) — **the proxy noise is 2.7× the quantity being
forecast**, so the model is confidently wrong exactly where it looks most
confident. Only a live BRTI feed could resolve this, and BRTI history is not free.

**Verdict on the endgame: DEAD, with the strong caveat that it is dead *for a
proxy-based model*.** The one honest positive is the gap-decile table: at τ = 60 s
the top decile of (model − mid) has mean mid 26.5 c and mean settlement 34.2 c
(n = 389), so *something* is there — it is simply not extractable through 0.74 bps
of proxy noise and a 1 c spread.

---

## 9. Honesty / caveats (all load-bearing)

1. **The order-book work is one day.** 64 markets, 9,282 snapshots, 2026-08-23
   08:00 → 2026-08-24 03:00 UTC. Every OBI number, the 6-second autocorrelation,
   the exact effective spread and the flicker statistics inherit that. They are
   internally split-half consistent but they are *one day*.
2. **6-second books are polls, not an event stream.** The `L = 0` row is an upper
   bound on what a real system sees (the book can have changed since the poll)
   and the `L = 6 s` row is a lower bound. The truth for a WebSocket stack is
   between them, and the whole signal lives in that gap.
3. Nothing below 6 seconds is observed anywhere in this corpus.
4. **BTC proxy** = Bybit perp, de-biased on a trailing 4-market median per
   `findings/k-basis.md` (differenced-basis σ = 0.74 bps, 97.8 % outcome match).
   The proxy cannot explain a signal that fails at zero latency.
5. **The fill-weighted maker P&L is an upper bound.** It assumes a proportional
   fill on every print, no queue loss, no inventory limit, no cancel/repost cost,
   no impact of one's own quoting on the flow, and no cross-through penalty
   beyond what the tape already shows. FLB's fill model, which is stricter, turned
   its +3.0 c raw number into +1.4 to +2.6 c per market; the same haircut applies
   here. It is nevertheless the exact aggregate P&L of the whole passive
   population, which is a well-defined and useful object.
6. Taker fee formula is the published standard, un-ceiled (the ceil is per order
   and amortises at any real clip). Maker fee 0, verified from the API by FLB.
7. 70 days, one series, one underlying, one venue. Weekly-trend inference uses
   n = 10.
8. Signal grids were pre-registered (four imbalance definitions × four horizons;
   four reversion signals × two delays × five horizons; six margins × four τ
   bands in the endgame; the whole grid is in `reports/kb_micro.csv`, not just
   the best cell). The `err_l1` / error-correction term, the latency sweep and
   the quote-entry endgame variant were added after seeing the first results —
   three forking paths, all reported in full, and the third one *reversed* a
   positive result rather than rescuing it.
9. **The endgame model is proxy-limited, not necessarily wrong.** σ_S at τ = 15 s
   is 0.27 bps against a 0.74 bps proxy error. Anyone with a real BRTI feed
   should redo §8 before accepting the kill.
10. `data/kb_micro/` holds this study's own intermediates (the Bybit 2026-08-23
   tick archive, parsed books, fine trades, the maker-cell aggregate). Nothing
   under `data/kalshi-fine/` or `data/recorder2/` was written to; both recorder
   heartbeats were verified fresh before and after (8 s and 56 s old at the end).

---

## VERDICT: DEAD — every own-microstructure signal in KXBTC15M is statistically real and economically unusable. Residual (BTC-orthogonal) mean reversion exists at 6 seconds (b1 = −0.30, t = −8.6) and vanishes at 1 minute (b1 = −0.004, t = −0.87 in honestly-predictive form); touch order-book imbalance predicts the next 6-second mid move at t = 7.3 and survives removing the concurrent BTC move — but its half-life is under six seconds (β 0.538 → 0.068 at 6 s latency) and its predictive extremes are 10-contract stub quotes; the binary shows no overshoot to a BTC shock at any horizon (β_k flat at 0.66–0.75 for k = 0…5); and the best decile long-short earns +0.85 c/contract gross mid-to-mid against a 0.79 c quoted spread and a ~1.75 c ATM taker fee, i.e. −2.8 c net. The one economically live object the tape does contain is not a signal but the maker's effective-spread capture (+0.329 c/contract, t = 5.56, at τ ≥ 300 s, ~0 inside two minutes) — and that is **decaying at −0.053 c/week (t = −3.7, −0.043 controlling for vol), with the flagship 11–17 c longshot cell falling from +3.01 c (FLB, 54 M contracts) to +1.36 c (this study, 372 M contracts) and printing −1.51 c in the most recent complete week.** The contract's one
genuinely unique mechanic — the settlement being a 60-second average, so that the
answer is partly determined before expiry — is also dead *for a proxy-based
model*: a model that prices the exact averaging collapse scores a worse Brier
than the market mid at both τ = 60 s (0.0529 vs 0.0440) and τ = 120 s (0.0660 vs
0.0614), and its quote-entry P&L is +0.3 to +2.0 c/contract with t < 1.4 in all
12 pre-registered cells and no second-half survival; the +7.6 c/contract that the
same model shows on self-selected prints is print-selection endogeneity, not edge.

---

## Follow-ups (ranked)

1. **Deployment-gate the decay, not the level.** Re-run `kb_micro_maker.py` weekly
   (it is one duckdb pass over the tape) and treat the weekly symmetric-maker
   series as the flagship's health monitor. If the next four weeks stay near
   +0.15 c the FLB ladder's $67 k/mo point estimate is already stale by ~3×.
2. **Quote-skew overlay for the FLB ladder.** The one place the microstructure
   work has value: touch imbalance predicts +0.36 c at 1 sd over 6 s, which is the
   same order as the maker's entire +0.33 c edge. Test *pulling the threatened
   side when I1 turns against it* inside the existing fill simulator — this is the
   "reprice, don't cancel" follow-up from `cancel-overlay.md` with a signal that
   actually has t = 7 rather than the spot-move triggers that failed at t ≈ 0.
   Gate: it needs a sub-second WS book feed, which nothing on this box has yet.
3. **Record fine books for 3–4 weeks.** Every book conclusion here rests on one
   day and 64 markets. The recorder is already running at 6 s; the marginal cost
   of a month is zero and it converts every §2 number from anecdote to evidence.
   Specifically needed: does I1's 6-second half-life hold across vol regimes, and
   what is the size distribution at the touch conditional on the signal.
4. **Sub-second scale.** The WS `orderbook_delta` channel would give true event
   time. Everything in §2 is measured at a granularity 10–100× coarser than the
   signal's own half-life, so the honest statement is "we cannot see it", not
   "it is not there".
5. **Replicate the maker-P&L machinery on the siblings.** `KXETH15M`, `KXSOL15M`,
   `KXXRP15M`, `KXDOGE15M` have identical mechanics and (per the corpus census)
   thinner books. If the +0.33 c effective-spread capture is larger there and has
   not yet decayed, the capacity constraint moves from "one series, 96 markets/day"
   to a five-underlying portfolio.
6. **Redo the endgame with a real BRTI feed.** §8's kill is proxy-limited by
   construction: at τ = 15 s the quantity being forecast has σ = 0.27 bps and the
   Bybit proxy carries 0.74 bps of differenced error. The gap-decile table still
   shows mean settlement 34.2 c where the mid is 26.5 c (τ = 60 s, n = 389). A
   CF Benchmarks BRTI subscription (or any 1-second feed of the actual index) is
   the single input that could turn this from "cannot see" into "is/is not there",
   and it is the only place in this whole study where more *data quality* rather
   than more *data quantity* would change a verdict.
7. **Test the decay hypothesis directly**: weekly edge correlates −0.76 with
   weekly volume. Pull `open_interest` and unique-counterparty proxies per week
   and see whether the passive side is getting more crowded (more depth at the
   touch, faster quote turnover) rather than the flow getting smarter.

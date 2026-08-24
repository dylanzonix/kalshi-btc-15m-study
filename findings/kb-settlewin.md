# kb-settlewin — the Kalshi BTC settlement window as a distinct phenomenon

**Date:** 2026-08-24. **Study type:** market-integrity characterisation / detection.
**This is a DEFENSIVE study.** It asks whether BTC behaves anomalously during the
60-second windows that decide Kalshi's BTC binaries, and whether anyone appears to be
exploiting them. It does not propose, design, or evaluate any activity intended to
influence a settlement price. Where the arithmetic of such activity is given, it is
given at order-of-magnitude level for the purpose of judging whether the risk is
material to *us*.

**Code:** `research/kb_settlewin.py` (stages `binpanel sec mkt mkt2 extra econ hedge
ramp2 probe report`).
**Report:** `reports/kb_settlewin.csv` (2,776 rows, 34 sections) +
`reports/kb_settlewin_multiplicity.csv`.
**Data:** entirely from disk — `data/kalshi_corpus/{markets,candles,trades,basis,
btc_1s,ladders_markets,ladder_snapshots}.parquet`, `data/raw/monthly|daily/klines/`
(BTC/ETH/SOL/DOGE/XRP 1m, Sep-2024 → Aug-2026), and read-only reads of
`data/kalshi-fine/` order books. **Zero API calls of any kind** (both live recorders'
heartbeats untouched throughout).

---

## 0. The object

Kalshi settles KXBTC15M (96/day) and the KXBTCD/KXBTC hourly ladders (24/day) on the
**simple average of the sixty 1-second CF Benchmarks BRTI prints in `[T−60s, T)`**,
where T is a publicly scheduled quarter-hour. `k-basis` confirmed the window
empirically (a 1-D scan over width and offset lands on width 60 s centred 32 s before
expiry, split-half stable). At a :00 boundary that single 60-second average
simultaneously settles a 15-minute market (median OI 402k contracts), an ~188-strike
hourly ladder (median summed OI 616k), and the KXBTC range series — and it also
becomes the **strike** of the next 15-minute market. So there is a known, scheduled,
60-second window, 96 times a day, on which ~$1M–$3M of binary payoff turns.

The four questions the angle poses, and the answers this study reaches:

| question | answer |
|---|---|
| (1) Is BTC's vol / volume / order flow anomalous in the window vs matched controls? | **No.** The settlement minute is at the *trough* of a strong intra-quarter-hour sawtooth that is fully present in 2024, before these markets mattered. |
| (2) Does any anomaly scale with the open interest at stake? | **No**, once the hour-boundary confound is removed. The naive "stake" effect is 100 % the :00 boundary; within a boundary type, stake has zero effect. |
| (3) Is it concentrated in near-the-money markets? | **No** on every settlement-*price* measure. One small symmetric-volatility cell survives (§6) and has a benign reading. |
| (4) Is Kalshi MM hedging flow visible near expiry? | **It cannot exist.** An ATM binary's delta at T−60 s is ~$790M per $1M of position — 300–800× the entire offshore volume traded in the window. These are unhedgeable; MMs must warehouse. |

## 1. Identification: four independent controls, chosen before looking

Everything at a settlement boundary is confounded with *being a quarter-hour boundary*,
which is a focal point for the whole crypto market. Four controls were used, each of
which breaks a different confound:

| control | breaks | n |
|---|---|---|
| **adjacent minute** `[T−120, T−60)` | slow vol regime, time-of-day, day | 5,712 boundaries |
| **pseudo-boundary** at `T−450` (minute 7–8 of the quarter) | "being a settlement window" while holding the quarter fixed | 6,111 |
| **venue-maintenance placebo** — Thursdays 07:00–09:00 UTC, when Kalshi is down and *no* BTC market settles on that quarter-hour | the presence of the stake itself, holding the calendar boundary fixed | 93 boundaries / 10 Thursdays |
| **pre-existence era + cross-asset** — Binance 1m for BTC/ETH/SOL/DOGE/XRP, Sep-2024 → Aug-2026 | everything Kalshi-specific: the effect must be absent in 2024 and weak on assets whose Kalshi crypto series are a small fraction of BTC's | 1.04M bars/asset |

All inference is **market- or day-clustered**; `k-basis §8` shows consecutive markets'
proxy errors are correlated at lag 1 (−0.34) because they share a 60-second boundary,
so market-minute standard errors would be badly understated.

## 2. Q1 — the settlement window is the *quietest* minute of its quarter hour

Binance 1m, log-demeaned within (day × hour) so only the intra-hour shape survives.
Contrast = minutes {14, 29, 44} (the KXBTC15M settlement windows that are not also
hour boundaries) minus every other non-:59 minute, day-clustered:

| era | log range | log quote volume | log \|return\| | n days |
|---|---|---|---|---|
| 2024 H2 | **−0.241** (t = −23.3) | −0.174 (t = −24.4) | −0.357 | 122 |
| 2025 H1 | −0.242 | −0.167 | −0.318 | 181 |
| 2025 H2 | −0.288 | −0.160 | −0.441 | 184 |
| 2026 H1 | −0.179 | −0.070 | −0.168 | 151 |
| 2026 corpus window | **−0.199** (t = −8.7) | −0.109 (t = −8.2) | −0.213 | 68 |

The minute in which BTC's settlement price is being fixed carries **16–25 % less range
and 7–16 % less volume** than the average minute of its hour (log −0.179 … −0.288
and −0.070 … −0.174) — and did so identically
in 2024. The whole shape is a sawtooth that peaks at :00/:15/:30/:45 and decays into
the boundary; the settlement window sits in the trough. This is the opposite of what a
stake-driven anomaly looks like.

At 1-second resolution on the corpus window (Bybit tick tape, 5,712 boundaries,
day-clustered), window vs the immediately preceding minute:

| metric | boundaries **with** an expiring market | boundaries **with none** (Kalshi down) |
|---|---|---|
| realised vol | **−4.1 %** (t = −2.66, n = 5,621) | +7.7 % (t = 1.29, n = 91) |
| quote volume | −3.9 % (t = −2.44) | +15.6 % (t = 2.22) |
| trade count | −5.5 % (t = −5.36) | +7.0 % (t = 1.33) |

The maintenance placebo done honestly — at the **day** level, because all 93 no-market
boundaries live on only 10 Thursdays, so a boundary-level t is fiction:

| metric | Thursdays (Kalshi down) | other days (Kalshi up) | difference | t | n days |
|---|---|---|---|---|---|
| log rv ratio | +0.132 | −0.005 | +0.137 | 1.25 | 10 vs 57 |
| log qv ratio | +0.149 | +0.042 | +0.108 | 1.27 | 10 vs 57 |
| log trades ratio | +0.109 | +0.030 | +0.079 | 1.31 | 10 vs 57 |

Every sign says quarter-hour boundaries are *less* active when a Kalshi settlement is
attached, not more. Nothing is significant at n = 10 Thursdays; the useful reading is
the bound — the 95 % interval on the rv effect is roughly [−0.08, +0.35] in logs, so a
Kalshi-presence effect **larger than ~+8 % on window range is ruled out**, and the
point estimate is negative.

## 3. Q2 — the "stake effect" is entirely the hour-boundary confound

Total stake settling on a boundary is bimodal: ~402k contracts at :15/:30/:45, ~1.02M
at :00 (15-minute market + hourly ladder). 71 % of the top stake quintile is simply
the :00 boundaries. Regressions are per **1 SD** of the regressor, controlling for
trailing 15-minute realised vol, day-clustered:

| stake regressor | sample | log rv ratio | log qv ratio | log trades ratio |
|---|---|---|---|---|
| log(total stake) — **confounded** | all, n=5,889 | **+0.036 (t=2.89)** | +0.035 (t=2.40) | +0.032 (t=3.55) |
| log(15-min OI) | :15/:30/:45 only, n=4,437 | −0.013 (t=−0.83) | −0.004 (t=−0.22) | −0.010 (t=−0.86) |
| log(15-min OI) | :00 only, n=1,452 | −0.005 (t=−0.15) | −0.010 (t=−0.33) | +0.001 (t=0.03) |
| **log(hourly-ladder OI)** (0.06M–2.8M, a 48× range) | :00 only, n=1,452 | −0.001 (t=−0.04) | +0.015 (t=0.59) | +0.006 (t=0.43) |
| **log(ladder OI genuinely *in play* at T−60)** — Σ OI_k·p_k(1−p_k) from the T−60 quote curve | :00 only, n=322 events | −0.052 (t=−0.76) | −0.020 (t=−0.33) | −0.019 (t=−0.40) |

Read down the column: the effect is +0.036 when stake is allowed to proxy for "it is
the top of the hour", and **zero, with the sign flipping negative, in every design that
holds the boundary type fixed**. The hourly ladder varies 48-fold in OI across :00
expiries and moves nothing. The interaction the angle asks for — bigger stakes ⇒ bigger
anomaly — is not there.

## 4. Q3 — no near-the-money concentration in any settlement-price measure

Moneyness is measured by **Kalshi's own mid at T−60 s** (candle bar `min_to_close = 1`).
No proxy, no look-ahead, and it is the market's own statement of how close to a coin
flip the outcome is. It is heavily bimodal — only **3.7 %** of markets have mid ∈
[0.35, 0.65] at T−60, 7.9 % in [0.2, 0.8] — because by then 95 % of the outcome is
already known (k-basis §9).

Mean |official − offshore residual| (§5) by moneyness bucket, day-clustered:

| \|mid−0.5\| at T−60 | n | mean \|push_off\| bps | mean \|differenced residual\| bps |
|---|---|---|---|
| ≤ 0.05 (**most flippable**) | 78 | **0.542** | 0.519 |
| 0.05–0.10 | 76 | **0.508** | 0.464 |
| 0.10–0.20 | 150 | 0.666 | 0.638 |
| 0.20–0.30 | 163 | 0.627 | 0.568 |
| 0.30–0.40 | 231 | 0.559 | 0.512 |
| > 0.40 (pinned, unflippable) | 5,136 | 0.594 | 0.593 |

Flat, with the two most flippable buckets the **lowest**. Continuous version: the
"in-play" measure `p(1−p)` from the T−60 mid has coefficient −0.001 (t = −0.14) on
|push_off| and −0.018 to −0.025 (t ≈ −1.1 to −1.8) on window realised vol — near-ATM
windows are, if anything, marginally quieter.

**Excess outcome flips.** k-basis established that the offshore proxy calls 97.8 % of
settlements correctly with a Gaussian error of σ_d = 0.74 bps. Systematic pushing near
the money must show up as flips in excess of that Gaussian, concentrated in high-stake
markets. By stake quintile (n ≈ 1,176 each):

| stake quintile | median stake (contracts) | proxy called it wrong | Gaussian prediction | **excess** |
|---|---|---|---|---|
| 1 | 258k | 3.06 % | 2.97 % | +0.09 pp |
| 2 | 371k | 2.21 % | 2.71 % | −0.50 pp |
| 3 | 467k | 1.70 % | 1.81 % | −0.11 pp |
| 4 | 614k | 1.19 % | 1.53 % | −0.34 pp |
| 5 | **1,115k** | 1.87 % | 1.56 % | **+0.31 pp** |

No gradient, no excess. Same by |official move| bucket (−1.2 pp to +0.4 pp).

## 5. The sharpest test: the official-vs-offshore residual, and whether Kalshi flow leads it

BRTI is a consolidation of **US spot venues**. Bybit's USDT perp is an entirely
different venue with a different participant set. Define

- `push_off` = −(level basis − trailing median of the level basis over the 4 prior
  markets), i.e. **how far the official BRTI print sat above what the offshore tape
  implied**, after causally removing the slow basis drift (k-basis §4). Measured
  std = 0.771 bps, mean +0.004 (t = 0.47), kurtosis 1.19.
- `push_diff` = −differenced basis (uses this market's own published strike leg).
  std = 0.750 bps.

A push confined to BRTI's US constituents lands in these residuals and nowhere else;
genuine information about BTC moves *both* tapes and cancels out.

The identifying contrast is **timing**: a participant who pre-positions on Kalshi and
then pushes must trade **before** the window opens. A participant who merely has the
live BRTI feed (which we do not) can only react **inside** it. Regressions are per 1 SD
of the imbalance, controlling for trailing vol and the 4-minute trend into T−60,
day-clustered:

| predictor | sample | β on `push_off` (bps/SD) | t |
|---|---|---|---|
| **pre-window** taker imbalance, T−300→T−60 | all, n = 5,834 | **+0.005** | **0.43** |
| pre-window imbalance | mid60 ∈ [0.2, 0.8], n = 464 | +0.055 | 1.56 |
| pre-window imbalance | mid60 ∈ [0.35, 0.65], n = 220 | −0.007 | −0.14 |
| pre-window imbalance | stake top 20 %, n = 1,175 | −0.009 | −0.30 |
| sign(pre-window imbalance), 5 % tails | n = 584 | +0.002 bps | 0.05 |
| sign(pre-window imbalance), 10 % tails | n = 1,168 | +0.015 bps | 0.65 |
| **in-window** imbalance, T−60→T | all, n = 5,834 | **+0.034** | **2.96** |
| in-window imbalance | mid60 ∈ [0.2, 0.8] | **+0.125** | **3.60** |
| in-window imbalance | mid60 ∈ [0.35, 0.65] | +0.116 | 2.10 |
| *placebo*: pre-window flow → **next** market's residual | n = 5,546 | −0.052 | −0.79 |
| *placebo*: pre-window flow → **previous** window's residual | n = 5,546 | +0.108 | 1.55 |

**Pre-window positioning has no predictive power for the settlement-window residual —
in the full sample, in the near-the-money subsets where it would matter, and in the
extreme-flow tails where a large directional position was actually taken.** In-window
flow does track the residual, robustly and more strongly near the money. That is
*reactive*: it is the signature of somebody watching the official index in real time
while it is being computed and trading Kalshi against it. It is a real information
asymmetry (§9), but it is not pushing.

## 6. Reversal — the classic manipulation signature — is absent

If the print is pushed, the push must revert. For a random walk, regressing the
post-window return `ln(P(T+60)/A)` on the window push `ln(A/P(T−60))`, where A is the
60-second average, has an **analytic slope of +0.5**. Verified empirically at the
pseudo-boundaries: **0.523 ± 0.037**.

| window | slope | t vs the +0.5 null | n |
|---|---|---|---|
| settlement, market attached | 0.444 | −0.98 | 5,621 |
| settlement, Kalshi down | 1.140 | +1.69 | 91 |
| pseudo-boundary T−450 | 0.523 | +0.62 | 6,111 |
| near-the-money (\|mid−0.5\| ≤ 0.10) | 0.779 | +0.75 | 154 |
| in-play `p(1−p)` top decile | 0.617 | +0.60 | 582 |
| :15 / :30 / :45 OI terciles (low→high) | 0.607 / 0.490 / 0.451 | +0.68 / −0.10 / −0.43 | 1,479 each |

Nothing. **The one cell that looked like reversal** — :00 boundaries, top hourly-ladder
OI tercile, slope −0.224 (t vs null = −2.59), and negative in both halves — is killed by
the cross-asset placebo. Using a 1-minute approximation of the same statistic on all
five majors in the corpus era:

| boundary | BTC | ETH | SOL | XRP | DOGE |
|---|---|---|---|---|---|
| **hour :59→:00** | 0.162 | 0.144 | 0.284 | 0.246 | 0.207 |
| :14→:15 | 0.571 | 0.579 | 0.547 | 0.369 | 0.558 |
| :29→:30 | 0.856 | 0.675 | 0.595 | 0.589 | 0.449 |
| :44→:45 | 0.760 | 0.769 | 0.662 | 0.525 | 0.512 |

Every asset shows the same collapse of continuation at the top of the hour, DOGE
included. BTC is not distinguished. It is a market-wide hourly microstructure effect.

## 7. The one thing that *did* change — and why it is not Kalshi

The step from minute :58 to minute :59 (i.e. **into** the hourly BRTI window) reversed
sign in 2026. Day-level means of the log step, DiD against 2024 H2:

| era | :58→:59 step, log range | DiD vs 2024H2 | log quote volume | DiD |
|---|---|---|---|---|
| 2024 H2 | −0.057 | — | +0.019 | — |
| 2025 H1 | −0.025 | +0.031 (t=1.15) | +0.035 | +0.015 (t=0.78) |
| 2025 H2 | −0.036 | +0.020 (t=0.65) | +0.043 | +0.023 (t=1.19) |
| 2026 H1 | **+0.109** | **+0.166 (t=4.72)** | **+0.180** | **+0.161 (t=7.08)** |
| 2026 corpus | **+0.188** | **+0.245 (t=4.88)** | **+0.147** | **+0.128 (t=4.37)** |

Real and large: the final minute before the top of the hour went from ≈5.5 % *below* its
predecessor to ≈21 % *above*. Two falsification tests both fail the Kalshi story:

1. **Within BTC, the effect is not proportional to Kalshi stake.** KXBTC15M settles
   with identical mechanics and identical stake at :14, :29, :44 and :59. The 2026
   DiD on log range is **+0.245 at :59, +0.10 at :44, +0.06 at :29, −0.00 at :14**.
   A stake-driven mechanism cannot produce a 5:1 spread across four identical stakes.
2. **Across assets, everybody has it.** 2026-corpus DiD on the :58→:59 step, log range:
   BTC +0.24 (t=4.9), XRP +0.06 (t=2.7), DOGE +0.06 (t=2.8), SOL +0.05 (t=2.5),
   ETH +0.04 (t=1.5). Same sign, same era, on assets whose Kalshi crypto series are a
   small fraction of BTC's. And the same DiD is positive at :29 and :44 on all five.

So a genuine, market-wide change in top-of-the-hour crypto microstructure arrived in
2026 H1 — hourly funding, hourly algo cycles, the general growth of hourly-settled
products are all live candidates and this study cannot separate them. It coincides
with the hourly BRTI window, and it is **not** attributable to the stake on it.

## 8. Q4 — hedging flow: the binaries are unhedgeable, so there is none

For an ATM binary, USD delta per N contracts is `N·φ(0)/(σ√τ)`. With
σ₁₅ = 19.60 bps (k-basis):

| time to expiry | σ remaining | **USD delta per $1M of ATM position** |
|---|---|---|
| 15 min | 19.6 bps | $204 M |
| 10 min | 16.0 bps | $249 M |
| 5 min | 11.3 bps | $353 M |
| 2 min | 7.2 bps | $557 M |
| **1 min** | 5.1 bps | **$788 M** |
| 30 s | 3.6 bps | $1,115 M |

Against that: the median 15-minute market carries **402k contracts** of OI, implying
**$320 M** of ATM delta at T−60 s, while the entire offshore tape trades a median of
**$1.14 M** in that window and **$26.5 M** over the whole 15 minutes. The delta is
**281× the window's total volume and 12× the market's whole 15-minute volume** — and
those are *whole-market* comparisons; even a maker holding 1 % of OI net would need to
trade 3× the window's entire volume.

The conclusion is structural, not statistical: **nobody delta-hedges a binary into
expiry, because it is arithmetically impossible.** Kalshi MMs must run flat in
contracts and warehouse the residual. There is therefore no predictable hedging flow
into the settlement window to look for, which is consistent with §2 finding none. It
also explains the FLB study's endgame result from the other side: the last-minutes
adverse selection makers suffer is *warehoused* risk, not hedging.

## 9. A trap worth recording: the test that looks like a smoking gun and isn't

An early, natural-looking statistic: among the 118 markets where the offshore proxy
called the settlement wrong, **68.6 %** resolved in the direction of the pre-window
Kalshi taker imbalance, against a 45.4 % base rate — t = 4.0, day-clustered. Paired
version: the official outcome aligns with pre-window flow **+10.1 pp more often than
the proxy outcome does** among markets finishing within 1 bps of strike (t = 4.12).

Both are artifacts. `proxy = official + noise`. Pre-window Kalshi flow is *informed*
about the true outcome (k-basis §9: at T−300 the tape already calls 83.7 % of
settlements). Any variable correlated with the truth will align with the truth more
often than with a noisy copy of the truth, and conditioning on "the proxy was wrong"
selects exactly the markets where the noise dominated. The apparent effect is pure
attenuation. It is also, separately, a **collider**: conditioning on |official move|
being small conditions on a common child of the flow's information and the price level.

The valid version of the same question is the residual regression in §5 — which is
orthogonal to the outcome by construction — and it is zero. Recording this because it
is precisely the shape of a false ALIVE.

## 10. Economics — why this is not worth doing, in numbers

Order-of-magnitude only, and deliberately not operational.

**Payoff side.** To profit from a flipped settlement you need a large one-sided Kalshi
position first, and that is measurable. Sweeping the live KXBTC15M book
(`data/kalshi-fine/`, 79 markets, 66 with usable snapshots at each horizon), median
average price paid and slippage vs the touch:

| contracts | at T−600 s | at T−300 s | % of markets fillable at all (T−300) |
|---|---|---|---|
| 10k | +0.97 c | +0.97 c | 100 % |
| 50k | +6.49 c | +5.05 c | 100 % |
| 100k | +13.3 c | +11.2 c | 98 % |
| 200k | +24.8 c | +23.9 c | 95 % |
| 400k | +39.8 c | +44.7 c | 76 % |

Acquiring 200k contracts costs ~$48k of slippage before anything else happens, and is
plainly visible as a ~24-cent move in a market whose whole point is that it is a coin
flip. The **chained-strike mechanic is a second deterrent**: the same 60-second average
that settles market *i* becomes the strike of market *i+1*, so any push is handed
straight back as an equal and opposite move in the next contract's moneyness.

**Cost side.** Kyle-λ on Binance's BTCUSDT perp over the corpus window (regression of
1-minute log return in bps on net taker flow in $M, 97,920 bars, day-clustered):
**0.528 bps per $1M** (t = 20.2) — i.e. ~$1.9M of net one-way aggression per bps.
That number is for the *deepest single offshore venue*; BRTI is a consolidation of US
spot venues that are individually far thinner but are continuously arbitraged against
the offshore price, and the dislocation would have to be *held for the full 60-second
averaging window* against that arbitrage, not merely printed once. The single-venue λ
is therefore a lower bound on cost by an unknown but large factor, and it is also
contaminated by information (flow moves price partly because it is informed).

The honest summary: the barrier is not one clean number; it is the combination of a
visible, expensive Kalshi footprint, a multi-venue index that must be held dislocated
for a full minute against arbitrage, a settlement mechanic that recycles the push into
the next contract's strike, and the fact that this is a CFTC-regulated DCM where such
conduct is prosecutable. **And the empirical result is that it is not happening.**

## 11. Multiplicity

85 tests in the pre-defined primary family (§2–§6 regressions). Bonferroni |t| cutoff
= **3.44**. Benjamini–Hochberg at FDR 10 % leaves 9 survivors
(`reports/kb_settlewin_multiplicity.csv`), of which:

- **6** are boundary-type contrasts (:00 vs :15/:30) — the hour-boundary effect,
  falsified as Kalshi-driven in §7.
- **1** is `in-window flow → residual` (t = 2.96) — real, reactive, discussed in §9/§12.
- **1** is `settlement reversal, top ladder-OI tercile` (t = −2.59) — killed by the
  cross-asset placebo in §6.
- **1** is `stake × in-play → window rv-ratio` (t = 2.83) — see below.

**The `stake × in-play` cell, honestly.** Within :15/:30/:45 boundaries only (no hour
confound), window realised vol scaled by the market's own trailing 15-minute vol rises
+0.024 per SD-product of log(stake) × p(1−p), t = 3.43; the pseudo-boundary placebo is
−0.003 (t = −0.53) and a "p(1−p) of the *next* market" placebo is −0.007 (t = −0.86);
split-half +0.015 (t = 1.85) / +0.023 (t = 1.91); with free vol controls instead of a
fixed normaliser it is +0.027 (t = 2.75). So it is not a normaliser artifact. But it is
**+2–3 % of window realised volatility**, it is **symmetric** — the same interaction on
the signed residual `push_off` is +0.007 (t = 0.59) and on |push_off| is −0.002
(t = −0.22) — and near-ATM markets show *more* post-window continuation, not reversal.
The natural reading is that high-OI markets that are still a coin flip 60 seconds out
are the genuinely uncertain ones, and uncertain moments are more volatile. That is what
"uncertain" means, not a manipulation signature. It is flagged as a follow-up, not a
finding, and it is the single cell in the entire study pointing the hypothesised way.

## 12. What this means for OUR strategies (the actionable half)

1. **The settlement-window manipulation risk is not the risk.** Nothing in a
   5,700-boundary panel with four independent controls says BTC is being pushed into
   Kalshi settlements. Strategies do not need a manipulation premium on terminal
   positions, and the FLB ladder's T−4 cutoff is not defending against this.
2. **The real, measured asymmetry is index access, and it is large.** At T−60 s the
   total remaining uncertainty about the settlement is σ ≈ 2.66 bps (k-basis §9), of
   which **0.74 bps is irreducible offshore-proxy error**. At the money that is
   `φ(0)·0.74/2.66 = 11.1 percentage points of probability` — an **11-cent** fair-value
   uncertainty on a 50-cent contract that a holder of the live BRTI feed simply does
   not have. §5 shows somebody is trading on exactly that: in-window Kalshi flow
   tracks the official-vs-offshore residual at t = 3.6 in near-ATM markets.
   **Concrete rule: do not rest or lift near 50 c inside the final 60 seconds while
   pricing off an offshore tape.** The exposure is rare (3.7 % of markets are
   mid ∈ [0.35, 0.65] at T−60; 7.9 % in [0.2, 0.8]) but it is the worst 11 cents in
   the series.
3. **Terminal near-the-money positions carry an extra risk premium — from basis, not
   from manipulation.** Size it as 11 pp at T−60 ATM, decaying as
   `φ(0)·0.74/σ_τ` with σ_τ = 19.6·√(τ/15) bps: 4.1 pp at τ = 2 min, 2.6 pp at 5 min,
   1.8 pp at 10 min (k-basis §6b).
4. **Do not build a BTC-side settlement-window signal.** Realised vol, volume and trade
   count in the window are *below* the adjacent minute, and none of them respond to
   stake or moneyness. There is no exploitable window effect on the underlying.
5. **Watch the hour boundary, not the stake.** §7's structural change is real, is
   market-wide, and arrived in 2026 H1. Any model whose vol input is estimated from
   adjacent minutes will misprice the :59 minute by ~21 % of range today and would have
   misestimated it the other way in 2024. That is a live model-maintenance item.
6. **Monitoring, cheaply.** The two statistics that would detect an actual regime change
   are `pre-window imbalance → push_off` and the settlement-window reversal slope vs
   the +0.5 null, per week. Both are one line of the existing panel. If a push regime
   ever starts, those move first.

## 13. Honesty / caveats

1. **The offshore tape is not BRTI.** Every "push" statistic is Bybit-vs-official.
   A manipulation that moved *all* venues identically (offshore included) would be
   invisible to `push_off` — but it would then have to show in the §2/§3 activity
   measures and in the §6 reversal, and it does not.
2. **The residual's floor is construction, not conduct.** BRTI is book-based and
   consolidated; every proxy here is trade-based on one venue. k-basis puts the
   irreducible differenced error at 0.74 bps and this study reproduces 0.750/0.771.
   A push smaller than ~0.5 bps is below this study's resolution. That is exactly the
   size that would flip the ~4 % of markets sitting within 0.5 bps of strike, so
   **sub-0.5 bps pushing on individual markets cannot be excluded** — only systematic,
   stake-scaled or moneyness-scaled pushing can.
3. **The maintenance placebo is 10 Thursdays.** It bounds rather than measures.
4. **Kalshi book depth is 1.3 days** (`data/kalshi-fine/`, 79 markets). The §10 sweep
   costs are indicative; that file is another study's live recorder and was read only.
5. **The `stake × in-play` cell (§11) is unresolved** and is the one result that could
   turn into something with more data.
6. **Attribution in §7 is open.** The study proves the 2026 hourly change is *not*
   proportional to Kalshi stake and *not* BTC-specific; it does not identify the cause.
7. 69 days of Kalshi data, one venue, one underlying for the settlement tests
   (2 years and 5 assets for the seasonality/placebo tests). One vol regime.
8. `open_interest` on the ladder is end-of-life OI; the T−60 in-play measure uses the
   T−60 quote curve but per-strike OI carried from the last bar at or before T−60.
9. Two known bugs were found and fixed during the study (a missing `cumsum` in the
   window-average helper, which produced a spurious −1.0 reversal slope, and a
   log-price offset mismatch). Both are visible in the module's history of the
   `win()` helper; all reported numbers are post-fix.

## VERDICT: DEAD (as a manipulation/anomaly hypothesis) — the Kalshi BTC settlement window is not anomalous: the 60 seconds that fix the print carry 16–25 % LESS range and 7–16 % less volume than the average minute of their hour, a sawtooth that is fully present in 2024 before these markets existed; the apparent "bigger stakes ⇒ bigger anomaly" effect (+0.036/SD, t=2.89) is 100 % the top-of-the-hour confound and collapses to zero (−0.001, t=−0.04) when the hourly ladder's 48-fold OI variation is used within :00 boundaries; there is no near-the-money concentration (mean |official-vs-offshore residual| is FLAT at 0.51–0.67 bps and LOWEST in the two most flippable buckets), no excess outcome flips by stake quintile (−0.5 to +0.3 pp vs the Gaussian), no reversal (slope 0.444 vs an analytic and empirically verified +0.5 null), and — the sharpest test — pre-window Kalshi order-flow imbalance has ZERO predictive power for the settlement-window residual (+0.005 bps/SD, t=0.43; −0.007, t=−0.14 near the money; +0.002 bps in the 5 % flow tails). Kalshi MM hedging flow cannot exist near expiry: an ATM binary's delta is $788M per $1M of position at T−60 s, 281× the entire offshore volume traded in that window. The one genuinely new structural fact — the final minute before the TOP OF THE HOUR flipped from −5.5 % to +21 % of adjacent-minute range in 2026 H1 (DiD t=4.7–7.1) — is falsified as Kalshi-driven twice over: it is 5× larger at :59 than at :14/:29/:44 despite identical KXBTC15M stake, and it appears with the same sign and timing on ETH, SOL, XRP and DOGE. **The actionable risk is not manipulation but index access: at T−60 s an ATM contract carries an 11.1-percentage-point fair-value error for anyone pricing off an offshore tape, and in-window Kalshi flow demonstrably tracks the official-vs-offshore residual (t=3.6 near ATM) — so never rest or lift near 50 c inside the final 60 seconds off a proxy price.**

## Follow-ups (ranked)

1. **Resolve the `stake × in-play` cell.** +2–3 % of window realised vol, split-half
   consistent, placebo-clean, symmetric. Needs (a) the corpus extended forward another
   ~10 weeks, (b) replication on the KXETHD/KXSOLD siblings where stake is an order of
   magnitude smaller — if the coefficient does not scale down with stake across series,
   it is endogenous uncertainty, and the question closes.
2. **Buy or borrow one month of real BRTI ticks.** It would convert the 0.74 bps
   irreducible residual into an actual measurement of the index's own within-window
   path, turn §5's reactive in-window result into a lead-lag at 1-second resolution,
   and lower the detection floor from ~0.5 bps to ~0.05 bps. This is the single highest-
   value data purchase in the whole KXBTC campaign — it is also worth ~11 cents of
   fair value on ATM terminal positions, i.e. it pays for itself as a *pricing* input
   independent of any detection use.
3. **Attribute the 2026 hourly change (§7).** Test against Hyperliquid's hourly funding
   timestamps, hourly TWAP/VWAP cycles, and the growth of hourly-settled prediction
   markets. Any model estimating settlement-window vol from adjacent minutes is
   currently ~21 % wrong at :59 and needs this.
4. **Standing monitor.** Weekly `pre-window imbalance → push_off` β and the
   settlement-window reversal slope, both already one line of `kb_panel.parquet`.
   A push regime would move these before it moved anything a P&L would notice.
5. **Replicate the whole battery on the ETH/SOL/XRP/DOGE 15-minute and hourly series.**
   Same mechanics, ~10× less stake — the ideal negative control for anything that
   later looks positive on BTC, and it multiplies the effective n for the near-ATM
   tests, which is where every design here ran out of power (n = 154–464).
6. **Re-run §5's in-window flow result with the 5–10 s `data/kalshi-fine` books** once
   they cover a few weeks: the sub-minute version separates "reacting to the official
   index" from "reacting to the offshore tape faster than we do", which matters for
   whether the 11-cent gap is index access or plain latency.

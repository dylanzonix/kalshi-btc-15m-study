# kb-xsec — cross-sectional and portfolio structure across SIMULTANEOUSLY-LIVE Kalshi BTC markets

**Date:** 2026-08-24. **Study type:** cross-market relative value + portfolio structure.
Every previous KXBTC15M/KXBTCD study looked at one instrument at a time. This one asks
whether the instruments that are live *at the same instant* on the *same settlement print*
are mutually consistent, whether their disagreements are tradeable, and how their risks
add up.

**Code:** `research/kb_xsec.py` (curve rebuild + cross-market join + joint-CDF fit),
`kb_xsec_an.py` (identity, arb, relative value), `kb_xsec_an2.py` (dispersion,
convergence, mirror RV, monotonicity), `kb_xsec_depth.py` (book depth from the live
recorders), `kb_xsec_live.py` (5-second re-measurement with real size),
`kb_xsec_kxbtc.py` (the KXBTC↔KXBTCD bucket identity), `kb_xsec_alts.py` (five-series
settlement chains), `kb_xsec_port.py` (portfolio / Kelly).
**Reports:** `reports/kb_xsec.csv`, `kb_xsec_tight.csv`, `kb_xsec_dispersion.csv`,
`kb_xsec_live.csv`, `kb_xsec_alts.csv`, `kb_xsec_port.csv`.

Offline over the existing corpora except two small, pre-registered, read-only signed GET
pulls (§8): 767 KXBTC bucket candle requests and ~3,000 for the five 15-minute series'
settlement chains + a 600-market candle sample.

---

## 0. The four questions, and the short answers

| # | question | answer |
|---|---|---|
| 1 | Is a contract's deviation from a **joint risk-neutral fit** to all live BTC contracts predictive? | **DEAD.** The joint fit is a *worse* forecaster than the raw quotes it is fitted to (Brier 0.0944 vs 0.0918); deviation does not predict the strike's own outcome (β=0.007, t=−0.09); it mean-reverts in the quote at β=−0.025/min, worth ~0.15c against ~2.4c of round-trip cost. Executable net **−2.3 to −2.7c in all 12 grid cells.** |
| 2 | Is there a stable **rich/cheap map** across the ladder? | **One cell, and it is a tick artifact more than an alpha.** Symmetrised over 727 events, the only significant bucket is the 0–3c deep tail (buyer EV −0.59c on a 1.87c mid, day-clustered t=−3.5, n=108k). Executable as a maker it is +1.11c/ct (t=6.6, split-half stable) — but mean ask 2.37c vs 1.26c fair value **is** the 1c tick, so it is queue rent, not a surface anomaly, and it is unfill-modelled. MARGINAL, gated. |
| 3 | **Cross-asset** implied vs realised vol ratios | Realised ratios measured *exactly* off each series' own settlement chain (BTC 19.6bps/15min; ETH ×1.35, SOL ×1.53, DOGE ×1.57, XRP ×1.66). Implied ratios, from a scale-free estimator needing no spot tape, sit within 0.94–1.25 of BTC's — inside the realised ratio's own day-to-day dispersion (sd 0.21–0.78), so no relative-vol trade, and the joint tail is extreme: **all five series simultaneously in their own top-5% |move| on 1.46% of windows vs 0.00003% under independence — a 46,861× excess.** |
| 4 | **Portfolio** across the 96 daily markets | The 96 are **serially independent** (|autocorr| ≤ 0.03 at lags 1–12; effective independent bets/day = 117 of 95) because the chained strike resets every 15 minutes. The 15-minute chain is also **uncorrelated with the simultaneous hourly ladder** (ρ = −0.067; 19 of 726 hours both-negative vs 20.6 expected). Calibrated Kelly: f\*=0.38 of the $3,500 per-market collateral → full-Kelly bankroll **$9.2k**, quarter-Kelly $37k, 69-day max drawdown **−$10.6k**, worst day −$4.8k, 19/69 days negative. |

Two genuine, riskless, model-free cross-market arbitrages **do exist** (§2, §3). Both are
verified to the last decimal and both are **too small to matter**: together roughly
**$0.3k–2.5k/month**, against a campaign floor of $10k/yr and a build cost of a real-time
dual-book execution system.

---

## 1. The instruments that are actually simultaneous, and the two hard identities

At any instant the live Kalshi BTC surface is: one KXBTC15M market, one KXBTCD hourly
ladder (~188 listed strikes, **median 7 two-sided**), the matching KXBTC range-bucket
ladder, and the four alt 15-minute series. The *next* hour's ladder is not live (98.2% of
KXBTCD markets have a 1-hour window), so there is exactly one ladder at a time.

Two relations are **venue-guaranteed**, not modelled:

1. **A KXBTC15M market closing at the top of an hour settles on the same BRTI 60-second
   print as that hour's KXBTCD ladder.** Its published `floor_strike` S is a number on the
   same axis as the ladder's $100 grid, so for `K_lo < S ≤ K_hi`:
   `P(BRTI>K_hi) ≤ P(BRTI≥S) ≤ P(BRTI>K_lo)` — exact, no basis, no timing, no model.
2. **`KXBTC[A,B] ≡ KXBTCD(A) − KXBTCD(B)`** (the k-ladders study proved the print is
   identical on all 1,593 shared expiries).

Both were re-verified here on settled outcomes before any pricing was done:

| check | n | result |
|---|---|---|
| `result(15m) == (BRTI ≥ S)`, using the **ladder's** print | 10,890 market-minutes | **100.000%** |
| ladder YES at `K ≥ S` ⟹ 15m YES | 10,890 | **100.000%** |
| 15m YES ⟹ ladder YES at `K < S` | 10,890 | **100.000%** |
| `bucket == D(A) − D(B)` on payoffs | 41,708 bucket-minutes | **100.000%**, 0 exceptions |

**Data.** I rebuilt the (event, minute) × strike ladder curves myself from the packed
`ladders_candles.parquet` **plus** the raw parts the k-ladders downloader had flushed —
read-only, their processes untouched. The rebuild **reproduces `ladder_snapshots.parquet`
exactly on all 809,425 overlapping cells (bid, ask, staleness, two-sided flag)** and
extends the usable set from 352 to **727 complete KXBTCD events** (43,707 curves,
1.69M cells). 726 of those hours have a matching top-of-hour KXBTC15M market with
1-minute bid/ask candles → **10,890 simultaneous market-minutes**.

---

## 2. The 15-minute ↔ hourly-ladder basis, and the arbitrage in it

`basis = mid(15m) − mid(ladder strike)` on pairs whose claims are near-identical. Under
correct pricing the basis must be ≈0 when the strike gap is ≈0, ≥0 on the `hi` side and
≤0 on the `lo` side, and grow with the gap. It does, exactly:

| strike gap | side | n | markets | basis mean (c) | t (day-clustered) | basis sd |
|---|---|---|---|---|---|---|
| ≤ $1 | hi | 77 | 6 | **+1.87** | 1.57 | 3.28 |
| ≤ $1 | lo | 144 | 12 | **−0.30** | −0.48 | 2.82 |
| $1–2 | hi / lo | 76 / 100 | 6 / 8 | +1.01 / −0.81 | 1.85 / −1.43 | 2.02 / 2.26 |
| $2–5 | hi / lo | 290 / 267 | 22 / 21 | +2.81 / −3.30 | 3.16 / −5.10 | 4.09 / 4.21 |
| $5–10 | hi / lo | 508 / 519 | 40 / 41 | +5.62 / −5.45 | 4.62 / −8.51 | 8.51 / 5.64 |
| $10–25 | hi / lo | 1429 / 1099 | 115 / 90 | +12.1 / −12.8 | 11.3 / −13.3 | 12.9 / 11.7 |
| $50–100 | hi / lo | 3864 / 3822 | 354 / 354 | +35.6 / −35.9 | 25.1 / −25.1 | 21.7 / 22.3 |

So there is **no systematic mispricing between the two books** — the basis is the genuine
value of the strike difference. What there *is* is **dispersion: 2.8–3.3c of standard
deviation between two order books quoting the identical claim**, which occasionally opens
a real arbitrage.

**Riskless arb, taker on both legs**, fee `7·p·(1−p)` c/contract per leg:
`A` buy 15m YES @ask, sell ladder YES @bid at `K ≥ S`; `B` sell 15m YES @bid, buy ladder
YES @ask at `K < S`. Both have payoff ≥ 0 in every state.

| strike gap | opportunities | rate | net>0 cells | max net | markets |
|---|---|---|---|---|---|
| ≤ $1 | 229 | **4.80%** | 11 | 10.04c | 3 |
| $1–2 | 186 | 4.84% | 9 | 1.99c | 4 |
| $2–5 | 576 | 1.74% | 10 | 5.54c | 7 |
| $5–10 | 1049 | 0.86% | 9 | 2.03c | 8 |
| $10–25 | 2571 | 0.97% | 25 | 4.64c | 17 |
| $25–100 | 11,961 | 0.07% | 8 | 2.75c | ≤6 |
| **total** | **16,572** | **0.43%** | **72** | | **45 of 726** |

Payoff violations: **0**. Split-half stable (H1 39 arbs / 32.1c, H2 33 / 50.2c); the 72
cells are spread over **45 of 726 markets and 32 of 68 days**, summing 82.3c per contract-pair.

The largest single case is worth reading as an existence proof. `KXBTC15M-26AUG132200-00`
had S = 63,500.43; the ladder strike 63,499.99 is the same claim to within $0.44. For
**thirteen consecutive minutes** the 15m market quoted 3–13c *above* the ladder — e.g. at
T−13 the 15m bid was 38c while the ladder's ask was 25c, both fresh, both with five-figure
cumulative volume on the strike. Net of both taker fees that is 10.0c riskless.

### 2b. Economics — measured depth, not assumed

Top-of-book resting size, from the two live recorders (read-only), last 15 minutes of life:

| instrument | price band | median bid size | median ask size | **min-side median** |
|---|---|---|---|---|
| KXBTC15M | 10–90c | 2,975–3,793 | 3,137–3,655 | **1,371–1,811** |
| KXBTC15M | <10c / >90c | 642 / 503 | 596 / 501 | 138 / 96 |
| KXBTCD (two-sided) | 10–90c | 591–845 | 650–884 | **196–397** |
| KXBTCD (two-sided) | <10c / >90c | 980 / 1,277 | 1,245 / 900 | 634 / 540 |

The ladder is the binding leg. Combining the 68-day arb frequency with the measured
min-side depth and de-duplicating into episodes:

| slippage on the fast leg | net-positive cells | $ over 726 markets | **$/month** (24 top-of-hour markets/day) |
|---|---|---|---|
| 0c | 72 | $241 | **$239** |
| 1c | 23 | $155 | $154 |
| 2c | 14 | $97 | $96 |

An independent 5-second re-measurement on 16 markets of live books (§2c) with a *fresh*
ladder quote gives **$442–2,417/month** across the same slippage sweep — same order of
magnitude, from a sample 45× smaller. Central estimate: **a few hundred dollars a month.**

### 2c. Why a stale ladder quote manufactures fake arbitrage (and kills the maker version)

The KXBTC15M book recorder runs at 5.00s; the KXBTCD recorder at exactly 60.0s per strike.
Scoring crossings against a carried-forward ladder quote gives a crossing rate that rises
monotonically with the quote's age:

| ladder-quote age | 0–5s | 5–15s | 15–25s | 25–35s | 35–45s | 45–55s | 55–65s |
|---|---|---|---|---|---|---|---|
| crossing rate | **0.00%** | 0.83% | 0.94% | 3.06% | 3.59% | **5.23%** | 4.06% |
| n | 319 | 725 | 742 | 752 | 752 | 707 | 394 |

Because the 15m mid moves **2.11c per 5s, 5.48c per 30s, 7.99c per 60s** (measured). So
most apparent crossings against a minute-old ladder quote are the 15m market having moved,
not an arbitrage. Only the ≤25s cells are usable, and they reproduce the 1-minute
corpus rate (0.4–0.9%).

The same measurement kills the attractive maker variant. Maker fee is 0 on both series, so
resting on the slow, thin ladder leg and crossing the 15m when filled looks cheap — the
1-minute corpus makes it look **4.6× better** than the taker version (438 positive cells,
414c, vs 72 / 82c). But the table above says a resting ladder order is lifted **precisely
when the 15m has already moved through it**: you would be *supplying* the arbitrage, not
taking it. That is the same adverse-selection structure `kalshi-flb-maker.md` found in the
endgame, and it applies here at every tau.

---

## 3. The KXBTC bucket identity — the venue's cleanest no-arb, priced

`KXBTC[A,B]` and `KXBTCD(A) − KXBTCD(B)` settle on one number, so
`buy bucket @ask, sell D(A) @bid, buy D(B) @ask` has payoff **exactly 0** in every state
and its cost is a pure arbitrage test. The k-ladders corpus has no KXBTC candles yet, so I
pulled a pre-registered sample myself: **60 events** (deterministic stride over the
complete KXBTCD events), **767 traded buckets, 33,465 bucket-minutes**, of which
**41,708 (bucket, minute, both ladder legs)** rows join.

Two traps, recorded because each silently produces a wrong answer rather than an error:

* the candlestick endpoint returns **`close_dollars`**, not `close` — a `.get("close")`
  yields `None` on every bar (the same class of bug as `count_fp` in the k-ladders study);
* **the two series' strike grids are offset by one cent.** A KXBTC bucket's `floor_strike`
  is a round dollar (62,900.00) while the KXBTCD strike below it is 62,899.99, so the join
  key is `A_ladder = A_bucket − 0.01`. Joining on the raw value returns **zero rows** and
  looks like "the ladder does not cover these strikes". (The identity is unaffected: the
  two differ only on `BRTI ∈ (62,899.99, 62,900.00]`, and payoffs agree on 41,708/41,708.)

| | all (41,708) | fresh bucket bar ≤120s |
|---|---|---|
| payoff identity violations | **0** | 0 |
| bucket-cheap gross > 0 | 2.78% | 2.79% |
| bucket-rich gross > 0 | 5.15% | 5.15% |
| **net > 0 after three taker fees** | **202 (0.48%)** | 202 |
| max net | 5.22c | 5.22c |
| `bucket mid − replication mid` (all three legs two-sided, n=18,775) | **+0.23c mean, 1.80c sd, |d|>2c on 14.2%** | |

**This one is not a staleness artifact: 199 of the 202 net-positive cells occur at
`stale = 0`**, i.e. with the bucket bar and both ladder bars closing at the same instant.

Capacity is the killer. The KXBTC series is 43× thinner than KXBTCD and no book recorder
covers it. Median per-minute bucket volume *at the violation* is **20.5 contracts**
(p75 = 240). 143 de-duplicated episodes carrying 114c total over 60 events →

| assumed clip | $/month at 24 events/day |
|---|---|
| 25 contracts | **$342** |
| 100 contracts | $1,367 |
| 250 contracts | $3,416 |

with three legs to cross simultaneously. The honest read of the median-volume figure is
the 25-contract row.

---

## 4. The joint risk-neutral surface: fitting it makes the prices worse

For every (event, minute) with ≥5 two-sided strikes I fit one risk-neutral CDF to the
whole curve (probit-linear in log-strike = lognormal, plus a quadratic-skew variant),
**leave-one-out** so a strike's deviation is never self-fitted. 592,638 strike-minutes /
31,075 curves.

| test | result |
|---|---|
| Brier of the raw quote mid vs Brier of the joint fit | **0.0918 vs 0.0944** — the fit is *worse* everywhere, in every time-to-expiry bucket |
| does deviation predict the strike's own outcome? | β(outcome−mid on deviation) = **+0.007**, event-clustered t = **−0.09** |
| does deviation predict the strike's own next quote? | mean-reverting but tiny: **β = −0.025 (1 min), −0.040 (2 min), −0.064 (5 min)** |
| executable (cross the spread in, cross out h minutes later), 12 pre-registered cells | **−2.29c to −2.68c in every cell**, |t| 19–224 |

A 5c deviation from the consensus surface is expected to revert **0.13c in a minute and
0.32c in five**, against a 1c spread plus ~1.4c of round-trip taker fee. Dead by ~10×.

Nor does the ladder inform the more liquid instrument. Interpolating the ladder CDF to the
15m strike (probit-linear between the two bracketing two-sided strikes) gives a second,
independent estimate of exactly what the 15m market prices. Its disagreement with the 15m
mid has **sd 5.45c** — and the ladder is the *worse* forecaster (Brier 0.16880 vs 0.16468;
averaging the two, 0.16600, does not beat the 15m alone). Trading the 15m on that signal
loses monotonically in the margin, which is the signature of a genuine anti-signal rather
than noise:

| margin | 1c | 2c | 3c | 4c | 5c | 6c | 8c | 10c | 15c |
|---|---|---|---|---|---|---|---|---|---|
| n (fill same minute) | 715 | 651 | 548 | 452 | 374 | 313 | 220 | 168 | 79 |
| hit rate | .520 | .473 | .442 | .398 | .374 | .326 | .309 | .292 | .228 |
| net c/ct (fill same minute) | +0.18 | −0.98 | −0.60 | −2.03 | −1.65 | −4.59 | −3.87 | −4.92 | −8.04 |
| net c/ct (fill next minute) | −0.33 | −1.79 | −2.58 | −2.36 | −2.20 | −4.12 | −3.34 | −5.48 | −7.98 |

The **bound-aware mirror** — trade the *ladder* using the 15m mid as the anchor, only in
the direction the no-arb bound permits — is positive (+14.6c/ct at gap ≤$5, margin 1c,
n=75/31 markets, t_day 1.25; +53c at margin 3c on n=20), but that is just the §2
arbitrage stripped of its hedge: same ~70 opportunities, full binary variance.

**Structural reason this whole family is dead:** for a ladder of *digitals*, the only
model-free constraints are monotonicity in K and the cross-series identities. Unlike a
vanilla option surface — where verticals and butterflies bound the density and a smooth
fit has real content — "deviation from a smooth digital surface" is a model view, and
Kalshi's individual quotes already contain more information than any 2- or 3-parameter fit
of them.

**Within-ladder monotonicity** (a free spread if `bid(K_hi) > ask(K_lo)`): on two-sided,
band-complete, ≤300s-stale curves, **24 of 40,630 curves (0.059%) are gross-crossed and 9
survive both taker fees over 68 days**, essentially all by one tick. Dead, as the k-ladders
study predicted.

---

## 5. Dispersion: the one stable rich/cheap cell, and why it is probably the tick

Symmetrised so the sample's +$21k BTC drift cannot masquerade as a bias: for every
two-sided cell take the **cheap side** (YES at mid if mid<50, else NO at 100−mid) and
compare its price to its realised win rate. 727 events, 68 days, event- and day-clustered.

| longshot price | n | mean price | win % | buyer EV (c) | t (event) | t (day) |
|---|---|---|---|---|---|---|
| **0–3c** | 108,316 | 1.87 | **1.28** | **−0.59** | **−3.37** | **−3.46** |
| 3–6c | 51,632 | 4.36 | 4.54 | +0.18 | 0.36 | 0.42 |
| 6–10c | 36,372 | 7.85 | 7.79 | −0.06 | −0.10 | −0.12 |
| 10–14c | 23,151 | 11.92 | 11.35 | −0.56 | −0.83 | −0.93 |
| 14–18c | 18,015 | 15.95 | 15.40 | −0.54 | −0.74 | −0.80 |
| 18–25c | 24,638 | 21.39 | 20.68 | −0.70 | −0.92 | −0.94 |
| 25–35c | 28,578 | 29.88 | 28.72 | −1.15 | −1.61 | −1.47 |
| 35–50c | 36,649 | 42.39 | 41.49 | −0.90 | −1.91 | −2.13 |

Everything from 3c to 35c is inside noise. **The `kalshi-flb-maker` 11–17c edge and its
5–15-minute window do not appear on the hourly ladder at quote level** (a 4×4 tte × price
grid: all 16 cells |t| < 1.3).

The one cell that survives is the deep tail, and its *executable* version is strikingly
stable:

| subset | n | mean ask | win % | maker sell-at-ask, fee 0 | t (day) |
|---|---|---|---|---|---|
| all | 106,811 | 2.370 | 1.257 | **+1.11c** | **6.62** |
| stale = 0 | 106,469 | 2.371 | 1.261 | +1.11c | 6.59 |
| first half | 54,795 | 2.375 | 1.230 | +1.15c | 4.94 |
| second half | 52,016 | 2.366 | 1.286 | +1.08c | 4.47 |
| tte 30–60m / 15–30m / 5–15m / 0–5m | 63.8k / 28.3k / 11.8k / 2.8k | 2.38 | 1.21–1.48 | +1.17 / +1.10 / +0.85 / +1.02 | 6.2 / 5.3 / 3.2 / 3.8 |

Aggregated to one position per (event, strike-side) at 200 contracts: **+$13.1/event**
(10.6 positions/event, 727 events) → $9.4k/month naive, max drawdown −$3,180, worst day
−$2,078, 12.0% of events lose, up to 11 strikes swept at once.

**Why this is MARGINAL and not ALIVE:**
1. The offer is 2c on 67,589 cells and 3c on 38,875 — i.e. **the entire edge is the 1c
   tick around a 1.26c fair value.** To be filled you must be *at* the best ask; joining it
   puts you behind the existing queue under Kalshi's price-time matching, and improving it
   to 1c turns +1.11c into −0.26c.
2. **There is no fill model here.** `ladders_trades.parquet` currently holds 65 tickers.
   The parent 15-minute study is the cautionary tale: its quote-conditioned +2 to +6c
   survived fill-weighting in the 5–15-minute band but became **−8.4c** in the last four
   minutes. Fill-weighting is the decisive missing measurement, and §2c shows the same
   adverse-selection mechanism is live on this ladder.
3. Within one event the deep-OTM strikes on one side are perfectly correlated — this is a
   50:1-payoff short-lottery book, not a diversified one.

---

## 6. Cross-asset: exact realised vol ratios and a 46,861× joint tail

Every settled 15-minute market publishes `floor_strike` (the previous quarter-hour index
print) and `expiration_value` (this one's), so **the settled-market listing is a free,
exact record of each asset's 15-minute realised move on a common grid, measured by the
venue's own settlement index** — no proxy, no basis, no timing error. I pulled all five
chains (6,494–6,501 settled markets each; **6,419 windows where all five settled**).

| series | realised sd, 15 min (bps) | ratio to BTC | daily ratio: mean / sd / p10 / p90 | day-1 autocorr |
|---|---|---|---|---|
| KXBTC15M | **19.61** | 1.000 | — | — |
| KXETH15M | 26.42 | **1.347** | 1.374 / 0.214 / 1.13 / 1.65 | 0.17 |
| KXSOL15M | 30.06 | 1.533 | 1.570 / 0.530 / 1.17 / 1.92 | 0.18 |
| KXDOGE15M | 30.70 | 1.565 | 1.581 / 0.700 / 1.07 / 2.29 | 0.27 |
| KXXRP15M | 32.53 | 1.659 | 1.482 / 0.780 / 1.05 / 2.03 | 0.45 |

15-minute return correlations are 0.665–0.868 (BTC–ETH 0.868); |move| correlations
0.58–0.82. The **ratio is not stable enough to anchor a relative-vol trade**: only ETH has
a day-to-day CV under 20% (0.214/1.374 = 16%); SOL/DOGE/XRP are 34–53%, so an implied-vol
mismatch would have to exceed roughly a third of the ratio itself before it was
distinguishable from ordinary regime drift — and `flb-multicoin.md` already caps alt
capacity at ~−$2k to +$1k/month.

**Implied vol, without any underlying tape.** If the market prices
`p = Phi(m / (sigma_imp*sqrt(tau_eff)))` and the true move is `m ~ N(0, sigma_real^2*(15-tau)/15)`,
then `Phi^-1(p) ~ N(0, (sigma_real/sigma_imp)^2 * (15-tau)/tau_eff)` — so the cross-sectional
spread of `Phi^-1(mid)` at a fixed tau **is** the realised/implied vol ratio, scale-free, with
no spot series at all. On a 120-market-per-series candle sample (600 markets):

| tau (min) | BTC | ETH | SOL | XRP | DOGE | ETH/BTC | SOL/BTC | XRP/BTC | DOGE/BTC |
|---|---|---|---|---|---|---|---|---|---|
| 10 | 1.040 | 1.111 | 1.163 | 1.041 | 1.226 | 1.069 | 1.118 | 1.001 | 1.179 |
| 7 | 0.986 | 1.159 | 1.155 | 1.140 | 1.232 | 1.175 | 1.171 | 1.156 | 1.249 |
| 5 | 1.239 | 1.277 | 1.286 | 1.165 | 1.333 | 1.031 | 1.038 | 0.941 | 1.076 |
| 3 | 1.194 | 1.150 | 1.156 | 1.250 | 1.251 | 0.963 | 0.969 | 1.047 | 1.048 |
| 2 | 1.011 | 1.052 | 1.036 | 1.066 | 1.034 | 1.040 | 1.025 | 1.054 | 1.022 |

The level is >1 everywhere including BTC (the 15-minute move is fat-tailed, so a Gaussian
z-transform over-states realised vol) — which is exactly why only the **ratios** are
interpretable. Those sit in **0.94–1.25**, i.e. no series' implied vol is more than ~25%
off BTC's, and the day-to-day dispersion of the *realised* ratio (sd 0.21–0.78 above) is
as large or larger. DOGE is the only series above 1.0 at all five taus (1.02–1.25), which
is a direction worth remembering, on a book 1.3% the size of BTC's. **No cross-asset vol
trade is established.**

**The joint tail, exactly.** Flagging each series' own top-5% |move| windows:

| simultaneous extremes | observed | if independent | **excess** |
|---|---|---|---|
| 3 of 5 | 1.53% | 0.113% | **13.5×** |
| 4 of 5 | 0.86% | 0.0030% | **289×** |
| **5 of 5** | **1.46%** | **0.0000312%** | **46,861×** |

This is the exact version of `flb-multicoin.md`'s worst-common-window stress
(−$6,392 across five ladders at S=250, vs −$1,505 single-series). Any multi-asset Kalshi
crypto book must be sized off this number: **the five underlyings are one trade in the
tail, and the tail is where a short-lottery book lives.**

---

## 7. Portfolio: what the 96 daily markets actually add up to

The 96 daily KXBTC15M markets are **sequential**, so the portfolio question is not a
covariance matrix but *how many independent bets a day the flagship ladder really places*.
Measured on the **full corpus (6,432 markets, 69 days)** rather than the parent study's
952-market tape sample, with a per-market P&L proxy for the `kalshi-flb-maker` ladder
(levels 11–17c, both sides, tau 4–15 min, activation = the side traded below L−1;
losses booked in full — the parent's own crossing assumption; wins scaled by α=0.688 so
the mean matches the parent's honest **+$17.10/market at S=250**):

| | value |
|---|---|
| mean / sd / min per market | **+$17.10** / $369 / −$1,505 |
| autocorrelation of per-market P&L, lags 1–12 | −0.016, −0.029, −0.025, +0.001, −0.010, +0.011, +0.003, −0.006, −0.006, −0.004, −0.025, +0.000 |
| var(day total) / (n_day · var(market)) | **0.81** → **effective independent bets/day = 117 of 95** |
| empirical Kelly f\* (per-market, on $3,500 collateral) | **0.380** → full-Kelly bankroll **$9,222**, quarter-Kelly $36,888 |
| 69-day max drawdown | **−$10,557** |
| worst day / days negative | **−$4,791** / 19 of 69 |
| terminal / monthly | $109,987 / **$47,821** (reproduces the parent's +$49k/mo from 6.8× the markets) |

Three structural findings:

1. **The chained strike makes consecutive markets independent.** Each KXBTC15M strike *is*
   the previous market's settlement print, so a trend never accumulates exposure — the
   market re-centres every 15 minutes. Autocorrelation is indistinguishable from zero at
   every lag out to three hours, and the day-total variance is *below* the independent
   benchmark. The naive "96 independent bets a day" is, unusually, correct.
2. **The 15-minute chain and the simultaneous hourly ladder are uncorrelated.**
   ρ(hourly-ladder P&L proxy, sum of the four 15m markets inside that hour) = **−0.067**
   over 726 hours; both-negative hours **19 of 726 vs 20.6 expected** under independence.
   The mechanism is the same one: the ladder has *fixed* $100 strikes (a trend sweeps many
   at once) while the 15m chain re-centres. **Diversification on this venue is available
   across instrument *type*, not across *asset*** — the five-coin book (§6) is one trade,
   the 15m-chain-plus-hourly-ladder book is two.
3. **The ladder's losses are round-trips, not trends.** P&L rises monotonically with the
   size of the 15-minute move: −$64/market when the settlement lands within 5bps of the
   strike, +$84 at 5–10bps, +$148 at 10–20, +$196 at 20–40, +$219 beyond 40. A level must
   move far enough to reach 11–17c to be sold at all; it loses only if it comes back.
   Any hedge or gate should target *reversion*, not volatility — which is also why
   `cancel-overlay.md`'s |z-move| triggers found nothing.

Adding the two cross-market arbs (§2, §3, together ~$0.3–2.5k/month) to a ~$48k/month
flagship changes the aggregate by 1–5% while requiring a second, latency-sensitive
execution path. **The portfolio conclusion is that the flagship is the portfolio.**

---

## 8. Politeness and provenance

- All pulls are read-only signed GETs through `research/kalshi_client.py` (a module with
  no non-GET code path). 767 requests for the KXBTC bucket sample at 0.50s spacing;
  ~2,400 for the five settlement chains (day-windowed — an unwindowed cursor walk
  silently truncates) and 600 for the alt candle sample, at 0.60s, single-threaded.
- Neighbour heartbeats (`data/recorder2/recorder2.log`, `data/kalshi-fine/kalshi_fine.log`)
  checked every 25 requests, with a pause on staleness. Their processes and files were
  never touched. recorder2's cumulative `kalshi_429` moved 420 → ~475 across the session
  while the k-ladders downloader was also running; recorder2 held 189 recs/min and
  kalshi-fine 12 book + 12 trade recs/min throughout. The k-ladders watchdog did lift its
  own floor 0.38 → 0.57s once and recovered, which is exactly its job.
- All book/curve rebuilds are read-only over other studies' parquet and `.jsonl.gz`.

## 9. Honesty / caveats

1. **Depth on the ladder leg comes from ~1 day of `data/recorder2` books** (57–473
   snapshots per price bucket in the last 15 minutes). It is the weakest input in §2b and
   every $/month figure scales linearly with it. The KXBTC bucket series has **no** book
   recorder at all; §3's capacity uses per-minute traded volume as a stand-in.
2. **The live 5-second cross-check is 16 markets on one day.** It agrees with the 68-day
   corpus in order of magnitude and nothing more; the 45× sampling-error gap between its
   $442–2,417/month and the corpus's $96–239/month is honest uncertainty, not a range I
   can narrow with the data on disk.
3. **§5 has no fill model.** It is quote-conditioned. The parent study's experience says
   fill-weighting can flip such a number's sign. The gate is `ladders_trades.parquet`
   reaching the deep-tail strikes.
4. **§7's per-market P&L is a proxy, not a P&L claim.** Activation uses 1-minute quote
   closes, all activated levels are assumed to fill on the loss side, and the win side is
   scaled by a single constant α to match the parent study's fill-modelled mean. The
   *correlation* results (autocorrelation, cross-instrument ρ, effective independent bets)
   are the robust output; they depend on the shape of the loss distribution, not on α.
5. **Multiplicity.** Every grid was pre-registered and is reported in full: 12 convergence
   cells, 20 relative-value cells, 18 mirror cells, 36 live-arb cells, 8 price buckets,
   16 tte × price cells, 7 gap buckets — ~120 reported cells. Applying Bonferroni across
   them, the only survivors are the deep-tail executable calibration (t = 6.6) and the
   cross-asset joint-tail excess (a deterministic count, not a t-test). The 0–3c
   *mid*-based buyer EV (t = −3.46) does **not** survive study-wide correction; its
   executable counterpart does, and the two agree.
6. **Ladder curve coverage is 727 of 1,593 events (46%)**, a fixed-seed-shuffled unbiased
   subsample across the whole window, growing as the k-ladders downloader runs. All
   headline numbers were computed at both 352- and 577- and 727-event coverage and did not
   move materially.
7. One underlying, one venue, 69 days, one vol regime (BTC $58k–$79k). Retention is a hard
   rolling ~68-day window; nothing before 2026-06-16 will ever exist.
8. The `KXBTC` bucket sample is 60 events (3.8% of the window). Its arbitrage *rate* is
   measured on 41,708 bucket-minutes; its *capacity* rests on a volume proxy.

## VERDICT: MIXED — the simultaneously-live Kalshi BTC contracts are mutually consistent to a degree that kills the relative-value premise: the two venue-guaranteed identities hold on 100% of 10,890 + 41,708 settled observations, the 15m↔ladder basis is exactly the value of the strike difference (≈0 at ≤$1 gaps, monotone thereafter), and a single risk-neutral CDF fitted to the whole ladder is a WORSE forecaster than the raw quotes it is fitted to (Brier 0.0944 vs 0.0918), with deviation-from-consensus unpredictive of outcomes (t=−0.09) and worth −2.3 to −2.7c executable in all 12 grid cells; two genuine riskless arbitrages DO exist and are verified to zero payoff violations — 15m↔ladder (0.43% of 16,572 market-minutes, max 10.0c, split-half stable) and KXBTC bucket↔ladder-pair (0.48% of 41,708, 199 of 202 at zero quote staleness) — but measured depth caps them at roughly $0.3–2.5k/month combined against a real-time dual-book build, and the tempting maker version is adversely selected (crossing rate rises 0%→5.2% with ladder-quote age because the 15m mid moves 8c/minute); the only stable cross-sectional rich/cheap cell is the ladder's 0–3c deep tail (+1.11c/ct selling at the ask, t=6.6, split-half stable) which is the 1c tick around a 1.26c fair value and is unfill-modelled; and on the portfolio question the news is good — the chained strike makes the 96 daily markets serially independent (|autocorr|≤0.03, 117 effective bets/day of 95) and uncorrelated with the simultaneous hourly ladder (ρ=−0.067 over 726 hours), giving a calibrated quarter-Kelly bankroll of $37k against a −$10.6k 69-day drawdown, while the five-coin book is one trade in the tail (all five in their own top-5% |move| on 1.46% of 6,419 windows vs 0.00003% independent, a 46,861× excess).

## Follow-ups (ranked)

1. **Fill-weight the ladder's deep tail.** The one open cell in this study. Needs
   `ladders_trades.parquet` extended to strikes quoted at 0–3c (the k-ladders tape stage
   runs last). Compute fill-weighted win rate vs quoted win rate by tte, exactly as
   `kalshi-flb-maker.md` §Result 2 did; the prior from §2c is that it is adversely
   selected.
2. **Record a KXBTC bucket book.** The §3 arbitrage is real and non-stale but its capacity
   rests on traded volume alone. A 5–10s bucket-book recorder alongside the existing ones
   is cheap and is the only way to price it.
3. **Extend the ladder curve coverage to all 1,593 events and re-run §2/§3/§5** — every
   number here is on 46% of the window and the pull is idempotent.
4. **Implied-vs-realised vol ratio across the five 15-minute series** using the scale-free
   estimator `sd(Φ⁻¹(mid))` at fixed tau (which needs no underlying at all, because
   `Φ⁻¹(p) ~ N(0, (σ_real/σ_imp)²·(15−τ)/τ_eff)`), on a larger candle sample than the
   600-market one here. If ETH's ratio (the only stable one) is persistently mispriced by
   more than ~16%, that is the one cross-asset trade worth sizing.
5. **A "reversion gate" for the flagship ladder.** §7.3 shows the loss is round-trips, not
   trends — markets settling within 5bps of the strike are the entire loss bucket. Test a
   gate on *realised reversion so far* (e.g. max-excursion minus current excursion) rather
   than on |move|, which `cancel-overlay.md` already killed.
6. **Watch the 15m↔ladder dispersion as a market-quality monitor.** 2.8–3.3c of sd between
   two books on an identical claim is large; if it compresses, the arb dies, and if it
   widens (a new listing, a fee change, a liquidity withdrawal) the §2 economics scale with
   it directly.
7. **The same top-of-hour identity exists on ETH/SOL/XRP/DOGE** (`KXETHD` ↔ `KXETH15M`,
   etc., all confirmed present). Thinner books, but the *dispersion* between two books on
   an identical claim should be larger there — worth one cheap replication before
   concluding the arb is BTC-sized.

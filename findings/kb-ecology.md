# kb-ecology — who is on the other side of KXBTC15M, and can their behaviour be traded?

**Date:** 2026-08-24. **Campaign angle B4** (counterparty identification, MM
withdrawal patterns, DMM obligations).
**Code:** `research/kb_ecology.py` (stages: `books fingerprint agents pnlmap cells
regime presence flow flow2 skew window bootbuild boot report`).
**Report:** `reports/kb_ecology.csv` (800 rows, 30 sections).
**Data:** `data/kalshi_corpus/` (trades 127.4M prints / 9.50e9 contracts / 6,431
markets; candles; markets), `data/kalshi-fine/` full-depth books
(11,615 snapshots, 78 markets, 2.34M price levels, 2026-08-23 08:03Z →
08-24 03:23Z, ~5.9 s cadence), plus primary-source research on Kalshi's
liquidity programs. **Six read-only GETs to the Kalshi API** (two market/series
objects, four help-centre/CFTC documents); no orders, nothing written outside my
own three files, both live recorders' heartbeats untouched.

---

## 0. Executive summary

1. **The ecology is disclosed, not inferred.** Kalshi publishes a Liquidity
   Provider Program table listing "**Crypto 15min markets — Termination Date
   8/31/26 — Provider Count 1**" and "**Crypto Hourly & Daily — 8/31/26 — 1**".
   There is exactly **one** Designated Liquidity Provider on our series, its
   contract **expires in 8 days**, and a second, retail-open subsidy (the
   Liquidity Incentive Program) pays **$1–$1,000 per market per day** for resting
   two-sided depth, scored by *share* of qualifying size.
2. **There is no MM withdrawal to trade against.** Across 11,615 full-depth book
   snapshots the quoted spread is **exactly one tick 95.8 %** of the time and
   depth within 5c of the mid is below 1,000 contracts on the thinner side in
   **0.23 %** of snapshots. Depth *rises* into the final minute. Spread carries
   no information: bucketed by market, the widest-quoting quintile earns the same
   as the tightest.
3. **The passive side does win — by 0.187 c/contract** (contract-weighted ratio
   estimator, 95 % CI [+0.115, +0.259], market-cluster bootstrap t = 5.05,
   n = 6,431 markets, 9.50e9 contracts). Takers lose that **plus ~1.04 c/contract
   in fees**. Gross passive P&L over the 70-day window is **+$17.8 M**; the
   standard-schedule taker fee take is **~$98.8 M**.
4. **That edge is decaying fast.** H1 (Jun 17–Jul 19) +0.310 c → H2 (Jul 20–Aug 23)
   **+0.108 c**; weekly it runs +0.38, +0.27, +0.32, +0.27, +0.14, +0.16,
   **−0.06**, +0.14, +0.18. The FLB longshot band (maker sells 11–20c, ≥4 min to
   close) reads **+2.19 c in H1 (t = 3.06) → +0.66 c in H2 (t = 0.82)**, and the
   last three weeks are **+0.40, −0.18, −1.42 c/contract**. This independently
   corroborates the live shadow ladder's failure (`SHADOW_STATUS.md`, −$36 to
   −$146/market over 76 markets).
5. **A methodological correction the campaign needs.** The "average of
   per-market ratios" estimator used in earlier KXBTC15M studies is **biased**
   here — within-market volume weights correlate with the market's own outcome —
   and it inflates every effect roughly 2×. Demonstration: on the same data it
   returns +0.385 c where the ratio estimator returns +0.187 c, and on a
   price-zone-conditioned slice it returns **−35 c/contract** where the ratio
   estimator returns **+1.7 c**. All headline numbers here use the ratio
   estimator with a 4,000-draw market-cluster bootstrap.
6. **Nothing behavioural survives as a standalone tradeable edge.** The
   favourite/longshot maker skew, the order-flow/inventory signal, the time-of-day
   "dead zone" and the depth-withdrawal signal are each either insignificant
   under proper weighting or fail walk-forward. Details in §4–§6.

**VERDICT: DEAD (with one live structural warning)** — see §8.

---

## 1. The disclosed ecology (primary sources)

| fact | source |
|---|---|
| **Crypto 15min markets: 1 Designated Liquidity Provider, terminating 8/31/26** | help.kalshi.com/en/articles/15410219-liquidity-provider-program (Active Programs table) |
| **Crypto Hourly & Daily: 1 provider, 8/31/26** | idem |
| DLPs are selected by **reverse auction** — applicants bid the minimum "Incentive Period Reward" they will accept to meet the requirements | idem |
| DLP status requires an executed **Market Maker Agreement**, which **excludes** the holder from the Liquidity Incentive Program | CFTC filing rules02112639183.pdf, Appendix A, "Eligible Participants" |
| **Liquidity Incentive Program** (open to ordinary US members): snapshot of the book **once per second at a random instant**; a snapshot is **excluded entirely unless both sides carry ≥ Target Size**; Target Size ∈ (100, 20 000) contracts; Discount Factor ≤ 1.00; Time Period Reward **$10–$1,000 per calendar day per market**; payout = your share of qualifying size × reward × (non-excluded snapshots / total snapshots) | same CFTC filing + help.kalshi.com/en/articles/13823851-liquidity-incentive-program |
| **Reference Price** = walking down from the best bid, the first level at which cumulative resting size reaches **one fifth of Target Size** — "a small order alone at the top of the book does not set it"; orders at or better than it get a 1.0× multiplier, deeper ones are discounted by `DiscountFactor^ticks` | help.kalshi.com LIP article (post-Feb-2026 wording) |
| LIP end date: the Feb-2026 CFTC filing says "the earlier of **September 1, 2026** or the date Kalshi amends or terminates"; the current help-centre page says "Program end: **January 1, 2027**" — i.e. it was extended by a filing we did not locate. Either way it is terminable at will | both sources |
| "Crypto 15min markets" as a DLP line item covers the whole 15-minute family (KXBTC15M and the ETH/SOL/XRP/DOGE siblings) — **one** provider for all of them | LP program table |
| Maker fee 0 / taker `0.07·C·P·(1−P)` on KXBTC15M; `fee_type = quadratic`, `fee_multiplier = 1` | `/series/KXBTC15M` (re-verified today) |

The public API exposes **no** liquidity-incentive field on the market object
(checked `/markets/{ticker}` and `/series/KXBTC15M` today) — eligibility and the
schedule are shown only on the web market page. That is a concrete monitoring gap
(see follow-ups).

**Why this matters more than any signal in this study.** The counterparty on this
series is (a) a single subsidised DLP whose subsidy contract expires
**2026-08-31**, and (b) an unknown number of LIP farmers whose payoff is a
*share of a fixed pot* for resting two-sided size — i.e. participants who are paid
to quote tighter and deeper than their own adverse-selection cost justifies.
Every KXBTC15M backtest in this repo is fitted on a window in which those
subsidies were running.

---

## 2. Fingerprinting the quoting agents (full-depth books)

11,615 snapshots × 2 sides × ~104 price levels = 2.34 M level observations.

**Shape of the book.** Median **104 quoted price levels per side**; top-of-book
median 2,860 contracts; cumulative depth walking down from the touch is almost
**linear at ~2,600–2,900 contracts per level for at least 12 levels**
(cum 9.6k at level 3, 16.0k at level 4, 37.8k at level 11). A natural book decays;
this one does not. This is machine-laid inventory, and the cumulative profile
brackets the whole legal LIP Target-Size range (100–20,000) within the top ~5
levels.

**Distinct agents resolvable by size signature.** 32.6 % of levels change between
consecutive ~6 s snapshots. Clustering by *exactly repeated* sizes:

| signature | evidence |
|---|---|
| **"2000-ladder"** | the modal repeated round size on **66 %** of the 22,577 snapshot-sides that have one; **224,305 level-observations at exactly 2000.00 (9.6 % of all levels)**; level deltas of exactly 2000 contracts occur 21,664 times. Across all modal ladders the median is **13 price levels held simultaneously at one identical size** |
| **"2100-ladder"** | 59,183 levels, runs centred ~8.9–9.4c |
| **"1250-ladder"** | 31,209 levels; becomes the modal ladder specifically in **08–09Z** |
| **"1350 / 1500 / 2600 / 1111 / 1536"** | smaller persistent uniform ladders at distinct price bands |
| retail / manual | 21,860 levels of size 1, 19,616 of size 30, 18,689 of size 23, … — unrounded, non-repeating |

Individual order sizes recovered from level deltas cluster hard on round lots:
**100 (58,852), 1 (35,897), 10, 20, 2000 (21,664), 5, 500, 8000 (6,611), 200**.
16.1 % of order events are exact multiples of 100, 4.5 % of 1000.

Synchronous blocks (identical signed delta at ≥3 levels within one snapshot):
**22,003 events**, i.e. at least one agent routinely moves a whole ladder at once.

**But no single agent dominates.** The modal uniform ladder explains a median of
only **3–4 % of displayed depth**. And the two sides are *not* mirror images: at
matched ticks-from-touch, yes-bid size equals no-bid size exactly on 2.7 % of
pairs, log-size correlation 0.13–0.35. So the book is several overlapping
machines plus retail, not one symmetric quoter. Counting them precisely is
impossible from aggregated depth — the venue does not expose per-order data.

---

## 3. MM withdrawal: there isn't any (this sub-angle is dead)

| measurement | result |
|---|---|
| quoted spread = exactly 1 tick | **95.8 %** of 11,615 snapshots (1.0c in the linear zone 77.3 %, 0.1c in the tapered wings 18.5 %) |
| spread ≥ 2c | **0.8 %** |
| depth within 5c of mid, thinner side < 1,000 ct | **0.23 %** of snapshots |
| … < 100 ct | **0.036 %** |
| median depth within 5c, 10–15 min to close → 0–1 min | 32.8k → **51.6k contracts** (it *increases* into settlement) |
| corpus-wide (97,194 market-minutes, 70 days): spread ≤ 1c | **97.3 %** (1.0c 61.6 %, 0.1c 27.6 %) |
| one-sided quote (bid = 0 **or** ask = 100), corpus-wide | 9.7 % — but this is the *decided-market* state (one side pinned at ~0), **not** withdrawal: inside the ATM band (mid 40–60c) it is **0.0 %** at every hour and every day of week |
| one-sided share by day of week | Mon 10.3 %, …, **Sat 8.5 %, Sun 9.2 %** — lowest at the weekend |
| ATM spread > 1c, by UTC hour (corpus, n = 18,551 ATM minutes) | 2.1 %–5.5 %, no diurnal structure |
| ATM spread, weekday vs weekend | 1.040c vs 1.038c |

A quoter that never widens, never goes one-sided, and adds depth into the
settlement print is behaving like an obligated/subsidised one. **There is no
"they're away, prices are worse" window to trade.**

Direct test of the hypothesis anyway: markets bucketed into quintiles by their
own ATM-spread-widening frequency show passive-side P&L of −0.41, −0.31, −0.50,
−0.33, −0.45 c/contract (Q1 tight → Q5 wide) — **flat**. (The negative level is a
selection effect: this panel keeps only markets that spent ≥5 minutes near 50c,
i.e. coin-flips, where the passive side loses.)

**Depth halvings do predict volatility, not direction.** 710 of 11,242 snapshots
(6.3 %) show depth-within-5c below half its own trailing median; the next 60 s
carries |mid move| 9.6c vs 7.4c baseline (Welch t = 5.87), and this survives
inside time-to-close buckets at 2–5 min (t = 3.34) and 5–10 min (t = 4.40) but
not at 10–15 min (t = 0.04). It is a direction-free short-horizon vol signal
partly co-determined with the move itself — useful for widening, not for alpha.

---

## 4. The P&L census: who wins, where

Maker P&L per print = (price the passive side received) − 100·1{that side won},
marked to official settlement. Maker fee is 0, so this is gross = net for the
passive side. Taker fee applied at the published schedule,
un-ceiled and with no participant discounts modelled — the two approximations
push in opposite directions; see caveat 5.

| | contracts | passive-side P&L | taker fee | taker net |
|---|---|---|---|---|
| whole corpus, 70 days | 9.50e9 | **+$17.75 M (+0.187 c/ct)** | ~$98.8 M (1.04 c/ct) | **−$116.5 M** |
| per market (mean) | 1.48 M | +$2,760 | $15,358 | −$18,118 |

95 % CI on the passive edge (market-cluster bootstrap, B = 4,000):
**[+0.115, +0.259] c/contract, t = 5.05**.

**The favourite/longshot structure.** Splitting every print by whether the passive
side sold the **cheap** side (price < 50c) or the **rich** side (> 50c):

| | contracts | ratio estimator | equal-weight (biased) |
|---|---|---|---|
| passive sells the **cheap** side | 5.07e9 | **+0.491 c** | +2.52 c (t = 12.2) |
| passive sells the **rich** side | 4.32e9 | **−0.169 c** | −2.25 c (t = −10.7) |
| difference | | **+0.661 c, 95 % CI [−0.338, +1.620], t = 1.33** | +4.77 c |

So: takers who lift the **underdog** lose; takers who lift the **favourite** win.
The point estimate is astonishingly stable — **H1 +0.653, H2 +0.661** — but the
bootstrap CI straddles zero and the weekly series flips sign (+3.29 one week,
−1.40 another). **Suggestive, not established.** Under the equal-weight estimator
it looks like a 12-sigma result; that is the bias described in §5.

Full 14 × 7 surface (price the maker received × time-to-close), in both weightings
with clustered t's and contract counts: `reports/kb_ecology.csv`, sections
`pnl_surface` / `surface_t`. Two features are worth naming: the edge lives in
|price − 50| ∈ 5–30c (equal-weight +6.9 to +8.0c) and **vanishes in the deep tail**
(|price − 50| > 45, i.e. below 5c / above 95c: +0.19 c, t = 1.77) — reproducing
`kalshi-flb-maker`'s "lottery tickets are fairly priced" finding on 30× the data.

**Decay.** Ratio estimator, by week (n ≈ 663 markets each):

| week beginning | passive c/ct | 95 % CI | FLB band 11–20c, τ≥4m |
|---|---|---|---|
| 2026-06-15 | +0.307 | [+0.03, +0.58] | +1.36 |
| 2026-06-22 | +0.383 | [+0.18, +0.60] | +3.15 |
| 2026-06-29 | +0.267 | [+0.04, +0.50] | +2.13 |
| 2026-07-06 | +0.318 | [+0.06, +0.58] | +2.24 |
| 2026-07-13 | +0.270 | [+0.04, +0.49] | +1.21 |
| 2026-07-20 | +0.135 | [−0.08, +0.35] | +3.24 |
| 2026-07-27 | +0.156 | [−0.07, +0.38] | +0.40 |
| 2026-08-03 | **−0.057** | [−0.27, +0.17] | +2.10 |
| 2026-08-10 | +0.139 | [−0.08, +0.35] | **−0.18** |
| 2026-08-17 | +0.177 | [−0.03, +0.38] | **−1.42** |

The whole passive complex is earning roughly half what it did in June, and the
specific band the campaign's flagship maker study trades has been **negative for
two consecutive weeks**. That is the same period in which the live shadow ladder
recorded a 17.3 % fill-win rate against a 10.4 % model.

---

## 5. Estimator bias — please propagate this to the other studies

Earlier KXBTC15M work (and my own first pass) summarised per-contract P&L as
*the equal-weighted mean of per-market ratios*, with a t-stat across markets.
Under perfect per-print calibration every print has zero expected maker P&L, so
any **outcome-independent** weighting is unbiased — but a market's *volume
weights are not outcome-independent*: markets that trend toward their eventual
result trade far more size at prices near that result. The ratio-of-sums is fine;
the mean-of-ratios is not.

Measured size of the distortion on this corpus:

| statistic | mean-of-market-ratios | contract-weighted ratio |
|---|---|---|
| whole-corpus passive edge | +0.385 c (t = 11.50) | **+0.187 c (t = 5.05)** |
| cheap-minus-rich | +4.77 c (paired t = 12.4) | **+0.661 c (t = 1.33)** |
| cheap-minus-rich, conditioned on yes-price > 50c | **−35.06 c (t = −34.1)** | **+1.72 c** |

The last row is the smoking gun: a statistic that must be ~0 under calibration
comes out at −35 c/contract with a 34-sigma t-stat purely from the weighting.
Any campaign result quoted as "mean per-market c/ct with market-clustered t"
should be re-derived as a ratio estimator with a cluster bootstrap before it is
believed.

---

## 6. Behavioural signals tested (pre-registered grids, all cells reported)

### 6.1 Order flow → quote drift → inventory reversal
Panel: 90,029 market-minutes, 6,431 markets. OFI = (yes-taker − no-taker
contracts)/total in minute t.

- **Quote drift is momentum, not reversion.** OFI quintile → next-minute mid
  change: Q1 −0.683 c (t = −6.1), Q5 +0.592 c (t = +5.2); at t+2 still +0.486 c
  (t = +3.8) for Q5. Per-market slope +2.07 c per unit OFI, t = +9.8.
  **There is no MM-inventory reversal to fade.**
- Realised mispricing of the *next* minute's prints falls with OFI (slope
  −4.60 c/unit, t = −11.6): after heavy yes-buying, the following minute's yes
  prints are ~1.1 c *too cheap*. The flow is informed at the minute scale.
- **De-confounded version** (residual after removing the mean maker P&L of the
  same price-bucket × tau cell, so the price level cannot drive it): in-sample
  the effect is clean and monotone — slope **+3.40 c, t = +3.60**, Q1 −1.44 c →
  Q5 +1.10 c. **Fitted on H1 and evaluated on H2 it collapses to +0.74 c,
  t = +0.76, non-monotone.** Walk-forward: **fails**.
- Honest fill accounting (you only get filled by takers who actually cross to the
  side you rest): the *pressured* side is what hurts — resting a YES offer after
  heavy yes-buying is −1.53 c (t = −3.1) and a NO offer after heavy no-buying is
  −0.91 c (t = −1.9), while the un-pressured side is ~0 (t ≈ 0.1). The tradeable
  content is defensive ("don't be the one filled into the pressure"), and it too
  is much weaker in H2.

### 6.2 Time-of-day / day-of-week ("are the pros away?")
Ratio estimator with bootstrap CIs:

| slice | passive c/ct | 95 % CI |
|---|---|---|
| all | +0.187 | [+0.115, +0.259] |
| weekday | +0.186 | [+0.100, +0.273] |
| **weekend** | **+0.188** | [+0.068, +0.315] |
| US 13–20Z | +0.194 | [+0.081, +0.309] |
| overnight 01–08Z | +0.201 | [+0.064, +0.335] |
| **09–13Z ("dead zone")** | **+0.114** | [−0.037, +0.270] |
| 14–08Z | +0.205 | [+0.123, +0.287] |

**No weekend effect whatsoever** (0.188 vs 0.186). The 09–13Z trough is
suggestive but its CI overlaps the rest of the day. Under the (biased)
equal-weight estimator the same slices look like a strong diurnal pattern
(hour 05Z +0.75 c t = 4.3, hour 13Z +0.004 c t = 0.02) and the 24-hour Spearman
correlation of passive edge with **median minute volume is +0.62 (p = 0.001)** —
more retail flow, more passive profit — while the correlation with fine-book
depth is **+0.035 (p = 0.88)**. So what varies over the day is *how much
uninformed flow arrives*, not *whether the makers are there*.

Walk-forward test of a "when not to trade" filter: rank hours on H1 only, drop
the worst k, score on H2. Dropping the 4 worst H1 hours (10, 11, 12, 13 UTC)
lifts H2 from +0.261 to +0.301 c (equal-weight) and the dropped hours earn
+0.060 c (t = 0.57). Directionally replicated, economically trivial (~0.04 c).

### 6.3 Skew policies
Full grid (5 OFI thresholds × 4 policies × 3 samples) in `reports/kb_ecology.csv`
section `skew_grid`. Every apparently large result there is an artefact of the
mean-of-ratios estimator (§5) — the honest ratio-estimator version of the same
contrast is the +0.661 c [−0.338, +1.620] cheap-minus-rich figure in §4.
Directional controls: "always sell NO" −0.348 c (t = −0.96), "always sell YES"
−1.162 c (t = −3.19); a one-sided maker is just a levered BTC direction bet.

### 6.4 Multiplicity
~400 grid cells are reported in the CSV (14 × 7 P&L surface × 3 statistics,
5 × 5 × 2 flow cells, 24 hours × 2 measures, 7 DOW, 60 skew cells, 6 window
cells). A Bonferroni bar at α = 0.05 over ~400 tests is |t| ≳ 3.6. Only two
things clear it: the **overall passive edge** (t = 5.05, and it is not a search
result — it is the single pre-specified headline) and the **in-sample** flow
residual slope (t = 3.60), which then fails walk-forward. Nothing else does.

---

## 7. Honesty / limitations

1. **Depth is one day.** Full-depth books cover 19.3 h and 78 markets
   (2026-08-23 08:03Z → 08-24 03:23Z). Every depth, ladder-signature and
   withdrawal number is from that window and is descriptive. Spread and
   one-sidedness are corpus-wide (96,474 market-minutes) and do carry 70 days.
2. **The book is aggregated by price level.** Kalshi publishes no per-order or
   per-participant data, so "how many agents" is inferred from size quantisation
   and synchronous deltas. A single participant using randomised sizes would be
   invisible; two participants both using 2000-lots would be merged. The
   agent count is a lower bound on distinguishable *signatures*, not a census.
3. **Passive P&L is marked to settlement and assumes no unwind or external
   hedge.** Real makers flatten and hedge on perps/options; their realised P&L
   differs. This measures the ex-post value of being the passive side of each
   print, which is the right quantity for "who is paying whom", not for "what
   does firm X earn".
4. **The aggregate passive edge is not achievable by any one maker.** Every
   print's passive side is *somebody*; a naive resting ladder gets an adversely
   selected subsample of them (it is filled when it is run over, and not filled
   when it is right). This is exactly why `kalshi-flb-maker`'s +3.0 c backtest
   became −$36 to −$146/market live. Read §4 as an accounting identity of the
   ecology, never as a strategy P&L.
5. **Taker fees are un-ceiled and assume the standard schedule for everyone.**
   The published formula is per *order*; we cannot group prints into orders, and
   Market-Maker-Agreement holders receive "discounts on fees, rebates on fees,
   revenue share from fees". Un-ceiling biases $98.8 M **down** (the real fee is
   rounded up to the next cent per order); unmodelled MM discounts bias it **up**.
   It is an order-of-magnitude figure, not a precise one, and it is not used in
   any of this study's verdicts.
6. **`sec_to_close`-based minute bucketing** aligns prints to candle bars by
   construction; a print at exactly 900 s is excluded (tau = 15 is empty).
7. **The LIP/DLP terms are as published today.** Kalshi may amend or terminate
   either program at any time; the CFTC filing text and the help-centre text
   differ slightly on how Reference Price is computed (best bid vs the
   one-fifth-of-Target-Size rule), which suggests an amendment after Feb 2026 that
   we have not located.
8. One day of book data cannot tell us whether the single DLP is the 2000-ladder,
   the 2100-ladder, or none of them.

---

## 8. VERDICT

**VERDICT: DEAD — the KXBTC15M counterparty is a permanently-present, subsidised
quoting complex (Kalshi discloses exactly ONE Designated Liquidity Provider on
the crypto 15-minute series, plus an open $1–$1,000/market/day two-sided-depth
subsidy), it never withdraws (spread is one tick 95.8 % of snapshots, depth
within 5c falls below 1,000 contracts on 0.23 %, and depth *rises* into
settlement), and none of the behavioural patterns it leaves behind survives
honest weighting: the passive side's whole-corpus edge is a real but small
+0.187 c/contract (95 % CI [+0.115, +0.259], market-cluster bootstrap) which has
already halved since June, the favourite/longshot maker skew is +0.66 c with a CI
spanning zero (t = 1.33 — it only looked like 12 sigma under a biased
mean-of-per-market-ratios estimator), the order-flow signal fails walk-forward
(in-sample slope +3.40 c t = 3.60 → H2 +0.74 c t = 0.76), and there is no
weekend, no overnight and no MM-absence pricing anomaly (weekend +0.188 c vs
weekday +0.186 c).**

**Two live consequences that are not "dead":**
- **2026-08-31**: the DLP contract on *both* the crypto 15-minute and the crypto
  hourly/daily series terminates. If it is not renewed, the book that every
  KXBTC15M study in this repo was fitted against may change discontinuously in
  9 days. Nothing should be deployed across that date without re-measuring.
- **The estimator correction in §5** invalidates the *magnitude* (not necessarily
  the sign) of several previously-reported KXBTC15M effects.

---

## 9. Follow-ups (ranked)

1. **Instrument the 8/31 event.** Snapshot spread, depth-within-5c, level count,
   and the 2000/2100/1250 ladder signatures every day from now through
   2026-09-07, and re-run §4's ratio estimator on the week after. This is a
   pre-registered natural experiment on what a DLP is worth to this book — and it
   is the cheapest high-information measurement available to the campaign.
2. **Re-derive every ALIVE result with the ratio estimator + cluster bootstrap.**
   Specifically `kalshi-flb-maker`'s +3.0 c/contract headline: my unconditional
   ratio-estimator version of the same band is +1.28 c (t = 2.26) overall,
   +0.66 c (t = 0.82) in H2 and **negative in the last two weeks**.
3. **Find the LIP schedule for KXBTC15M.** It is on the web market page but not
   in the public API. If Target Size, Discount Factor and daily reward can be
   read, the *entire* shape of the resting book becomes predictable — and the
   subsidy is claimable by an ordinary member (MM-agreement holders are excluded,
   we would not be one). $1–$1,000/market/day × 96 markets/day is a larger and
   far more certain number than any edge measured in this study.
4. **Scrape `kalshi.com/regulatory/notices` on a cron** for LIP/LP amendments and
   `/series/fee_changes` for fee changes; both are regime breaks.
5. **Per-order identification.** Kalshi's WebSocket delta feed publishes
   level-by-level changes at event granularity rather than 6 s snapshots; that
   would turn the "signature" analysis in §2 into something much closer to an
   order-level census, and would let the synchronous-block detector actually
   count agents.
6. **Replicate the whole census on `KXETHD`/`KXSOLD`/`KXBTCD`.** The LP table
   shows "Crypto Hourly & Daily" also has exactly one provider terminating
   8/31/26; the hourly ladder's ~7-strike two-sided window (from `k-ladders`) is a
   very different obligation surface from the 104-level 15-minute book.

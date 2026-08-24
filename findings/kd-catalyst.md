# kd-catalyst — the 8/31/26 DLP termination: dated hypothesis + measurement apparatus

**Date:** 2026-08-24. **Campaign angle: THE CATALYST** (the single Designated
Liquidity Provider's subsidy contract on the crypto 15-minute family is listed as
terminating 2026-08-31, ~7 days out).
**Code (all READ-ONLY, kd_* only):** `research/kd_catalyst.py` (pre-June FLB tape
extractor), `kd_catalyst_regress.py` (full-life trend/volume regressions),
`kd_catalyst_periods.py` (period + weekly-percentile significance),
`kd_catalyst_curve.py` (unified weekly curve), `kd_catalyst_baseline.py`
(pre-event spread/depth baseline).
**Reports:** `reports/kd_catalyst_weekly_full.csv` (unified full-life weekly FLB
curve, 2025-12 → 2026-08), `kd_catalyst_weekly_hist.csv`, `kd_catalyst_permkt_hist.csv`.
**Data read (never written):** `data/kalshi_corpus/hist/` (18,062 markets to
inception 2025-12-10, tapes+candles pulled by another study), `trades.parquet`,
`markets.parquet`, `ladder_snapshots.parquet`; 4 read-only web fetches of Kalshi
help-centre / CFTC primary sources. Both live recorders' heartbeats left untouched.

---

## 0. Executive summary — three results, one of which revises the campaign headline

1. **PRIMARY-SOURCE REFRAME (Part 1/2): 8/31/26 is not a KXBTC15M-specific cliff —
   it is a program-wide, recurring incentive-period boundary, and the base rate is
   renewal, not lapse.** The Active-Programs table lists *nearly every non-sports
   series* with the **same** 8/31/26 termination date (Crypto 15min, Commodities
   15min, Crypto Hourly & Daily, WTI [2 providers], Truth, Rotten Tomatoes,
   elections, weather, …). Sports differ (10/31, 12/31). The underlying filings end
   programs on "the earlier of **September 1, 2026** or the date Kalshi amends or
   terminates", and Kalshi has already **amended/extended** at least one (LIP:
   Sep-1-2026 → Jan-1-2027) and **re-filed its incentive programs on 2026-08-04**.
   The umbrella LP program is reported authorized **to December 2027**. So 8/31 is a
   self-certification/incentive-period roll date, most likely re-auctioned or
   extended. **The "rarest asset — a known dated structural change" framing is
   materially weakened: the modal outcome on 9/1 is *no observable change*.**

2. **CAUSAL STORY FALSIFIED (Part 3, the decisive empirical work).** I extended the
   flagship FLB maker-edge curve (band 11–17c, 240–900s to close) back to series
   inception (2025-12-10) — **6 months earlier** than any prior study, which all
   began ~2026-06-15. On the full life the edge shows **no significant time trend**
   (−0.005 c/day, market-clustered t = −0.64, n = 19,354 markets). The DLP
   demonstrably *arrived* in Dec-2025→Feb-2026 (ATM spread compressed 16c → 1c and
   has been one tick ever since), yet **the edge did not die then** — it stayed
   positive and *peaked* in Jun-Jul-2026 (+2.21 c, t = 3.72), **five months into the
   mature single-DLP regime**. The wave-B "clean linear decay to negative" is a
   **window artifact**: those studies anchored on the Jun-Jul local peak and read
   the August reversion-to-baseline as a structural death. August as a whole is
   **+0.44 c (t = 0.44)** — statistically indistinguishable from the Feb-May
   baseline (+0.55 c, t = 1.08) and from zero. The recent negative weeks (Aug10
   +0.07, Aug17 −1.51) are **within the historical noise band** (6 of 29 reliable
   weeks were negative; Mar30 was −1.21, Mar16 −1.00, Apr20 −0.85) and are **not
   significant** (last 2 weeks −0.73 c, t = −0.54).

3. **The apparatus is live and the baseline is being banked now (Part 4).** Current
   pre-event ATM baseline (ladder_snapshots, last 3 d): spread **median 1.00c,
   ~96% one-tick** (kb-ecology corpus figure), **97.1% two-sided**, ~49–104 book
   levels, depth-within-5c median **32.8k→51.6k** into close. Forward predictions
   are pre-registered in §5 with thresholds, keyed to the recorder files, and made
   **conditional on the observed 8/31 outcome** (renew / re-auction / lapse), with
   the spread/depth series as the discriminator.

**VERDICT: DEAD as a tradeable edge; the catalyst is a REAL but LOWER-PROBABILITY
event than the campaign assumed, and its cleanest predicted effect is on
spread/depth (DLP-caused), NOT on the FLB edge (which this study shows is not
DLP-caused).**

---

## 1. Part 1 — what is actually known vs inferred (primary sources)

Read-only fetches: help.kalshi.com/en/articles/15410219 (LP program),
CFTC filing rules0501262787.pdf, WebSearch of CFTC/Kalshi/analyst sources.

| claim | status | source |
|---|---|---|
| Crypto 15min markets: **Provider Count 1, Termination 8/31/26** | **KNOWN** | LP Active-Programs table (re-confirmed today) |
| The **same 8/31/26** date applies to ~all non-sports series (Commodities 15min, Crypto Hourly&Daily, WTI=2, Truth, Rotten Tomatoes, elections, weather, album, weekly-Trump) | **KNOWN (new)** | same table — this is the reframe: 8/31 is not series-specific |
| Sports carry **different** dates (Baseball 10/31/26, Golf/Tennis 12/31/26) | KNOWN | same table |
| DLPs selected by **reverse auction** (bid the min Incentive Period Reward) | KNOWN | LP article |
| DLP requires an executed **Market Maker Agreement**; MMA holders **excluded** from the retail LIP | KNOWN | LP article + CFTC Feb-2026 filing |
| Program-end pattern is "**earlier of Sept 1 2026 or amendment/termination**" | KNOWN | CFTC filing text (verbatim, Block-Trade-Rebate filing; LIP filing identical wording) |
| Kalshi has **amended/extended** before: LIP end Sep-1-2026 → **Jan-1-2027** | KNOWN | help-centre vs Feb-2026 filing discrepancy |
| Kalshi **re-filed** incentive programs **2026-08-04**, ahead of a Sept-14 deadline | KNOWN | analyst reading of CFTC portal (navnoorbawaresearch) |
| Umbrella LP program (May-2026 filing) reportedly runs **to December 2027** | REPORTED (2nd-hand; PDF not machine-readable in-box) | WebSearch summary of May-2026 filing |
| Sealed DLP reward cap **$50,000/week per series** (Confidential Appendix B) | REPORTED | analyst; exact per-provider payout is sealed |
| The public API exposes **no** DLP/LIP field on market/series objects | KNOWN | kb-ecology probes (re-confirmed) — so DLP presence/exit is only observable via the help-centre table and via microstructure |
| Whether the crypto-15m DLP will **renew / re-auction / lapse** on 8/31 | **UNKNOWN** | not disclosed; §5 handles all three |

**Known vs inferred bottom line.** The date and terms are known. The *consequence*
of the date is inferred, and the inference has flipped versus the campaign's prior:
given the shared date, the "or amendment" language, the demonstrated extension
history, the Aug-4 re-file, and the Dec-2027 umbrella, **renewal or re-auction is
far more likely than lapse.** A lapse cannot be ruled out and is the high-value
tail; that is what the apparatus is for.

## 2. Part 2 — historical analogues

**2.1 The cleanest analogue is our own series' DLP *arrival* (a natural
experiment we have full data for).** From the historical candles I built the ATM
(mid 40–60c) quoted-spread timeline over the whole life (25 markets/week sampled;
`kd_catalyst` candle pass):

| week | ATM spread | | week | ATM spread |
|---|---|---|---|---|
| 2025-12-08 (inception) | **16.0c** | | 2026-02-02 | 2.0c |
| 2025-12-15 | 5.0c | | 2026-02-16 | 2.0c |
| 2025-12-29 | 4.0c | | **2026-02-23** | **1.0c** |
| 2026-01-05 | 3.0c | | 2026-03 … 2026-06 | **1.0c (permanent)** |
| 2026-01-19 | 2.0c | | | |

The book converged from a 16c, occasionally one-sided quote at launch to a
permanent one-tick, always-two-sided machine book by **late February 2026** —
coincident with the steepest relative volume growth (Feb mean volume 46k→149k).
**This is a dated DLP-arrival event study, and it is what a DLP is worth to this
book: it is the whole difference between a 16c and a 1c spread.** It is also the
template for what a *departure* would look like in reverse (§5).

**2.2 Renewal base rate (the "renew vs replace vs lapse" question).** Direct
primary-source evidence (Part 1): Kalshi *extends* these programs (LIP → Jan 2027)
and *re-files* them ahead of deadlines (Aug-4-2026). No instance of a crypto DLP
being allowed to lapse is documented. Combined with the shared 8/31 date across a
dozen series, the base rate points to **coordinated renewal/re-auction**.

**2.3 Honest limitation.** A full cross-series microstructure event study over
*every* identifiable DLP arrival/departure (the brief's ideal deliverable) is
**not achievable from in-box data**: the API exposes no DLP field, and
web.archive.org is blocked from this box, so I cannot date per-series DLP
arrivals/departures from archived LP tables. The within-series arrival study (2.1)
is the rigorous analogue available now; the cross-series version is a follow-up
that needs an external Wayback pull of the LP table's history (§6).

## 3. Part 3 — our own series' history: the causal test (decisive)

Method: full KXBTC15M tape from inception. Pre-June from `hist/trades/*.jsonl.gz`
(92–100% monthly coverage; missing ~2.5% at random within Apr-Jun), live from
`trades.parquet`. Passive maker P&L per print = (price the passive side received)
− 100·1{that side settled in the money}, band 11–17c, 240–900s to close,
contract-weighted, market-clustered inference. **Methodology validated:** my
live-period weekly numbers reproduce `DECAY-VERIFIED.md` to ±0.01c
(+1.483/+2.961/… /−1.683 vs +1.49/+2.97/…/−1.70).

**Full-life weekly curve** (`reports/kd_catalyst_weekly_full.csv`; reliable weeks
= band contracts > 1M, n = 29):

| era | mean maker c/ct |
|---|---|
| Dec-2025 (tiny vol, 16c book) | +7.2c (noise, ignore) |
| Jan-2026 | +1.49c |
| Feb-2026 | +0.34c |
| Mar-2026 | +1.39c |
| Apr-2026 | +0.26c |
| May-2026 | +0.43c |
| **Jun-2026** | **+2.60c** |
| **Jul-2026** | **+2.01c** |
| **Aug-2026** | **+0.44c** |

**Regressions (contract-weighted, market-clustered):**

| test | slope | t | reading |
|---|---|---|---|
| **FULL LIFE** cpc ~ time | **−0.0048 c/day** | **−0.64** | **no trend** |
| Feb-01+ (mature book) ~ time | −0.0050 | −0.64 | no trend |
| Feb–Jul (excl Aug crash) ~ time | **+0.0078** | +0.86 | if anything *up* |
| Jun-15+ (the wave-B window) ~ time | −0.0566 | −2.01 | the artifact: starts at the peak |
| cpc ~ log(volume), Feb+ | −5.21 c/e-fold | −10.25 | **cross-sectional only** |

**Period means (market-clustered t):** Feb-May +0.551 (t=1.08) · Jun-Jul +2.212
(t=3.72) · **August +0.440 (t=0.44)** · last 2 wk −0.731 (t=−0.54) · last wk
−1.412 (t=−0.77).

**Four conclusions that revise the campaign story:**
1. **The FLB edge's death does NOT line up with DLP arrival.** DLP/book maturation
   = late Feb 2026; the edge was positive for the *entire* mature-book period and
   peaked in Jun-Jul, 5 months later. Mere DLP presence did not compete it away.
2. **It does NOT line up with volume growth either** — as a time series. Volume
   grew ~monotonically 400→2.4M/market (Dec→Aug); the edge did not monotonically
   fall (Jun-Jul had *both* peak volume and peak edge). The strong *negative*
   cross-sectional volume coefficient (−5.2 c/e-fold) is a **within-period market-
   selection effect** (high-volume markets are the ones that trended to a decisive
   result, where the longshot side loses), not a causal decay channel.
3. **There is no significant full-life decay.** The edge is a small, very noisy
   signal (reliable-weekly mean +1.20c, std 1.55c, range −1.51…+4.99). The
   "decaying to negative" headline measured a real Jun-Jul→Aug reversion and
   mis-attributed a peak-reversion as a structural death.
4. **The recent negativity is not significant and not unprecedented.** −0.73c over
   the last 2 weeks sits in the bottom ~14% of reliable weeks — worse weeks
   occurred in Mar and Apr with the DLP fully present and the edge subsequently
   recovering.

**Implication for the catalyst:** because the FLB edge is *not* DLP-caused, the
DLP's departure has **no well-founded predicted effect on the edge**. The prior
theory "edge died because the subsidised MM arrived → its exit is the reversal" is
**not supported by the extended data**. The DLP's exit has a well-founded predicted
effect only on **spread and depth**, which §2.1 shows are entirely DLP-determined.

## 4. Honesty / limitations
- Pre-June maker P&L is marked to settlement from the taker side of prints (aggregate
  passive edge, an accounting identity — NOT an achievable single-quoter P&L; queue
  position makes a real ladder materially worse, see SHADOW_STATUS −$47…−$193/mkt).
- Missing ~2.5% of Apr-Jun tapes (random within month); immaterial to weekly means.
- Dec-2025 and the 2026-01-05 week (−8.3c) are low-liquidity noise, excluded from
  "reliable weeks."
- Spread timeline is a 25-market/week candle sample (yes_bid/yes_ask close), not the
  full book; it agrees with the full-depth kb-ecology figure (1 tick 95.8%) on the
  overlap, so the pre-Feb widening is trusted.
- Renewal base-rate rests partly on 2nd-hand (analyst) readings of the May-2026
  filing; the Dec-2027 authorization and $50k/wk cap are REPORTED, not verified
  in-box (the PDF is not machine-readable here).
- 8/31 outcome is genuinely unknown; §5 does not bet on which branch occurs.

## 5. Part 4 — PRE-REGISTERED forward predictions (scored after 9/1)

**Baseline (pre-event), banked now** — sources: `data/kalshi-fine/` full-depth
books (~6s), `data/kalshi_corpus/ladder_snapshots.parquet` (minute), `data/brti/`
(1s BRTI + Kalshi book), `data/kalshi-fine/shadow_pnl.jsonl` (live FLB ladder).
These CANNOT be reconstructed after the fact; the recorders are running.

| metric | pre-event baseline (2026-08-17→31 window) |
|---|---|
| ATM (mid 40–60c) quoted spread, median | **1.00c** |
| ATM spread one-tick fraction | **≈96%** (corpus 95.8%) |
| ATM two-sided fraction | **97.1%** |
| depth within 5c of mid, median (10-15m→0-1m) | **32.8k → 51.6k contracts** |
| book level count (per side), median | **~100** (fine) / ~49 (minute sample) |
| FLB band maker c/ct (11-17c, 240-900s) | **≈ +0.4c**, weekly σ ≈ 1.5c |
| FLB fill-weighted win rate (live shadow) | **18.2%** (model benchmark 10.4%) |
| calibration Brier (T-10min / T-2min) | **0.186 / 0.096** |

**Scoring protocol.** Compare the **7 trading days before 8/31** to the **7 days
after 9/1** on each metric, from the recorder files above, market-clustered.

**Branch A — DLP RENEWS / rolls same provider (MODAL, ~60-75% prior).**
Prediction: **no discontinuity.** All eight metrics within their pre-event weekly
noise band on 9/1–9/7. Specifically ATM median spread stays 1.00c; one-tick
fraction stays >90%; depth-within-5c median stays >30k. If this holds, the catalyst
was a non-event and the campaign should stop treating 8/31 as a regime break.

**Branch B — DLP LAPSES / withdrawn (HIGH-VALUE TAIL).** Predicted book reversion
*toward the pre-Feb-2026 regime* (§2.1), with these falsifiable thresholds on the
9/1–9/7 window vs baseline:
- ATM median spread **rises to ≥ 2c** (directional; §2.1 shows 2-5c is the no-mature-DLP level). *Primary discriminator.*
- ATM one-tick fraction **falls below 80%**.
- ATM one-sided-quote frequency **rises above 1%** (baseline ~0%).
- depth within 5c of mid **falls > 30%** (e.g. median < 23k contracts).
- book level count **falls below 40** per side.
- FLB maker edge: **NO directional prediction.** Because the edge is not DLP-caused
  (§3), I explicitly predict its change is **statistically indistinguishable from
  its own pre-event noise** even under a lapse. A wider spread mechanically lets a
  resting longshot ladder capture more edge per fill, but fewer fills; net second-
  order and sign-ambiguous. *(Registering "no effect" here is the sharp, falsifiable
  claim that separates this study from the prior theory.)*
- short-horizon calibration Brier (T-2min) **degrades by ≥ 0.005** as depth thins.

**Branch C — RE-AUCTION to a different/additional provider.** Prediction:
transient spread/depth dislocation in the first 24-48h of 9/1 (new quoter
calibrating), reverting to baseline within a week; ladder size-signatures (the
"2000/2100/1250-ladders" from kb-ecology §2) **change identity** even though
aggregate spread/depth recover. Detect via the size-signature census on 9/1-9/3.

**What would make me wrong / update:** if under a confirmed lapse (Branch B)
spread does NOT widen, the DLP was never the marginal quoter (LIP farmers or
organic MMs suffice) — a bigger surprise than the edge result. If the FLB edge
*does* move significantly under a lapse, §3's "not DLP-caused" conclusion is wrong.

## 6. Follow-ups (ranked)
1. **Score branches A/B/C on 9/1-9/7** from the recorder files with the §5 thresholds.
2. **External Wayback pull** of help.kalshi.com/…/15410219 history to date per-series
   DLP arrivals/departures → the cross-series event study §2.3 could not do in-box.
3. **Watch the CFTC portal / kalshi.com/regulatory** for a late-Aug amendment that
   resolves the branch *before* 8/31 (would pre-empt the whole experiment).
4. **Re-check the June-July elevation cause** — was it a BTC-vol / retail-inflow
   regime, not a microstructure change? If retail longshot demand drove the peak,
   the FLB edge is a *flow* phenomenon, orthogonal to the DLP entirely.

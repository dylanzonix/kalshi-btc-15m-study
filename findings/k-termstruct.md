# k-termstruct — cross-series term-structure consistency: KXBTC15M vs KXBTCD

**Date:** 2026-08-24. Code: `research/k_termstruct.py`. Report:
`reports/k_termstruct.csv` (t1 15m impl-vs-real, t2 hourly VRP, t3 same-expiry gap)
plus intermediates `reports/k_ts_hourly_fit.parquet` (67,880 ladder-curve fits)
and `reports/k_ts_matched.parquet` (54,248 matched 15m×hourly minutes).
Inputs are all local, read-only: `data/kalshi_corpus/{ladder_snapshots,candles,
markets,basis,btc_1s}.parquet`. Zero API calls; the live daemons were untouched.

## Hypothesis
The 15-minute markets (KXBTC15M) are nested inside the hourly ladders (KXBTCD):
four consecutive 15m markets tile each hour, and both series settle on the
**identical** CF Benchmarks BRTI 60-second average. Test whether they are mutually
consistent, whether the Kalshi-implied vol term structure (15m vs hourly at the
same instant) is coherent, whether Kalshi-implied vol differs from realized vol
(structural richness), and whether any wedge is tradeable net of fees.

## Method — implied vol without look-ahead
- **Hourly implied vol (well-conditioned anchor).** Each (event, minute)
  `ladder_snapshots` curve is a set of (strike K, two-sided mid P). Since
  `Phi^{-1}(P) = lnF/v - v/2 - (1/v)·lnK` is **linear in ln K**, a probit-linear
  regression recovers `v_H = sigma_H·sqrt(tte_eff)` (slope) and the implied forward
  `F_H` (intercept) with no external data. Fit quality is excellent: **median
  R² 0.982** over 67,880 curves (n≥5 two-sided strikes, tte 2–60 min).
- **Validation of the machinery:** the fitted `F_H` tracks Bybit 1-s spot at the
  same minute with **corr 0.99997** and a **−3.8 bps** median offset that is exactly
  the known BRTI−Bybit level basis — i.e. the fit recovers the *official-measure*
  forward. This is what makes the cross-series comparison basis-free: `F_H` and the
  15m strike `K15` are both official-BRTI dollars.
- **15m implied vol (pooled, no per-market inversion, no selection):** at each
  `min_to_close` k, pool **all ~5,870 markets** and regress `Phi^{-1}(yes_mid)` on
  consistent-basis moneyness `m = ln(spot_t / K15_bybit)` through the origin
  → slope = `1/v_15`. (A per-market inversion `v=m/z` is ill-conditioned near ATM
  and its |p−0.5|≥6c filter induces selection bias — the earlier draft's "15m vol
  0.82× hourly" was that artifact; the pooled fit reverses it, below.)
- **Realized vol** from `btc_1s` (Bybit, 0.68 s mean staleness, gated stale≤10/≤60 s),
  consistent-basis so the level basis cancels in the log-return.
- TWAP settlement (`Var` of a terminal 60-s average) handled as `tte_eff = tte − 40 s`
  for per-unit-time reporting; the `u²` calibration test uses raw `v_H` (the ladder
  already prices the 60-s-average terminal, so `v_H` *is* its implied sd — no
  correction needed there).

## Result 1 — SAME-EXPIRY the two series are consistent (no cross-series arb)
In the final quarter-hour the `:00`-closing 15m market and the hourly ladder settle
on the **identical** BRTI print (verified: max |settle_H − settle_15| = 0.0 over
5,164 matched minutes / 909 events). Reading the ladder curve at the 15m strike
(`ladderP`) vs the 15m mid:

| statistic | ladderP − 15m_mid |
|---|---|
| mean | **+0.0013** (0.13 pp) |
| median | +0.0005 |
| std | 0.0445 |

The two series price the same event **identically** on average. The ~4.4 pp scatter
is non-simultaneous quotes + strike-grid interpolation, **not** signal:
`ladderP` does **not** beat the 15m mid at predicting the outcome
(Brier 0.1757 vs **0.1731** — the 15m mid is better), and a taker that trades the
gap loses **−3.6 c/ct (t = −4.3, n=2,463)** at every threshold. There is no
overlapping-expiry mispricing to harvest.

## Result 2 — BOTH series are structurally RICH (a variance risk premium)
Kalshi-implied vol systematically exceeds subsequently-realized vol.

**Hourly** (event-clustered mean of `u² = (realized_move/v_H)²`; `u²<1` ⇒ rich):

| tte | mean(u²) | t vs 1 | implied/realized vol |
|---|---|---|---|
| 55 min | 0.852 | −2.3 | 1.083 |
| 45 min | 0.881 | −1.7 | 1.065 |
| 25 min | 0.807 | −2.7 | 1.113 |
| 15 min | 0.771 | −4.0 | 1.139 |
| 5 min | 0.612 | −6.4 | 1.278 |

Pooled 25–55 min band: mean(u²) = **0.835 (t = −2.5, 1,509 events)**, rich in
**both** split-halves (H1 0.916 t=−0.7; H2 0.762 t=−3.6) — sign persistent,
magnitude ~8–14 % rich in vol / ~16 % in variance.

**15m** (pooled cross-market probit fit, n≈5,870/minute — extremely robust):

| min_to_close | implied vol | realized vol | implied/realized |
|---|---|---|---|
| 14 | 23.8 bps | 19.1 bps | **1.25** |
| 10 | 20.8 | 16.0 | 1.30 |
| 6 | 16.3 | 11.5 | 1.42 |
| 3 | 12.7 | 7.4 | 1.72 |
| 2 | 12.2 | 5.6 | 2.17 |

Implied > realized at **every** minute. (The instantaneous-spot start point injects
microstructure noise into the *realized* leg, so these ratios are lower bounds on
the true richness.) This is the same phenomenon the flb-maker study monetized:
overpriced implied vol = overpriced OTM/longshot digitals.

## Result 3 — term structure: the near-term is MORE rich (coherent, not a relative edge)
Implied vol **per unit time** is higher for the 15m series (~8.5e-5/√s at
min_to_close 10–14) than the hourly ladder (~5.9e-5/√s), and the 15m richness ramps
into expiry (implied/realized 1.25 → 2.17) while realized vol/√s stays flat. So the
Kalshi vol term structure is *inverted vs fair value* — near vol is overpriced
relative to far vol. **But both series are rich in the same direction**, so this is
one common variance risk premium, **not** a relative 15m-vs-hourly mispricing.

## Result 4 — tradeability (construction c): NOT harvestable as a taker
The premium is real but the taker fee eats it. Selling the overpriced OTM digitals
on the hourly ladder against actual bid/ask (short OTM-up at `yes_bid`, short OTM-down
at `no_bid`, mid 3–30 c, hold to settlement, fee `ceil(0.07·C·p(1−p))`):

| tte | gross | net | t(net) | OTM-up realized-yes |
|---|---|---|---|---|
| 30–35 min | +0.21 c | **−1.02 c** | −2.5 | 0.119 |
| 15–20 min | +1.04 c | **−0.19 c** | −0.5 | 0.110 |
| 5–8 min | +0.64 c | **−0.61 c** | −1.1 | 0.103 |

Gross is positive (OTM digitals win 10–12 % vs their 3–30 c price — the VRP is real),
but **net is negative at every horizon** after the ~1.2 c taker fee — exactly the
kalshi-backtest (taker DEAD) / flb-maker (maker ALIVE) split, now confirmed on the
hourly ladder too. The **cross-series calendar vol spread** (sell rich 15m vol, buy
less-rich hourly vol) is strictly worse: it pays taker fees on **both** legs
(~2.4–3.4 c round trip), both legs are negative-EV to *buy*, and the different
expiries make it a genuine vol-spread with real path/expiry risk — not an arb. The
only positive-EV way to collect this premium is as a **maker** (fee 0), which is
precisely `findings/kalshi-flb-maker.md`'s +3 c/ct result; the hourly ladder
replicates that same maker setup but adds no cross-series advantage.

## Honesty / caveats
1. Realized vol from a Bybit-perp proxy for BRTI; consistent-basis construction
   cancels the level basis (differenced basis ~0.7 bps, small vs 8–30 bps moves).
   `btc_1s` ends 2026-08-22, so the newest ~1.5 % of markets drop from realized tests.
2. The hourly `u²` test clusters by event (mean within event first); nearby hours
   still carry mild autocorrelation, so SEs are modestly optimistic — but the effect
   is present in both split-halves and across all seven horizons.
3. Short-tte hourly fits sit on fewer strikes and a steeper curve (possible upward v
   bias). The independent pooled 15m fit shows the identical into-expiry ramp, so the
   term-structure shape is corroborated by a second method, not one fragile fit.
4. `ladderP` uses the parametric fit at K15 (K15 is rarely a grid strike); the
   Brier/predictive test that kills the same-expiry trade does not depend on it.
5. Taker sim: one contract per (strike, minute) at the quoted bid, held to
   settlement, no depth/queue modeling (depth is real, ~$1.5–4.5k/level) — but the
   conclusion is a *negative* net, which more realistic fills only worsen.

## VERDICT: DEAD (edge) / consistent (diagnostic) — The 15-minute and hourly BTC series are mutually consistent where they overlap (final-quarter-hour same-expiry gap mean +0.13 pp, and the ladder does not out-predict the 15m mid), so there is no cross-series arbitrage. Both series are structurally RICH — Kalshi-implied vol exceeds realized by ~8–14 % hourly (mean u²=0.835, t=−2.5, persistent in both halves) and 25–117 % on the 15m series into expiry (pooled n≈5,870/min) — and the near-term is more overpriced than the far-term. But the premium is a single common variance risk premium, not a relative mispricing, and it is NOT harvestable as a taker: selling the overpriced OTM digitals is gross-positive but net −0.2 to −1.0 c/ct after the ~1.2 c fee, and the cross-series calendar vol-spread pays fees on both legs while taking real expiry risk. The only positive-EV harvest is the maker short-vol trade already documented in findings/kalshi-flb-maker.md.

## Follow-ups (ranked)
1. The one live edge is maker short-vol; the hourly `KXBTCD` OTM strikes are a second
   venue for the flb-maker ladder (extreme prices are the norm there) — re-run the
   flb fill/queue sim on `ladders_trades` + `data/recorder2` KXBTCD books to size it,
   diversifying the 96-events/day cap.
2. The into-expiry richness ramp (15m implied/realized 1.25→2.17) says the last few
   minutes are the richest maker window — cross-check against flb's T-4 cutoff, which
   the endgame adverse-selection there already offsets.
3. Replicate the VRP diagnostic on `KXETHD`/`KXSOLD` hourly ladders (same mechanics)
   to confirm the premium is a venue/structure feature, not BTC-specific.

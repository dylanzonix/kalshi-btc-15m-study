# k-basis — BTC 1-second corpus + reverse-engineering the Kalshi settlement basis

**Date:** 2026-08-23. **Study type:** data construction + calibration. This is *not* a
P&L hypothesis — it produces the measurement that decides whether every other
KXBTC15M study is trustworthy, and it quantifies the label noise they all inherit.

**Code:** `research/k_basis_bybit.py` (tick archive → 1s bars), `k_basis_kraken.py`
(Kraken USD ticks), `k_basis_usdspot.py` (Coinbase/Bitstamp 1m), `k_basis_kalshi.py`
(settled markets = ground truth), `k_basis_build.py` (corpus assembly),
`k_basis_analyze.py` (all tables).
**Data:** `data/kalshi_corpus/btc_1s.parquet`, `data/kalshi_corpus/basis.parquet`,
schema + gap documentation in `data/kalshi_corpus/btc_1s.README.md`.
**Report:** `reports/k_basis.csv` (20 tables, long format).

Public unauthenticated GETs only. No orders. Kalshi calls spaced ≥0.30 s with 429
backoff; `recorder2` and `kalshi-fine` heartbeats checked before, during and after —
both stayed fresh and neither process was touched.

---

## 0. Question

Kalshi settles KXBTC15M on CF Benchmarks BRTI. Verbatim from `rules_primary`:

> If the simple average of the sixty seconds of CF Benchmarks' BRTI before 8:30 PM EDT
> … is at least the simple average of the sixty seconds of CF Benchmarks' BRTI before
> 8:15 PM EDT …, then the market resolves to Yes.

BRTI history is not free (api.cfbenchmarks.com does not answer from this box). Every
study so far has therefore priced these markets off a *proxy* tape — Binance perp
1-minute closes — and simply asserted the basis was small. This study measures it.

## 1. The ground truth is free, exact, and self-consistent

A settled market publishes `expiration_value` (the official BRTI 60-second average at
its close) and `floor_strike` (the same quantity 15 minutes earlier). **Consecutive
markets chain exactly**, so the settled-market list is a free record of the official
BRTI print every 15 minutes — 6,438 of them over the retention window.

| check | result |
|---|---|
| settled KXBTC15M markets pulled | **6,438** (2026-06-17 00:00Z .. 2026-08-24 00:30Z), 6,430 with both legs |
| market duration == 900 s | 6,430 / 6,430 |
| `floor_strike[i] == expiration_value[i-1]` (contiguous pairs) | **6,413 / 6,413 exact** (max mismatch $0.000000) |
| `result == (expiration_value >= floor_strike)` | 6,430 / 6,430 |
| gaps in the 15-minute chain | 16 |
| median volume | $1,405,047 |

**Independent cross-check against a different pull.** `data/kalshi_corpus/markets.parquet`
is written by the parallel corpus study, from a separately-written paginator, hours
apart from this one. Joined on ticker (n = 6,430):

| check | result |
|---|---|
| `expiration_value` identical | **6,430 / 6,430** (max diff 0.0000000000) |
| strike identical | **6,430 / 6,430** (max diff 0.0000000000) |
| `result` identical | 6,430 / 6,430 |
| in their pull but not ours | 104 (they recover one extra day, back to 2026-06-16) |

Two independent scripts agree to the cent, so the official print is not a parsing
artifact of either. Their pull reaches one day further back; a future revision should
adopt that extra day.

**Independent cross-check against a different series.** The KXBTCD hourly ladders
(292,270 settled markets, 1,593 hourly close times, median 188 strikes per hour) carry
the same `expiration_value`. Every one of the 1,593 close times is internally
consistent across its whole ladder, and at every close time present in both series the
hourly print equals the 15-minute print **exactly (1,592/1,592)**. Two independently
paginated Kalshi series agree to the cent on the official index.

## 2. The corpus

`data/kalshi_corpus/btc_1s.parquet` — 6,048,000 rows, one per UTC second from
2026-06-15 to 2026-08-24, 149 MB. Gaps are explicit rows with null prices, plus a
`stale_s` counter. Full schema in `btc_1s.README.md`.

| source | instrument | quote | covered span | seconds printing | mean stale | **longest gap** |
|---|---|---|---|---|---|---|
| Bybit tick archive | BTCUSDT perp | USDT | 06-15 … 08-22 | 68.53 % | 0.68 s | **50 s** |
| Kraken ticks | XBT/USD spot | **USD** | 06-15 … 07-08 (pull incomplete, see §10.6) | 21.80 % | 4.66 s | 309 s |
| Coinbase 1m | BTC-USD spot | **USD** | 06-16 … 08-22, 97.1 % of minutes | — | — | — |
| Bitstamp 1m | BTC/USD spot | **USD** | 06-16 … 08-24, 98.6 % of minutes | — | — | — |
| Binance 1m (local archive) | BTCUSDT perp | USDT | 97.0 % of minutes | — | — | — |

Coinbase, Bitstamp, Gemini and Kraken all answer **directly** from this box —
CONTEXT.md's "Coinbase Exchange BLOCKED (403 on datacenter IPs)" is stale, no proxy is
needed. Kraken and Coinbase/Bitstamp are actual BRTI constituent venues quoted in USD.

The only real hole is the Bybit archive's T+1 publication: 2026-08-23 onward is empty,
costing the last 98 of 6,430 markets (1.5 %). It backfills by re-running the puller.

**A forward-fill trap worth recording:** `close_ff` will carry a stale price across a
source's entire no-data region. Ungated, the partially-downloaded Kraken column alone
produced a −179 bps "basis" with 500 bps dispersion out of nothing. Every estimator
here requires a real print inside the window *and* `stale_s ≤ 300 s` at its start.

## 3. Where is the settlement window? (empirical, not assumed)

Scanning window width and end-offset and minimising the dispersion against the
official print locates the window without trusting any clock:

| width | best offset | dbasis std | implied window centre |
|---|---|---|---|
| 30 s | −18 s | 1.169 bps | −33 s |
| **60 s** | **−2 s** | **0.717 bps** | **−32 s** |
| 90 s | +11 s | 1.014 bps | −34 s |

Three different widths independently imply a window centred ~32–34 s before expiry;
the true rule `[T−60s, T)` is centred at −30 s. Width 60 is uniquely best (0.717 vs
1.014/1.169), which confirms the *averaging length* as well as the placement. **The
rules text is exactly right, and the timestamps line up.**

The residual ~2-second offset is a genuine lead, and it survives two controls:

- **Split-half.** Both halves independently pick −2 s (H1 0.705 bps @ −2 vs 0.734 @ 0;
  H2 0.730 vs 0.750). Not a fitted artifact.
- **Per-source.** If −2 s were a clock or timestamp bug in this pipeline, every source
  would inherit it — they share one second grid and one set of Kalshi timestamps.
  They don't:

  | source | argmin offset | std @ argmin | std @ 0 | reading |
  |---|---|---|---|---|
  | Bybit BTCUSDT perp (offshore, USDT) | **−2 s** | 0.717 | 0.742 | **leads BRTI by 2 s** |
  | Kraken XBT/USD spot (BRTI constituent) | **+4 s** | 1.113 | 1.198 | **lags BRTI by 4 s** |

  Opposite signs on a shared grid. This is ordinary cross-venue lead-lag — the offshore
  perp prints first, BRTI (a consolidation dominated by larger US venues) follows, and
  Kraken trails both — not a defect in the alignment. Kraken's estimate is the weaker
  of the two (n=1,987, sparse tape, a much flatter minimum), so treat its magnitude as
  indicative and its sign as the point.

Offset 0 (the literal rule) is used throughout the rest of this study — the conservative
choice; −2 s is worth ~0.25 pp of call accuracy.

## 4. The level basis is real, large, and moves

`basis_bps = 1e4·ln(proxy / official)` at the settlement window, n = 6,332 unless noted:

| proxy | mean | median | std | p1 | p99 | de-biased by trailing 4 markets |
|---|---|---|---|---|---|---|
| kraken_usd avg60 (n=1,988) | −0.86 | −0.86 | 0.93 | −3.15 | +1.39 | 1.00 |
| bitstamp_usd hl2_1m (n=6428) | −0.86 | −0.84 | 1.08 | −3.47 | +1.68 | 1.10 |
| coinbase_usd hl2_1m | −1.00 | −0.97 | 1.12 | −4.09 | +1.67 | 1.07 |
| **bybit_perp avg60** | **+4.24** | +4.06 | **2.82** | −2.37 | +10.91 | **0.76** |
| binance_perp hl2_1m (n=6236) | +4.58 | +4.40 | 2.99 | −2.08 | +11.89 | 1.18 |
| bybit_perp last trade | +4.27 | +4.12 | 3.68 | −4.83 | +13.88 | 2.69 |

Two different populations. The USD spot venues sit ~1 bps *below* BRTI with ~1.1 bps
dispersion that **does not de-bias away** — it is measurement noise, not drift. The
USDT perps sit ~4.2–4.6 bps *above* BRTI (the USDT-vs-USD basis plus perp carry) with
~2.9 bps dispersion that is almost entirely slow drift: a causal trailing median over
just the previous 4 markets (one hour) collapses Bybit's 2.82 bps to **0.76 bps**.

That drift is not a nuisance term to be waved away. Weekly means:

| week | bybit level | week | bybit level |
|---|---|---|---|
| 06-15 | +4.41 | 07-20 | +2.22 |
| 06-22 | **+8.07** | 07-27 | +5.59 |
| 06-29 | +6.62 | 08-03 | +3.35 |
| 07-06 | +2.71 | 08-10 | +4.98 |
| 07-13 | +2.67 | 08-17 | **+1.43** |

**A fixed −4.5 bps constant (the number `findings/kalshi-backtest.md` reports) is wrong
by up to ±3.5 bps depending on the week.** Any model that maps a perp price to a BRTI
level must track the basis, not hard-code it.

## 5. The number that actually matters: the *differenced* basis

The outcome is a comparison of two 60-second averages 15 minutes apart, and both legs
are published. So the level basis cancels and what decides the outcome is
`dbasis = proxy 15-min move − official 15-min move`:

| proxy | dbasis std | MAD | p1 / p99 | **call accuracy** | wrong | H1 / H2 acc |
|---|---|---|---|---|---|---|
| **bybit_perp avg60_ff** | **0.742** | 0.482 | −1.77 / +1.74 | **97.836 %** | 137 / 6,332 | 98.13 / 97.53 |
| bybit_perp avg60_obs | 0.789 | 0.518 | −1.89 / +1.83 | 97.757 % | 142 | 98.10 / 97.40 |
| kraken_usd avg60_ff (n=1,987) | 1.198 | 0.755 | −2.75 / +3.03 | 98.037 % | 39 | — |
| coinbase_usd hl2_1m | 1.348 | 0.659 | −3.52 / +3.64 | 96.810 % | 202 | 97.08 / 96.54 |
| bitstamp_usd hl2_1m | 1.379 | 0.742 | −3.25 / +3.54 | 96.842 % | 203 | 97.36 / 96.33 |
| binance_perp hl2_1m | 1.391 | 0.688 | −3.65 / +3.64 | 96.937 % | 191 | 97.45 / 96.39 |
| bybit_perp vwap60 | 1.626 | 0.778 | −4.38 / +4.29 | 96.526 % | 220 | 97.01 / 96.02 |
| bitstamp_usd close1m | 3.059 | 1.210 | −8.42 / +8.40 | 94.975 % | 323 | 95.27 / 94.68 |
| **binance_perp close1m** | **3.288** | 1.486 | −9.37 / +9.40 | **93.489 %** | 406 | 94.09 / 92.85 |
| bybit_perp last trade | 3.392 | 1.604 | −9.73 / +9.82 | 93.004 % | 443 | 93.72 / 92.27 |

Three findings, in order of importance:

1. **Modelling the 60-second average is worth ~4.8 pp of accuracy.** Last-trade /
   1-minute-close proxies land at 93.0–95.0 %; the 60-second average lands at 97.8 %.
   `findings/kalshi-backtest.md` used Binance 1-minute vwap and reported 97.05 % proxy
   agreement — consistent with this table's middle rows, and ~0.8 pp worse than the
   best available construction.
2. **Tape density beats quote-currency fidelity.** Bybit's USDT perp has a 4.2 bps
   level basis and still wins, because its 2.1 M prints/day make the 60-second average
   nearly noiseless. The USD-quoted constituents have a ~1 bps level basis but only
   1-minute resolution, which costs them ~0.6 bps of differenced error.
3. **Stable.** Bybit's dbasis std is 0.651–0.883 bps in every one of the 10 weeks, and
   0.734 / 0.750 across the two halves.

## 6. How the error scales with distance to strike

Model: if `dbasis ~ N(0, σ²)` with σ = 0.742 bps, a market whose official move is |m|
bps from the strike is called correctly with probability Φ(|m|/σ).

| |official move| | n | share | empirical acc | Gaussian Φ(|m|/σ) |
|---|---|---|---|---|
| [0, 0.5) | 264 | 4.2 % | 0.682 | 0.638 |
| [0.5, 1) | 276 | 4.4 % | 0.837 | 0.842 |
| [1, 2) | 473 | 7.5 % | 0.983 | 0.979 |
| [2, 3) | 435 | 6.9 % | **1.000** | 0.9996 |
| [3, 5) | 801 | 12.7 % | 1.000 | 1.000 |
| ≥ 5 | 4,083 | 64.5 % | 1.000 | 1.000 |

The empirical curve tracks the Gaussian prediction within a few points everywhere, so
**the entire proxy error is characterised by one number: σ_d = 0.74 bps.** Beyond 2 bps
from the strike there is not a single misclassification in 5,319 markets.

Where the 137 errors live:

| stat | value |
|---|---|
| proxy calls the settlement wrong | 137 / 6,332 = **2.16 %** |
| median \|official move\| on wrong calls | **0.398 bps** |
| median \|official move\| on correct calls | 8.158 bps |
| wrong calls with \|move\| < 1 bps | 129 of 137 (94 %) |
| wrong calls with \|move\| < 2 bps | 137 of 137 (**100 %**) |
| share of all markets with \|move\| < 1 bps | 8.53 % |
| share of all markets with \|move\| < 2 bps | 16.00 % |
| median \|15-min move\| | 7.91 bps |

**This is the label-noise floor for every proxy-based KXBTC15M backtest**, and it is
not uniform: it is zero for 84 % of markets and concentrated entirely in the 16 % that
finish within 2 bps of the strike. A study whose P&L is driven by near-ATM outcomes
carries a 2 % label error; one driven by the tails carries essentially none.

## 6b. What this costs a live model — the number downstream studies need

σ of the official 15-minute move over the sample is **19.60 bps**. At τ minutes to
expiry the move still to come has σ_τ = 19.60·√(τ/15), so a moneyness error of ε bps
translates, at the money, into an implied-probability error of ≈ φ(0)·ε/σ_τ:

| construction | moneyness err | **ATM prob err, τ=10** | τ=5 | τ=2 |
|---|---|---|---|---|
| any **1-minute close / last-trade** proxy | 3.29 bps | **8.2 pp** | 11.6 pp | 18.3 pp |
| published strike + Bybit avg60, **no de-biasing** | 2.82 bps | 7.0 pp | 9.9 pp | 15.7 pp |
| Binance 1m **intra-minute average** (≈ `kalshi-backtest.md`) | 1.39 bps | **3.5 pp** | 4.9 pp | 7.8 pp |
| ratio-of-proxies, **Bybit avg60** | 0.74 bps | **1.8 pp** | 2.6 pp | 4.1 pp |
| published strike + Bybit avg60, de-biased on trailing 4 markets | 0.76 bps | 1.9 pp | 2.7 pp | 4.2 pp |

Note Kalshi *publishes* `floor_strike` exactly, so a live system never has to proxy the
strike leg — but for Bybit the two routes land in the same place (0.74 vs 0.76 bps),
because the differenced basis and the causally de-biased level basis measure the same
short-horizon noise.

**Being fair to `kalshi-backtest.md`:** it used the 60-second *vwap* of the Binance 1m
bar, not the close, and reported 97.05 % proxy-outcome agreement — which brackets this
study's `binance_perp hl2_1m` (96.94 %). So its handicap was ~1.4 bps / **3.5 pp** at
τ=10, not the 8.2 pp a close-based proxy would carry. Quoting the close1m row against
that study would overstate its handicap ~2.4×.

Even so, 3.5 pp is not nothing: that study traded on margins of **2–10 c** between its
model probability and the quoted price, so its smallest margins sit at or below its own
measurement noise, and selecting trades on a noisy estimate is adverse (a
winner's-curse tilt toward negative P&L), not merely noisy. This does **not** overturn
its DEAD verdict — gross topped out at +0.5 c against a ~1.7 c fee, a gap far too large
for a cleaner proxy to close — but its Brier comparison against the market (0.1878 vs
0.1847) was made with a ~2× degraded input, and the ~1.9 pp improvement available here
is of the same order as the 0.3 pp Brier gap it lost by.

## 7. Blending helps, and it survives a train/test split

Weights are fitted by OLS **on the first half only** and applied unchanged to the
second half. Equal-weight variants are fixed a priori. Full grid in `reports/k_basis.csv`.

| blend | weights | H1 train std / acc | **H2 test std / acc** |
|---|---|---|---|
| bybit alone | 1.00 | 0.734 / 98.13 % | 0.750 / 97.53 % |
| equal(coinbase, bitstamp) | .5/.5 | 1.311 / 97.51 % | 1.160 / 97.37 % |
| equal(bybit, coinbase, bitstamp) | ⅓ each | 0.913 / 98.20 % | 0.833 / 97.91 % |
| **OLS(bybit, coinbase, bitstamp)** | .769/.046/.182 | 0.640 / 98.69 % | **0.645 / 98.11 %** |
| **OLS(bybit, coinbase, bitstamp, binance)** | .805/.146/.244/−.197 | 0.621 / 98.63 % | **0.610 / 98.21 %** |
| equal(bybit, kraken) — n=1,987, June–early July only | .5/.5 | 0.656 / 98.89 % | — |

The fitted weights sum to ~1.0 without being constrained to, which is a good sign the
regression is finding a genuine consensus price rather than fitting noise. The
four-venue blend cuts test-half misclassifications from 77 to 54 (97.53 % → 98.21 %)
and holds its train-half performance almost exactly out of sample. Kraken's partial
sample hints it would help more, but 588 markets cannot be split-half validated and it
is reported as indicative only — though its estimate was stable as its sample grew 3.4x
(equal-weight 0.664 -> 0.656 bps from n=588 to n=1,987).

## 8. Structure in the residual

**Autocorrelation of dbasis:** lag-1 = **−0.343**, and −0.03 … +0.01 at lags 2–8.
This is mechanical and important: consecutive markets share a boundary timestamp
(market *i*'s strike window is market *i−1*'s settle window), so the measurement noise
in that shared 60-second average enters two consecutive differences with opposite
signs. **Consecutive markets' proxy errors are not independent** — anything computing
standard errors over market-minutes rather than clustering on markets (or better,
on days) will understate them.

**Time of day** (UTC, dbasis std): 0.69–0.73 overnight, peaking at **0.83 in 12–15 UTC**
— the US morning, which also carries the largest mean |move| (17.2 bps). Mild.

**Move size:** dbasis std rises monotonically across |move| quintiles, 0.673 → 0.866
bps. The proxy error scales gently with volatility rather than being homoskedastic;
using a constant σ_d slightly over-states accuracy in fast markets.

## 9. Bonus: how settlement information accumulates in the endgame

Because the strike leg is published exactly, all remaining uncertainty at T−s is in the
settle leg, and an observer who has seen the first (60−s) seconds of the averaging
window can form the martingale estimate
`est = [Σ prices already inside the window + s·P(T−s)] / 60`. Comparing that to the
same tape's strike-window average needs no basis estimate and uses no future data:

| seconds to expiry | window seconds seen | call accuracy | err std |
|---|---|---|---|
| 900 (market open) | 0 | 53.4 % | 19.36 bps |
| 600 | 0 | 71.5 % | 15.35 |
| 300 | 0 | 83.7 % | 9.75 |
| 120 | 0 | 91.7 % | 5.32 |
| **60** (window opens) | 0 | **95.4 %** | 2.66 |
| 45 | 15 | 96.8 % | 1.59 |
| 30 | 30 | 97.6 % | 1.07 |
| **20** | 40 | **97.8 %** | 0.84 |
| 5 | 55 | 97.9 % | 0.75 |
| 0 | 60 | 97.8 % | 0.74 |

**Information saturates ~20 seconds before expiry** — by then a tape observer knows the
outcome as well as they ever will. This is a mechanical explanation for the endgame
adverse selection in `findings/kalshi-flb-maker.md`: fills in the last 2–4 minutes win
22.5 % against a 15.3 % quoted base rate and cost makers −8.4 c/contract. Traders
lifting longshots in the final minutes are running exactly this computation, and the
averaging mechanic hands it to them for free. It also says the maker study's
`tau_stop ≥ 4 min` cancel rule is defending against a real, quantifiable information
asymmetry rather than an artifact — at 300 s the tape says 83.7 %, at 60 s it says
95.4 %.

## 10. Honesty / caveats

1. **This is a calibration, not an edge.** Every accuracy figure here is computed at or
   after expiry using the completed window. It bounds what a proxy-based *backtest* can
   know; it is not a tradeable signal, because a trader at T−60 s does not have the
   finished average (see §9 for what they do have).
2. **BRTI is a book-based index; every proxy here is trade-based.** The irreducible
   0.74 bps is partly that construction difference and cannot be removed without
   licensed BRTI data. No claim is made that it can be driven to zero.
3. The −2 s offset is reported but **not used** in the headline numbers; offset 0 (the
   literal rule) is used throughout, which is the conservative choice.
4. `tau`-free by design: no parameter in §4–§6 was selected on outcomes. The only
   fitted objects are the §7 blend weights (train half only, test reported separately)
   and the §3 window offset (single smooth 1-D scan, split-half confirmed).
5. **The last 98 markets (1.5 %) have no Bybit data** (archive T+1). Bitstamp covers
   them; the headline n is 6,332 not 6,430.
6. **Kraken's pull was incomplete at write time** — the venue rate-limits to ~1 req/s
   and the window needs ~4,300 requests. It reached 2026-07-08 (1,988 of 6,430 markets,
   31 %), all of it one contiguous June-early-July block. Its rows are reported with their own n and are explicitly **not** split-half
   validated; its lead-lag estimate in §3 is used for its *sign*, not its magnitude. It
   is the only USD *tick* source, so finishing it is the one clear improvement
   available, and it is follow-up #1.
7. Coinbase/Bitstamp/Binance estimators are 1-minute bars; `hl2_1m` is a stand-in for
   the within-minute average and is demonstrably better than `close1m`, but it is still
   a 3-point summary of 60 seconds.
8. The official print is rounded to 2 decimals (~0.0014 bps at $70k) — negligible.
9. 69 days, one underlying, one venue, one vol regime (BTC $58k–$77k over the window).

## VERDICT: DONE (calibration delivered, no P&L claim) — the official BRTI print is free and exact from Kalshi's own settled-market chain (6,413/6,413 self-consistent, 1,592/1,592 cross-checked against KXBTCD, 6,430/6,430 identical to an independently written pull); a 60-second average of the Bybit tick tape reproduces the 15-minute settlement comparison with σ_d = 0.74 bps and calls 97.84 % of outcomes correctly (98.21 % out-of-sample for a train-fitted four-venue blend), with 100 % of errors confined to the 16 % of markets finishing within 2 bps of strike. Three things every downstream KXBTC15M study must now use: (1) proxy-based backtests carry a ~2 % label-noise floor, zero away from ATM and concentrated near it; (2) the level basis is +4.2 bps and swings +1.4 to +8.1 bps week to week, so a fixed constant is wrong and must be replaced by a trailing correction; (3) modelling the 60-second average cuts the ATM implied-probability error at 10 minutes to expiry to **1.8 pp**, against 3.5 pp for the intra-minute-average construction the earlier taker backtest used and 8.2 pp for any 1-minute-close or last-trade proxy.

## Follow-ups (ranked)

1. **Finish the Kraken USD tick pull** (~85 min at the venue's ~1 req/s) and re-run
   `k_basis_build.py` + `k_basis_analyze.py`. It is the only USD *tick* source, the
   partial sample suggests bybit+kraken reaches ~0.55 bps, and it would separate "Bybit
   leads by 2 s" from "BRTI lags all trade tapes by 2 s".
2. **Re-run `findings/kalshi-backtest.md`'s vol model on `avg60_ff` + the published
   `floor_strike`.** §6b puts its moneyness input at ~3.5 pp of ATM probability noise at
   τ=10 versus 1.8 pp available here — a ~2× improvement, and the same order as the
   0.3 pp Brier gap it lost to the market by. Its DEAD verdict is very unlikely to flip
   (gross topped out at +0.5 c against a ~1.7 c fee) but the Brier comparison deserves
   the better underlying before it is treated as settled.
3. **Hand §6 to the flagship maker study as a label-noise weight.** Its edge lives at
   11–17 c — i.e. markets that are *not* near ATM at decision time — so the 2 % floor
   should barely touch it, but that should be demonstrated per-market rather than
   assumed, using `basis.parquet`'s `official_move_bps`.
4. **Use §9 as the endgame model.** The accuracy-vs-time curve is a direct estimate of
   how informed the taker flow can be at each `tau`; the maker sim currently concedes
   every race as an assumption, and this replaces that assumption with a measurement.
5. **Track the level basis live.** §4 shows it moves ±3.5 bps week to week; a trailing
   4-market median removes most of it. Any live system pricing off a perp needs that
   correction as a running state variable, not a constant.
6. **Extend the corpus forward daily** — Bybit publishes T+1, Kalshi retains ~10 weeks,
   so June data will age out. A daily append keeps the panel growing instead of sliding.

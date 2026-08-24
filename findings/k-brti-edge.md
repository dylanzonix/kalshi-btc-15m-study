# k-brti-edge — the settlement index itself: BRTI construction, reconstruction, lead-lag, and final-minute exploitability

**Date:** 2026-08-24. **Study type:** informational-edge hunt on the settlement
index (CF Benchmarks BRTI), the quantity Kalshi KXBTC15M settles on.
**Code:** `research/k_brti_edge.py`. **Report:** `reports/k_brti_edge.csv`.

Data READ only (no process touched, no orders):
- `data/brti/hist_cache/BRTI_*.json.gz` — **actual 1-second CF Benchmarks BRTI**
  prints (owned by the live BRTI recorder daemon; heartbeat fresh before/during/after).
- `data/kalshi_corpus/{markets,trades}.parquet` — official strike/settle/result + tick tape.
- `data/kalshi_corpus/btc_1s.parquet` — Bybit + Kraken 1-second bars (k-basis study).

This is the follow-on the k-basis study could not do: k-basis proxied the
settlement from trade tapes because "BRTI history is not free." A live recorder
has since obtained the **actual** CF Benchmarks 1-second feed (WS + REST + a 65-day
historical cache), so the index itself is now measurable.

---

## 0. Question (the assigned angle)

1. **Construction** — what goes into BRTI, and can the official settlement print be
   reconstructed from constituent-exchange data?
2. **Lead-lag** — is the composite *predictable from its constituents with a lead*?
   A one-second lead is a genuine informational edge on the settlement value.
3. **Divergence / exploitability** — is any of it tradeable inside the final minute
   net of fees, and does it need the paid feed or does public data suffice?

## 1. Construction (methodology + empirical validation)

CF Benchmarks BRTI (CME CF Bitcoin **Real-Time** Index) is a **once-per-second,
order-book-based** composite of BTC-USD markets on constituent exchanges meeting
the CME CF criteria — **Coinbase, Bitstamp, Kraken** (and other approved USD
venues). It combines the constituents' order books into a **volume-weighted
mid-price via price-volume curves**, with quality controls excluding stale/
outlier venues. It is **USD-quoted and book-based** — not trade-based, not USDT.
(Source: CF Benchmarks CME CF Real-Time Indices Methodology; corroborated by CME
education pages. The 5 MB methodology PDF is image-only and did not text-extract;
the constituent list and once-per-second cadence are consistent across sources.)

Kalshi settles KXBTC15M on the **simple average of the sixty 1-second BRTI prints
before close** (`[T-60s, T)`), `result = yes` iff that average ≥ the strike
(itself the prior window's average).

**Empirical validation — the feed *is* the settlement, exactly.** Averaging the
recorder's actual 1-second BRTI over `[T-60s, T)` reproduces Kalshi's official
`expiration_value`:

| markets w/ full 60s window | max \|diff\| | exact (<$0.005) |
|---|---|---|
| **479** | **$0.005** (= 2-dp rounding) | **99.2 %** |

So the settlement window is exactly `[T-60, T)` and the 1-second feed reconstructs
the official print to the cent. Everything below rests on this.

## 2. Reconstruction from constituents (1-second, level-basis removed)

How well does a single public venue track the actual 1-second BRTI?

| venue | quote | n (seconds) | 1s tracking error (bps, basis-removed) |
|---|---|---|---|
| **Kraken** XBT/USD (a real constituent) | USD | 136,591 | **1.56** |
| **Bybit** BTCUSDT perp (offshore, not a constituent) | USDT | 424,143 | **3.04** |

A constituent (Kraken) tracks ~2× better than the offshore perp, as expected, but
even it carries ~1.6 bps of second-by-second noise — BRTI is a book-mid consensus
of *several* venues, so no single trade-based venue reproduces it tick-for-tick.

## 3. Lead-lag — a constituent leads the composite by one second

Cross-correlation of 1-second **log returns**, `corr(BRTI_ret[t], venue_ret[t+lag])`
(lag>0 ⇒ venue leads BRTI):

| lag (s) | −2 | −1 | 0 | **+1** | +2 | +3 |
|---|---|---|---|---|---|---|
| **Bybit** perp | .01 | .02 | .08 | **.83** | .13 | .00 |
| **Kraken** USD | .08 | .13 | .20 | **.28** | .01 | −.01 |

**Both venues lead BRTI by exactly one second**; Bybit's lag-+1 correlation is
**0.83** versus 0.08 contemporaneous. This is a strong, clean 1-second lead of the
liquid offshore perp over the US-spot composite — genuine cross-market price
discovery, and it independently corroborates k-basis's window-offset finding
("Bybit leads BRTI by ~2 s") by a completely different method (1-second returns).

**But the lead is not enough to beat the direct feed** (§5): single-venue level
noise (Bybit 3.0 bps, Kraken 1.6 bps at 1 s) swamps the sub-second lead in the
place that decides outcomes — the last few seconds, where the direct feed's own
forecast error is already <0.2 bps.

## 4. How sharp is the feed as a settlement forecaster? (the edge's fuel)

Martingale estimate at `s` seconds-to-close = (sum of the 60−s observed BRTI prints
+ s × last observed) / 60. Its error vs the realised settlement, from the **actual
feed** vs the best **public proxy** (Bybit, differenced-basis construction):

| s (sec to close) | **BRTI feed err (bps)** | Bybit-proxy err (bps) |
|---|---|---|
| 45 | 1.47 | 1.60 |
| 30 | 0.82 | 1.12 |
| 20 | **0.43** | 0.85 |
| 10 | **0.17** | 0.73 |
| 5 | **0.07** | 0.71 |

The feed's error **collapses toward zero** as the window fills, because it *is* the
settlement series. The public proxy **plateaus at ~0.71 bps** — the differenced-
basis floor k-basis identified; it cannot do better no matter how close to expiry
because it is a different price series. Median 15-min move is ~7.9 bps, so by
T−20 s a feed subscriber knows the outcome except within ~1 bps of strike — and
that near-ATM band is exactly where mispriced resting orders survive.

## 5. Exploitability — final-minute stale-quote pickoff (the result)

Strategy: a BRTI-feed subscriber, at each trade in the settlement window, forms the
§4 martingale P(yes) using **only prints before that second**, and lifts a resting
order (a real trade that printed at price `p`) whenever the feed says it is
mispriced in its favour (confidence gate `pgate`, positive EV net of fee). Fills at
the observed trade price and size; realised P&L uses the official outcome. n = 479
markets (the cluster unit); fee = 7·P·(1−P) c/contract. `L` = reaction latency.

**BRTI feed, L = 0 (instant reaction), whole pre-registered grid in the CSV:**

| window | pgate | net c/ct | $/mkt | t (n=479) | H1 t | H2 t | contracts |
|---|---|---|---|---|---|---|---|
| ≤30 s | 0.95 | **+1.09** | 50.8 | **2.98** | 2.70 | 3.70 | 2.24 M |
| ≤20 s | 0.95 | +0.82 | 23.8 | **3.24** | 2.90 | 3.21 | 1.39 M |
| ≤15 s | 0.95 | +0.64 | 12.9 | **3.04** | 2.62 | 3.21 | 0.97 M |
| ≤10 s | 0.99 | +0.32 | 3.2 | **3.24** | 2.63 | 3.02 | 0.48 M |
| ≤45 s | any | ~0 / neg | — | <1 | — | — | — |

The edge is **negative/noisy before ~30 s** (martingale still uncertain: 1.5–2.3 bps
error) and turns **robustly positive inside the final 30 s** with a high-confidence
gate — **split-half significant in both halves** at ≤30/≤20/≤15 s.

**Sign robustness (headline ≤30 s, pgate 0.95, L=1 s):** of 128 markets where it
fires, **127 are positive** (99 %), median $13.6. The dollar mean is lumpy
(top-5 markets = 69 % of the total; one +$6.8 k, one −$3.1 k), so the 2%-trimmed
mean is **$10.1/mkt (t=4.34)**. It wins in nearly every market it fires in; the
size is concentrated in high-volume near-ATM markets with lots of stale liquidity.

**It is a sub-2-second latency race** (BRTI feed, ≤30 s, pgate 0.95):

| reaction latency L | net c/ct | $/mkt | t | H1 t | H2 t |
|---|---|---|---|---|---|
| 0 s | 1.09 | 50.8 | 2.98 | 2.70 | 3.70 |
| 1 s | 0.91 | 39.0 | 2.22 | 1.96 | 2.83 |
| 2 s | 0.89 | 34.1 | 1.91 | 1.70 | 2.79 |
| 3 s | 0.66 | 22.0 | 1.49 | 1.27 | 2.53 |
| 5 s | 0.06 | 1.4 | 0.05 | dead | — |

Reacting within ~1 s keeps it; by 5 s it is gone. This is the **opposite** of the
maker-cancel case (`findings/cancel-overlay.md`, where latency bought nothing):
here I am the *taker* hitting stale quotes, and speed is the whole game.

**The paid feed is the moat.** The same strategy on the **public Bybit proxy**
(§4 plateau) does not replicate the edge — ≤30 s pgate 0.95: **−0.43 c/ct, t=−0.18**;
its best cell (≤20 s pgate 0.9) is +1.3 c/ct, t=1.96 with **inconsistent split
halves**. The feed's sub-0.2 bps forecast near expiry is what turns the near-ATM
pickoffs from a coin-flip into a 99%-win-rate edge.

## 6. What this is, economically

This is the **taker mirror** of the FLB maker's endgame loss
(`findings/kalshi-flb-maker.md`: last-4-min longshot fills win 22.5 % vs 15.3 %
quoted, −8.4 c/ct to the maker). The counterparty here is exactly that slow maker
resting stale quotes into expiry. This study's contributions: (a) the signal is the
**settlement index feed itself**, whose forecast error is 4–10× smaller than any
public proxy near expiry; (b) the taker edge is **net-positive and split-half
stable** (+1 c/ct, t≈3, 127/128 markets positive) but confined to the final ~30 s;
(c) it **requires the paid feed and sub-2 s latency** — public data does not do it.

Capacity: at full capture (winning every race for observed volume) $39/mkt (L=1 s)
→ naive ×96 mkts/day ≈ $110 k/mo. But the contracts I "capture" were *already
taken* by the informed takers who actually printed them, so I compete for that flow:
at 10–25 % capture, $4–10/mkt → **$11–28 k/mo**, and only if latency stays ≤1–2 s.

## 7. Honesty / caveats (load-bearing)

1. **The pickoff captures observed traded volume at mispriced levels, assuming I
   win the race for it.** That is an *upper bound* on capacity: those prints are the
   informed flow itself; I must beat them (and the maker's cancel) to the resting
   order. The latency table shows how fast that must be (≤1–2 s). $/mkt scales
   linearly with capture share; the *per-contract* edge and t-stats do not.
2. **Requires a live CF Benchmarks BRTI feed** (recorder rx-latency ~0.09 s). CF
   index data is normally **licensed/paid**; the recorder reaches a WS/REST endpoint
   but the license terms and cost are **unverified** and are a real operational
   barrier. If a feed subscription is unavailable or its ToS forbids trading use,
   the edge is inaccessible and the public-proxy version (§5) is ~zero.
3. **Sample = 479 markets** (the historical cache holds ~2 hours/day over 65 days,
   varying hour-of-day), ~9 weeks, one underlying, one vol regime. Markets are the
   cluster unit; t-stats are event-clustered over the 479. Not the full ~6,500.
4. **No look-ahead:** martingale uses only BRTI prints strictly before the decision
   second (latency variants push it back further); the confidence σ(s) is a property
   of BRTI dynamics, not outcomes; split-halves confirm stability.
5. Fee = 7·P·(1−P) c/contract un-ceiled (the published `ceil(0.07·C·P·(1−P))`, per
   contract, ATM 1.75 c, tiny at the extreme prices where most pickoffs sit); the
   per-order ceil adds ≤1 c, amortised. Maker fee is 0 but irrelevant (this is taker).
6. The dollar total is fat-tailed (top-5 markets = 69 %); the robust statistic is the
   99 % per-market win rate and the 2%-trimmed t=4.3, not the raw mean.
7. Bybit is used both as a reconstruction/lead-lag probe and as the public-proxy
   counterfactual; it is not itself a BRTI constituent (offshore USDT perp). Kraken
   (a constituent) is only partially covered (June–early July) in `btc_1s.parquet`.

## VERDICT: ALIVE (capacity- and latency-gated, feed-dependent) — the CF Benchmarks BRTI settlement feed reconstructs Kalshi's official print exactly (479/479 to $0.005) and forecasts the settlement to 0.17 bps at 10 s / 0.07 bps at 5 s to close, 4–10× sharper than the best public proxy (which plateaus at 0.71 bps); a constituent leads the composite by exactly 1 second (Bybit lag-+1 corr 0.83, Kraken 0.28) but the lead is swamped by single-venue level noise near expiry. Using the feed to pick off stale Kalshi resting orders in the final ~30 s nets +1.09 c/ct (t=2.98, both split-halves significant, 127/128 firing markets positive; 2%-trimmed t=4.3), decaying to zero by 5 s of reaction latency. The public-data version is not tradeable (t=−0.18). It is a real, feed-dependent, sub-2-second latency-race taker edge — the mirror of the FLB maker's endgame loss — worth ~$11–28 k/mo at a realistic 10–25 % capture share, gated on obtaining a licensed BRTI feed and winning the final-second race against the informed flow that already contests it.

## Follow-ups (ranked)
1. **Verify the BRTI feed's license/ToS and true latency** from a would-be trading
   box — this is the deployment gate; without a usable feed the edge is inaccessible.
2. **Live shadow-taker** off the recorder's WS feed (research-only): measure real
   race outcomes vs resting orders (do stale asks survive the ~0.9 s to my arrival?)
   — replaces the "capture observed volume" assumption with a measurement, exactly as
   `kalshi-fine` did for the maker side.
3. **Extend the historical BRTI cache to full-day coverage** (REST backfill) to grow
   n from 479 toward the full ~6,500 and re-test time-of-day structure.
4. **Combine feed + 1 s Bybit lead** for the final-second forecast — marginal given
   the feed is already <0.1 bps at 5 s, but quantify.
5. **KXBTCD hourly ladders**: same feed, many more near-ATM strikes per close time —
   more pickoff surface per event, diversifies the 96/day cap.

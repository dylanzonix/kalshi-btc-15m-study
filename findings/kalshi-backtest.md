# Kalshi BTC 15-min binary mispricing backtest (extends hypothesis 9)

**Date:** 2026-08-23. Code: `research/kalshi_backtest.py` (download) +
`research/kalshi_backtest_analyze.py` (analysis). Report: `reports/kalshi_backtest.csv`
(full margin × delay × segment sweep). Raw pulls (markets + candles JSONL, obs/trade
parquets) in session scratchpad only.

## Hypothesis
Kalshi's KXBTC15M 15-minute BTC up/down binaries are mispriced relative to a fair value
computed from distance-to-strike and trailing realized vol of the underlying, by enough
to beat the ~1.7c/contract ATM taker fee.

## Data
- **All 6,457 settled KXBTC15M markets** (complete history retained by the API:
  2026-06-16 → 2026-08-23, one market/15min, ~96/day), via cursor pagination:
  `floor_strike` (= prior interval's BRTI 60s-average), `expiration_value` (official
  BRTI settlement print), `result`, volume. Median volume **$1.37M/market**; results
  3,239 no / 3,218 yes. Sanity: `result == (expiration_value >= floor_strike)` holds
  for 100% of markets.
- **1-min candlesticks for 3,222 markets** (every 2nd market chronologically — no
  selection bias), each with price + yes_bid + yes_ask OHLC per minute. 16 candles per
  market, 100% quote completeness. Mean quoted spread 0.8c (1.05c at 14 min to expiry
  tapering to 0.4c at 2 min).
- **Underlying:** Binance USDT-perp BTCUSDT 1m klines from the local archive
  (June 1 – Aug 21 UTC, 118,080 bars). Markets closing after Aug 21 24:00 UTC are
  excluded from model observations (Aug-22 daily file not yet published), leaving
  **3,164 markets → 41,132 market-minute observations** (decision minutes at
  tau = 14…2 min before expiry).

## Settlement-basis check (proxy honesty)
Kalshi settles on the CF Benchmarks BRTI 60s average; we proxy with Binance-perp 1m
vwap. Both the strike (vwap of the 60s bar ending at market open) and the settlement
(vwap of the final bar) are mapped through the same proxy, so the constant basis
cancels by construction:
- Level basis: BRTI sits **-4.5bps ± 3.0bps** below Binance perp (n=6,332 settlement prints).
- Basis **drift** over a market's 15 minutes: median |0.67|bps, std 1.4bps — small vs the
  median |15-min move| of 7.9bps but not zero.
- Proxy outcome (`binance_settle_vwap >= binance_strike_vwap`) matches the official
  result **97.05%** of the time. The 3% disagreements are markets finishing within
  ~1-2bps of strike — an irreducible label-noise floor for any Binance-based model.

## Model
- P(settle ≥ strike) = Φ( ln(S_t/K_proxy) / (k·σ·sqrt(τ_eff)) ), σ = EWMA of trailing
  Binance 1m log returns computed strictly from bars up to the decision minute
  (**no future data in σ**).
- 60s-TWAP settlement mechanic: for Brownian motion Var(avg over final Δ=1min) =
  σ²(τ − Δ + Δ/3), so **τ_eff = τ − 2/3**; additionally no trading with τ < 2 min
  (final-minute mechanics not modeled).
- Free parameters fit on TRAIN ONLY (markets closing before 2026-07-16, n=1,420):
  EWMA halflife grid {2h, 4h, 6h} + 24h simple → **2h halflife** won; vol multiplier
  grid 0.40–1.80 → **k\* = 0.75** (naive 1m realized vol overstates effective 15-min
  dispersion by ~25% — bid-ask bounce in 1m closes + short-horizon mean reversion).
  Test = markets closing 2026-07-16 → 2026-08-21 (n=1,744).

## Result 1 — the market is well calibrated; the model never beats it
Brier scores, mid vs model (test-only shown; train similar):

| horizon | Brier(market mid) | Brier(model) | n |
|---|---|---|---|
| 10 min left | 0.1847 | 0.1878 | 1,744 |
| 5 min left | 0.1207 | 0.1298 | 1,744 |
| 2 min left | 0.0627 | 0.0714 | 1,744 |
| all minutes | 0.1574 | 0.1630 | 22,672 obs |

Decile calibration (all obs, tau=10): every bucket's realized win rate is within a few
points of its mid price; e.g. 30c markets win 34% (n=413), 55c win 55% (n=414), 85c win
87% (n=292). Only visible tilt: **longshots at tau=10 slightly overpriced** — mid
0.15-0.16 bucket wins 8.6% in train (n=151) and 13.0% in test (n=162). See Result 3.

## Result 2 — model-vs-quote policy: DEAD out of sample
Policy: one position per market, first minute (tau 14→2) where model P clears the
quoted ask (buy YES) or bid (buy NO) by a margin; hold to settlement. Fills cross the
quoted close of the decision minute (delay=0, optimistic — quote may be stale vs the
Binance print) or of the NEXT minute (delay=1, conservative, includes 1-min adverse
selection). Fee: taker 0.07·P·(1−P) per contract (~1.75c ATM), un-ceiled.

Test period (Jul 16 – Aug 21), per-contract $ (full table in `reports/kalshi_backtest.csv`):

| margin | delay | n | hit | gross/ct | net/ct | t(net) |
|---|---|---|---|---|---|---|
| 2c | 1 | 1,731 | 54.0% | -0.006 | **-0.021** | -1.9 |
| 4c | 1 | 1,583 | 53.5% | +0.001 | **-0.012** | -1.1 |
| 5c | 1 | 1,440 | 53.3% | +0.005 | **-0.008** | -0.7 |
| 8c | 1 | 1,004 | 50.4% | -0.013 | **-0.026** | -2.0 |
| 10c | 1 | 705 | 50.8% | -0.013 | **-0.025** | -1.6 |

- **Net is negative at every margin 2–10c, in both fill variants.** Best OOS is
  -0.8c/contract (margin 5c); gross tops out at +0.5c vs a ~1.7c fee.
- Train showed a small positive at 8–10c margins (+0.8 to +1.7c/ct, t≈0.5–0.8,
  n=370–640) that **fully reverses out of sample** (-2.5c/ct, t=-1.6) — noise/overfit,
  exactly the trap the honesty rules warn about. The train-selected config (margin 10c)
  loses money OOS.
- delay=1 vs delay=0 changes net by only ~0.1-0.4c → Kalshi quotes track the underlying
  within a minute; there is no stale-quote latency edge at 1-min granularity.

Capacity is therefore moot, but for scale: ~35-45 trigger-markets/day and ~$1.5-4.5k
resting per cent level mean even a hypothetical +1c/ct edge at ~3,000 contracts/trade
would be ~$30-40k/mo — the venue could support a real edge if one existed. This model
has none.

## Result 3 — residual favorite-longshot tilt: inconclusive
Buy-the-favorite at tau=10 (YES at ask when mid 0.70-0.90, NO at 1−bid when mid
0.10-0.30), with fees: train +1.7c/ct (n=598, t=1.1) → test **+0.5c/ct (n=719,
t=0.36)**. Sign persists OOS but is statistically nothing at this sample. Needs the
full 6.5k markets + the KXBTCD strike ladders (many more extreme-price observations)
and ideally maker fills to be resolved.

## Honesty / approximations (all stated)
1. Underlying is a **Binance-perp proxy for BRTI**; ratio construction cancels the
   level basis, drift (std 1.4bps/15min) and the 3% outcome-label noise near the
   strike remain. A real system would consume RTI directly.
2. σ fitted (halflife, k) on train only; margin also selected on train; test period is
   a true walk-forward. No parameter was tuned on test data.
3. TWAP settlement approximated by τ−2/3 variance; τ<2min never traded.
4. Fills at 1-min candle quote closes — intra-minute quote path unobserved. The
   delay=1 variant bounds this from the conservative side; conclusions identical.
5. Fee formula 0.07·C·P·(1−P) is the published standard but **unverified from this box**
   (kalshi.com fee page Cloudflare-blocked); un-ceiled (per-order ceil adds ≤1c,
   amortizes at size). Maker fee (~0-0.0175 formula) not modeled.
6. One position per market, no early exit, no partial fills, no queue modeling.
7. Candle sample = every 2nd market (3,222/6,457), chronological stride, no cherry-pick.

## VERDICT: DEAD — Kalshi's 15-min BTC binaries are well calibrated (OOS Brier 0.185 at 10min-to-expiry, beating our trailing-vol model everywhere), and the model-vs-quote taker policy nets -0.8c to -2.7c per contract out of sample at every margin 2-10c; the ~1.7c ATM taker fee eats the largest observed gross edge (+0.5c).

## Follow-ups (ranked)
1. **Maker-side / favorite-longshot at 10min:** the one persistent (if insignificant)
   tilt — longshots overpriced by 2-5c at tau=10. As a taker it nets +0.5c (t=0.4);
   as a maker (zero/near-zero fee, earn the 1c spread) the same tilt would be
   +1.5-2.5c/ct if fillable. Test with all 6,457 markets + KXBTCD ladders (extreme
   prices are the norm there), and model queue/fill rates from the trades endpoint.
2. **Options-implied vol instead of realized:** the market beats a realized-vol model —
   maybe because it embeds IV. Price the binaries off the Deribit/OKX smile (snapshot
   cron from venue-recon follow-up 2) and re-test; also directly compare Kalshi hourly
   KXBTCD ladder vs Deribit digitals at matched timestamps.
3. **Sub-minute latency study:** delay=0 vs delay=1 gap is only ~0.2c, so 1-min quotes
   are efficient — but the tick-level `/markets/trades` endpoint + Bybit/Binance tick
   archives could test 1-10s reaction windows.
4. **Cross-venue same-underlying:** Polymarket 5-min BTC up/down vs Kalshi 15-min
   (both free 1-min histories) for direct binary-vs-binary mispricing.

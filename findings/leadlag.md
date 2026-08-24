# Study: BTC leads alts at 1-minute scale (hypothesis 7)

## Hypothesis
BTC 1m returns predict the next 1m (and next 5m) returns of major alts
(ETH, SOL, DOGE, XRP), enough to trade the alt after a large BTC move.

## Method
- Data: Binance USDT-M perp 1m klines, 2024-09-01 .. 2026-08-21 (1,036,800 bars
  per symbol, no gaps on the BTC grid). Code: `research/leadlag.py`.
- Correlations: corr(BTC close-to-close 1m ret at t, alt ret at t+1) and alt
  cumulative ret over t+1..t+5. Full period + split halves (H1/H2 by time).
- Event backtest (honest): signal at bar t close when |BTC 1m ret| > k * sigma
  (sigma = trailing 24h rolling std of BTC 1m rets, shifted — no lookahead).
  Enter alt at bar t+1 OPEN in direction sign(BTC move), exit at t+1+N open.
  Non-overlapping events. Costs 7 bps/side (5 fee + 2 slip) = 14 bps round trip.
- No parameter was tuned to make anything work; the full k x N grid is reported.

## Numbers (full table in reports/leadlag.csv)

Correlations, n ≈ 1.04M minutes:

| alt  | same-min | next-1m (t)     | next-5m (t)   | next-1m H1 / H2   |
|------|----------|-----------------|---------------|-------------------|
| ETH  | 0.791    | -0.0089 (-9.0)  | -0.0059 (-6.0)| -0.0087 / -0.0091 |
| SOL  | 0.734    | -0.0017 (-1.7)  | -0.0053 (-5.3)| -0.0083 / +0.0067 |
| DOGE | 0.663    | +0.0199 (+20.3) | -0.0054 (-5.5)| +0.0037 / +0.0401 |
| XRP  | 0.624    | +0.0110 (+11.1) | -0.0055 (-5.6)| +0.0032 / +0.0222 |

Event backtest — best cells of the 24-cell grid (all others worse):

| alt  | k | N | events | gross bps | net bps | t(gross) |
|------|---|---|--------|-----------|---------|----------|
| DOGE | 4 | 1 | 6,113  | +1.38     | -12.62  | 1.95     |
| DOGE | 3 | 1 | 15,390 | +0.58     | -13.42  | 1.88     |
| XRP  | 4 | 1 | 6,113  | +0.57     | -13.43  | 1.11     |
| ETH  | 2 | 1 | 47,539 | -0.18     | -14.18  | -2.24    |

All 24 cells: gross between -0.91 and +1.38 bps/trade; every net is <= -12.6 bps.
Win rates 45-48% everywhere.

## Reading
- The contemporaneous link is enormous (0.62-0.79 same-minute corr) — but
  prediction is essentially gone. Next-1m corr is at most +0.02 (DOGE), and for
  ETH/SOL it is actually slightly NEGATIVE. By 5 minutes every alt shows small
  mean-reversion (-0.005ish) after BTC moves, not continuation.
- The lag structure is consistent with an arbed effect: the follow-through that
  remains lives in the least-liquid of the four (DOGE, XRP), grew in H2 for DOGE
  (corr 0.040) but is still worth ~1-2 bps gross per event at best.
- Best tradeable cell (DOGE, k=4, N=1) earns 1.38 bps gross vs 14 bps taker
  costs — off by an order of magnitude. Even at 0-fee maker with zero slippage
  (unrealistic for a taker-style momentum signal, since you must cross the
  spread to react in time) it is roughly breakeven, and t=1.95 on the best cell
  of a 24-cell searched grid is not evidence of anything.

VERDICT: DEAD — the same-minute BTC-alt correlation (0.62-0.79) is real but the predictive part is at most +0.02 corr / ~1.4 bps gross per event vs 14 bps round-trip costs; the effect is arbed, as expected.

## Follow-ups (only if someone insists)
- Sub-minute data (aggTrades/bookTicker from data.binance.vision) is the only
  place this could still live; at 1m the horse has left.
- DOGE next-1m corr doubling in H2 (0.004 -> 0.040) is the one mildly curious
  number; at 1-2 bps gross it still cannot pay taker costs, so only interesting
  as a maker-side microstructure question, not as this strategy.

# Naive baseline kills — harness calibration (hypothesis 8)

## Hypothesis
The backtest harness (src/engine.py, signal on close t → fill at open t+1,
7 bps/side costs) should give classic naive strategies ~zero or negative net
performance. If any naive strategy shows net Sharpe > 1, suspect a leak in the
harness before believing anything else it produces.

## Method
- Data: local Binance USDT-M 1m klines, BTCUSDT + SOLUSDT, 2024-09-01 →
  2026-08-21 (~24 months, 1,036,800 1m bars each), resampled to 1h and 1D bars.
- Engine: src/engine.py unmodified. Net = taker 5bps + slip 2bps per side;
  gross = fee 0/slip 0 through the same code path. No funding (price-only test).
- No parameter tuning; canonical textbook parameters only. Split-half (H1/H2)
  reported for every run as a stability check.
- Strategies:
  - momentum: pos = sign(trailing 1h/4h/24h return), hourly rebalance
  - mean reversion: fade trailing 1h move when |move| > 2 x trailing sigma
    (rolling 168h std of 1h returns, shifted 1 bar — past-only), hold 1/2/4h
    (~1.8k trigger events per symbol)
  - RSI(14) Wilder, daily: long <30, short >70, else flat
- Code: research/naive_baselines.py. Output: reports/baselines.csv (84 rows:
  2 symbols x 7 strategies x {full,H1,H2} x {net,gross}).

## Results (full period)

| symbol | strategy | net Sharpe | net total | gross Sharpe | gross total | trades |
|---|---|---|---|---|---|---|
| BTC | momentum_1h | -14.79 | -100% | -0.79 | -60% | 15,352 |
| BTC | momentum_4h | -6.54 | -99.8% | 0.21 | -1% | 12,230 |
| BTC | momentum_24h | -2.60 | -92% | 0.04 | -15% | 9,767 |
| BTC | meanrev_2sig_hold1h | -4.35 | -78% | -0.72 | -24% | 1,817 |
| BTC | meanrev_2sig_hold2h | -3.65 | -79% | -0.86 | -33% | 2,438 |
| BTC | meanrev_2sig_hold4h | -2.91 | -79% | -0.75 | -36% | 3,026 |
| BTC | rsi14_daily_30_70 | -1.14 | -42% | -1.07 | -40% | 91 |
| SOL | momentum_1h | -9.38 | -100% | -1.24 | -92% | 15,280 |
| SOL | momentum_4h | -3.52 | -99.8% | 0.26 | -18% | 12,301 |
| SOL | momentum_24h | -2.00 | -97% | -0.55 | -77% | 10,064 |
| SOL | meanrev_2sig_hold1h | -0.90 | -44% | **1.37** | +98% | 1,806 |
| SOL | meanrev_2sig_hold2h | -0.62 | -43% | 1.10 | +90% | 2,471 |
| SOL | meanrev_2sig_hold4h | -0.68 | -54% | 0.61 | +40% | 3,003 |
| SOL | rsi14_daily_30_70 | -0.78 | -41% | -0.73 | -40% | 76 |

Key numbers:
- **Net Sharpe > 1 rows across all 84 rows (incl. split halves): 0.**
  Best net row anywhere: SOL meanrev hold2h H1 at Sharpe 0.71 (t=0.71) —
  which flips to Sharpe -2.59 (t=-2.57) in H2. Noise, not signal.
- All 14 full-period net runs are negative. Hourly-rebalanced strategies get
  destroyed by exactly the mechanism expected: ~10-15k trades x 14 bps
  round-trip = total wipeout; gross versions of the same runs hover near zero
  (e.g. BTC momentum_24h gross Sharpe 0.04, net -2.60).
- The one interesting gross reading: SOL 1h mean reversion, gross Sharpe 1.37
  (t=1.92, 1,770 trades). Real-looking short-horizon reversion, but (a) far
  below the ~14 bps/trade cost hurdle (net -0.90), and (b) concentrated in H1
  (gross 2.46) and gone in H2 (gross 0.01). Consistent with the earlier
  liquidation-cascade DEAD finding: majors' minute-scale reversion exists
  gross and is uncapturable at taker costs.

## Harness sanity conclusions
- Gross ≈ 0, net ≈ gross minus (trades x 14 bps): cost accounting behaves
  linearly and in the right direction on every strategy.
- No same-bar fill leak evident: high-turnover sign-flip strategies — the ones
  most sensitive to a close-fill leak — are the worst performers, not the best.
- Split-half instability of the one gross positive is exactly what noise
  should look like.

VERDICT: DEAD — all 14 naive strategy/symbol combos are net-negative (best net
Sharpe anywhere incl. halves: 0.71, unstable); the harness hands out no free
positives, calibration passed.

## Follow-ups
- SOL gross 1h reversion (t=1.92) could only matter with maker fills; a
  limit-order/maker-rebate variant of the engine would be needed to test it
  honestly — queue risk makes bar-based simulation of that unreliable, so low
  priority.
- These baselines are the reference floor: any future study on the same data
  showing net Sharpe > 1 should be diffed against research/naive_baselines.py
  for methodology drift before being believed.

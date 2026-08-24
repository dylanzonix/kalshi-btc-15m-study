# BTC volatility risk premium via Deribit DVOL (hypothesis 13)

## Hypothesis
BTC options systematically price more volatility than gets realized (a vol risk
premium, VRP). If confirmed, short-vol expressions elsewhere (CME options via a
US broker; selling Kalshi's wide near-50/50 binaries, which are pure vol bets)
are structurally favorable even though Deribit itself is not US-accessible.

## Data
- **DVOL**: `public/get_volatility_index_data`, currency=BTC, resolution=1D,
  paginated. **Retention: full history since index launch 2021-03-24** (probes
  at 2021-01-01 return empty; first bar 2021-03-24). 1,979 daily bars through
  2026-08-23. Deribit API is reachable DIRECT from this box (no proxy).
- **RV, full sample**: Deribit BTC-PERPETUAL 1D candles (same venue as the
  options' underlying index, close-to-close log returns, annualized sqrt(365)).
- **RV, high-precision**: local Binance 1m BTCUSDT klines 2024-09-01..2026-08-21
  (720 complete UTC days); daily realized variance from squared 1m and 5m log
  returns.
- **Wave-2 daily-expiry snapshots**: recorder2 launched 2026-08-23 05:44Z —
  <1 day accrued, so no snapshot-based implied history exists yet. The 1-day
  analog uses DVOL as the implied proxy, with a single calibration point from
  the first snapshot hour (see Q4).

No look-ahead: VRP(t) = DVOL close(t) − RV over days t+1..t+30 (or t+1 for the
1-day analog). Regime buckets use trailing data only. Code:
`research/dvol_vrp.py`; daily panel: `reports/dvol_vrp.csv`.

## Q1 — Average 30d VRP

| sample | RV measure | n | mean (vol pts) | median | NW-t (lag 44) | % days > 0 |
|---|---|---:|---:|---:|---:|---:|
| 2021-03..2026-08 | c2c daily | 1,948 | **+9.23** | +10.97 | **+5.92** | 73.2 |
| same, variance pts | c2c daily | 1,948 | +0.011 (ann. var) | | +4.93 | 73.2 |
| 2024-09..2026-07 | 1m intraday | 690 | +1.66 | +4.59 | +0.93 | 65.9 |
| 2024-09..2026-07 | 5m intraday | 690 | +2.32 | +5.54 | +1.27 | 69.3 |
| 2024-09..2026-07 | c2c (same days) | 690 | +6.11 | +10.73 | +2.82 | 72.3 |

Overlap-robust check: non-overlapping 30-day windows (every 30th obs, 65
windows) give mean +11.0, plain t = +5.0; across all 30 possible offsets the
t-stat ranges +4.0..+5.8. **The full-sample premium is real, not an
overlapping-window artifact.**

Two honest complications:
1. **The premium has compressed monotonically**: 2021 +18.5 (t 4.8) → 2022
   +12.8 → 2023 +6.7 → 2024 +8.5 → 2025 +4.6 (t 1.6) → 2026 YTD +4.2 (t 0.9).
   The market has gotten better at pricing BTC vol.
2. **Intraday RV runs ~4.5 vol pts above c2c RV** for BTC (30d means on the
   local sample: 1m 46.0, 5m 45.4, c2c 41.6 — mostly genuine intraday
   variation, not microstructure noise, since 5m ≈ 1m). A short-vol position
   delta-hedged intraday realizes something closer to intraday RV, and against
   that the 2024-26 premium is only +1.7..+2.3 pts and NOT significant. A
   once-a-day hedger realizes c2c, against which it is +6.1 (t 2.8).

## Q2 — Regime dependence (trailing-info buckets, full sample, c2c)

| trailing 30d RV quintile | mean VRP | NW-t | %>0 |
|---|---:|---:|---:|
| Q1 (18–35) calm | **+0.25** | +0.10 | 51.3 |
| Q2 (35–45) | +8.85 | +5.45 | 81.5 |
| Q3 (45–55) | +5.05 | +2.50 | 65.4 |
| Q4 (55–69) | +14.60 | +5.51 | 83.5 |
| Q5 (69–101) stressed | **+17.43** | +5.93 | 84.4 |

By DVOL level: bottom quintile (DVOL 32–44) VRP +2.1 (t 1.1, 60% pos); top
quintile (DVOL >78) +21.1 (t 7.7, 89% pos). By trailing 30d return: fattest
after big rallies (+15.1, t 7.5, 90% pos in ret Q5) and after crashes (+12.8,
t 3.4 in ret Q1); thinnest flat markets (+4.4).

**Confirmed strongly regime-dependent: the premium lives in elevated-vol
regimes (post-crash AND post-rally) and is ~zero in calm ones.** As of
2026-08-23 DVOL ≈ 42 — bottom quintile, i.e. the thin-premium regime. Selling
vol indiscriminately today earns little; a conditional rule (sell only when
DVOL/trailing RV is elevated) is where the historical premium was.

## Q4 — 1-day analog (DVOL proxy vs next-day RV, 2024-09..2026-08)

- DVOL(t) − next-day annualized RV: **+4.20 vol pts (1m RV) / +5.23 (5m RV)**,
  68.7% / 71.5% of days positive, plain t = +6.6 (windows non-overlapping),
  n = 719. Median next-1d-RV / DVOL = 0.87.
- **In variance space the 1-day premium mostly vanishes**: mean realized/implied
  variance ratio 0.945 (median 0.754, p95 2.21, max 15.1 on 2025-10-09 — the
  Oct-2025 cascade, where the vol-point spread was −115). Selling 1-day
  variance earned only ~5.5% of premium on average; the frequent small wins are
  ~offset by rare 2–15x blowups. The vol-point mean is largely a Jensen
  (concavity) effect.
- Proxy calibration (n=1, first snapshot hour 2026-08-23 05:59Z): 1-day ATM
  mark IV 43.1, 0.08d 44.0, 2d 45.6 vs DVOL 41.9–42.1 — short-dated implied
  sat 1–3 pts ABOVE DVOL, so the DVOL proxy currently UNDERstates 1-day
  implied rather than inflating the measured premium. Caveat: in calm regimes
  term structure is usually upward-sloping, which would bias the low-DVOL
  bucket the other way; one snapshot cannot settle this — recorder2 will.
- By DVOL tercile the 1-day vol-point premium is largest in the CALM tercile
  (+5.50, 76% pos) — unlike the 30d premium. Frequent-small-win days are most
  reliable when vol is low, but that is exactly where the variance-space edge
  is thinnest per trade.

**Kalshi connection** (kalshi-backtest study): a near-50/50 wide binary is
approximately a pure bet on |move| vs implied — closer to a VOL-space than a
variance-space payoff, and with capped loss (max loss = 1 − price, no 15x
tail). The 69-72% hit rate of implied-over-realized at the 1-day horizon is
therefore genuine structural support for SELLING those binaries when their
implied move exceeds DVOL-scaled expectations — with the caveat that the
premium at daily horizon is a few vol points, so fees/spread (Kalshi ~1-2c
round trip on a ~50c contract) can consume it; the joint recorder2 history is
the right data to price that precisely.

## Tradable expression for a solo US person
- Deribit options: NOT US-accessible — the premium's existence is what this
  study establishes, not a Deribit trade.
- CME BTC options via a US broker: expresses the 30d premium, but that premium
  is currently in its thin regime (2025-26: +4-6 pts c2c, ~+2 pts vs intraday
  RV, ns) and CME margin/fees are heavy for solo scale. Only attractive as a
  CONDITIONAL seller in elevated-vol regimes (DVOL > ~55-60), where the
  historical premium was +10-21 pts with t > 3.
- Kalshi binaries: US-accessible, capped-loss, and aligned with the confirmed
  1-day vol-point premium — the most promising solo expression; needs the
  recorder2 joint history to net out fees.

## Caveats
- c2c vs intraday RV gap means "the" VRP is hedge-frequency-dependent; both
  reported throughout.
- DVOL is itself an option-implied index (VIX-style, includes wings); ATM IV is
  typically 1-3 pts below DVOL, so ATM-selling premia are slightly smaller than
  the DVOL-minus-RV numbers.
- 1-day analog uses DVOL (30d) as the 1d-implied proxy; single calibration
  point suggests it currently understates 1d implied, but term-structure bias
  by regime is unverified until recorder2 accrues.
- Regime buckets are full-sample quintile cuts (breakpoints use full-sample
  info); the monotone pattern across independent bucketings (trailing RV, DVOL,
  ret30) and its size make it unlikely to be a cut artifact.
- RV uses Binance perp (basis noise vs Deribit index is negligible at daily
  scale) and Deribit perp c2c for the full sample.

## VERDICT: MIXED — the BTC 30d vol risk premium is real over 2021-2026 (+9.2 vol pts, NW-t 5.9, 73% of days, robust in non-overlapping windows) but has compressed to +4 pts (ns) in 2025-26 and is ~zero in calm regimes like today's; the 1-day analog is positive in vol points (+4-5, t 6.5, 69-72% of days) yet nearly vanishes in variance space, so the solo-tradable takeaway is conditional short-vol (elevated-DVOL regimes) and capped-loss Kalshi binary selling, not unconditional premium harvesting.

## Follow-ups
1. Once recorder2 accrues 2-4 weeks: measure actual 0-2 DTE ATM IV vs DVOL by
   regime (kills the proxy caveat) and backtest Kalshi wide-binary selling
   against options-implied P(strike) directly, net of Kalshi fees.
2. Conditional 30d short-vol sim: sell only when DVOL > 55 (top-40% regime),
   priced off CME option specs + margin, walk-forward — is the +10-21 pt
   conditional premium harvestable at solo scale after CME fees?
3. ETH analog: DVOL exists for ETH (ethdvol already recorded); ETH premium may
   be less compressed than BTC's.
4. Term-structure signal: probe whether DVOL minus short-dated ATM IV (from
   recorder2) predicts next-day premium capture better than DVOL level alone.

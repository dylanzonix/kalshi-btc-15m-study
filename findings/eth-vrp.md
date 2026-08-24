# ETH volatility risk premium via Deribit ETHDVOL (backlog: dvol-vrp follow-up #3)

## Hypothesis
ETH's vol risk premium is larger and less compressed than BTC's (findings/dvol-vrp.md
found BTC's real but compressed to ~+4 pts and ~0 in calm regimes). If ETH IV is
structurally overpriced vs realized, ETH short-vol expressions (CME ETH options,
Kalshi ETH binaries) would be more attractive than the BTC versions.

**Result: hypothesis REJECTED.** ETH's premium is SMALLER than BTC's on average
(paired spread −3.1 vol pts, NW-t −2.3), went NEGATIVE in 2025, and vanishes
entirely against intraday RV in the 2024-26 sample.

## Data
- **ETHDVOL**: `public/get_volatility_index_data`, currency=ETH, 1D bars.
  **Retention: full history since launch 2021-03-24** (same launch date as BTC
  DVOL; probes before that return empty). 1,979 daily bars through 2026-08-23.
  Direct access, no proxy.
- **RV, full sample**: Deribit ETH-PERPETUAL 1D candles, close-to-close log
  returns, annualized sqrt(365).
- **RV, high-precision**: local Binance 1m ETHUSDT klines 2024-09-01..2026-08-21
  (720 complete UTC days), daily realized variance from squared 1m and 5m returns.
- **BTC comparison**: paired daily join against the BTC panel
  reports/dvol_vrp.csv (read-only), identical construction.

No look-ahead: VRP(t) = ETHDVOL close(t) − RV over t+1..t+30 (t+1 for the 1-day
analog); regime buckets trailing-only. Newey-West lag 44 for overlapping 30d
windows + non-overlapping subsamples. Code: `research/eth_vrp.py`; panel:
`reports/eth_vrp.csv`.

## Q1 — Average 30d ETH VRP

| sample | RV measure | n | mean (vol pts) | median | NW-t (44) | % > 0 |
|---|---|---:|---:|---:|---:|---:|
| 2021-03..2026-08 | c2c daily | 1,948 | **+6.09** | +7.88 | **+2.69** | 65.5 |
| same, variance pts | c2c | 1,948 | +0.08 | +0.09 | +2.00 | 65.5 |
| 2024-09..2026-07 | 1m intraday | 690 | **−1.88** | −0.02 | −0.63 | 49.7 |
| 2024-09..2026-07 | 5m intraday | 690 | −0.02 | +1.12 | −0.01 | 53.5 |
| 2024-09..2026-07 | c2c (same days) | 690 | +1.52 | +4.73 | +0.45 | 58.6 |

Non-overlapping 30d windows (65 windows): mean +7.6, t +2.65; across all 30
offsets t ranges +1.9..+2.8. The full-sample premium is real but roughly
**two-thirds of BTC's** (+6.1 vs +9.2) with weaker significance (t 2.7 vs 5.9)
and lower hit rate (65% vs 73%).

Yearly: 2021 +17.1 (t 2.3) → 2022 +8.6 → 2023 +6.8 (t 3.3) → 2024 +4.4 →
**2025 −3.4 (t −0.7, only 48.5% of days positive)** → 2026 YTD +5.1 (t 0.8).
The 2025 sign flip came from repeated RV blowouts vs implied: Jan-Apr 2025
30d RV ran 85-100 pts against DVOL in the 60s-70s (VRP −15 to −33 by month);
sellers were run over for four consecutive months, then Aug and Dec 2025
(+19, +23) partially paid it back.

**Intraday-RV correction hits ETH harder than BTC.** ETH intraday RV runs
+3.4 pts above c2c (1m 68.7, 5m 66.8, c2c 65.3 on the local sample vs DVOL
66.8). Against 1m RV the 2024-26 ETH premium is −1.9 pts — an intraday-hedged
short-vol position earned *nothing* (49.7% of days positive, a coin flip).
BTC's same-sample figure was +1.7..+2.3 (ns but positive).

## Q2 — Regime dependence (trailing-info buckets, full sample, c2c)

| trailing 30d RV quintile | mean VRP | NW-t | %>0 |
|---|---:|---:|---:|
| Q1 (16–49) calm | −0.87 | −0.30 | 49.2 |
| Q2 (49–60) | +5.99 | +1.90 | 72.2 |
| Q3 (60–72) | +4.48 | +1.86 | 67.4 |
| Q4 (72–92) | +10.55 | +2.26 | 68.4 |
| Q5 (92–144) stressed | +10.32 | +1.80 | 70.3 |

By ETHDVOL level: Q1-Q4 (DVOL 31–95) all +/−0..+4 and ns; **top quintile
(DVOL > 95) +22.9, NW-t +6.0, 87% positive** — the entire reliable premium
lives in the top DVOL quintile. By trailing 30d return: fattest after rallies
(ret Q4 +11.0 t 5.5, Q5 +8.2), **~zero after crashes (ret Q1 +0.9, t 0.2)** —
unlike BTC, where post-crash VRP was +12.8 (t 3.4). Selling ETH vol into a
drawdown historically earned nothing; the 2025 Q1 losses are that pattern.

Same qualitative shape as BTC (regime-dependent, zero when calm) but the ETH
conditional premium is thinner everywhere except the extreme-DVOL bucket.

## Q3 — ETH − BTC premium spread (paired days, key comparison)

- **IV spread**: ETHDVOL − BTC DVOL = +14.0 pts on average (92% of days
  positive). ETH options do price much more vol — but ETH *realizes* even more.
- **VRP spread (c2c, full sample): −3.14 pts, NW-t −2.26, ETH>BTC on only 44%
  of days.** Non-overlapping windows: mean −3.4, t −2.25 (offset-range t
  −2.4..−1.7). By year: 2021 −1.4, 2022 −4.2, 2023 +0.1, 2024 −4.1 (t −2.6),
  2025 −8.0, 2026 YTD +1.0. Never significantly positive in any year.
- **1m-RV spread (2024-26 local): −3.53 pts** (NW-t −1.6; non-overlap t −1.4).
  The intraday-RV correction that shrank BTC's premium shrinks ETH's *more*.
- Calm-regime check (BTC-DVOL bottom quintile): ETH VRP +2.7 (t 1.1) vs BTC
  +2.1 (t 1.1) — ETH is NOT a premium refuge when BTC is calm; both ~zero.
- 1-day spread: −1.7 pts (NW-t −1.8) — ETH also thinner at daily horizon.

## Q4 — 1-day analog (ETHDVOL proxy vs next-day RV, 2024-09..2026-08)

- ETHDVOL(t) − next-day RV: **+2.48 pts (1m) / +4.18 (5m)**, 63.4% / 67.0% of
  days positive, plain t +2.47 (non-overlapping), n=719. Median next-1d-RV /
  ETHDVOL = 0.90. Weaker than BTC's +4.2/+5.2 at 69-72% hit rate.
- Variance space: mean realized/implied variance ratio **1.076** (median 0.81,
  p95 2.68, max 32.1 on 2025-02-02) — selling 1-day ETH variance LOST ~8% of
  premium on average; the tail is fatter than BTC's (max 15.1). In variance
  space the ETH 1-day premium is negative.
- By DVOL tercile the vol-point premium is again calm-concentrated: T1 (46-64)
  +7.4, 74% pos; T3 (71-96) −1.3, 53% pos.
- Hit rate by year: 2024 68.9%, 2025 59.5%, 2026 66.8% — noticeably less
  stable than BTC's.
- Same proxy caveat as BTC: DVOL is 30d implied used as 1d proxy; recorder2
  (KXETH15M/KXETHD + Deribit snapshots) is accruing the data to replace it.

## Tradable expression for a solo US person
- The premise for preferring ETH expressions is dead: **every US-accessible
  short-vol expression is weaker in ETH than BTC.** CME ETH options: the 30d
  premium to sell is smaller, went negative for a full year (2025), and the
  post-crash bucket — when IV looks juiciest — pays zero. Only the DVOL>95
  regime (top quintile, +23 pts, t 6.0) is reliably fat, and ETHDVOL is 57
  today (19th percentile).
- Kalshi ETH binaries (KXETH15M/KXETHD, being recorded): the 1-day vol-point
  premium exists (+2.5-4.2 pts, 63-67% hit rate) and capped loss avoids the
  32x variance tail, but it is thinner and less stable than the BTC analog,
  while Kalshi fees are the same. Sell the BTC ones first if either.
- Long-ETH-vol / short-BTC-vol relative value: the −3.1 pt spread has the
  right sign for it, but both legs need option venues; on CME that is two
  margin-heavy books for ~3 pts/yr-ish of edge before fees — not solo-scale.

## Caveats
- Same as BTC study: DVOL includes wings (ATM IV typically lower); c2c vs
  intraday RV gap makes "the" VRP hedge-frequency-dependent (both reported);
  1-day analog uses 30d DVOL as proxy until recorder2 accrues; regime quintile
  breakpoints use full-sample info (pattern monotone across three independent
  bucketings).
- BTC comparison uses the BTC panel as saved 2026-08-23; both panels end the
  same day, paired on 1,948 common dates.
- 2025's −3.4 mean is one year (n=365 overlapping) — it shows the premium can
  go negative for a full year, not that ETH VRP is permanently dead.

## VERDICT: MIXED — the ETH 30d VRP exists full-sample (+6.1 vol pts, NW-t 2.7, 65% of days) but the hypothesis that it is wider/less compressed than BTC's is REJECTED: the paired ETH−BTC spread is −3.1 pts (NW-t −2.3, negative or flat in 5 of 6 years), ETH's premium went negative through 2025 (−3.4), is a coin flip against intraday RV in 2024-26 (−1.9 pts, 49.7% positive), and is thinner than BTC's at the 1-day horizon too — so ETH is the WORSE short-vol underlying, with the only reliable pocket in the ETHDVOL>95 top quintile (+22.9, t 6.0), far from today's 57.

## Follow-ups
1. recorder2 joint history (2-4 weeks): actual ETH 0-2 DTE ATM IV vs ETHDVOL
   by regime, and Kalshi ETH binary selling priced net of fees — will show
   whether the thin 1-day ETH premium survives real fees (BTC first, though).
2. Conditional trigger study: ETHDVOL > 95 occurs ~20% of days historically —
   check how often since 2024 (regime may be gone) before valuing the +23 pt
   conditional bucket.
3. The 2025 ETH VRP inversion coincided with the ETH/BTC ratio collapse and
   spot-ETF flows; a cross-asset test (does BTC VRP predict ETH VRP, or does
   the IV spread mean-revert?) could turn the −3 pt spread into a relative
   -value signal, but venue constraints make it non-tradable solo.

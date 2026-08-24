# New-perp-listing behavior (hypothesis 6)

## Hypothesis
Newly listed Binance USDT perps drift down after listing; shorting them
(net of actual funding paid and taker costs) is profitable and consistent.

## Method
- Listings = symbols whose EARLIEST funding month in `data/raw/monthly/fundingRate/`
  falls in 2025-10..2026-06 (archive starts 2025-09, so 2025-09 firsts are
  excluded as un-datable). 207 candidates found.
- Classified manually into **crypto-native (n=101)** vs **tokenized tradfi**
  (stocks/ETFs/commodities: AAPLUSDT, SPYUSDT, XAUUSDT... n=105); the
  hypothesis is about crypto listings, tradfi reported separately. 1 symbol had
  no klines (GAIBUSDT); LITUSDT excluded as suspect relisting (funding starts
  548h after klines — old ticker reused). Clean crypto pool **n=100**.
- Downloaded 1d klines for listing month + next 2 months from
  data.binance.vision (src/download.py). Listing day = first 1d kline; funding
  start is within ±12h of kline start for nearly all crypto listings (sanity ok).
- Short trade: enter day-2 OPEN (no lookahead — day 1 is the listing day),
  exit day-30 close. Net = -price return + actual cumulative funding received
  by the short (per-event, from funding archive, interval-aware) - 14bps
  round-trip taker+slip. Small alts likely worse than 14bps.
- Benchmarks (matched entry/exit dates per event): BTC, SOL, DOGE.
- Overlap-aware check: equal-weight daily portfolio short of all names on
  post-listing days 2-30 (300 trading days, median 9 concurrent names).

## Results — crypto-native listings (n=100-101)

### Raw post-listing drift (descriptive)
| window | n | mean | median | frac down |
|---|---|---|---|---|
| day 1 (open→close) | 101 | +5.1% | -4.7% | 56% |
| day 1-5 | 101 | -6.8% | -13.7% | 69% |
| day 6-30 | 101 | -9.5% | -24.2% | 72% |
| day 31-60 | 90 | -17.5% (t=-4.9) | -22.9% | 77% |
| **down after 30d** | 101 | | | **74%** |

The typical new listing loses ~30% (median) in its first month and keeps
bleeding in month 2. But the mean is dragged toward zero by huge right-tail
pumps (BEAT +373%, LIT +347%, PIEVERSE +175% over the 30d hold).

### Funding behavior
- Week-1 funding, annualized: mean **-99%/yr** but median +5%/yr — strongly
  bimodal. Roughly half of listings launch with deeply negative funding
  (shorts pay), half near-zero/positive.
- Actual cumulative funding received by a day2-30 short: mean **-4.2%**
  (median ~0, t=-3.9). Later funding (day 8-60) still negative on average
  (-52%/yr mean, median +1.5%). So funding is a real ~4%/month average cost
  to the short, not a killer, but bimodal: on the names that pump, shorts
  often also pay heavy funding (double bleed).

### Short day2-30, net of actual funding + 14bps costs
- Unhedged: mean **+9.1%** (t=1.22), median **+29.4%**, 70% winners.
  Worst events: -376% (BEAT), -193%, -161% — an uncapped short can lose
  multiples of notional. Capped at -100% (1x liquidation): mean +16.4%, t=3.35.
- **BUT the sample period was an alt bear market.** Matched-window benchmark
  returns: BTC -7.9%, SOL -11.6%, DOGE -12.5% on average. Much of the raw
  edge is market beta (daily portfolio beta vs BTC = -0.76).
- Hedged (short listing + long benchmark, net funding+costs), n=100:
  | hedge | mean | median | t | frac>0 |
  |---|---|---|---|---|
  | BTC | +4.8% | +22.1% | 0.74 | — |
  | SOL | +1.1% | +16.7% | 0.17 | — |
  | DOGE | +0.2% | +16.5% | 0.02 | 61% |
  Capped at -100%: BTC +9.9% (t=2.2), SOL +6.5% (t=1.5), DOGE +5.7% (t=1.3).
- Day 31-60 short (funding normalized, no listing-pump blowups), hedged, n=89:
  vs BTC +9.3% (t=2.5), vs SOL +6.4% (t=1.7), vs DOGE +3.9% (t=1.1);
  64-72% winners. Ordering shows the "edge" shrinks as the benchmark gets
  more alt-like — consistent with generic alt underperformance, not a
  listing-specific effect.

### Overlap-aware daily portfolio (days 2-30, EW short, gross)
+48bps/day, ann. Sharpe 1.57, t=1.42 over 300 days — but funding drag is
-14.4bps/day and BTC-hedging drops it to +34.5bps/day (t=1.08); hedged AND
net of funding ≈ +20bps/day, t<1. Monthly gross: positive 6/10 months,
range -57% (Apr-26) to +63% (Oct-25). Not consistent.

### Tokenized tradfi listings (n=105, control)
No effect: day1-30 mean +3.2%, 49% down after 30d, short net mean -1.9%
(t=-0.7). Funding mildly positive. As expected for tracking products —
confirms the crypto result is not a data artifact.

## Honesty caveats
- n=100 events but only ~10 cohort months in a SINGLE regime (Oct-25..Jul-26
  alt bear). Cohort-month mean short-net is positive in only 5/9 months.
- Event returns overlap in calendar time; cross-sectional t-stats overstate
  significance (that's why the daily-portfolio t of ~1.0-1.4 is the honest one).
- Liquidity is fine (median day-1 volume $111M quote) — capacity is not the
  constraint; tail risk is.

## VERDICT: MIXED — the down-drift is real (74% of 100 new listings down after 30d, median -30%), but the tradeable hedged short net of actual funding has t≈0.0-1.3 (mean +0.2% vs DOGE hedge) with -100%..-390% tail losses; the unhedged profits mostly rode the alt bear market.

## Follow-ups
- Retest when a non-bear cohort exists; the strategy has never been observed
  in an alt bull market, where listing pumps (the -300% tails) get worse.
- The day 31-60 window is the best-behaved variant (no launch-pump blowups,
  funding normalized, t=1.1-2.5 depending on hedge) — worth revisiting with
  more cohorts, and with a proper multi-alt (not BTC) hedge basket.
- A filtered version (short only listings with positive/neutral week-1
  funding, i.e., skip the crowded-short launches) was NOT tested — doing so
  on this sample would be in-sample tuning; pre-register it for new cohorts.

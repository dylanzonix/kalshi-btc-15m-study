# HYPE standalone carry deep-dive (hypothesis 15)

## Hypothesis
~95% of the executable HL carry-basket capacity (findings/hl-basket.md) is one
coin: short HYPE perp + long HYPE spot (native asset, trust-minimized hedge).
Sized with measured book depth (findings/hl-depth-audit.md), what does the
position actually net by size, what are its failure modes, and when should it
be exited?

## Method (code: research/hype_deep.py; output: reports/hype_deep.csv)
- Data: 5000 hourly funding prints + 1h perp and spot candles, 2026-01-26 22:00
  .. 2026-08-23 05:00 UTC (208.3 days), from the hl_basket cache (HL API caps
  history at ~5000 hourly bars).
- Sim: continuous hold at constant target notional $50k/$200k/$600k/$1.2M.
  Coin qty fixed within each month, reset to target at month starts (without
  resets, HYPE's 2.7x price rise lets the position drift to ~2.7x notional and
  overstates carry per deployed dollar by ~2x — the first draft of this study
  made exactly that mistake; monthly figures now reconcile with hl-basket's
  HYPE rows to the third decimal). Funding = rate x perp mark x qty hourly;
  basis marked to market with real candles both legs.
- Costs size-dependent from measured book walks (reports/hl_depth.csv HYPE
  rows): per-side = fee (5bp perp / 7bp spot, worst taker tier) + slippage
  linearly interpolated through the measured quarter/half/full walks, floored
  at 2bp. Round trip: $50k 32bp, $200k 37bp, $600k 70bp, $1.2M 95bp (audit's
  96bp reproduced). Monthly trims charged at the same per-$ rate.
- Margin: HYPE maxLeverage 10 => maintenance 5%; short-perp liquidation
  distance = (1/L - mm)/(1 + mm), isolated, no intramonth top-up.
- Regime: daily funding vs trailing spot returns, drawdown-from-peak state, and
  Binance HYPEUSDT open interest (PROXY — HL publishes no OI history; 208 daily
  metrics files from data.binance.vision).
- Depth-by-hour: HYPE perp books from data/recorder/ (read-only) plus this
  study's own perp+spot recorder launched at data/hype-deep/ (l2Book, ~5s).

## 1. Net carry by size (208.3 days held, one entry + one exit + monthly trims)

| size | RT cost bps | funding $ | basis $ | entry/exit $ | trim $ | net window $ | **net $/yr** | net %/yr | steady-state $/yr* |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| $50k  | 32 | 2,681 | +71 | 160 | 130 | 2,462 | **4,315** | 8.6% | 4,595 |
| $200k | 37 | 10,723 | +284 | 734 | 595 | 9,678 | **16,960** | 8.5% | 18,247 |
| $600k | 70 | 32,169 | +853 | 4,190 | 3,393 | 25,439 | **44,579** | 7.4% | 51,921 |
| $1.2M | 95 | 64,338 | +1,706 | 11,436 | 9,260 | 45,348 | **79,466** | 6.6% | 99,505 |

*steady-state = excl. one-off entry/exit, incl. trims — the run-rate once in.

- Gross funding 9.4%/yr; **basis drift net POSITIVE (+0.14% of notional over
  the window)** — the hedge cost nothing to mark. Every month positive:
  Feb 0.55% / Mar 0.70% / Apr 0.45% / May 0.79% / Jun 1.05% / Jul 0.78% /
  Aug(p) 0.90% (matches hl-basket's HYPE standalone rows).
- Round trip repaid in 1.7 / 2.0 / 3.8 / 5.1 weeks of carry.
- On CAPITAL (spot $S + perp margin at 2x = 1.5S): ~4.4-5.8%/yr. This is a
  carry stream, not a get-rich trade; its virtue is near-zero beta (hl-basket:
  daily BTC beta ~0) on a native-asset hedge.
- Trim costs are 13-17% of total costs; band-based (rather than calendar)
  rebalancing would cut them.

## 2. Drawdown anatomy
**Funding droughts are shallow and short.** 88.1% of hours positive. Longest
run of rate<=0: 15 hours (Mar 11-12), paying only -4.6bp. Only 7 runs >=10h in
7 months. Worst rolling 7d: -2.0%/yr annualized (Mar 2). Worst rolling 30d:
**+3.4%/yr (Mar 15) — the 30d funding never went negative in the window.**
The soft spot was Feb-Mar chop: 30d positive-share bottomed at 0.746 (Mar 14),
below the basket study's 0.8 eligibility screen — the screen would have benched
HYPE for ~2 weeks precisely in its coldest stretch.

**Basis excursions are small and mean-reverting.** Relative basis (spot/perp-1):
median +2bp, p1/p99 -12/+12bp, extremes -31/+29bp. Worst cumulative basis
drawdown per $1: -0.65%, accrued as a slow 4-month bleed (Jan 29 peak ->
May 22 trough), not a crash; worst single day -0.35% (Aug 19).

**Margin stress — the real risk.** Worst 4h perp up-move: **+18.7% (Aug 19
16:00 UTC, 4 days ago)**; next cluster +12-15% (Jan 27-Feb 3); p99 of all 4h
windows +7.5% (n=4996). Short-perp liquidation distance (mm=5%, isolated):

| leverage | liq distance |
|---:|---:|
| 1.5x | 58.7% |
| 2.0x | 42.9% |
| **2.6x** | **31.9%** |
| 3.0x | 27.0% |
| 4.0x | 19.0% |

**Leverage <=2.6x keeps liquidation >30% away; run 2x** (42.9% ≈ 2.3x the
worst observed 4h move, which itself was 2.5x the p99).
Aug-19 case study: price +19% on the day; basis touched -21bp at the close and
was back to -0.5bp within 48h; daily funding ROSE from 1.7bp to 5.5 -> 9.7bp/d
(~35%/yr) after the rally. The MTM hit was transient noise; an
under-margined short getting liquidated into the spike was the only way to
actually lose.

## 3. Funding-regime dependence — does the pocket dry up when you'd want out?
**No — it dries up near TOPS, not in drawdowns** (210 daily obs):

| state | mean funding ann | share of days rate<=0 |
|---|---:|---:|
| price >15% below rolling peak (n=60) | 8.4% | **2%** |
| within 15% of peak (n=150) | 8.8% | 9% |
| worst 30d-return quartile (-26..-4%) | 8.6% | **0%** |
| best 30d-return quartile (+28..+78%) | 12.0% | 4% |
| top 7d-return quartile | 9.2% | 20% |

corr(daily funding, trailing 30d return) = +0.26 (t=3.6): funding runs hottest
in sustained uptrends, but the deepest-drawdown buckets still paid 8-9%/yr with
near-zero negative days. Negative-funding days cluster around short-term
momentum spikes (top ret7 quartile: 20% of days) — i.e. the moments margin risk
peaks are also the moments to expect a few negative prints, and both point the
same way: de-risk into rallies, not into sell-offs. Binance-OI (proxy) 7d
change vs funding: corr -0.11 (t=-1.6, n.s.) — no OI early-warning found.
Caveat: one 7-month sample containing one -30% drawdown; no bear-market
observation exists for HYPE funding at this size.

## 4. Depth caveat re-measured (recorder books)
Recorder coverage is honestly thin: the shared recorder (data/recorder/, perp
books only) started 05:22 UTC today, and spot books exist only in this study's
own recorder (data/hype-deep/, HYPE perp + @107 spot, launched 06:46 UTC) —
so "depth by hour" currently spans ~2 Sunday-early-morning hours, the same
session class as the wave-3 audit, not a climatology. Medians per UTC hour:

| leg | hour | n | spread bp | bid@10bp | ask@10bp | slip$50k (fill) | slip$200k (fill) |
|---|---|---:|---:|---:|---:|---:|---:|
| perp | 05 | 268 | 0.13 | $76k | $155k | 2.0bp (1.0) | 2.6bp (0.38) |
| perp | 06 | 544 | 0.13 | $164k | $129k | 1.2bp (1.0) | 2.2bp (0.82) |
| spot | 06 | 88 | 0.38 | $203k | $174k | 1.0bp (1.0) | 3.6bp (0.89) |

Consistent with the audit's 13-snapshot medians ($276k/$480k spot at 10bp,
$101k perp clip): $50k clips fill inside 2-4bp; $200k mostly exhausts the
visible 20 levels (fills 0.4-0.9 => slips at >=200k are lower bounds — the
audit's aggregated-book method, which sees past truncation, remains the source
for large-clip costs). No hour observed yet where a $50k clip couldn't fill at
<5bp. The hype-deep recorder keeps accruing 24/7; re-run
`depth_by_hour()` after a weekday US session before trusting size >$600k.

**Volume context (capacity):** window median spot volume $60.7M/day, but last
30d median is $37.8M and falling; window p10 $25.6M, min $9.4M. $600k = 1.6%
of the recent median; $1.2M = 3.2%.

## Recommendation
- **Max size $600k** (≈1-1.6% of daily spot volume; steady-state ~$52k/yr,
  ~$45k/yr including one annual round trip, 3.8-week cost payback). The books
  can absorb $1.2M (95bp RT, 5-week payback) but that is >3% of a DECLINING
  spot volume — scale to $1.2M only if 30d median spot volume recovers above
  ~$60M/day.
- Perp leverage 2x, margin buffer pre-funded for a 20% 4h move (observed).
- Enter/exit in ~$50-100k clips at 10bp book depth; never market the full size.

## Exit triggers (all measurable from free data, check daily)
1. **Funding regime break**: trailing-30d mean funding < 3%/yr annualized
   (window low 3.4%) OR 30d positive-hour share < 0.75 (window low 0.746).
   Either means the regime is colder than anything in 7 months of history.
2. **Basis stress**: spot/perp < -15bp sustained >24h absent a same-day rally
   (window p1 is -12bp; the only -31bp print mean-reverted in 48h). Persistent
   spot discount = spot-leg unwind pressure with no funding compensation.
3. **Liquidity decay**: 30d median spot daily volume < $20M (half the current
   declining level — makes even $600k a >3% footprint) or 10bp spot book depth
   persistently < $50k across sessions.
Ops rule, not exit: on any 4h move >10%, top up perp margin same-hour and trim
notional back to target — sharp rallies are when negative prints and margin
risk coincide.

## Caveats (honesty)
- One 7-month window, one regime (HYPE $29 -> $78; worst drawdown -30%). No
  bear-market funding observation. n=7 monthly observations of the carry.
- Costs interpolated from ONE session's book measurements (Sunday 05-07 UTC,
  likely thin); depth-by-hour re-measurement so far covers the same session.
- Slippage is a static book walk; no impact/refill dynamics. Passive execution
  would beat it; a stressed exit (trigger 2/3 firing fast) would do worse —
  the 95bp RT is not the stressed-exit cost.
- Liquidation math is isolated-margin, no top-up, first-tier maintenance (5%);
  HL margin tiers could raise mm at larger notionals.
- Binance OI is a cross-venue proxy for HL positioning.
- HL pays no interest on margin USDC; on-capital yield ~4.4-5.8%/yr at 2x —
  compare against T-bills before deploying.

## VERDICT: ALIVE — short-perp+long-spot HYPE nets ~$45k/yr at the recommended $600k max size (7.4% on notional, 9.4%/yr gross funding, basis drift POSITIVE, worst 30d funding still +3.4%/yr, funding persists through price drawdowns) and ~$79-100k/yr at $1.2M if spot volume recovers; the binding risks are margin (worst 4h move +18.7% => cap leverage at 2x) and thinning spot volume, not funding regime or basis.

## Follow-ups
1. Keep data/hype-deep/ recorder running; re-run depth_by_hour() after >=1
   weekday NY session and before any size upgrade past $600k.
2. Paper-track the three exit triggers daily (single cron: fundingHistory +
   candleSnapshot + l2Book, ~5 calls/day).
3. Margin tier check: pull HL margin table id 52 to confirm maintenance stays
   5% at $1.2M short notional.
4. If HYPE spot volume keeps declining, revisit the $600k recommendation
   monthly — capacity is a moving target and shrank ~40% within the window.

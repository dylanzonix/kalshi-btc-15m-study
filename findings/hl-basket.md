# Executable Hyperliquid single-venue carry basket, walk-forward (hypothesis 12)

## Hypothesis
The Binance carry basket (+1.6%/mo) was only an UPPER BOUND because 50/51 coins
had no same-venue spot hedge. On Hyperliquid, perp and spot trade on ONE venue
(USDC-margined), so short-perp + long-spot is actually executable and the hedge
can be marked to market with real candles. Does the carry survive honest basis
marking and costs, walk-forward?

## Method (code: research/hl_basket.py; monthly series: reports/hl_basket.csv)
- Universe: live HL perps with a matching USDC spot pair from spotMeta (exact
  token, Unit-wrapped U<name> incl. truncations like UFART, numbered like XMR1;
  best pair by day volume). 26 matches; 22 with usable candle+funding overlap.
  Name-matching produces some FALSE pairs (perp TRUMP -> dead "@9" token, $338/day;
  BERA/AZTEC/CFX near-zero volume) — the volume filter removes them from
  selection; they only appear in the diagnostic table.
- Data: hourly funding (fundingHistory, wave-1 pagination/cache) + 1h perp and
  spot candles (candleSnapshot). HL serves only the most recent ~5000 hourly
  bars, so the window is 2026-01-26 .. 2026-08-23 (~6.9 months).
- Walk-forward, monthly, no look-ahead: at each month start, using only
  trailing data: trailing-60d mean annualized funding > 0 AND sign consistency
  (share of hours with positive funding) > 0.8 AND trailing-30d median daily
  notional >= $250k on BOTH legs. Rank by trailing-60d funding, take top N
  (N=5, N=10), equal weight 1/N (unfilled slots sit in USDC), hold 1 month.
  Coins persisting across rebalances are not churned. First selection
  2026-04-01 (needs 60d trailing) -> 5 monthly holds, Aug partial (to Aug 23).
- P&L per $1 per-leg notional, hourly, honest: qty fixed at the month's first
  hour OPEN (signal at month end, fill next bar open); each hour
  pnl = funding_rate x perp_mark (collected on the short perp) + spot-minus-perp
  mark-to-market (real candles, both legs) — i.e. BASIS DRIFT IS IN THE P&L,
  which the Binance sim could not do.
- Costs per side per leg on turnover (entries + exits): taker 3.5bp perp /
  7bp spot; taker+2bp slip each leg; maker-ish 1bp both legs.
- Variants: wf_top5, wf_top10, and no-rebalance basket chosen once at 2026-04-01
  (top-8 requested; only 6 passed the filters) held to the end.

## Results — 5 monthly holds, Apr..Aug-23 2026 (n=5 months: SMALL SAMPLE)

Monthly net (taker costs), per $1 per-leg notional:

| variant | Apr | May | Jun | Jul | Aug(p) | mean/mo | ann (x12) | worst mo |
|---|---|---|---|---|---|---|---|---|
| wf_top5       | +1.14% | +1.33% | +0.88% | +1.36% | +1.22% | **+1.19%** | **+14.2%** | +0.88% |
| wf_top10      | +0.63% | +0.68% | +0.54% | +0.68% | +0.76% | +0.66% | +7.9% | +0.54% |
| norebal_top8* | +0.79% | +1.21% | +0.90% | +1.07% | +1.15% | +1.02% | +12.3% | +0.79% |

*only 6 coins passed the filters at Apr-1: PURR XMR FARTCOIN XPL HYPE PUMP.

- **Every month positive in every variant and every cost case.** Day-count
  annualization of wf_top5 taker is +15.0%/yr (the x12 figure is conservative
  because August is partial).
- Cost sensitivity, wf_top5 ann: maker 15.1% / taker 14.2% / taker+slip 13.8%.
  Turnover is low (~0.7-0.9x of one leg per month incl. final exit): costs are
  ~1%/yr, not the story.
- Decomposition, wf_top5: gross funding +1.35%/mo; **basis drift averages only
  -0.07%/mo** (range -0.38% Aug .. +0.18% Jul). The hedge marked with real
  candles barely dents the carry — this converts the Binance "upper bound"
  into a measured net number.
- Risk (daily resolution, pre-cost, wf_top5): max drawdown -0.89%, worst day
  -0.56%, annualized daily Sharpe ~4.2 (145 daily obs).
- wf_top10 is wf_top5 diluted: only 5-7 coins ever pass the eligibility screen,
  so 3-5 of the 10 slots sit in USDC. The eligible pool, not N, binds.
- Selection is stable: XMR 5/5 months, PUMP 5/5, HYPE 4/5, PURR 4/5 — the
  walk-forward basket is essentially the wave-1 pocket list rediscovered
  out-of-sample each month.

### Is it hedged? BTC correlation
- Monthly net vs BTC monthly return: corr +0.19..+0.86 — but on n=5 points this
  is noise, and what co-moves is funding INTENSITY (funding runs hotter in
  bullish months), not directional exposure.
- **Daily basket pnl vs BTC daily return (145 obs): corr -0.02..-0.12, beta
  -0.002..-0.010 per $1 notional.** Directionally flat. The hedge works.

### Sensitivity: drop the suspect legs (XMR1 backing unclear — wave-1 caveat)
| variant | taker ann | worst mo | all months positive? |
|---|---|---|---|
| wf_top5 (full)        | +14.2% | +0.88% | yes |
| wf_top5 excl XMR      | +9.4%  | +0.59% | yes |
| wf_top5 excl XMR+PURR | +6.9%  | +0.29% | yes |

The edge does not die with its fattest coin.

### HYPE standalone (the capacity anchor), monthly reset, per $1 notional
funding: Apr +0.45% / May +0.79% / Jun +1.05% / Jul +0.78% / Aug(p) +0.89%
= +4.0% over 4.7 months (~+10%/yr); total basis drift +0.02%. Every month
positive. (The wave-1 90d estimate was 11.4%/yr — realized OOS slightly cooler.)

## Capacity (the honest catch)
1%-of-median-daily-spot-volume caps over the OOS window: HYPE $599k, ZEC $29k,
XMR $13k, PUMP $6.5k, PURR $5.1k, FARTCOIN $3.5k, XPL $2.6k.
- **Equal-weight top-5 (the simulated return stream) is capacity-starved**:
  basket size = 5 x the smallest cap ≈ $13-26k -> only ~$2-4k/yr extracted.
- **Cap-weighted deployment ≈ 95% HYPE**: ~$630k deployable across the
  recurring 6 coins -> at realized net rates ≈ **$60-70k/yr**, of which HYPE
  ~$60k. Lower than wave-1's $114k heuristic because HYPE's realized OOS
  funding (~10%/yr) ran cooler than the 90d window used there.
- Perp legs are never binding (HYPE perp does ~$290M/day).

## Caveats (honest)
- **n=5 monthly holds** (last partial) — anecdote-scale by our own standard.
  145 daily P&L observations give the corr/Sharpe some footing, but one bad
  funding regime would not yet have shown up. HL's 5000-candle cap prevents a
  longer basis history from this box.
- Per-coin buy&hold diagnostics (scratchpad hl_basket_percoin.csv) mark funding
  on fixed COIN quantity, so notional drifts with price; the basket sims reset
  notional monthly (constant-$ figures quoted here).
- Spot legs are mostly Unit-wrapped tokens (UBTC/USOL/UFART/UPUMP/UXPL/UZEC) or
  XMR1: bridge/custody risk on the long leg is real and unpriced here. XMR1
  backing remains unverified (excl-XMR row above is the hedge against that).
- Returns are per $1 per-leg notional. Real capital ≈ $1 spot + ~0.3 perp
  margin+buffer -> on-capital returns ≈ figures /1.3 (wf_top5 taker ~11%/yr).
  HL pays no interest on idle USDC margin.
- Short perp margin is marked separately from the spot leg on HL: a violent
  rally produces unrealized spot gains but realized perp margin drain —
  liquidation risk under fast moves is not modeled; run low leverage.
- Hourly funding applied on close marks; fills at bar opens with flat bps —
  no book-depth simulation. Positions assumed <=1% of daily volume.

## VERDICT: ALIVE — walk-forward top-5 nets +1.19%/mo (+14.2%/yr) after taker costs with all 5 OOS months positive, basis drift costs only 0.07%/mo, daily BTC beta ~0, and it survives removing XMR (+9.4%) — but capacity is ~$60-70k/yr and ~95% of it is a single coin (HYPE at ~10%/yr).

## Follow-ups
1. Live paper-tracking: record hourly funding + both-leg marks for the current
   basket from the recorders' cadence going forward — extends the tiny 5-month
   OOS window in real time and catches regime change fast.
2. Verify Unit-wrapped token redemption mechanics and XMR1 backing (the long
   leg's custody risk is now the biggest unknown, bigger than market risk).
3. Intramonth margin stress: simulate the perp leg's margin path at 2-3x
   leverage through the worst 4h rallies in the window to size the buffer.
4. HYPE concentration: since capacity is ~95% HYPE anyway, a dedicated
   HYPE-only study with L2-book fill simulation (l2Book API) would nail the
   real entry cost and capacity beyond the 1%-of-volume heuristic.
5. Weekly-rebalance variant to multiply sample count (5 -> ~20 decisions) once
   more candle history accrues.

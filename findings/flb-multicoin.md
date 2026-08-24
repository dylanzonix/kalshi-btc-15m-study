# Multi-coin maker FLB: does the KXBTC15M ladder replicate on ETH/SOL/XRP/DOGE? (wave 7)

**Date:** 2026-08-23. Code: `research/flb_multicoin.py` (markets / tapes /
candles / depth / analyze). Report: `reports/flb_multicoin.csv` (sections:
`sample`, `depth`, `fill_vs_quote`, `pooled_4_15`, `policy_sim`,
`splithalf_S250_tau4`, `pnl_corr`, `worst_common_window`, `combined_stats`).
Parent study: `findings/kalshi-flb-maker.md` (KXBTC15M maker ladder, ALIVE).
Same pipeline, same honest fill model (activation below p−1c, full fill on any
cross-through, opt/prorata/pess queue variants), same 11-17c band, T−4 cancel.

## Hypothesis
The BTC maker-side longshot edge (+3.0c/ct in the 5-15min window, ladder
+$17-64/market) generalizes to Kalshi's other crypto 15-min series
(KXETH15M, KXSOL15M, KXXRP15M, KXDOGE15M), multiplying capacity ~5x.

## Data
- **Settled markets:** 6,374 per alt series (retention start = closes from
  2026-06-17T00:00Z, same as BTC), through Aug 23.
- **Volumes (contracts, whole retention window)** — these series are FAR
  thinner than BTC:

| series | total cts | median/mkt | p10-p90/mkt | vs BTC median |
|---|---|---|---|---|
| KXBTC15M | 9,445M | 1,387,981 | 0.78M-2.27M | 1x |
| KXETH15M | 495M | 70,044 | 37k-130k | **5.0%** |
| KXSOL15M | 150M | 20,643 | 10k-40k | **1.5%** |
| KXXRP15M | 168M | 22,658 | 11k-47k | **1.6%** |
| KXDOGE15M | 136M | 18,149 | 9k-38k | **1.3%** |

- **Tape sample:** 477 markets/series (>=300 target met), **aligned windows**:
  every 2nd close-time of the BTC study's 953-market sample, so the same
  15-min windows exist in all five series (enables the cross-series tail
  analysis). No outcome/volume selection. Trades: ETH 1,277k, SOL 519k,
  XRP 537k, DOGE 457k (BTC: 18.6M on 2x the windows).
- **Tape integrity:** per-market `sum(count_fp)/volume_fp` = **1.0000
  (min=max) on all 477x4 markets** — tapes complete.
- **Quotes:** fresh 1-min candle pulls (yes_bid/yes_ask closes) for all
  sampled alt markets.
- **Displayed depth:** live orderbook snapshots taken during this session —
  **53 snapshots over ~45 min (one Sunday-morning session)** of the active
  market per series. Much weaker than even BTC's 3h input; flagged below.
  BTC control read ~1,960/level, consistent with the parent study's 1,700.

## Fee verification (all four series)
`/series/{t}`: `fee_type: "quadratic"`, `fee_multiplier: 1` for all four —
NOT the `quadratic_with_maker_fees` type. `/series/fee_changes` (historical
included): empty for all four. **Maker fee = 0 on every series studied.**

## Result 1 — the flow anatomy REPLICATES: anti-informed 5-9m window, informed endgame
Fill-weighted maker EV, longshot asks 11-17c (quote-conditioned win rate from
candles in parens where sample permits; full table in CSV):

| band | BTC ev | ETH ev | SOL ev | XRP ev | DOGE ev |
|---|---|---|---|---|---|
| 10-15m | +3.22 | +1.37 | +3.93 | +0.28 | +3.68 |
| **5-9m** | **+3.52 (t 2.5)** | **+3.70 (t 0.9)** | **+1.90 (t 2.2)** | **+4.53 (t 2.2)** | **+6.80 (t 1.2)** |
| 2-4m | −8.4 | +0.09 | −1.46 | −3.53 | −2.06 |
| 0-2m | −3.3 | −4.81 | −8.49 | +2.55 | −5.39 |

- The **5-9m band is positive in all five series** — the anti-informed
  lottery-flow window is a general feature of Kalshi crypto 15-min markets,
  not a BTC quirk. Two of four alts have clustered t≈2.2 on that band alone.
- The **informed window is the final ~4 minutes on the alts too**, if
  anything concentrated in the final 2 (0-2m: −4.8 to −8.5c on ETH/SOL/DOGE
  vs BTC's worst band being 2-4m). XRP's +2.55 at 0-2m is the one anomaly
  (85k cts, likely noise).
- Pooled 11-17c, tau 4-15min (the harvest window):

| series | ev/ct | contracts | t_clus | n_mkts |
|---|---|---|---|---|
| BTC | +3.01c | 54.1M | **1.99** | 833 |
| ETH | +2.78c | 1.29M | **0.07** | 420 |
| SOL | +2.88c | 0.33M | 1.85 | 422 |
| XRP | +2.31c | 0.43M | 0.32 | 417 |
| DOGE | +5.67c | 0.31M | 0.19 | 402 |

Contract-weighted EV is positive everywhere, but only BTC survives
market-level clustering. ETH's +2.78c has t=0.07: its positive EV lives in a
few high-volume markets; the typical market is a wash.

## Result 2 — the LADDER does not replicate (policy sim, tau_stop=4, pro-rata, measured depth)

| series | S=250: $/mkt (t) | $/mo naive | H1 / H2 $/mkt | depth-scaled S (~13% share) | $/mo at scaled S |
|---|---|---|---|---|---|
| BTC | +$17.1 (1.24) | +$49k | +$8 / +$26 (both +) | 250 (D~1,700) | **+$49k** |
| ETH | **−$7.9 (−0.38)** | −$23k | −$40 / +$24 | ~38 (D~250) | **−$2.6k** |
| SOL | +$25.1 (1.34) | +$72k | **+$52 / −$1.6** | ~2 (D~10-50) | +$0.5k |
| XRP | −$1.1 (−0.05) | −$3k | −$1.8 / −$0.3 | ~8 (D~0-210) | +$0.2k |
| DOGE | +$8.2 (0.44) | +$24k | −$1.8 / +$18 | ~3 (D~20) | +$0.3k |

- **ETH is negative outright** despite +2.78c raw fill EV — the crossing rule
  (full fill when price sweeps through the level) eats it, exactly the
  mechanism that killed the naive BTC sim.
- **SOL's headline +$25/mkt is not real**: split-half shows it is entirely
  H1 (Jun 17-Jul 20, +$52, t=2.22) and **gone in H2 (−$1.6, t=−0.06)**. BTC
  was positive in both halves; no alt series is.
- **XRP flat in both halves. DOGE positive only in H2 (t=0.68).**
- 92-94% of sim engagements fill the full S via crossings on every series —
  on the alts S=250 is **5-25x the displayed book** and a large multiple of
  the real longshot prints in the window (~600-1,100 cts/mkt), so the
  S=250 "$/mo" columns are fictional capacity; the depth-scaled column is
  the honest one.
- **Aggregate multi-coin at honest queue shares: BTC +$49k/mo, the four alts
  together ≈ −$1.6k/mo (ETH's negative outweighs the tiny positives).**
  Adding the alt ladders adds nothing; even the fictional uniform-S=250
  aggregate (+$119k/mo) relies on SOL's H1-only edge and DOGE noise.

## Result 3 — cross-series tail: the catastrophes are simultaneous
Per-window ladder P&L (S=250, tau4, pro-rata) across the 477 aligned windows
present in all five series:
- Pairwise P&L correlations all positive: BTC-ETH **0.48**, others 0.18-0.32.
- Combined book: mean +$15.8/window, std $1,396, P(combined loss > $250) =
  **26.6%**.
- **Worst common window 2026-06-23T16:00Z: −$6,392** — vs the per-series
  worst-case full sweep of −$1,505 (7 levels x 250 x avg 86c loss). I.e. in
  that window **more than 4 of the 5 ladders were max-swept simultaneously**
  (9 more windows lost >$4.6k combined). A 5-coin ladder at S=250 has
  ~4.2x the single-series max loss with ~1.06x BTC-only mean P&L — the five
  underlyings are one trade; size the combined book off the joint tail, not
  five independent Kellys.

## Honesty / caveats
1. Alt displayed depth is from **53 snapshots over ~45 minutes of one Sunday
   morning** — the weakest input here (the BTC control matched the parent
   study's recorder2 median, which is reassuring, but alt depth needs the
   forward recorder before believing any capacity number).
2. Same modeling caveats as the parent study: pro-rata stand-in for
   price-time queues, crossings booked at p, no re-quoting, no early exit,
   tau_stop=4 inherited from the BTC grid (not re-tuned here — deliberately).
3. Our size is assumed not to move taker flow. On books this thin that
   assumption is definitely false at S>=50; another reason the alt capacity
   numbers are upper bounds.
4. Contract-weighted EVs (Result 1) and per-market sims (Result 2) disagree
   on ETH/DOGE because fills are concentrated in a few whale markets;
   clustering by market is the honest read.
5. 477 markets/series ≈ 7.5% of the settled population, aligned stride
   sampling, no outcome selection; 9.5 weeks, one vol regime.

## VERDICT: DEAD — the maker-ladder edge does NOT generalize: fill-level flow anatomy replicates on all four alt series (5-9m anti-informed window positive everywhere, informed flow in the final ~4 min), but the honest ladder sim is negative on ETH (−$7.9/mkt), flat on XRP, and split-half-unstable on SOL/DOGE, while 20-100x-thinner books cap honest multi-coin capacity at roughly −$2k to +$1k/mo added vs BTC-only ≈ +$49k — and the five ladders' tail losses hit simultaneously (worst common 15-min window −$6.4k at S=250 across all series, >4 of 5 ladders max-swept at once).

## Follow-ups
1. If BTC deployment proceeds, still record alt-series books alongside
   (cheap) — if Kalshi's alt 15-min volumes grow 10x, ETH's 5-9m band
   (+3.7c) becomes worth re-testing with real depth data.
2. The 5-9m anti-informed window being universal suggests testing the SAME
   band on KXBTCD/KXETHD hourly ladders (parent follow-up #4) before any
   alt-coin 15M work.
3. Any future multi-coin sizing must model the joint sweep: use the aligned-
   window combined P&L series in `reports/flb_multicoin.csv`
   (`worst_common_window`, `pnl_corr`) as the stress scenario.

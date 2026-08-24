# Kalshi KXBTC15M maker-side favorite-longshot harvest (hypothesis 18)

**Date:** 2026-08-23. Code: `research/kalshi_flb.py` (tape download + fill-weighted
analysis + policy sim). Report: `reports/kalshi_flb.csv` (three sections:
`fill_vs_quote` adverse-selection table, `policy_sim` full sweep,
`displayed_depth`). Raw tapes (18.6M trades, parquet) in session scratchpad only.
Follow-up to `findings/kalshi-backtest.md` (taker DEAD) and
`findings/polymarket-updown.md` (taker FLB DEAD) — both recommended exactly this.

## Hypothesis
KXBTC15M longshots (3-20c) are overpriced (wave-2: 15c bucket wins 9-13%). A maker
resting asks at longshot prices pays zero fee and earns the bias — IF the fills you
actually get aren't concentrated in the markets where the longshot was about to win
(the Polymarket adverse-selection lesson).

## Data
- **Tape:** full `/markets/trades` tick tape for a **stratified sample of 953
  markets** (every ~6.7th settled market chronologically, Jun 17 → Aug 23; 952
  usable), **18,613,980 trades**. Integrity: per-market `sum(count_fp)` equals the
  market's reported `volume_fp` **exactly (ratio 1.0000) on all 952 markets** — the
  tape is complete, no pagination double-count. Fields: time (μs), yes price
  (deci-cent), size (fractional contracts), taker side (semantics verified against
  docs.kalshi.com/getting_started/order_direction: `taker_side=yes` ⇒ taker bought
  YES at yes_price).
- **Tape retention limit (documented):** the endpoint returns ZERO trades for the
  first 96 markets (closes before 2026-06-17T00:00Z); verified by binary search +
  spot checks. Study window is therefore Jun 17 – Aug 23 (~9.5 weeks).
- **Quotes:** wave-2 1-min candle cache (3,222 markets, yes_bid/yes_ask closes).
- **Displayed depth:** `data/recorder2` KXBTC15M order-book snapshots (60s cadence)
  — only **7 markets / ~3h** existed at run time. Median displayed size at each
  1c ask level 11-20c ≈ **1,700 contracts** (typ. 1,000-1,100 MM ladder + extras).
  This is the weakest input; flagged everywhere it's used.

## Fee verification (maker fee = 0 on this series)
- Exchange API `/series/KXBTC15M`: `fee_type: "quadratic"`, `fee_multiplier: 1`.
  Across all 273 series, exactly **2** carry `fee_type: "quadratic_with_maker_fees"`
  (KXBTCMAX125, KXBTCMAX150) — the API itself distinguishes maker-fee series, and
  KXBTC15M is not one. `/series/fee_changes?series_ticker=KXBTC15M&show_historical=true`
  → empty (no overrides ever).
- help.kalshi.com/en/articles/13823805-fees confirms maker fees exist only on select
  markets per the fee schedule. The kalshi.com fee-schedule page itself is behind a
  Vercel JS challenge even via residential proxy (2 tiny attempts, then stopped) —
  so the **0.07·C·P·(1−P) taker formula remains "published standard, page unverified
  from this box"** (same caveat as wave 2; irrelevant to the maker side).
- No settlement fee assumed (standard schedule). **Risk: Kalshi can add maker fees
  per series — `/series/fee_changes` is the thing to monitor.**

## Result 1 — the overpricing is real but time-banded (quote-conditioned)
Candle quotes, one obs per market × cent-level × band, longshot side ask 11-17c:

| band (to expiry) | pooled win rate | pooled price | maker gross |
|---|---|---|---|
| 10-15 min | .110 | ~.14 | **+2 to +6c/ct** (several cells t≈2-2.5) |
| 5-9 min | .122 | ~.14 | **+1.5 to +3.4c/ct** |
| 2-4 min | .153 | ~.14 | ≈ 0, mixed sign |
| ≤2 min | .150+ | ~.14 | negative |

Sub-10c levels (3-9c): win rates ≈ price everywhere — **no edge in the deep tail**,
the lottery tickets are fairly priced; the mispricing lives at 11-18c.

## Result 2 — adverse selection: the final 4 minutes flip the sign (the core result)
Fill-weighted (weight = contracts actually lifted from makers) vs quote-conditioned
win rates, pooled 11-17c (full table in `reports/kalshi_flb.csv`):

| band | win(quoted) | win(filled) | adv. selection | maker EV on real fills |
|---|---|---|---|---|
| 10-15m | .110 | .112 | +0.2pp | **+2.6c/ct** (29M cts) |
| 5-9m | .122 | .104 | **−1.9pp** | **+3.2c/ct** (45M cts, t_clus=2.06) |
| 2-4m | .153 | .225 | **+7.2pp** | **−8.4c/ct** (19M cts) |
| 0-2m | .150 | .169 | +2.0pp | −3.3c/ct (9M cts) |

Pooled 11-17c, tau 4-15min: **+3.01c/contract on 54.1M contracts, market-clustered
t = 1.99 (n=833 markets)**. (11-20c: +2.57c, t=1.01 — 18-20c is noisier.)
So: longshot buyers in the 5-15min window are *anti-informed* (retail lottery flow —
fills win LESS than the quote base rate); longshot buyers in the last 4 minutes are
informed (+7pp) and eat makers alive. Polymarket's lesson reproduces exactly, but
here it is confined to the endgame, leaving a harvestable window.

## Result 3 — honest policy sim (the crossing rule matters)
Policy: after the side demonstrably trades below p−1c (ask would actually rest),
rest a sell at p (cents), size S per level per side, levels 11-17c both sides,
cancel survivors at `tau_stop` minutes before expiry, hold fills to settlement.
Fill model from the tape:
- prints at exactly p (taker buys the side at p): capped at S; queue variants
  opt (front) / pro-rata share S/(S+D), D=1,700 / pess (behind D).
- **crossing rule:** if the side's price ever prints ABOVE p while the order rests,
  the order fills IN FULL regardless of queue (the remainder is marketable as the
  book lifts through it) — booked at p. This is the adverse path. Without this rule
  the sim overstates profit ~60%+ (naive version: +$300k/mo "edge" at tau_stop=4).

S=1000/level, pro-rata (`policy_sim` section has the full 684-cell sweep):

| tau_stop | EV/ct | $/market | t (n=952) | naive monthly (×2880 mkts) |
|---|---|---|---|---|
| 0 (rest to end) | **−0.31c** | −$20 | −0.32 | **−$59k — DEAD** |
| 2 | −0.40c | −$23 | −0.36 | −$65k |
| 4 | +1.38c | +$64 | 1.15 | +$184k |
| 6 | +2.58c | +$90 | 2.01 | +$260k |

- Split-half: tau_stop 4/6 positive in BOTH halves (H1 Jun17-Jul19 t=0.3-0.8;
  H2 Jul20-Aug23 t=1.2-2.3). Sign stable, H1 alone not significant.
- Queue variant barely matters (pess/opt within 20% of pro-rata) because the
  catastrophes (crossings) fill everyone and dominate variance.
- S sensitivity ≈ linear (EV/ct 2.4-2.6c at S=250/1000/2500) — the cap rarely binds
  vs ~8k prints/level/market; **S=250 (≈13% queue share): +$23/market
  ≈ $67k/mo point estimate, t=2.07** (95% CI roughly $4k-$130k/mo).
- Per-market distribution (tau6, S=1000): mean +$90, std $1,385, min **−$6,020**
  (losing side swept at all 7 levels), P(loss>$1k)=8.2%. 3 of 10 weeks negative
  (worst −$30k on ~95 sampled markets ≈ −$200k at full scale). Short-lottery profile.
- **Kelly:** empirical full-Kelly bankroll for the S=1000 ladder ≈ **$24.5k**
  (tau6; $54k at tau4); half-Kelly ≈ $50k. Collateral mechanics: selling side s at
  p = buying the other side at 1−p → ≤$12k locked per market (7 levels × 2 sides ×
  S=1000), recycled every 15 min (markets are sequential).

## Ops reality (Q4)
~96 markets/day, one at a time. Per market: ≤14 rests + ≤14 cancels at T-6/T-4 +
fill tracking = trivial vs Basic-tier API limits (200 read / 100 write tokens/s at
10/request ⇒ 20 reads/s, 10 order-writes/s; docs.kalshi.com/getting_started/rate_limits).
No latency race is assumed anywhere (the crossing rule concedes every race), so no
colocation needed. Real engineering: WS book+fill feeds, crash-safe order state,
collateral recycling at :00/:15/:30/:45, and a fee-change monitor.

## Honesty / caveats (all load-bearing)
1. **Displayed depth from 3 hours of one day** (7 markets). If true average depth at
   11-17c is 3-5x higher, pro-rata capture and $/month shrink proportionally (EV/ct
   unchanged). Historical depth is unrecorded anywhere — must be collected forward.
2. Kalshi matching is **price-time, not pro-rata**; pro-rata is a modeling stand-in
   between the opt/pess bounds shown. All three agree in sign at tau_stop ≥ 4.
3. Crossing fills booked at p (real marketable remainder can fill better — mildly
   conservative); conversely a real bot might cancel before some crossings (we
   assume it never wins that race — also conservative). No re-quoting after fills
   (conservative), no early exits (unmodeled).
4. `tau_stop` was chosen on the same data that shows the band structure (grid
   {0,2,4,6} all reported). The split-half consistency mitigates but does not cure
   this; the 5-15min band edge itself (Result 2) was visible before any policy grid.
5. 9.5 weeks, one underlying, one venue, one vol regime. Monthly extrapolations
   assume Aug-like flow persists and **nobody adapts** — the headline $/month
   numbers are upper bounds on a visible, copyable edge.
6. Our size assumed not to change taker behavior (fills = observed prints).
7. Sample = every ~6.7th market (chronological stride, no outcome selection).

## VERDICT: ALIVE — makers selling KXBTC15M longshots at 11-17c with 5-15min to expiry earned +3.0c/contract gross on 54M contracts (market-clustered t≈2.0, maker fee verified 0); adverse selection is real but confined to the final 4 minutes (fills there win 22.5% vs 15.3% quoted, −8.4c/ct), and an honest fill sim (full fill on any cross-through) still nets +$64-90/market (t=1.2-2.0, sign stable across halves) ≈ $67k/mo at a conservative 13% queue share — the first positive-expectancy result of this series, gated on capacity inputs measured from only 3h of order-book data.

## Follow-ups (ranked)
1. **Record KXBTC15M books for 2-4 weeks** (extend recorder2 cadence to 5-10s for
   the active market) → real depth/queue-turnover distributions; re-run the sim with
   per-market-minute D instead of a 3-hour median. This is the deployment gate.
2. **Paper-trade the ladder live** (research-only shadow orders against the WS feed):
   measures actual queue position, cancel-race outcomes vs the concede-all
   assumption, and re-quote value.
3. **Cancel-on-spot overlay:** using Binance 1s prices, test canceling when spot
   moves >kσ toward the strike — recovers part of the −8.4c endgame band as profit
   or at least confirms the concede-all bound is tight.
4. **KXBTCD hourly ladders**, same treatment (extreme prices are the norm there;
   tape retention permitting) — diversifies the 96-events/day cap.
5. **Tape retention is ~10 weeks** — re-pull monthly to extend the panel and watch
   for edge decay / fee changes (`/series/fee_changes`).

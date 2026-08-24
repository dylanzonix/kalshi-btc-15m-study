# KXBTC15M market-lifecycle study (opening / convergence / death / liquidity profile)

**Date:** 2026-08-24. Code: `research/k_lifecycle.py`. Report:
`reports/k_lifecycle.csv` (parts A profile, B_open_cal, C_death, D_policy, E_tail).
100% offline over `data/kalshi_corpus/` (markets/candles/btc_1s parquets) — **zero
Kalshi API calls**; recorder2 + kalshi-fine heartbeats verified fresh before/after.

## Hypotheses
Are the first and last minutes of a KXBTC15M market's 15-minute life systematically
mispriced? (a) opening: are the first quotes stale/wide/wrong vs the concurrent BTC
price; (b) is there a farmable convergence drift; (c) death: panic / liquidity
withdrawal in the last 60-90s; (d) the full volume/liquidity/efficiency profile; plus
a walk-forward policy that trades only in the most-mispriced lifecycle window.

## Data
- **6,432 api_full markets with candles** (2026-06-16 → 08-24), 16 one-minute candle
  buckets each (`min_to_close` 14=first trading minute … 0=minute ending at close),
  price + yes_bid + yes_ask OHLC, volume, OI. Quotes 100% present.
- **Underlying:** `data/kalshi_corpus/btc_1s.parquet` — 1-second Binance-perp
  close (forward-filled, `stale_s`), 2026-06-15 → 08-23. Opening-spot obs use
  `stale_s ≤ 5s` (2.8% dropped).
- **Tape** (127.4M prints) aggregated by `sec_to_close` via duckdb for the volume/
  clip-size profile.
- Walk-forward split at **2026-07-20** (train ≈ Jun16–Jul19, test ≈ Jul20–Aug24),
  matching the sibling studies. Taker fee = `0.07·P·(1−P)` cents/ct (un-ceiled,
  amortized-at-size; maker fee verified 0 by `kalshi-flb-maker`).

## Result A — the lifecycle liquidity/efficiency profile (the deliverable context)
Per `min_to_close` (14=open → 0=last minute), from candles + tape:

| min_to_close | spread mean (c) | frac spread ≤1c | candle vol (ct) | OI (ct) | Brier(mid) |
|---|---|---|---|---|---|
| 14 (open) | **1.05** | 0.955 | 106,700 | 68,200 | 0.234 |
| 10 | 0.97 | 0.970 | 80,000 | 207,000 | 0.185 |
| 5 | 0.65 | 0.978 | 97,000 | 294,000 | 0.114 |
| 2 | 0.40 | 0.973 | 121,800 | 356,000 | 0.057 |
| 1 | 0.30 | 0.966 | 134,100 | 385,500 | 0.027 |
| 0 (last) | 0.10 | 0.999 | 104,900 | 427,300 | 0.000 |

- **Spread tightens monotonically into expiry** (1.05c → 0.10c). There is **no
  death-time spread widening or liquidity withdrawal** — the opposite of a panic
  story. The tapered 0.1c tick below 10c/above 90c lets the spread keep shrinking as
  the outcome resolves and price pins toward 0/100.
- **OI accumulates monotonically** (68k → 427k contracts): positions build across the
  whole life; nobody unwinds into the close.
- **Volume is U-shaped** (tape, by sec-to-close): highest in the first ~60s and the
  last ~90s, trough around t−4 to t−7 min. **Clip size ~triples into expiry** (median
  print ~65 ct mid-life → 100-183 ct in the final 90s), while taker-buys-YES stays
  flat at 50.3-52% throughout — no directional flow tilt across the life.
- Brier(mid) falling 0.234→0 is mechanical resolution, not an efficiency signal; the
  efficiency question is answered by B/D below.
- **The opening (t−14) is the widest-spread, least-resolved point** — the natural
  place to look for mispricing, which is what Parts B/D/E do.

## Result B — opening quotes are efficient w.r.t. the concurrent BTC price
Opening mid = mid of the yes_bid/yes_ask at the first candle close (t−14). Moneyness
at open = (Binance spot at `open_ts` − strike)/strike, **basis-corrected** by a
trailing 96-market rolling median (the +4.3bps mean is the known BRTI-vs-Binance
level basis; strictly causal correction).

- **B1 calibration:** opening mid is well calibrated — realized-minus-priced gap is
  within ±2.5c in every mid bucket 20–80c (n=36–1,417). The only tilt is a mild
  compression toward 50 near the money (mid 45-48 wins 44%, gap −2.4; mid 52-55 wins
  56%, gap +2.1).
- **B2 staleness test (the key one):** a linear-probability model
  `result ~ opening_mid + moneyness_open` gives the spot-move coefficient **t = 0.67**
  (R² rises 0.0642 → 0.0643). The opening quote has **already absorbed the concurrent
  spot move** — there is no stale-quote-at-50 edge. Spread is not wider when the move
  is large (corr(|move|,spread) = −0.02), so quotes aren't stale even after big moves.
- **B3 momentum:** BTC is mildly mean-reverting across 15-min buckets
  (corr(prev_move, result) = −0.032) and the opening quote already leans the right way
  (corr(prev_move, opening_mid) = −0.081): after a big prior up-move the market opens
  at mid 49.0 (wins 49.3%); after a big prior down-move it opens at 51.2 (wins 53.5%).
  A small residual under-lean after down-moves, but not tradeable (below).

## Result C — no convergence drift to farm; no death panic
- **Convergence:** because opening quotes are already efficient (B), there is no
  systematic drift of mid toward a fair value over the first minutes for a maker to
  farm — the drift that exists is just the outcome resolving, priced correctly at each
  step (B1, and the taker model's OOS Brier loss at every tau in `kalshi-backtest`).
- **Death:** candle spread in the last 5 minutes only *tightens* (0.65c→0.10c),
  fraction-wide (>1c) stays 1-3%, and mid moves to the resolving outcome. The endgame
  danger is not spread/quote — it is the **fill-side adverse selection** already
  quantified by `kalshi-flb-maker` (final-4-min longshot fills win 22.5% vs 15.3%
  quoted, −8.4c/ct) and confirmed un-hedgeable by latency in `cancel-overlay`. This
  study adds nothing tradeable to the death window; it confirms the microstructure
  (top-of-book) shows no independent panic signal.

## Result D — opening-window policies are DEAD out of sample
- **Favorite-at-open taker** (buy the favored side at the quote when |mid−50| ≥ edge,
  t−14): gross positive in train, flips **negative gross in test** (−0.5 to −1.6c) at
  every edge 1-8c; net t = −2.3 to −3.1. Decisively dead — the train tilt is noise
  (same trap `kalshi-backtest` flagged; the tau−10 version is the +0.5c/t=0.4 nothing
  it already reported).
- **Spot-move taker at open** (buy the side the basis-corrected pre-open move favors):
  positive only in the extreme tail and **not robust** — flips sign under a fixed vs
  rolling basis estimate, and its test t stays <1.5 with n≈55 at the threshold where
  it's positive. Not a tradeable edge.

## Result E — one honest residual: quote under-reacts to *large* pre-open moves
Win rate of the move-favored side vs the opening mid on that side, by |basis-corrected
pre-open move|:

| \|move\| (bps) | n | win_move % | priced (mid) % | gap (c) | t |
|---|---|---|---|---|---|
| 0-1 | 2,149 | 51.1 | 50.7 | +0.5 | 0.45 |
| 1-2 | 1,620 | 51.1 | 51.9 | −0.8 | −0.65 |
| 2-3 | 975 | 52.9 | 53.7 | −0.8 | −0.50 |
| 3-5 | 940 | 54.6 | 55.5 | −0.9 | −0.55 |
| 5-8 | 409 | 59.7 | 58.7 | +1.0 | 0.41 |
| **>8** | **122** | **69.7** | **60.5** | **+9.2** | **2.30** |

For moves up to 8bps the opening quote is exactly fair (all |t|<0.7). Only when BTC has
already moved >8bps by the instant of open (n=122, ≈1.7 markets/day) does the opening
quote under-react: the favored side is priced ~60c but wins ~70% — momentum
continuation the quote hasn't caught. **This is a post-hoc tail bin (not
pre-registered), one bucket, t=2.30 that halves under split-half, sign-unstable at
lower thresholds — a follow-up lead, not a claim.** Economically it is ~1.7 mkts/day at
a ~7c/ct gross edge net of the ~1.7c fee; real capacity exists but the sample cannot
support deployment.

## Honesty / caveats
1. Underlying is Binance-perp (btc_1s), a proxy for the CF Benchmarks BRTI settlement;
   the level basis (+4.3bps) is removed by a causal trailing-median correction, but
   basis *drift* within a market (std ~1.4bps, per `kalshi-backtest`) and the ~3%
   near-strike label noise remain. This is why E's tail signal must be treated as a
   lead, not an edge — a real system would consume RTI directly.
2. Fills in D/E cross the yes_ask/yes_bid **close of the t−14 candle** (~60s after the
   `open_ts` spot signal), so the quote has already had a minute to adjust — a
   conservative (harder-to-win) fill assumption, and E's tail edge survives it.
3. Walk-forward split fixed at Jul-20 before any policy was run; E's binning was chosen
   after seeing the data (one forking path, disclosed).
4. One underlying, one venue, ~10 weeks, one vol regime. Candle spreads are
   top-of-book only (no depth); the depth/queue reality lives in `data/kalshi-fine/`
   (sibling daemon, read-only).
5. Taker fee un-ceiled per-contract (amortizes at size); maker fee 0 (verified by
   `kalshi-flb-maker`). E's tail is far enough from 50c that fees don't change the sign.

## VERDICT: DEAD — the KXBTC15M lifecycle is efficient at both ends: spread tightens monotonically into expiry (1.05c→0.10c, no death panic or liquidity withdrawal), OI builds monotonically, volume is U-shaped with clip size tripling into the close; opening quotes already absorb the concurrent BTC move (spot-move t=0.67 beyond the quote, calibration gaps <2.5c), so there is no stale-open, no farmable convergence drift, and both opening taker policies flip to negative gross out of sample (favorite-at-open net t=−2.3 to −3.1). The one residual — the opening quote under-reacting to pre-open BTC moves >8bps (n=122, win 69.7% vs priced 60.5%, gap +9.2c, t=2.30) — is a post-hoc, n-starved tail lead, not a tradeable edge.

## Follow-ups (ranked)
1. **The >8bps opening under-reaction (Result E)** is the only live thread: re-test on
   the forward `data/kalshi-fine/` tape as it accrues (need months to get n into the
   hundreds per half), pre-registered threshold, RTI-based moneyness, and a same-minute
   fill from the live book rather than the t−14 candle close. Also replicate on
   `KXETH15M`/`KXSOL15M` (independent underlyings) for out-of-sample power.
2. Cross-check E against a proper σ√τ fair value (the move should be scaled by
   trailing vol, not a fixed bps threshold — a high-vol regime makes 8bps ordinary).
3. Everything else here is confirmatory context for the flagship maker ladder
   (`kalshi-flb-maker`): the lifecycle profile (spread/OI/volume/clip by minute) is
   the liquidity backdrop that study's capacity numbers sit on.

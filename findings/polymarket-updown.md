# Polymarket 5-min BTC up/down: efficiency, calibration, and the stale-quote trade

**Date:** 2026-08-23. Code: `research/polymarket_updown.py` (data pipeline: enumerate /
prices / kalshi pulls), `research/polymarket_updown_analyze.py` (panel build).
Report: `reports/polymarket_updown.csv` (per-market panel, 2,566 rows).
Raw dumps: `data/raw/polymarket_updown/` (markets.csv, prices.jsonl.gz,
kalshi_15m.jsonl.gz, flagged_tape.csv, panel2.parquet, spot1m/ = Binance spot 1m).

## Hypothesis
Polymarket's 5-minute BTC up/down markets (`btc-updown-5m-<epoch>` slugs, series
`btc-up-or-down-5m`, id 10684) lag live spot in the final 60-90s before cutoff, so
"price the current window from spot, lift stale quotes" pays after fees.

## Market mechanics (documented from API + docs)
- **Cadence/retention:** one market per 5-min window, 288/day. Slug epoch = window
  START. Gamma retains closed events back to **2025-12-18** (earliest:
  `btc-updown-5m-1766031900`; series created 2025-11-21) ≈ **72k resolved markets**.
  Gamma `/events?series_id=10684` offset caps at ~3,000 — paginate with
  `end_date_min/max` windows instead. We pulled **2,593 resolved markets (Aug 13-21)**,
  clob `prices-history` fidelity=1 for all (0 errors) → 2,564 with usable panels.
- **Resolution:** Chainlink BTC/USD **60-second TWAP stream** value at window end vs
  value at window start (`>=` → Up). Verified empirically against Binance spot 1m:
  candidate "twap60(end) ≥ twap60(start)" matches realized outcomes **99.5%** when the
  spot-implied margin is 2-10bps and **100%** >10bps (n=496); mismatches only inside
  the <2bps proxy-noise band. (Naive close-vs-open matches only 88.6% — wrong model.)
- **Fees (from docs.polymarket.com/polymarket-learn/trading/fees + gamma
  `feeSchedule`):** `crypto_fees_v2`: **taker fee = 0.07 × p × (1-p) per share**
  (1.75c at p=0.5, 0.63c at p=0.9), **maker fee 0**, 20% maker-rebate program.
  `feesEnabled: true` on these markets. No gas (relayer). Tick 1c, min order $5.
- **Liquidity:** median volume **$46k per 5-min market** (25%: $33k, 75%: $64k; US
  afternoons ~$66-69k median, 04-10 UTC ~$35-40k). Live book (quiet hours, T-100s):
  1c spread, ~$90-450 per level, ~$1-2k within 5c of mid. 102/2,593 markets traded
  <$1k (dead hours) — their `prices-history` prints sit at the 0.505 placeholder.
- `prices-history` at fidelity=1 returns ~60s-cadence snapshots at offsets ~+12s,
  +72s, ..., +252s, +315s past window open; pre-window quotes flatline at 0.505.

## Calibration (n=2,564 resolved markets, quote at T-45s = offset +255s)
| bucket | n | quoted | realized |
|---|---|---|---|
| 0.0-0.1 | 957 | .019 | .014 |
| 0.1-0.2 | 104 | .143 | **.096** |
| 0.2-0.3 | 78 | .243 | .256 |
| 0.3-0.4 | 61 | .353 | .344 |
| 0.4-0.5 | 57 | .445 | .316 |
| 0.5-0.6 | 85 | .526 | .482 |
| 0.6-0.7 | 51 | .646 | .725 |
| 0.7-0.8 | 62 | .747 | .710 |
| 0.8-0.9 | 120 | .857 | **.900** |
| 0.9-1.0 | 987 | .983 | .988 |

- Brier by offset: +15s .241, +75s .205, +135s .163, +195s .118, **+255s .051**
  (constant-0.5 baseline = .25). Restricted to vol>$10k markets: .047.
- **Mild favorite-longshot bias** (longshots 0.1-0.2 overpriced ~4.7pp, favorites
  0.8-0.9 underpriced ~4.3pp; pattern survives the vol>$10k filter). **Not
  monetizable as taker:** buying the favorite side (all bands 0.55-0.999 tested,
  both at +195s and +255s) at quote +0.75c half-spread +0.07·p(1-p) fee nets
  -1.5c to +2.1c/share, **all |t| < 1**. The 0.07·p(1-p) fee ≈ the entire bias.

## The stale-quote lag trade — killed by the trade tape
Spot model: z = (spot(+240s) − twap60(start)) / (σ_1m·√⅓), q = Φ(z), σ_1m =
trailing-120-min 1m vol. Logistic y ~ logit(pm) + logit(q): the spot model **does**
add information beyond the T-45s quote (β_model t≈3.9 at +255s, t≈4.0 at +195s) —
the market is not fully efficient at 1-min granularity. But:

1. **Snapshot backtest (fantasy):** buy favored side when |z|>2 and its quote <0.90
   → n=43, +29.9c/share, t=+6.2. Looks incredible. It isn't real:
2. **Trade-tape verification** (data-api `/trades`, all 43 cases, full tape):
   - **26/43 "signals" had ZERO trades in the final minute** — the "quote" was the
     0.505 placeholder print on a dead market. Nothing to lift.
   - 15/43 had real prints at/below the assumed exec price after signal time
     (+246s). Fill sizes real: median **$1.4k** executable. But hit rate drops to
     12/15, and the 3 losers fill you in FULL as the market blows through your
     price (adverse selection): +$100-176 on each winner vs **-$720 to -$1,030 on
     each loser**. Net: **-$586 on $11.9k deployed over 9 days (t=-0.13)**.
   - Same artifact explains the seductive "disagreement thr=0.25" cell
     (+7.3c, t=2.75, 1 of 8 cells tested): dominated by dead-hour placeholder quotes.
3. n=15 executable events is anecdote-sized (say it plainly), but the sign of the
   mechanism is structural: at 60s snapshot fidelity the only fills you reliably get
   are the ones where the "sure thing" reversed. Sub-minute WS-book execution is NOT
   ruled out by this test — but it must clear 0.07·p(1-p) taker fee + 1c tick +
   competition from the MMs who are already repricing these books within seconds
  (T-45s Brier .051 ≈ near-perfect given ~55s of residual BTC vol).

## Vs Kalshi 15-min (KXBTC15M, n=564 settled, 1-min bid/ask candles)
| | Polymarket 5m (T-45s) | Kalshi 15m (T-60s) |
|---|---|---|
| Brier | .0508 | .0455 |
| Reliability (bucket-weighted (p−ŷ)²) | **.00077** | .00420 |
| Median spread at T-60s | ~1c | **0.1c** (deci-cent ticks) |
| Median volume | $46k/market | ~$1.9-2.7M/market |
| Taker fee | 0.07·p(1−p) | ceil(0.07·C·p(1−p)) — same formula |

Both are well-calibrated where the mass is (extreme buckets); Kalshi's worse
reliability number comes from n=7-22 mid buckets (noise). Kalshi shows the same
longshot-overpricing tilt (0.1-0.2 quoted .139 vs realized .091). Call it:
**Kalshi is the tighter, deeper market; Polymarket is (slightly) the better-calibrated
one per dollar of Brier, and neither leaves a taker edge after the identical 7% fee
formula.**

**Cross-book "arb": structurally impossible.** The contracts are different events —
Polymarket = sign of 5-min change of a Chainlink 60s-TWAP, Kalshi = sign of 15-min
change of CF BRTI. At the 477 shared settlement instants (:00/:15/:30/:45), outcome
correlation is only **0.39** (agreement 69.6%). "P_yes(Kalshi)+P_down(PM) < 0.95"
occurs in 27% of overlaps, but among those flagged pairs the outcomes DIFFER 53.5% of
the time — both legs can lose. There is no complementary pair to lock.

## Honest caveats
- Binance spot 1m is a proxy for Chainlink's multi-exchange TWAP (validated to ~2bps).
- `prices-history` is a ~60s-cadence snapshot of (apparently) the mid; a live check
  caught it 13c away from the live book mid during a fast move — treating it as
  executable is exactly the error the tape check corrects.
- Bybit tick data: not on disk from the bybit-tick study yet (only a 1,000-row
  sample), so the sub-minute variant was not tested here.
- All strategy sims are taker-side; a passive/maker variant (0 fee + 20% rebate,
  capturing the favorite-longshot tilt by quoting favorites) is untested — needs
  live book recording, not snapshots.

VERDICT: DEAD — the final-minute "lift stale Polymarket quotes from spot" trade is a snapshot artifact: tape-verified fills lose -$586 on $12k over 9 days (adverse selection eats the t=+6 mirage), the favorite-longshot tilt (~4pp) is smaller than the 0.07·p(1-p) taker fee at every band (|t|<1), and no Kalshi cross-book arb exists because the contracts are non-complementary events (outcome corr 0.39).

## Follow-ups
1. **Maker-side FLB harvest (P1):** quote the favorite at 0.85-0.95 passively (0 fee,
   +20% rebate, bias worth ~4pp). Needs the live recorder to capture book queues +
   fill toxicity on these markets — extend the Hyperliquid recorder study's scope
   (they own the recorder), or record clob books at 1-5s cadence for a week.
2. **Sub-minute stale-quote test (P2):** once live 1s book snapshots exist, redo the
   lag test with real latency accounting; the logistic t≈4 says information is there,
   the question is purely whether it survives fee+spread at seconds scale.
3. **Kalshi 15M same treatment (P1):** its 0.1c ticks and deeper books make the same
   FLB tilt (quoted .139 vs realized .091, n=22 here — pull the full ~6.5k settled
   markets) potentially harvestable where Polymarket's 1c tick isn't.
4. **Retention windfall (P2):** 72k resolved Polymarket 5m markets back to Dec 2025
   are free — enough to study regime-dependence (vol-of-vol, funding events, NY open)
   of binary calibration at scale.

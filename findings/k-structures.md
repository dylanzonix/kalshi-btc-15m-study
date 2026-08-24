# k-structures — internal no-arb consistency of Kalshi BTC structures + combo/cross-asset surface

**Date:** 2026-08-24. Angle: structures, combos, and everything not yet enumerated —
range/bucket vs ladder identity, within-ladder monotonicity, the COMBO (parlay)
feature, cross-asset (ETH/SOL) relative value, and a mechanical-feature sweep.
**Code:** `research/k_structures.py` (`snapshot | livebook`). **Reports:**
`reports/k_structures_snapshot.csv`. Read-only throughout: offline corpus +
`data/recorder2` books (read-only) + a handful of signed GET-only recon calls.
No orders. Simulation/research only.

Builds on `findings/k-ladders.md` (corpus + its follow-ups #1/#2 are the core of
this study) and `findings/kalshi-flb-maker.md` / `kalshi-backtest.md` (the 15M edge).

---

## 1. Within-ladder no-arb (KXBTCD monotonicity) — the cleanest internal test — **DEAD**

The venue guarantees `YES(>K)` is non-increasing in `K` (if BRTI > K_hi then
BRTI > K_lo, so the payoff `YES(K_lo) − YES(K_hi) ∈ {0,1} ≥ 0` for K_lo < K_hi).
A **free spread** exists whenever `bid(K_hi) > ask(K_lo)`: buy YES(K_lo) at ask,
sell YES(K_hi) at bid, collect `credit = bid_hi − ask_lo` up front for a
guaranteed-non-negative future payoff. **Fees do not kill this** — the quadratic
taker fee at size is `0.07·P·(1−P) ≈ 0.0175 c/contract/leg`, so a genuine 1c
crossing nets ~0.96 c/contract. The only question is whether crossings are
**real and simultaneously executable**.

**Test A — snapshot screen, full corpus** (`ladder_snapshots`, 3.64M rows,
95,619 (event,minute) curves, two-sided quotes only):
- **43 crossed curves / 89,770 = 0.048 %**, in **only 16 of 1,591 events** (1.0 %),
  concentrated in the 2026-08-20/21 rally.
- **81 % are exactly one tick (1c)**; max 31c (a wing strike vs an absent offer).
- Freshness makes **zero difference**: all 43 have `stale_s = 0` on both legs — so
  these are *not* stale-carry artifacts of the forward-fill.
- Realized bucket payoff on the max-credit trade: **0.000** — BRTI never landed in
  the bucket, so even the "extra" leg paid nothing; the credit is all there was.

**Test B — live-book acid test** (`data/recorder2` full KXBTCD orderbooks,
27 hourly events, **1,688 real full-ladder sweeps**, real depth). The recorder
polls all 188 strikes sequentially ~216 ms apart, so a sweep spans ~41 s
(~1 sweep/min); I group by sweep and record the actual time gap between any
crossed pair's legs.
- **Zero crossings in 1,492 depth-bearing sweeps (0.000 %).**
- Tightest monotonicity margin (`ask_lo − bid_hi`, min over pairs per sweep):
  minimum **0** (touching, one tick from a cross) on only **5 of 1,492** sweeps,
  **never negative**. Median margin 1c. The book is arbitrage-free to the tick.
- Parser verified: the reconstructed `yes_bid`/`yes_ask` curve is cleanly monotone
  with tight 1–2c spreads (e.g. 26AUG2312 mid-sweep: 98/99 → 4/5 across 10 strikes).

**Conclusion:** the 43 phantom snapshot crossings are timing artifacts of comparing
two 1-minute candle **closes** whose last prints fell at different sub-minute
instants while the ladder shifted one tick; they never coexist in the real,
simultaneous book. **The KXBTCD ladder is internally arbitrage-free. DEAD.**
(This resolves k-ladders follow-up #2, which was flagged "dead on fees alone" —
the sharper truth is it's dead on *executability*: the crossings aren't real.)

## 2. Range-bucket vs ladder identity `KXBTC[A,B] ≡ KXBTCD(A) − KXBTCD(B)` — **BLOCKED offline**

The settlement identity is venue-guaranteed and exact (k-ladders: same BRTI print
on all 1,593 shared expiries; KXBTC `between` result = `floor < BRTI ≤ cap` on
100 %). The **quote** test — does the bucket's ask sit inside the ladder-spread it
must equal — is the natural next arb. **It cannot be run offline yet:**
- `ladder_snapshots`/`ladders_candles` are **KXBTCD only**; the KXBTC bucket candle
  stage of the running k-ladders pull has not produced data.
- No KXBTC range book exists in `data/recorder2` (it records KXBTCD only) or
  anywhere on disk.
- `ladders_markets.final_yes_bid/ask` for KXBTC are **100 % degenerate** (0 of
  292,028 two-sided) — final quotes are pinned, useless for a live arb.

Given §1 (the ladder side is arb-free to the tick), any bucket-vs-ladder arb must
originate entirely from **KXBTC mispricing**, and KXBTC is 43× thinner than KXBTCD
(median 11 traded strikes/event vs 26; §II of the corpus). Prior: depth, not
signal, decides it, and there is little depth. Downstream test once the KXBTC
candle pull lands.

## 3. COMBO / parlay feature — **novel structural finding; no capacity → untested hypothesis**

Kalshi **does** have a parlay feature: `/multivariate_event_collections`
(1,389 collections). Contrary to the prior census conclusion that "nothing outside
KXBTC15M/KXBTCD/KXBTC can interact," the cross-category collection
**`KXMVECROSSCATEGORY-R`** (`size_min = 2`, `is_single_market_per_event = false`)
lists the **intraday crypto binaries as eligible legs**: KXBTC15M, KXETH15M,
KXSOL15M, KXXRP15M, KXDOGE15M and the hourly KXBTCD/KXETHD/KXSOLD/KXXRPD/KXDOGED —
alongside ~100 sports series. So you can parlay e.g. "BTC up AND ETH up" this 15m,
or "BTC up two 15-min intervals in a row." **This is a genuinely new tradeable
structure this project had not enumerated.**

**Why it's not (yet) an edge:**
- The combined markets are **on-demand synthetic**: a probe of 100 open
  `KXMVECROSSCATEGORY` combined markets showed **volume 0, OI 0, zero two-sided
  quotes**, and a sampled combined market's orderbook was **completely empty**
  (`{no_dollars:[], yes_dollars:[]}`). There is no resting combo book to rest
  against or lift at capacity.
- **The clean arb (model-free Fréchet bounds), for the record:** a combo paying $1
  iff all legs YES satisfies `P(all) ≤ min_i P(leg_i)` and
  `P(all) ≥ max(0, ΣP − (n−1))`. If `combo_bid > min-leg ask`, SELL the combo +
  BUY the cheapest leg = locked credit (settlement nets ≤ 0 against you, and can
  gain $1). This is a *real* static arb — but it needs a resting combo bid to sell
  into, which does not exist, and the prior is that the venue prices parlays with a
  margin **in its favor** (rich), takeable only by selling, i.e. exactly the side
  the missing liquidity blocks.
- **Verdict:** untested hypothesis, blocked by (a) no combo resting liquidity and
  (b) no historical combo quote data (combos aren't in any corpus). Would require
  forward recording of combo quotes to test; low prior on capacity.

## 4. Cross-asset relative value (KXETH15M / KXSOL15M vs KXBTC15M) — **untested, needs a data pull**

Confirmed live and same-mechanics (`KXETH15M`, `KXSOL15M`, `KXXRP15M`, `KXDOGE15M`
+ hourly `…D`). The hypothesis (brief §3): the vol ratio implied by each series'
ATM 15M price should match the realized vol ratio of the underlyings; a persistent
mismatch is relative value even if each series is individually efficient. **Not
tested** — no ETH/SOL Kalshi corpus exists on disk (only BTC), and building one is
a large settlement+candle pull that competes with the running daemons + k-ladders
pull for the shared per-IP rate budget (recorder2 `kalshi_429` already climbing).
Method for a future run: pull KXETH15M/KXSOL15M settled markets + 1-min candles,
compute per-market ATM-implied σ (invert the up/down binary), and regress the
implied σ_ETH/σ_BTC ratio on the realized-return-vol ratio from the on-disk
ETH/SOL/BTC 1m klines (`data/raw`). Even if a mismatch exists, note the RV trade is
**not a clean arb** (no shared settlement), so it must clear costs on both thin legs.

## 5. Mechanical-feature sweep (from corpus + rules + API) — flags, no live edge

| feature | value | exploitable? |
|---|---|---|
| tick structure | KXBTC15M `tapered_deci_cent` (0.1c below 10c / above 90c); KXBTCD/KXBTC `linear_cent` (1c everywhere) | no — documented; the taper only matters for longshot maker P&L (already in FLB study) |
| fee | maker **0**, taker `ceil(0.07·C·P·(1−P))` c; at size ≈ 0.0175 c/ct/leg at P=0.5 | this is why §1's 1c crossings would be profitable *if real* — they aren't |
| settlement | 60×1s BRTI average before close; strike[t] = settlement[t−1] (chained) | the partially-realized average in the final ~60s is a nowcasting angle — prior studies found the last 2–4 min efficient/adverse (out of scope here) |
| maker-fee canary | only `KXBTCMAX150` carries `quadratic_with_maker_fees` among BTC series | monitor `/series/fee_changes` — a maker fee on KXBTC15M/KXBTCD kills the FLB edge |
| retention | hard rolling ~68 days; aged-out markets 404 (trades+candles gone) | re-pull weekly; not an edge |
| combo eligibility | crypto binaries are `KXMVECROSSCATEGORY` legs (§3) | new surface, currently illiquid |

## Honesty / caveats
1. §1 Test B covers **27 hourly events / ~1 day** of recorder2 books (all that
   exists); it is decisive on *those* events (zero crossings, margin never < 0) but
   is not the full 68-day window. The full-corpus snapshot screen (§1 Test A) IS the
   whole window and independently finds crossings vanishingly rare, event-clustered,
   and payoff-less. Both point the same way.
2. Book parser reconstructs top-of-book from Kalshi's `orderbook_fp` (yes_dollars =
   resting YES bids, no_dollars = resting NO bids → YES ask = 100 − best NO bid);
   verified against a hand-checked monotone curve. Depth is real (contracts per
   level), simultaneity is per-sweep (legs within ≤41s, adjacent strikes ≤~1s).
3. Recon used ~12 signed GET-only calls, 0.5s spaced; recorder2 `kalshi_429` moved
   523→528 (normal drift), both daemon heartbeats fresh throughout. No process touched.
4. §3/§4 are labeled untested hypotheses, not findings — no P&L is claimed for them.

## VERDICT: MIXED — the cleanest internal no-arb (KXBTCD ladder monotonicity) is rigorously DEAD: crossings are 0.048% of snapshot curves (16/1591 events, 81% one tick, zero realized bucket payoff) and **zero in 1,492 real simultaneous depth-bearing order-book sweeps** (margin never negative), so the ladder is arbitrage-free to the tick and the phantom crossings are candle-close timing artifacts. The range-bucket↔ladder quote identity is BLOCKED offline (no KXBTC quotes on disk). A genuinely new structural surface was found — the crypto 15M/hourly binaries ARE parlay legs in `KXMVECROSSCATEGORY-R`, correcting the prior census — but combined markets carry zero resting liquidity (empty books), so the model-free Fréchet-bound combo arb is an untested, capacity-blocked hypothesis. Cross-asset (ETH/SOL) relative value remains untested pending a data pull. No tradeable structural edge found; no false ALIVE.

## Follow-ups (ranked)
1. **Bucket-vs-ladder quote arb** — re-run once the k-ladders KXBTC candle stage
   lands: per (expiry, minute) test `KXBTC[A,B]` ask vs the KXBTCD spread it must
   equal, two-sided + fresh + `edge_pinned` respected, fees both legs, expiry-clustered
   t. Prior: dead on KXBTC thinness (§2).
2. **Record combo quotes forward** for `KXMVECROSSCATEGORY` crypto-leg parlays
   (there is no historical combo data anywhere) → test the Fréchet-bound consistency
   §3. Gate: does any resting combo bid ever appear? If never, the angle is dead on
   capacity regardless of pricing.
3. **Cross-asset RV** §4 — pull KXETH15M/KXSOL15M settlement+candles, invert ATM
   implied σ, regress the implied σ-ratio on the realized-vol ratio from on-disk
   ETH/SOL/BTC klines; report both legs' costs (not a clean arb).
4. **Final-60s settlement nowcast** using `data/kalshi_corpus/btc_1s.parquet`
   (1s BRTI-proxy prints): does the partially-realized 60s average beat the market
   price in the last minute? (prior studies suggest efficient — quantify).

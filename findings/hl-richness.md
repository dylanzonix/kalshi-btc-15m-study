# Why Hyperliquid funding runs structurally rich — and will it decay? (hypothesis 20)

**Date:** 2026-08-23. Code: `research/hl_richness.py` (pull / mech / demand / trend /
xsec). Report: `reports/hl_richness.csv` (sections: `trend_agg`, `trend_coin`,
`mech`, `floor_decomp`, `xsec`, `hl_universe`). Raw caches in scratchpad
(`hl_ext/`, `premidx/`, `hlrich/`; HL request spacing ≥0.35s, zero 429s).
Mechanism study behind findings/xvenue_funding.md (ALIVE, 4.5%/yr net OOS),
venue-funding-sweep.md ($17k US lane), kraken-futures.md (HL richer on 72% of
137 vs KF), and the flagship hl-basket.md (+14.2%/yr walk-forward).

## Question
HL funding is richer than Binance on 33/39 liquid overlaps, richer than Kraken
Futures on 72% of 137, some spreads 100%-persistent for 13 months. Is that a
formula artifact, a demand structure, or an un-arbed anomaly — and how much of
the ~9-14%/yr HL carry basket should survive 12 months?

## Data
- HL hourly funding **with the premium index** (`fundingHistory` returns both),
  merged from three caches + a new pull: **Sep-2025..Aug-2026 for 44 coins**,
  and 177 live coins for Jan-25..Aug-23 2026 (881,830 coin-hours).
- Binance: local funding archive Sep-2025..Jul-2026 (830 perps) +
  **premiumIndexKlines 5m** (data.binance.vision) Feb..Jul-2026 for 16 overlap
  coins — Binance's own premium index, hourly time-averaged from 5m closes.
- Kraken Futures: 291 perps × 1yr hourly funding (wave-6 cache; 1 file re-pulled).
- Snapshots: metaAndAssetCtxs (OI/premium/oracle), HLP vaultDetails, Binance
  2026-08-20 all-symbol metrics day (OI value, long/short ratios).

## 1. Mechanics: the formulas are the same — and the mechanical differences go the WRONG way

Docs (docs.hyperliquid.xyz, binance FAQ 360033525031), verified against data:

| component | Binance | Hyperliquid | verified |
|---|---|---|---|
| 8h funding | avg premium P + clamp(i−P, ±0.05%) | identical | HL: **exact to 1e-11 on all 881,830 coin-hours** (F_hr=(P+clamp(1e-4−P,±5e-4))/8); BN: reconstructed from its own 5m premium klines to median 3e-6..4e-5 per interval |
| interest i | 0.01%/8h (=10.95%/yr) | 0.01%/8h (=10.95%/yr) | floor prints observed: 0.0001 (8h), 0.00005 (4h symbols), 0.0000125/hr (HL) — all = 10.95%/yr |
| premium averaging | 8h, minute samples, linearly weighted to funding time | 1h, 5s samples | — |
| payment | every 8h (some 4h/1h) | hourly at F/8 | — |
| cap | ±0.75×MMR or ±2% | ±4%/hour | **neither cap bound once** in 11 months on any studied coin (0 pinned prints) |
| reference | own spot index | weighted-median CEX spot oracle | — |

So the **interest-rate component explains 0.0%/yr of the spread** (identical
constant both sides) and **caps explain ~0** (never bind on these coins).
Decomposition on matched hours, Feb–Jul 2026 (`mech` section; spread = HL − BN,
demand = both premium processes through the SAME hourly formula, cadence =
Binance's 8h smoothing vs hourly on its own premium):

| coin | spread | demand comp. | cadence comp. | mean prem HL (bps) | mean prem BN (bps) | %hrs prem>0 HL / BN |
|---|---|---|---|---|---|---|
| BTC | +2.1% | +2.4% | −0.2% | −4.1 | −4.9 | 2.8 / 0.3 |
| ETH | +3.9% | +4.1% | −0.1% | −3.9 | −4.9 | 5.9 / 1.1 |
| ZRO | +12.9% | +14.0% | −1.1% | +1.3 | −4.1 | 61 / 2.5 |
| ZEC | +8.4% | +10.5% | −2.1% | −1.5 | −5.2 | 32 / 5.3 |
| NEAR | +7.1% | +10.0% | −2.8% | −0.9 | −4.4 | 28 / 2.2 |
| HYPE | +5.0% | +6.3% | −1.2% | −1.3 | −3.7 | 31 / 10 |
| XMR | +10.7% | +9.4% | +1.3% | +4.1 | +2.1 | 84 / 68 |
| pooled (16) | +6.9% | +8.4% | **−1.6%** | — | — | — |

**Demand (the premium gap) explains ~120% of the spread; the cadence/averaging
difference explains −23%** (HL's hourly sampling punishes negative-premium
excursions that Binance's 8h smoothing flattens into the dead zone — hourly
cadence DEPRESSES HL funding, it does not inflate it). The spread is a real
price phenomenon: HL perps trade 1-5bp richer against CEX spot than Binance
perps do against their index, persistently.

## 2. Structure: HL richness = the interest-rate floor actually binding

The formula has a dead zone: premium ∈ [−0.049%, +0.051%] ⇒ funding pins at
exactly i = 10.95%/yr. **60.3% of all 881,830 HL coin-hours (177 coins, 7mo)
sit exactly on that floor.** Decomposition of realized HL funding
(`floor_decomp`, Feb–Jul):

| coin | HL ann | %hrs floor | %hrs above | floor contrib | above contrib | below contrib |
|---|---|---|---|---|---|---|
| BTC | +3.5% | 34% | **0.0%** | +3.7% | 0.0% | −0.2% |
| ETH | +4.2% | 40% | **0.0%** | +4.4% | 0.0% | −0.2% |
| HYPE | +8.3% | 73% | 3.7% | +8.0% | +1.3% | −1.0% |
| LINK | +9.3% | 78% | 0.6% | +8.6% | +0.2% | +0.6% |
| PUMP | +7.7% | 80% | 0.6% | +8.7% | +0.1% | −1.2% |
| FARTCOIN | +12.3% | 85% | 9.0% | +9.3% | +3.4% | −0.4% |
| ZRO | +11.7% | 66% | 19% | +7.2% | +7.9% | −3.4% |
| XMR | +24.4% | 66% | 31% | +7.2% | +18.3% | −1.1% |
| PURR | +25.4% | 84% | 14% | +9.2% | +20.6% | −4.3% |

Three facts fall out:
1. **BTC/ETH funding on HL is never above the floor** — their entire richness
   is the floor partially binding (premium sits in the dead zone 34-40% of
   hours vs Binance being pushed below it). The same floor exists on Binance;
   there, basis arbitrageurs push the premium to ≈ −5bp (below the zone on
   most prints — BN premium >0 only 0.3-1% of hours), grinding realized BTC
   funding to 1.3%/yr vs HL's 3.5%.
2. **The carry-basket workhorses (HYPE/LINK/AAVE/PUMP/NEAR) are floor
   annuities**: 73-85% of hours pinned; the floor contributes ~8-9%/yr of
   their 8-12%. HYPE's realized funding is now ≈100% floor (+8.0 of +8.3%).
3. **Above-floor excess lives exactly where hedging is hardest**: XMR (+18%
   above floor; XMR1 "spot" backing unverified), PURR (+21%; HL-native, thin
   spot), ZRO (+8%; no HL spot), FARTCOIN (+3%; $2.4M/day wrapped spot) — vs
   0.0% for BTC/ETH with deep Unit spot and trivial external arb. HYPE, the
   one basket coin with a real $120M/day spot market, has had its above-floor
   premium arbed to near zero (17%/yr in Sep-25 → ~9% now, i.e. to the floor).

Demand context: HL user base is long-skewed levered flow; the short side is
supplied by MMs/HLP (protocol vault: market making + liquidations, $188.5M TVL,
**current APR 6.9%** — the passive competitor for short-side capital on-venue;
USDC margin earns 0). Listing exclusivity is nearly a non-factor by count —
only 4/177 live HL perps lack a Binance perp — but all 4 run rich (CASHCAT
+127%, PURR +25%, APEX +15%, MNT +9%/yr; Mann-Whitney p=1e-4, n=4 = anecdote).
Cross-sectionally (40 coins, 11mo mean spread): **36/40 coins have a positive
HL−BN spread**; spread vs HL/BN OI ratio Spearman +0.21 (p=0.19), vs Binance
long/short ratio −0.28 (p=0.08) — weak, the floor mechanism above is the story,
not OI skew per se.

## 3. The arbitrageur question: is it already compressing? NO.

Monthly panels, funding-interval-aware, Sep-2025..Jul-2026 (11 months):

| series | n coins | mean | slope/mo | t | verdict |
|---|---|---|---|---|---|
| HL−Binance spread (equal-wt) | 36 | +3.9%/yr | −0.07% | −0.53 | flat |
| HL−Binance (pooled FE, month-clustered, 417 obs) | 40 | — | −0.05% | **−0.34** | **no compression** |
| HL−Kraken spread (pooled FE, 395 obs) | 35 | +5.6%/yr | +0.46% | **+3.21** | **widening** |
| HL absolute funding (equal-wt) | 34 | +2.5%/yr | −0.20% | −0.41 | regime noise |

- Monthly HL−BN path: 6.6, 4.8, 4.0, 2.0, 3.1, 2.7, 2.4, 3.6, 5.3, 3.8, 4.6
  (%/yr) — mean-reverting around ~4%, not trending to zero. Point-estimate
  linear "half-life" ≈ 32 months, statistically indistinguishable from ∞.
- **The tradeable object got better, not worse**: rank by trailing-3mo
  |spread|, hold top-10 next month → realized gross 5.2%/yr (Dec-Mar) →
  8.4%/yr (Apr-Jul).
- Per-coin (37): 24 negative slopes vs 13 positive, mean first-3-months 5.1% →
  last-3 4.7%. Significant decays are the former monsters (ZEC 25.6→10.1%);
  significant widenings: WLD (t=6.7), kPEPE (t=2.4).
- What HAS decayed is the absolute level of the fattest basket coin: HYPE
  17%→~9%/yr — compression TO the floor, consistent with arb supply arriving
  where the spot hedge is real. XMR went the other way (Feb 14% → peak 38% in May → Jul 20%/yr).
- Why arbitrage doesn't close it: nothing legal stops a non-US actor, but the
  short-HL/long-CEX box costs ~3.6%/yr amortized fees + two-venue margin,
  bridge/counterparty risk, and funds it with capital that could sit in HLP at
  ~7%. The observed persistent net spread (4-9%/yr on the top decile) is
  plausibly the equilibrium required return for bearing that stack, not free
  money waiting for arbitrageurs to notice.

## Verdict on the basket's 12-month survival
Of the flagship basket's ~9-14%/yr: the **~8-11%/yr floor-annuity core should
survive** — it is a protocol constant (0.01%/8h ≈ 11%/yr) that pays whenever
HL premiums stay out of discount, 73-85% of hours currently, with zero
compression trend in 11 months of data. The **excess above ~11% is the fragile
part**: it is unhedgeable-coin premium (XMR/PURR-style) that decays coin-by-coin
exactly when a credible hedge appears (HYPE's did). Expect the basket to run at
the LOW end, ~9-11%/yr gross / ~8-10% net, not 14%. Concrete kill-switches to
monitor: (1) HL changing the interest-rate parameter or funding formula (it has
tweaked funding mechanics before — 2023 history shows a different clamp regime);
(2) HL spot/Unit infrastructure deepening for a basket coin (arbs that coin to
its floor); (3) sustained negative-premium regime (bear-market crowding of
shorts pushes below the dead zone — SOL already sits there: −3.3%/yr realized).
Cross-venue spread trade (xvenue): trend supports continuation at the OOS
4.5%/yr net; size to the assumption it persists, re-test monthly.

## Caveats (honest)
- Mech decomposition covers Feb–Jul 2026 (4,320 matched hours/coin, 16 coins);
  the cadence component absorbs residual reconstruction error of Binance's
  premium average (median 3e-6..4e-5 per interval ≈ ±1-2%/yr precision) — its
  sign (negative) is robust, its exact magnitude is not.
- Trend sample = 11 monthly points per coin (pooled FE mitigates); one macro
  regime (the whole window is post-2024-bull chop). A deep bear would push
  premiums below the dead zone venue-wide — the floor is conditional on flow,
  not guaranteed.
- Monthly spreads are autocorrelated; equal-weight slope t-stats on 11 points
  are indicative. The pooled month-clustered t is the honest one.
- HL "premium" is vs its CEX-spot oracle; Binance's is vs its own index —
  small definitional wedge unquantified (both spot-referenced; for majors the
  baskets nearly coincide).
- Exclusivity comparison: n=4 exclusive coins. Anecdote, flagged as such.
- Kraken-side widening could partly be Kraken's own funding falling (its book
  grew); it still means no compression of HL richness vs that venue.

## VERDICT: ALIVE — HL's richness is not a formula artifact (formulas are identical; interest explains 0%, caps never bind, and hourly cadence actually costs HL −1.6%/yr pooled): ~120% of the +6.9%/yr pooled spread is HL perps trading 1-5bp richer vs spot, which keeps funding pinned at the protocol's 10.95%/yr interest floor 60% of all coin-hours (73-85% on the basket coins) while Binance arbs grind their premiums below it; 11 months of data show NO spread compression vs Binance (pooled t=−0.34) and WIDENING vs Kraken (t=+3.2), so expect the basket's ~8-11%/yr floor-annuity core to survive 12 months and the above-floor excess (XMR/PURR-type, unhedgeable coins) to erode coin-by-coin as credible hedges appear — plan on ~9-11%/yr gross, not 14%.

## Follow-ups (ranked)
1. **Monitor the floor**: a weekly cron re-pull of fundingHistory for the
   basket + a diff of the HL docs funding page (interest-rate parameter and
   clamp) — the single highest-value early-warning signal for the basket.
2. Premium-regime dashboard: share of hours in dead zone / below, per basket
   coin, monthly — leading indicator of compression-to-floor (it front-ran
   HYPE's 17→9% cooling).
3. Extend the trend panel each month (Binance archive posts monthly; KF is
   one call); re-run `trend` — 11 points is thin, 17+ by year-end.
4. The 4 HL-exclusive coins (CASHCAT/PURR/APEX/MNT) as a mini-basket: rich,
   no external anchor, but unhedgeable — quantify a spot-hedged PURR carry
   (PURR has native HL spot, was 4/5 months in the walk-forward basket).
5. Bear-regime stress: 2023-2024 HL funding history exists (fundingHistory
   serves from launch) — pull 2024H2 for the majors to measure how the floor
   behaved in a drawdown regime (different formula era pre-?: verify the
   clamp change date first).

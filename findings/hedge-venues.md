# Hedgeability matrix for the Binance carry basket (follow-up to hypothesis 1's CATCH)

**Date:** 2026-08-23. Snapshot of live spot tickers taken ~05:40 UTC from this box
(all venues direct; Coinbase via DC proxy per policy). Code:
`research/hedge_matrix.py` (parses ticker dumps in scratchpad; re-fetch commands in
header). Outputs: `reports/hedge_matrix.csv` (coin x venue matrix),
`reports/hedge_walkforward.csv` (restricted walk-forwards).

## Hypothesis
The 51 union carry-basket coins (reports/baskets.json), un-hedgeable on Binance spot,
can be spot-hedged elsewhere — ideally on venues a US person can legally use
(Kraken, crypto.com, Coinbase, Hyperliquid spot), else on US-restricted venues
(OKX, Gate, MEXC).

## Method
- Full spot ticker dumps from OKX, Gate, MEXC, Kraken, crypto.com, Hyperliquid
  (spotMetaAndAssetCtxs), Coinbase products (DC proxy; stats fetched only for matches).
- Base-coin mapping: strip USDT, strip 1000/1M multiplier prefixes (1000RATS→RATS);
  quote suffixes normalized (USDT/USD/USDC; HL pairs vs USDC/USDT/USDH).
- **Collision control by price:** every ticker match validated against same-timestamp
  cross-venue prices and Binance's last local daily close (Jul-2026). Caught 5 real
  collisions that string-matching alone would have miscounted: ARC on MEXC (92x off),
  STAR on Hyperliquid spot (66x off), GUA and SIREN on Gate, ESPORTS on MEXC.
  Gate's BTW_USDT is a dead listing (0 vol, 0 px) — excluded.
- Volumes = 24h quote (~USD) volume from the same snapshot. One day, one snapshot —
  weekend volumes, treat as order-of-magnitude.

## Results

### 1. Coverage (51 coins)

| class | n | meaning |
|---|---|---|
| us_legal | 19 | listed on ≥1 of Kraken/crypto.com/Coinbase/HL-spot (18 of 19 via **Kraken**) |
| restricted_only | 30 | only on Gate (34 listed) and/or MEXC (47 listed) |
| unhedgeable | 2 | SPORTFUN, XAG — no spot anywhere checked |

- **OKX spot lists 0 of 51** (any quote). Coinbase lists 1 (APR-USD, $336k/day).
  crypto.com lists 1 (ARC_USD, $788/day). HL spot: 0 (its "STAR" is a different token).
- MEXC is the broadest (47/51) but is US-restricted; Gate 34/51 likewise.
- Kraken is the surprise: 19/51 listed — but **median 24h volume only $34k**;
  largest is ESPORTS at $396k. These are existence proofs, not liquidity.

### 2. Walk-forward restricted to hedgeable subsets (same rules as carry_portfolio.py)

| variant | mean net/mo | worst mo | ann (upper bound) |
|---|---|---|---|
| original saved run (reports/carry_portfolio.csv) | **1.61%** | -0.39% | 21.0% |
| original rules re-run today (data drift, see note) | 1.46% | -0.39% | 18.8% |
| any-venue-hedgeable (49 coins) | **1.60%** | -0.39% | 20.8% |
| US-legal-hedgeable (19 coins) | **2.00%** | -0.32% | 26.8% |

- Dropping the 2 unhedgeable coins costs nothing: 1.60% vs 1.61% — the carry is not
  concentrated in unhedgeable names.
- The US-legal-19 variant *beats* the original (2.00%/mo, baskets of 16-19 names,
  near-zero turnover after month 1). **Do not take this at face value**: (a) today's
  listings applied retroactively = listing-date look-ahead — Kraken listed many of
  these in 2026, plausibly *because* they stayed prominent (survivor bias);
  (b) 16-19 names, 8 months — selection noise; (c) equal-weight assumed, but real
  capacity is wildly uneven across the 19 (see below).
- Data-drift note: re-running the original unrestricted rules today gives 1.46%/mo
  because data downloaded by later studies changed the volume-filter medians; the
  49-coin restricted run reproduces the saved original almost exactly.

### 3. Depth sanity check — top-10 by est extraction (carry_scan est_extract_usd_yr), require best-hedge-venue spot vol ≥ 5x position (position = deployable_usd = 1% of perp vol)

| coin | extract $/yr | position $ | best any-venue vol | 5x pass any | best US-legal vol | 5x pass US |
|---|---|---|---|---|---|---|
| GUA | 128k | 105k | mexc $96k | NO | — | NO |
| BEAT | 82k | 219k | gate $14.6M | yes | — | NO |
| SIREN | 75k | 152k | mexc $81k | NO | — | NO |
| ESPORTS | 63k | 183k | kraken $396k | NO | kraken $396k | NO |
| SKYAI | 61k | 212k | gate $1.4M | yes | — | NO |
| EVAA | 39k | 111k | gate $230k | NO | kraken $34k | NO |
| CLO | 30k | 75k | mexc $164k | NO | — | NO |
| AIA | 25k | 26k | gate $541k | yes | — | NO |
| BULLA | 19k | 27k | mexc $273k | yes | — | NO |
| HANA | 16k | 12k | gate $654k | yes | — | NO |

**0/10 pass on US-legal venues; 5/10 pass on any-venue (all via Gate/MEXC).**

### 4. Capacity if positions are capped at spot-vol/5 per coin

- **US-legal basket (19 coins): total capacity ≈ $289k deployed → ≈ $77k/yr at the
  26.8% upper bound.** Half of that sits in 4 names (ESPORTS/TAC/APR/AKE); 8 of 19
  coins cap below $7k each.
- Any-venue basket (49 coins): ≈ $1.56M deployed → ≈ $325k/yr upper bound — but
  Gate/MEXC bar US persons, so this branch is not executable for us.

### 5. Costs are understated for the US-legal branch
The 40bps round-trip assumption is calibrated to liquid books. On Kraken pairs
doing $10-100k/day, taker fees alone are 26-40bps and spreads plausibly 50-200bps;
entering a position equal to 20% of daily volume takes days of careful participation.
Realistic net on the US-legal branch is likely half the headline or less.

### 6. The other leg still dangles
Even with a US-legal spot hedge, the SHORT-PERP leg is on **Binance**, which US
persons cannot use either. Only 1/51 coins has a Hyperliquid perp (per hypothesis 1).
This study solves (partially) the spot side only; a US-executable version of the
whole trade still lacks a perp venue for these names.

## VERDICT: MIXED — 49/51 basket coins have a spot market somewhere and the restricted walk-forwards hold up (US-legal 19-coin subset: 2.0%/mo upper bound), but US-legal spot depth caps the strategy at ≈$289k deployed / ≈$77k/yr optimistic upper bound (0/10 top coins pass the 5x-volume check on US-legal venues), and the full-size version ($325k/yr) lives on Gate/MEXC, which bar US persons — as does the Binance perp leg itself.

## Follow-ups
1. **Perp-leg venue scan:** check which of the 19 US-legal-spot coins have perps on
   venues a US person can actually short (Hyperliquid, dYdX, Kraken futures?) — the
   trade is only executable end-to-end if both legs exist; HL perp funding on any
   overlap coins is directly harvestable without Binance at all.
2. **Kraken listing dates** (via first trade in free `Trades?since=0` history) to
   remove the listing look-ahead from the 19-coin walk-forward — cheap and decisive.
3. **Kraken order-book depth snapshot** (free `Depth` endpoint) for the top-5 US-legal
   coins: replace the vol/5 heuristic with measured cost of a $10-50k entry.
4. **Unhedged (naked short) variant:** given funding sign consistency >85%, test the
   basket short-perp-only with price P&L included — if meme drift is the risk, measure
   it instead of assuming a hedge we can't execute.
5. Weekend-vs-weekday volume: re-snapshot Tue/Wed to confirm today's (Sunday) volumes
   aren't 2-3x understated.

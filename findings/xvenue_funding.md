# Cross-venue funding spread: Binance vs Hyperliquid (hypothesis 4)

## Hypothesis
Funding rates for the same perp differ persistently across venues. Long the perp on
the venue paying less / short on the venue paying more = delta-neutral carry with no
spot leg needed.

## Method
- Universe: 830 Binance USDT perps (local archive dirs) x 177 live HL perps
  (api meta, delisted excluded). Prefix-normalized (Binance 1000X/1000000X/1MX vs
  HL kX). **Overlap: 173 symbols.**
- Took top 40 by min(Binance avg daily quote vol Jul-2026, HL dayNtlVlm).
- HL hourly funding pulled from fundingHistory (paginated), Binance funding from
  local monthly archive. Common window **2026-02-01 .. 2026-08-01** (6 months,
  bounded by local Binance archive ending Jul-2026).
- Aligned to common 8h UTC windows: timestamps rounded to the nearest hour
  (raw payment times carry ms jitter that mis-buckets boundary payments — this bug
  initially halved the sample; fixed), funding summed per (prev, t] window on both
  venues, only complete windows kept (8 HL hourly payments + full Binance count for
  its interval). n = 541-542 windows per coin; 39/40 coins usable (GRAM listed on HL
  mid-sample, dropped by the min-history filter).
- Spread = Binance − HL funding per 8h window, annualized x1095.
- Costs: 4 taker legs (2 venues x in/out) ≈ 30bps round trip, amortized monthly
  = **3.6%/yr** deducted from gross |spread|.
- Output: `reports/xvenue_funding.csv`; code `research/xvenue_funding.py`.

## Results
Structural venue-level basis: **HL funding runs richer than Binance on 33/39 coins**
(mean spread negative). The trade is almost always short-HL / long-Binance.

Top of the table (6 months, annualized):

| coin | gross \|spread\| | net after 3.6% fees | t | sign cons (8h) | months same sign | min day vol |
|------|------|------|-----|------|------|------|
| ZRO   | 13.0% | **9.4%** | -17.0 | 80% | 6/6 | $10.5M |
| XMR   | 10.9% | **7.3%** | -11.7 | 59% | 6/6 | $25M |
| kBONK | 8.8%  | **5.2%** | -9.9  | 68% | 6/6 | $9.3M |
| TAO   | 8.6%  | **5.0%** | -12.7 | 74% | 6/6 | $16.5M |
| ZEC   | 8.4%  | **4.8%** | -12.9 | 75% | 6/6 | $511M |
| WLD   | 8.2%  | **4.6%** | -13.2 | 75% | 6/6 | $14.3M |
| kPEPE | 8.0%  | **4.4%** | -14.8 | 62% | 6/6 | $24M |
| MON   | 7.5%  | 3.9% | -9.7 | 58% | 6/6 | $8.2M |
| NEAR  | 7.1%  | 3.5% | -14.1 | 66% | 6/6 | $58M |
| ONDO  | 6.8%  | 3.2% | -15.6 | 73% | 6/6 | $19M |

- 16/39 coins net-positive after fees; median gross |spread| across all 39 ≈ 3.5%/yr
  (i.e., the typical major is NOT worth it; the edge lives in the top decile).
- Majors are dead: BTC 2.1% gross (-1.5% net), SOL/XRP ~0% spread.
- Spread windows are autocorrelated (lag-1 AC 0.2-0.64), so quoted t-stats are
  inflated ~1.5-2x; even halved, the top-10 remain highly significant (|t|>5).

**Out-of-sample persistence** (selection on trailing data only): rank coins by
|spread| over Feb-Apr, trade that direction May-Jul:
- corr(H1,H2 spread) = 0.39, rank-corr = 0.45, sign agreement 31/39 (79%).
- Top-10 by trailing |spread|: mean trailing 8.0%/yr → **realized 8.1%/yr gross,
  4.5%/yr net** in the held-out 3 months; 9/10 kept sign (only TRX flipped, small).

## Capacity and economics
- Binding volume for the top-10 names: $8M-$511M/day; HL OI $8M-$440M. At ≤0.1% of
  the smaller venue's daily volume, per-coin clips of $10k-$500k are unremarkable.
  Capacity is NOT the constraint here — fees and spread stability are.
- A 10-coin, $50k/leg book ($500k gross notional, ~$150-250k margin at 2-4x across
  both venues) at the OOS-realized 4.5% net ≈ **$22k/yr**; at the in-sample top-10
  average (~6% net) ≈ $30k/yr. Squarely in the mission's $10k-$200k band.
- Fee sensitivity: monthly churn assumption is conservative given 6/6-month sign
  persistence; quarterly amortization (1.2%/yr) lifts realized OOS net to ~6.9%/yr
  and makes 26/39 coins net-positive. Maker fills on one or both legs help further.

## Caveats (honest)
- Both legs are perps: no spot needed, but the position carries cross-venue mark
  divergence (basis) risk and needs margin maintained on two venues; a leg can get
  liquidated in a fast move if under-collateralized.
- Spread can compress: this is a 6-month sample of one regime; ZRO/XMR-sized spreads
  are exactly the kind arb capital eventually closes. Monitor, don't assume.
- Access: Binance.com is not available to US persons and HL's US status is grey —
  same executability asterisk as the earlier carry studies. The measurement stands;
  the venue-access problem is real for a US-based operator.
- t-stats overstated by autocorrelation (noted above); sample = 6 months, 542
  windows/coin — adequate n, short regime coverage.

VERDICT: ALIVE — persistent cross-venue funding spread (HL richer than Binance on 33/39 coins); trailing top-10 selection captured 8.1%/yr gross / 4.5%/yr net out-of-sample, ~$22k/yr on a $500k-notional book, capacity not binding.

## Follow-ups
- Extend Binance funding past Jul-2026 via data.binance.vision daily files to bring
  the sample to the present and re-test.
- Check HL funding-formula mechanics (premium clamp + interest component) to see if
  part of the spread is a formula artifact that's still harvestable but predictable.
- Mark-price divergence study: how far do Binance vs HL marks drift intraday
  (liquidation-risk sizing for the two-legged book)?
- Widen past top-40: mid-caps below the volume cutoff may show larger spreads
  (the earlier carry scan's meme cluster overlaps HL on only a handful of names —
  check the 133 remaining overlap symbols).

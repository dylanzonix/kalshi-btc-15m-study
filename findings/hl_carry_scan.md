# Hyperliquid funding-carry scan (hypothesis 3)

## Hypothesis
The Binance carry scan found ~125 funding pockets but the meme-perp cluster was
unhedgeable on one venue (50/51 basket coins had no Binance spot). Does the same
carry exist on Hyperliquid, where perps and spot live on ONE venue?

## Method
- Universe: `{"type":"metaAndAssetCtxs"}` → 232 listed perps, 177 live (delisted
  skipped). ALL 177 scanned — no coverage compromise needed.
- Funding: `{"type":"fundingHistory"}` paginated by startTime, hourly rates,
  ~6.9 months per coin (5,040 hourly events; window = last 210 days). Coins listed
  more recently have shorter histories; <30d excluded.
- Annualization: rate x 8760 (HL funding is HOURLY, paid every hour).
- Capacity: same heuristic as reports/carry_scan.csv — deployable =
  min(1% median daily notional volume [120d of 1d candles], 2% OI value),
  extraction = deployable x max(|ann_funding_90d| - 2%/yr haircut, 0).
- NEW vs the Binance scan: `est_extract_hedged_usd_yr` also caps the position at
  1% of the HL spot pair's day notional volume (`spotMetaAndAssetCtxs`), since the
  point of HL is the one-venue spot hedge — you must trade the spot leg too.
- API pacing: sequential, ~1.1s/request (HL weight limit rejects faster), ~50 min.
- Output: reports/hl_carry_scan.csv. Code: research/hl_carry_scan.py.

## Results

**11 HL pockets >$10k/yr (vs 125 on Binance). 4 >$50k/yr.**

| coin | ann 90d | consist | t | perp-cap $/yr | HL spot | spot vol/day | hedged $/yr |
|------|--------:|--------:|----:|----------:|:-------:|-------------:|------------:|
| BTC  | +7.2%  | 0.74 | 35 | 1,046,688 | UBTC  | $35.0M | 18,223 |
| ETH  | +7.0%  | 0.77 | 38 |   393,533 | UETH  | $20.8M | 10,423 |
| HYPE | +11.4% | 0.88 | 52 |   343,548 | HYPE  | $120.6M | **113,750** |
| CASHCAT | +127% | 1.00 | 26 | 171,440 | none  | — | 0 |
| ZEC  | +5.3%  | 0.85 | 19 |    34,738 | UZEC  | $12.7M | 4,205 |
| SOL  | +3.5%  | 0.46 | -10 |   26,373 | USOL  | $18.0M | 2,686 |
| LIT  | +11.9% | 0.91 | 36 |    19,927 | none  | — | 0 |
| NEAR | +12.1% | 0.92 | 53 |    17,009 | none  | — | 0 |
| XMR  | +29.1% | 0.97 | 41 |    15,453 | XMR1  | $4.6M | 12,400 |
| FARTCOIN | +15.5% | 0.97 | 55 | 12,783 | UFART | $2.4M | 3,248 |
| PUMP | +10.4% | 0.90 | 50 |    12,031 | UPUMP | $8.5M | 7,148 |

All 11 pockets are POSITIVE funding (longs pay shorts) → harvest = short perp +
long spot, both on HL, USDC-margined. Total hedged extraction across the 8
spot-hedgeable pockets: ~$172k/yr (HYPE is 2/3 of it).

### Overlap with the Binance meme-perp cluster
Binance's 18-coin persistent cluster (ann>10%, consistency>=0.9, >$10k/yr:
B BLESS BSB BULLA EDGE ESPORTS EVAA FARTCOIN HANA JCT MAGMA SKYAI TAC UB US
USELESS VELVET XMR): **only FARTCOIN and XMR exist on HL at all** (perp or spot).
The other 16 are simply not listed. The clusters barely overlap — HL does not give
access to the Binance micro-meme carry; it offers a different, smaller set.

### HL funding runs HOTTER than Binance for the same coins (90d ann)
XMR +29.1% vs +14.5% · HYPE +11.4% vs +3.3% · NEAR +12.1% vs +3.5% ·
FARTCOIN +15.5% vs +10.3% · PUMP +10.4% vs +4.6% · BTC +7.2% vs +4.1%.
Consistent premium across every overlap coin — HL longs pay more, plausibly
because HL's user base skews long-levered and the funding formula clamps less.
This also means a cross-venue box (short HL perp / long Binance perp) collects
the spread with no price risk, but Binance perps aren't executable from a US IP.

## Caveats (honest)
- t-stats are on hourly observations which are strongly autocorrelated (HL
  funding uses smoothed premiums); treat as overstated. Same method as the
  Binance scan, so cross-venue comparisons are apples-to-apples.
- CASHCAT is a 43-day-old listing at 127%/yr, 100% sign consistency — n=1,033
  hourly events but only ~6 weeks of regime; new-listing funding this extreme
  usually collapses. No spot pair, so unhedgeable anyway. Anecdote, not a pocket.
- XMR1 "spot" does $4.6M/day but Monero cannot be bridged natively — backing of
  that ticker is unclear (likely synthetic/custodial). Verify what XMR1 actually
  is before treating short-XMR-perp/long-XMR1 (+27% net) as a real hedge.
- Spot leg costs are not modeled beyond the 2%/yr haircut (HL spot fees ~4-7bps
  taker per side; one-time entry/exit, small vs the carry).
- Capacity numbers are heuristics (1% volume / 2% OI), not fill simulations.
- Funding snapshot: mid-Feb→Aug 2026. The 90d column drives extraction; a
  regime change (e.g. HYPE funding normalizing) kills the estimate.

## VERDICT: ALIVE — HL has only 11 pockets >$10k/yr vs Binance's 125 and misses 16/18 of the Binance meme cluster, but 8 pockets are hedgeable with a liquid same-venue spot pair (impossible on Binance), led by HYPE: +11.4%/yr funding, 88% sign consistency over 6.9 months, ~$114k/yr at spot-capped size.

## Follow-ups
1. HYPE deep-dive: funding stability by month, spot-perp basis behavior, and a
   walk-forward sim of short-perp/long-spot incl. fees — this is the single
   highest-value pocket and it's one-venue executable.
2. Investigate XMR1 backing; if real, XMR at +29% is the fattest per-dollar edge.
3. Cross-venue HL-vs-Binance funding spread (needs non-US execution for the
   Binance leg — or check if Binance spot via data-only + another venue works).
4. Re-scan monthly; HL listings churn fast (CASHCAT/GRAM class) and new
   high-funding listings appear frequently.

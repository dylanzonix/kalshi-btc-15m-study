# Kraken Futures as the missing US-legal perp leg (hypothesis 19)

**Date:** 2026-08-23. Code: `research/kraken_futures.py` (fetch / analyze / persist).
Output: `reports/kraken_futures.csv` (270 PF_ perps, full pocket scan + Kraken-spot
and Hyperliquid joins). Raw caches (instruments, tickers, 277 funding histories,
11 HL funding histories) in scratchpad `kf_cache/` (re-pullable in ~8 min).
Motivated by findings/hedge-venues.md (19 US-legal-hedgeable basket coins, perp leg
missing) and findings/venue-funding-sweep.md ($17k/yr US-lane capacity cap).

## Hypothesis
futures.kraken.com is a US-usable perp venue with real depth, giving (a) a
single-venue fully-US-legal carry (short Kraken perp + long Kraken spot) for the
basket coins, and (b) a deep far leg for the HL-funding-richness spread that lifts
the $17k/yr US-lane cap.

## API access (all DIRECT from this box, no proxy needed)
- `/derivatives/api/v3/instruments` — 299 instruments: **277 tradeable PF_ linear
  multi-collateral perps**, 8 FF_ fixed-maturity, 14 inverse (PI_/FI_).
- `/derivatives/api/v3/tickers` — vol24h, volumeQuote (USD), OI, mark, live funding.
- `/derivatives/api/v4/historicalfundingrates?symbol=PF_XBTUSD` — **exactly 1 year
  of hourly funding free, whole year in one call** (8,823 rows, 2025-08-20..now).
  All 277 pulled, 0 failures; 270 with ≥30d history scanned.
- Conventions identical to hl_carry_scan: `relativeFundingRate` is the hourly rate;
  ann_all = realized sum / elapsed years; ann_90d = mean(90d)×8760; per-event sign
  consistency; deployable = min(1% vol24h, 2% OI) from a single Sunday ticker
  snapshot (order-of-magnitude only); extraction = deployable × max(|ann90|−2%, 0).

## US availability — the deal-breaker, stated precisely (researched 2026-08-23)
- **futures.kraken.com (the 277-perp venue measured here) is NOT available to US
  persons.** Instrument metadata lists only non-US platform codes
  (`europa`, `mtf`, `payward_global_trading`, ...); `countriesBanned` is used only
  for GB (UK retail crypto-derivatives ban) — US exclusion is platform-level, and
  Kraken's public docs offer US derivatives only through a separate arm.
- What US customers actually got: on ~2026-06-15 Kraken launched **CFTC-regulated
  perpetual futures for eligible US clients on Kraken Pro** — contracts listed on
  **Bitnomial** (CFTC-regulated DCM/DCO owned by Kraken parent Payward), cleared
  through Kraken Derivatives US (NinjaTrader Clearing, an FCM/NFA member).
  Launch suite: **BTC, ETH, SOL, XRP, ADA, LINK, DOGE, LTC, AVAX** (9 assets;
  Kraken support now lists 16 contracts). Retail-eligible after a futures unlock
  (no ECP/net-worth gate reported; Kraken's usual state exclusions, e.g. NY, apply).
  USD-only collateral; 8h funding (settled daily 3pm CT); futures-style fee stack
  per trade (Bitnomial exchange fee + NFA fee + clearing fee + per-contract
  commission). xStocks/equity perps explicitly NOT available to US users.
- **The Bitnomial US perps are a separate order book and a separate funding market**
  from the PF_ contracts measured here. PF_ funding is only a proxy for what they
  pay, and no public Bitnomial market-data endpoint was found from this box
  (probes 404) — US-suite depth/funding is UNVERIFIED, and the product is ~2 months
  old.

Sources: [Kraken blog — first CFTC-regulated perps for US traders](https://blog.kraken.com/product/kraken-derivatives-us/first-cftc-regulated-perpetual-futures-for-us-traders),
[The TRADE](https://www.thetradenews.com/kraken-launches-first-cftc-regulated-perpetual-futures-for-us-traders/),
[Kraken support — US Perpetual Futures](https://support.kraken.com/articles/us-perpetual-futures),
[Businesswire 2026-06-15 launch](https://www.businesswire.com/news/home/20260615010932/en/Kraken-Launches-Perpetual-Futures-for-US-Clients).

So the literal hypothesis fails on legality alone: the venue with the data and the
depth is non-US; the US-legal product covers ~9-16 majors only. The rest below
scores what the venue would offer even ignoring that.

## Results

### 1. Venue shape: deep head, dust tail
$1.02B/day total perp volume, $403M OI — but **88% of volume in the top 10**
(BTC $349M, SOL $186M, XRP $120M, ETH $111M, ZEC, HYPE, TRUMP, DOGE, SUI, PUMP).
Only 37/270 perps do >$1M/day; **median perp does $37k/day** — Kraken's alt perp
tail is as thin as its alt spot tail (hedge-venues §1).

### 2. Standard pocket scan: the pocket phenomenon barely pays here
198 perps have |ann90|>10% and 135 >30% (thin-book funding is wild), but capacity
kills it: only **3 pockets >$10k/yr, 0 >$50k/yr, venue total $184k/yr**
(vs Binance $15.5M, MEXC $3.7M, HL $2.1M, per venue-funding-sweep):

| symbol | ann90 | ann_all | consist | t | vol24h | deployable | est $/yr |
|---|---|---|---|---|---|---|---|
| PF_XBTUSD | +3.3% | +3.6% | 0.71 | 45.0 | $349M | $3.08M | 40k |
| PF_ETHUSD | +4.6% | +3.2% | 0.69 | 29.8 | $111M | $1.11M | 29k |
| PF_HYPEUSD | +11.1% | +8.7% | 0.66 | 24.1 | $25M | $248k | 23k |

Replication check: 31 Binance pockets (|ann90|>5%) have Kraken perps and **84%
show the same funding sign on Kraken** — the phenomenon is real here too — but
their combined Kraken-side extraction sums to **$31k/yr** (books too thin).

### 3. Payoff (a): single-venue Kraken carry — structurally EXISTS, capacity ~zero
Of the 19 US-legal-hedgeable basket coins, only **3 have Kraken perps**
(plus XAG, the "unhedgeable" silver perp):

| symbol | ann90 | ann_all | perp vol24h | Kraken spot vol | deployable | est $/yr |
|---|---|---|---|---|---|---|
| PF_SWARMSUSD | +209% | +133% | $6.6k | $9.9k | $66 | 137 |
| PF_ARCUSD | +67% | +77% | $20k | $10k | $202 | 131 |
| PF_ZEREBROUSD | +49% | +97% | $4.4k | $83k | $44 | 21 |
| PF_XAGUSD | +38% | +38% | $188k | none | $1.9k | 675 |

The fully-single-venue trade (short Kraken perp + long Kraken spot, both legs on
one exchange) exists and pays the right sign at spectacular rates — on a **$44-202
position**. Total extraction across all three: **~$290/yr**. Dead on capacity, and
the perp side isn't US-legal anyway (these coins are not in the Bitnomial suite).

### 4. Payoff (b): HL-vs-Kraken spread — HL-richness confirmed (4th venue), cap NOT lifted
137 coins on both venues. HL 90d funding richer on **72%**, median spread
**+7.8%/yr** — the hyp-4 premium again. But where Kraken has depth, the spread
compresses, because **Kraken's own funding runs rich** (BTC +3.6%/yr realized over
12 months, t=45 — unlike dYdX/crypto.com which run cheap):

Monthly persistence, 13 common months (Aug-2025..Aug-2026), spread = HL − KF,
net = |mean| − 3.6%/yr (4-leg taker convention from venue-funding-sweep),
cap = min(KF, HL deployable):

| coin | mean spread | months HL richer | net | cap | est $/yr | in US suite? |
|---|---|---|---|---|---|---|
| AAVE | +10.3% | 100% | 6.7% | $54k | 3.6k | no |
| LINK | +8.9% | 100% | 5.3% | $45k | 2.4k | **yes** |
| LTC | +8.4% | 100% | 4.8% | $23k | 1.1k | **yes** |
| WIF | +10.6% | 92% | 7.0% | $7.9k | 0.6k | no |
| AVAX | +6.5% | 100% | 2.9% | $25k | 0.7k | **yes** |
| PEPE | +5.5% | 69% | 1.9% | $45k | 0.9k | no |
| DOGE | +3.2% | 77% | 0 | $97k | 0 | yes |
| ETH | +2.9% | 100% | 0 | $1.1M | 0 | yes |
| BTC | +2.3% | 85% | 0 | $3.1M | 0 | yes |
| SUI | +2.0% | 77% | 0 | $79k | 0 | no |
| SOL | +0.3% | 54% | 0 | $861k | 0 | yes |

The cruel structure: **the deep Kraken books (BTC/ETH/SOL/XRP, $0.3-3M deployable
each) have spreads inside the fee bar; the coins that clear the bar (AAVE/LINK/LTC/
WIF/AVAX, 92-100% monthly persistence!) have $8-54k Kraken books.** Total net
extraction ≈ **$9.2k/yr**, of which the Bitnomial-US-suite subset (LINK+LTC+AVAX)
is ≈ **$4.2k/yr** — and even that assumes Bitnomial's US contracts pay the same
funding as PF_ and have comparable depth, both unverified. The $17k/yr US-lane cap
from venue-funding-sweep is **not lifted**; at best it becomes ~$17k + ~$9k with a
non-US far leg, or +$4k US-legal-if-the-proxy-holds.

### Caveats
- Capacity from one Sunday ticker snapshot (weekend volumes likely 2-3x light —
  same caveat as hedge-venues; direction of conclusion unaffected by 3x either way).
- PF_ funding as proxy for Bitnomial US contracts is an untested assumption; the
  US product is 2 months old with no public data found.
- 3.6%/yr fee amortization assumes monthly rebalance; a hold-forever spread on
  100%-persistent pairs (AAVE/LINK/LTC) amortizes cheaper — could roughly double
  the $9k, still O($20k).

## VERDICT: DEAD — Kraken Futures is not the missing US-legal perp leg: the 277-perp venue itself is closed to US persons (the US-legal product is a separate ~9-16-major Bitnomial suite), only 3/19 basket coins have Kraken perps with a combined $290/yr capacity, and the HL-richness spread on Kraken's deep books (BTC/ETH/SOL) is inside the fee bar because Kraken funding itself runs rich — netting ~$9k/yr (≈$4k US-suite), leaving the $17k US-lane cap essentially intact.

## Follow-ups
1. **Kraken Futures 1yr hourly funding is free and one-call-per-symbol** — best
   funding-history API found so far; useful reference leg for any future
   cross-venue study regardless of this verdict.
2. AAVE/LINK/LTC HL-KF spreads at 100% monthly persistence over 13 months are the
   cleanest confirmation yet that the HL premium is structural, not venue-pair
   noise — strengthens the venue-funding-sweep follow-up #5 (model WHY HL runs rich).
3. If Bitnomial ever exposes public market data (or CoinGlass/CoinAPI adds it),
   check US-perp funding + depth directly; the LINK/LTC/AVAX spread would then be
   a genuinely fully-US-legal trade, if a small one.
4. PF_XAGUSD (silver perp, +38%/yr funding, 86% consistency, $188k/day): the only
   commodity perp pocket seen so far; a non-US person could short it against
   spot silver/ETF. Small ($675/yr at the standard clip) but a novel asset class.

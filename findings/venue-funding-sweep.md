# Funding pockets on 4 more venues + all-venue spread matrix (extends hyp. 3/4)

**Date:** 2026-08-23. Code: `research/venue_funding_sweep.py`. Outputs:
`reports/venue_funding_pockets.csv` (per venue-contract pocket stats, 6 venues),
`reports/venue_funding_matrix.csv` (coin x venue 90d funding + max pairwise spread).
Raw funding caches (~87MB) in scratchpad `vfs_cache/` (re-pullable in ~25 min).

## Hypothesis
The persistent funding pockets found on Binance/HL exist on other venues too, and
the same coin's funding differs across venues enough that a two-venue perp-perp
spread (no spot leg) is harvestable — ideally on venues a US person can access.

## Method
- New venues pulled (direct, no proxy, public, sequential + sleeps):
  **Gate** (top 250 of 935 USDT perps by 24h vol, ~140d funding via from/to chunks),
  **MEXC** (top 250 of 1,142, up to ~220d via page pagination),
  **dYdX** (all 56 active markets with >$1k/day vol — of 296 listed; 4.1mo hourly),
  **crypto.com** (top 120 of 357 perps by 24h vol, ~100d hourly via end_ts paging).
- Same pocket stats as `reports/carry_scan.csv`. Two methodology upgrades needed:
  annualized funding = realized sum of period rates / elapsed years, and per-row
  funding intervals (MEXC `collectCycle`; else payment spacing snapped to 1/2/4/8h)
  — several contracts switch 8h↔4h↔1h mid-history and a single median interval
  mis-scales them up to 4-8x (caught on MEXC LAB/DEXE).
- Capacity heuristic identical to prior scans: deployable = min(1% daily vol,
  2% OI), extraction = deployable x max(|ann 90d| − 2%/yr, 0). **Caveat:** daily
  vol/OI here are a single 24h ticker snapshot, not a months-long median.
- Matrix: merged with existing `carry_scan.csv` (Binance, 655 syms) and
  `hl_carry_scan.csv` (HL, 177 coins as of today); coins prefix-normalized
  (1000X/kX/1MX → X). Spread = max minus min of per-venue **90d annualized**
  funding. Persistence = sign consistency of calendar-month mean spread over all
  common months (computed for the top-30 liquid rows + top both-US-ish rows;
  HL monthly series pulled on demand).
- **Window mismatch caveat:** Binance's local archive ends 2026-07-31, all other
  venues end 2026-08-23, so "90d" spreads vs Binance are ~3-week offset; monthly
  persistence stats are calendar-aligned and clean. KAITO (snapshot spread 122%/yr
  vs 12%/yr monthly mean) shows how much the offset can matter for spike coins.
- Venue access labels (research-only, not legal advice): crypto.com, dYdX = us-ok;
  HL = gray; Binance, Gate, MEXC = restricted for US persons.

## Results

### 1. Pocket counts (est extraction > $10k/yr after 2%/yr haircut)

| venue | scanned | >$10k/yr | >$50k/yr | sum est $/yr |
|---|---|---|---|---|
| Binance | 655 | **125** | 37 | $15.5M |
| MEXC | 245 | **42** | 9 | $3.7M |
| Gate | 247 | **24** | 6 | $1.4M |
| Hyperliquid | 177 | 11 | 4 | $2.1M |
| crypto.com | 119 | 1 | 1 | $0.2M |
| dYdX | 56 | 0 | 0 | — |

**Total: 203 venue-pockets across 150 unique coins.** 78 pockets are off-Binance;
31 of those are coins that are NOT already a Binance pocket (net-new inventory).
The two US-friendly venues are barren: dYdX is simply too thin (BTC does ~$4.8M/day,
the whole venue's liquid tail is 56 markets), and crypto.com's only pocket is BTC
itself (5.7%/yr long-pays, big book). The pocket phenomenon lives on the offshore
retail venues.

Notable net-new pockets (not on Binance): MEXC/Gate **equity & pre-market perps** —
SKHYNIX +59%/yr (Gate, 87% sign consistency, ~$132k/yr est), BTW +81%/yr (MEXC,
~$137k/yr), MUSTOCK, SILVER, CXMT, TRUMPOFFICIAL −18%/yr on $179M/day volume
(~$59k/yr). A whole asset class of funding pockets that doesn't exist on Binance.
Also ACE: shorts paid −180%/yr on HL and −164%/yr on MEXC vs −34%/yr on Binance.

### 2. All-venue matrix
339 coins listed on >=2 of the 6 venues (196 on >=3, 103 on >=4). Median max
pairwise spread across all 339: **12.1%/yr** (75th pct 27%, 90th 65%). Restricting
to pairs whose thinner leg does >=$250k/day: 167 coins, median 9.2%, of which 104
still exceed 6%/yr gross — i.e. above round-trip cost of a 4-leg taker spread
(~3.6%/yr amortized monthly, per the hyp-4 convention).

Top spreads (90d annualized; full table in the CSV):

| coin | spread | hi venue | lo venue | pair class | thin-leg vol | months | monthly sign persist |
|---|---|---|---|---|---|---|---|
| DEXE | 359% | binance | mexc | restricted | $1.0M | — | (MEXC history hole) |
| HOME | 309% | binance | gate | restricted | $2.4M | 4 | 75% |
| LAB | 284% | binance | mexc | restricted | $3.7M | 6 | 50% |
| COTI | 199% | binance | mexc | restricted | $1.0M | 10 | **90%** |
| ACE | 146% | binance | hyperliquid | one-usish | $128k | — | — |
| GWEI | 145% | binance | gate | restricted | $0.9M | 4 | 75% |
| KAITO | 122%* | binance | hyperliquid | one-usish | $654k | 7 | 100% (mean 12%/yr) |
| PIPPIN | 101% | binance | gate | restricted | $495k | 3 | 100% |

(*) snapshot inflated by the Binance/other window offset; monthly mean is the
honest number. The monster spreads are all between two venues where funding is
*hugely negative on both* (LAB −396% Binance vs −680% MEXC) — the spread trade
does not require touching the crowded short side's absolute level, but these are
manipulation-prone micro-coins; treat the top of this table as a curiosity list.

### 3. The US-accessible lane (the actionable question)
Every liquid coin present on HL + dYdX + crypto.com shows the **same structural
fact found in hyp-4: HL funding runs rich**. Top fully-US-ish pairs, all
short-HL / long-other, all 4/4 common months same sign:

| coin | pair | gross spread | net (−3.6% fees) | thin-leg deployable | est $/yr |
|---|---|---|---|---|---|
| SOL | HL / dYdX | 14.2% | 10.5% | $63k | $6.6k |
| ETH | HL / dYdX | 11.1% | 7.5% | $101k | $7.6k |
| BTC | HL / dYdX | 7.2% | 3.6% | $49k | $1.7k |
| SUI | HL / crypto.com | 10.4% | 6.8% | $8k | $0.5k |
| AAVE | HL / crypto.com | 27.3% | 23.7% | $565 | $0.1k |
| DOGE | HL / crypto.com | 9.2% | 5.6% | $7k | $0.4k |

**Sum ≈ $17k/yr** at the conservative 1%-of-volume/2%-of-OI clip. The spread is
real and persistent (it is the same HL-richness premium measured against Binance
in hyp-4, now confirmed against two more venues), but the second US-ish leg is
always the capacity binder: dYdX's entire liquid universe and crypto.com's alt
books are 100-1000x thinner than the HL side. One-usish pairs (Binance or
Gate/MEXC as the far leg) are 10x bigger but require a restricted venue.

## VERDICT: MIXED — pockets replicate broadly off-Binance (67 new venue-pockets >$10k/yr on Gate/MEXC incl. a novel equity-perp class, 104 liquid coins with >6%/yr cross-venue spread), but the fully US-accessible slice is capacity-starved at ~$17k/yr because dYdX and crypto.com books are tiny.

## Follow-ups
1. **Equity/pre-market perp funding on Gate+MEXC** (SKHYNIX, BTW, MUSTOCK, SILVER,
   CXMT...): a pocket class absent from all prior scans, sign-consistent, $25-140k/yr
   each by the standard heuristic. Deserves its own study: how do these settle,
   what's the real borrow/hedge, do the two venues' rates co-move (Gate-MEXC
   SKHYNIX spread was ~4%/yr — they do).
2. **Kraken futures** (futures.kraken.com, untested from this box) — the missing
   US-legal venue with real book depth; if its API is reachable it could unblock
   the capacity problem in section 3.
3. COTI binance-mexc: 199%/yr spread, 90% monthly sign persistence over 10 months,
   $1M/day thin leg — best restricted-pair candidate; worth an aligned-window
   event-level study like hyp-4's.
4. Refresh Binance funding archive to 2026-08 when data.binance.vision posts it,
   to kill the window-offset caveat.
5. HL-richness premium: now confirmed vs 3 venues. A dedicated study on WHY
   (HL's 8h-premium formula vs interest-rate clamp) might predict when it decays.

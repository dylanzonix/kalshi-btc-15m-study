# Migration / delisting funding events as a deliberate event strategy

**Date:** 2026-08-23. Code: `research/migration_events.py` (scan/merge),
`research/migration_fetch.py` (MEXC+HL pulls for dead contracts),
`research/migration_events_analysis.py` (cross-venue table + hedged econ).
Output: `reports/migration_events.csv` (95-row event catalog). Working data in
scratchpad `mig/` (MEXC funding for 86 delisted contracts, HL funding for 13,
terminal-month premiumIndexKlines/klines for 23 key events, Binance spot
survival table).

## Hypothesis (from findings/coti-anatomy.md follow-up 3)
COTI's V1→V2 migration paid ~4%/3wk to a MEXC-Gate perp-vs-perp holder. If
migration/delist events are schedulable and recurring, whoever can still hedge
should be able to harvest the funding deliberately.

## What was cataloged
- **Data-driven scan** (COTI signature: 7d-smoothed |funding| >100%/yr for
  4-70d) over Binance archive (830 perps, Sep-25..Jul-26), MEXC (602) and Gate
  (580) caches: 1,372 venue-runs → 977 merged events. **Precision for
  schedulable events is ~10%**: 100 are post-listing dumps, ~860 unattributable
  crowded-short/squeeze episodes (DEXE's −97% July collapse, T's −38%/Jul with
  no corporate event at all), only ~91 delist-linked + 5 migration/rename.
- **Complete Binance perp-delist catalog from series termination**: **n=86
  perp delists in 11 months (~8/month)** — the event class IS recurring and
  schedulable. Plus 5 migrations/renames and the Aug-17-2026 spot-purge batch.

## Base rates (n=86 delists, terminal 14d funding)
median +0.8%, mean −0.1%, std 6.6%. 32/86 (37%) exceed |3%|:
- **hot-negative (14)**: OM −40.3%, NFP −17.1%, ZKJ −13.0%, COS −10.4%,
  PUFFER −9.1%, TRU −8.0%, SXP −6.2%, RDNT −6.4%… (shorts pay longs)
- **hot-positive (18)**: RVV +10.7%, NEIROETH +10.4%, YALA +10.2%, A2Z +9.2%,
  SKATE +9.0%, 42 +7.8%, WHY +7.6%… (longs pay shorts — low-float squeeze coins)

Migrations split cleanly: **frozen-transfer swaps pay huge** (COTI −55%/27d,
AERGO→HPP −38%/30d with MEXC's contract *suspended* for exactly the swap month);
**smooth renames pay nothing** (TON→GRAM +0.1%, MKR→SKY +0.3%, FXS→FRAX −0.1%).

## Lead times (the "schedulable" part is real)
| signal | lead | evidence |
|---|---|---|
| Binance Monitoring Tag → delist | 24–87d | HFT 87d, PYR/VANRY 45d, ACX 24d; waves every 4–9 wks; tag alone does NOT imply a funding event (ACX/HFT/VIC stayed ~0) |
| futures-delist notice → settlement | 2–10d | Jan-28→30 (2d), Aug-3→7 (4d), Jun-26→Jul-2 (6d), Feb-13→23 (10d) |
| spot-delist notice → cease | ~14d | Aug-3→17 batch |
| migration sunset notice | 30d+ | COTI, AERGO swap dates public weeks ahead |

Funding concentrates post-announcement in the delist cases (OM's blowout run
started on announcement day; NFP paid −17.3% in its 6-day notice window), but
can also front-run it by a month (VANRY −36%, T −38% during July vs Aug-3
announcement).

## Why it is NOT harvestable (the kill, structure by structure)
**1. Perp-vs-perp (the COTI structure).** MEXC kept funding history for 81/86
dead contracts, so this is measured, not guessed. In symmetric death events the
far venue prints the SAME funding to a rounding error (OM spread −0.02pp,
NFP +0.03, PUFFER −0.02, TRU −0.20, RDNT +0.01, 42 −0.02 per 14d) **and MEXC
settles the same hour as Binance** (OM: identical timestamp). Median |spread|
across the 30 hot events with a MEXC leg: **1.2pp/14d** vs ~0.3–0.5% 4-leg
costs. Every large spread (ZKJ −13.7, COS −7.8, RVV +9.5, YALA +9.0, A2Z +8.9,
DAM +4.4, CHESS +4.2) coincides with the far leg dying within ±1 day — the
spread exists only when you can't hold it. Sole exceptions in 11 months:
SKATE (+4.2pp, MEXC survived 43d) and HIPPO (+3.5pp, 8d) — ~2 events/yr,
~+3–4% gross each, on dying books (≤$50k deployable), with exit basis
unverifiable because MEXC wipes klines for dead contracts. ≈ **$200–1,500/yr**.

**2. Long-perp + short-spot (hot-negative tail).** Naive econ at announcement
entry (premiumIndexKlines convergence + funding, costs 34bps): OM **+44.6%**,
NFP +17.1%, ZKJ +13.9%, SXP +5.3%, PUFFER +3.5% — premiums converge cleanly to
settlement (OM entry −7.3% discount → −0.3%). But the hedge is *shorting a
delisting token*: Binance pulls margin at announcement, no borrow exists
anywhere else for these names. The number is an upper bound for someone who
already holds inventory, not a strategy.

**3. Short-perp + long-spot (hot-positive tail) — the trap.** Looks like a
riskless cash-and-carry collecting +4–11%/wk; it is the well-known "delisting
pump": between announcement and settlement the perp premium exploded to
**+89% (CHESS), +61% (YALA), +27% (A2Z), +23% (DAM), +16% (42), +13% (IR)**.
Daily-close accounting nets −0.6% to −85% per event. Holding to (index-based)
settlement rescues the P&L only if you post ~1x collateral and survive the
mark excursion; the funding is fair compensation for squeeze risk, not free
money. Also 8/18 hot-positive coins had no Binance spot at all — the "long
spot" leg lives on MEXC/Gate with its own transfer risk.

**4. Frozen-swap migrations (COTI, AERGO).** The fat funding exists precisely
because NO venue keeps a functional hedge leg: cross-venue spot dispersed to
−17% (COTI), MEXC suspended the AERGO contract for the swap month, Gate wipes
history. Confirms coti-anatomy at the class level: the funding is the price of
the untradeable leg.

**Spot-leg survival** (asked in the brief): in joint delists Binance spot
outlives futures settlement by ~7–10 days (NFP: futures Jul-2, spot Jul-10;
OM: Feb-23 → spot through March) — a live leg exactly where the structure
needs an impossible *short*; squeeze events mostly have offshore-only spot.

## US-lane check: DEAD
- HL listed 13/86 delisted coins (15%); several were already dead-on-HL
  (RDNT/MYRO/AI return zeroed rows). Where HL genuinely traded through the
  event its funding matched Binance (OM −36.6 vs −40.3/14d; OMNI −15.3 vs
  −14.5) — nothing to capture, same borrow problem. Best observed asymmetric
  pair, NEIROETH short-Binance/long-HL +6.9pp/14d, still needs the restricted
  leg.
- Kraken/Coinbase spot list almost none of the event coins (COTI, OMNI, TRU,
  AERGO, HIGH exceptions — spot only, no shorting facility for dying alts).
  No US-executable configuration was found in the entire catalog.

## VERDICT: DEAD — migration/delist funding events are real, recurring (~8 delists/mo, 2–10d notice, monitoring-tag lead 3–12wk) and pay up to 40%/2wk, but across n=86 delists + 5 migrations every hedgeable configuration prices to ~0 (perp-vs-perp median spread 1.2pp/14d, far legs die simultaneously), the paying configurations are unhedgeable (borrow pulled; frozen swaps; terminal squeezes to +89% premium), and the US lane has no executable structure at all.

## Follow-ups
1. **Delisting-pump lottery (directional, other side):** 6/18 hot-positive
   events saw +13–89% premium explosions in the final 48h. A tiny LONG in
   low-float perps at delist announcement is the trade the squeezers run —
   needs price-path study, capacity trivial but hit rate unknown.
2. **Monitoring-tag announcement drift:** delist announcements crash spot ~20%
   (NFP batch). The Aug-11-2026 tag list (GLMR, ICX, MOVR, RARE, SOPH) is the
   live watchlist for the next wave — measurable short-drift study on tag/
   announcement dates, no funding leg needed.
3. When data.binance.vision posts 2026-08: complete the Aug-17 spot-purge
   batch (VANRY/T funding through settlement) and the COTI endgame
   funding-cap check (carried from coti-anatomy).
4. **Live capture at next announcement:** MEXC wipes klines at death — a
   recorder subscribing to both venues' books at the next delist announcement
   (2–10d window, ~monthly) would pin the cross-venue exit basis that this
   study could not reconstruct.

Sample-size notes: n=86 delists is adequate for base rates; hot subsets
(n=14/18) and migrations (n=5) are small; 19/23 econ sims assume T-3d
announcement (only OM/NFP/42-batch dates verified) — flagged in the CSV.

Sources: [MEXC OM delist notice (pub Feb 13 2026)](https://www.mexc.com/announcements/article/delisting-of-omusdt-perpetual-futures-pair-feb-23-2026-08-17827791533730),
[Binance ACX/HFT/PIVX/PYR/VANRY/VIC delist (pub Aug 3 2026)](https://www.binance.com/en/support/announcement/detail/64cf7544b98e4f2ca7f54ba11fd72d9d),
[Binance ALCX/ARDR/NFP/POND delist](https://www.binance.com/en/support/announcement/detail/a9c1a7bb97064c69a660316bff39f2bd),
[coincu on Jan-30 batch](https://coincu.com/news/binance-2026-perpetual-contracts-delist/),
[crypto.com AERGO→HPP swap](https://crypto.com/us/product-news/aergo-token-swap-and-rebrand-to-hpp),
[KuCoin TON→GRAM rename delist](https://www.kucoin.com/announcement/en-kucoin-futures-will-delist-the-tonusdt-perpetual-contract-2026-06-15),
[monitoring-tag warning-system comparison](https://www.easymm.io/post/crypto-exchange-delisting-warning-systems-compared-2026),
[Binance monitoring tags Aug-11-2026](https://en.coin-turk.com/binance-adds-monitoring-tag-to-5-cryptocurrencies-warns-of-possible-delisting/),
[DEXE collapse](https://cryptoticker.io/en/dexe-dexe-crash-rug-pull-fears-2026/),
[Binance AERGO 2025 spot delist](https://www.binance.com/en/support/announcement/detail/db7ad1c7aa6248cda735102cdcdc4b8d).

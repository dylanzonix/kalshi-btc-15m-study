# Alignment audit of the mid-tail cross-venue funding pairs

**Date:** 2026-08-23. Code: `research/midtail_audit.py` (audit / fetchprem / final).
Output: `reports/midtail_audit.csv` (all 339 cross-venue pairs, band-labeled).
Spawned by findings/coti-anatomy.md follow-up #4; extends findings/venue-funding-sweep.md.

## Hypothesis
The coti-anatomy audit killed 14/20 TOP cross-venue spreads as window artifacts
(median 16.5x shrink) and hypothesized the 6-27%/yr mid-tail — smaller, mostly
liquid pairs — would survive event-aligned recomputation better. Audit the whole
lane, produce the honest survivor list and the honest lane TOTAL.

## Method (data hygiene — no tuning, no window shopping)
- Every pair in `reports/venue_funding_matrix.csv` (339 coins x their max-spread
  venue pair), not just the mid-tail band, recomputed on **matched event
  timestamps with per-row funding intervals** (reusing coti_anatomy /
  venue_funding_sweep machinery; MEXC collectCycle, spacing-snapped elsewhere;
  8h/4h/1h regime switches handled). All funding from the sweep's caches +
  the local Binance archive + the HL carry-scan cache (7-8 months deep).
- Aligned stats per pair: matched-90d spread ending at the **common** end date,
  full-overlap spread, calendar-month spread series (>=60% coverage months),
  monthly sign persistence.
- **Survivor rule** (pre-registered thresholds, both estimators must agree):
  >=4 common months, min(|matched-90d|, |monthly-mean|) >= 6%/yr (the band
  floor = 3.6%/yr 4-leg taker cost + margin), same sign, >=70% monthly sign
  persistence, and no dislocation flag.
- **Basis-dislocation flag** (COTI broken-peg signature): any leg's perp-vs-index
  basis > 1% (Gate/MEXC tickers, HL mark-vs-oracle, Binance day-avg premium
  index — 157 daily premiumIndexKlines files fetched for 2026-08-21/22), or
  cross-venue perp price disagreement > 1% between same-minute snapshots.
  The HL snapshot is ~20 min older than the others; cross-price checks
  involving HL are excluded (the skew alone fabricates 1-2% "dislocations" —
  caught on PEOPLE/PNUT/PEPE, whose per-leg bases are all <0.2%).
- Capacity: conservative heuristic on the thin (lower-volume) leg,
  deployable = min(1% day vol, 2% OI), extraction = deployable x
  max(|aligned spread| − 3.6%/yr, 0), aligned = monthly-mean estimator.
- Bands: sub-cost (<6%), **midtail (6-27%)**, large (>27%, contains the
  top-20 already audited). Venue-lane: us-accessible (dYdX/crypto.com only),
  gray (adds Hyperliquid), restricted (any of Binance/Gate/MEXC).

## Result 1 — the mid-tail mostly survives alignment (the top-20 didn't)

| band | n | shrink q25 / median | SURVIVES | MIRAGE | SHORT-HIST | DATA-HOLE |
|---|---|---|---|---|---|---|
| midtail 6-27% | 162 | 0.68 / **1.00** | **72** | 61 | 27 | 2 |
| large >27% | 86 | 0.32 / 1.00 | — | mostly mirage/short | — | 2 |
| sub-cost <6% | 91 | 0.19 / 0.96 | — | — | — | — |

The mirage mechanism was concentrated at the top: mid-tail matched-window
spreads reproduce the snapshot almost 1:1 (median shrink 1.00). The window
artifact that fabricated COTI's 199%/yr barely touches the 6-27% band.
44% of mid-tail pairs survive the full test; the kills are real, e.g.
PORTAL 11.8%→0.5%, SKYAI 6.0%→−0.0%, SOXL +10.6%→**−9.3%** (sign flip),
GIGGLE 15.7% 90d vs 0.6%/yr 10-month mean, MMT 21%→0% (persistence 33%).

## Result 2 — but the surviving dollars are small and thin

Mid-tail (162 pairs): snapshot est **$120k/yr → $78k/yr** in aligned survivors.

| venue-lane | survivors | aligned est $/yr | note |
|---|---|---|---|
| restricted | 55 | $49.6k | thin leg is HL(23)/Gate(20)/cdc(10) — median deployable ~$4k |
| gray | 14 | $28.2k | almost all = the known HL-richness premium vs dYdX/crypto.com |
| us-accessible | 3 | $0.01k | capacity-dead |

The task's headline filter — **spread 6-27% AND min-leg volume > $3M/day —
matches only 11 pairs: 7 survive ($52.2k/yr aligned), 4 are mirages**
(PORTAL, SKYAI, SOXL, LITE — $11.4k/yr of snapshot estimate killed):

| pair | aligned 90d | monthly mean | months/persist | aligned est $/yr | caveat |
|---|---|---|---|---|---|
| BEAT binance-gate | +12.7% | +18.4% | 4 / 100% | $15.0k | gate leg vol/OI **4.6 — washy**; 4 months only |
| ETH HL-dydx | +11.1% | +14.5% | 4 / 100% | $11.0k | HL-premium trade (known) |
| FARTCOIN mexc-gate | +9.4% | +7.6% | 5 / 100% | $8.7k | gate leg vol/OI 1.6 |
| DOGE HL-cryptocom | +9.3% | +10.5% | 4 / 100% | $6.8k | HL-premium trade |
| SOL HL-dydx | +14.2% | +13.3% | 4 / 100% | $6.1k | HL-premium trade |
| BTC HL-dydx | +7.2% | +10.1% | 4 / 100% | $3.2k | HL-premium trade |
| LINK HL-gate | +6.7% | +6.5% | 5 / 100% | $1.3k | |

**History-depth honesty:** 41 of the 72 mid-tail survivors rest on exactly 4
common months (Gate/crypto.com/dYdX cache depth), i.e. anecdote-grade. The
survivors with >=6 common months — all HL-vs-Binance/MEXC pairs where the
caches are deep — number 18 and carry only **$6.7k/yr** (NEIRO, STABLE, AERO,
MON, FET, VIRTUAL, LDO, STBL...; spreads 6-26%/yr, persistence 83-100%).
The long-history kills (GIGGLE, SYN, MMT, PORTAL, SKYAI — all 9-10 months)
show exactly how 4-month persistence dies when more data arrives.

## Result 3 — the honest lane TOTAL

All 339 cross-venue pairs, snapshot vs aligned (survivors-only = pairs passing
the full test; "aligned all" credits even mirage pairs their monthly-mean edge):

| venue-lane | n | snapshot $/yr | aligned all $/yr | survivors-only $/yr (n) |
|---|---|---|---|---|
| restricted | 287 | $406k | $122k | **$72k** (74) |
| gray | 39 | $26k | $31k | **$31k** (32) |
| us-accessible | 9 | $0.3k | $0.2k | $0.2k (7) |
| **total** | 335 | **$432k** | **$153k** | **$103k** (113) |

- The restricted-lane collapse ($406k → $72k confirmed) **lands inside
  coti-anatomy's extrapolated $40-90k** — the mirage fraction of the headline
  estimate is ~82%. The gray lane *grows* slightly on alignment (the HL
  premium is real) but is capacity-bound by the far US-ish leg, consistent
  with the sweep's ~$17k US-lane figure.
- Concentration: the top 5 surviving pairs carry 48% of the $103k.
- Dislocation flags (unharvestable regardless of spread): COTI (basis −1.9%
  Binance / −2.3% MEXC — the detector reproduces the known broken peg), ONG
  binance-gate (−1.0%/−1.3%, both legs pinned under index), WIF/EGLD/ARB
  crypto.com cross-price 1.4-1.7% (thin cdc books; est value trivial), VINE
  (HL basis +1.1%). Together they carried ~$20k of snapshot estimate.
- Data holes: CFG, EUL (binance-cryptocom), GRVT (gate-mexc), KORU
  (cryptocom-gate) — no usable common history.

## Caveats
- Binance's archive ends 2026-07-31, so matched windows for Binance pairs end
  there — aligned by construction, but blind to August; refresh when the Aug
  monthly posts.
- Volume/OI are single-snapshot; BEAT's $15k (the largest single survivor)
  sits on a gate leg with vol/OI 4.6 — plausibly wash-inflated; likewise
  MAGMA (3.4), ESP (3.8), ADA-cdc (3.8).
- Capacity heuristic (1% vol / 2% OI) and 3.6%/yr cost convention are the
  same as all prior lane studies — comparable, not validated by fills.

## VERDICT: MIXED — the 6-27%/yr mid-tail is NOT the top-20's mirage (median aligned/snapshot shrink 1.00; 72/162 pairs survive matched-window recompute with >=4-month sign persistence), but the honest lane total collapses from $432k to ~$103k/yr of confirmed spread — $72k needs restricted venues, $31k is the known HL-richness premium, and only ~$6.7k rests on >=6 months of history — so the mid-tail is real but small, thin, and majority-unconfirmed at 4 months of data.

## Follow-ups
1. Deepen Gate + crypto.com funding history (Gate API pages further back) and
   re-test the 41 four-month survivors; the GIGGLE/SYN/MMT kills predict a
   meaningful fraction will die with 9-10 months of data.
2. Refresh the Binance funding archive when 2026-08 posts (kills the Jul-31
   truncation on 94 mid-tail Binance legs, and checks Aug's COTI-style events).
3. BEAT gate-leg print-pattern check (aggTrades-style, as done for COTI) before
   believing the single largest surviving line item.
4. Equity-perp curiosity: several stock-perp spreads (MRVL 21%, NVDA 18%,
   RKLB 16%, MSFT 13% aligned) *grew* on alignment but have only 2-3 common
   months — folds into the sweep's equity-perp follow-up.
5. The 18 deep-history survivors (HL-vs-Binance/MEXC, $6.7k/yr) are the only
   pairs meeting every honesty bar; a per-pair drawdown/MtM profile (as done
   for COTI) would finish qualifying them.

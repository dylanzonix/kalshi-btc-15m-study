# Anatomy of the COTI Binance-MEXC "199%/yr" funding spread

**Date:** 2026-08-23. Code: `research/coti_anatomy.py` (fetch / coti / screen).
Output: `reports/coti_anatomy.csv` (top-20 restricted-pair aligned audit).
Extra raw data pulled: Binance premiumIndexKlines 1h Sep25-Aug26 + Aug perp/spot
1d klines + one day aggTrades (data.binance.vision, now under `data/raw/` and
scratchpad `coti_anatomy/`); MEXC perp/index/spot klines + deals (public API).

## Hypothesis
The sweep's COTI Binance-MEXC spread (199%/yr 90d snapshot, 90% monthly sign
persistence over 10 months, findings/venue-funding-sweep.md) is too large to be
real; find the catch, then check how much of the restricted-lane estimate
(~$325-363k/yr across 130 restricted pairs) survives the same scrutiny.

## Part 1 — event-aligned recompute: the spread is EXACTLY zero

Binance archive funding (1,086 events, Sep-1-2025..Jul-31-2026) vs MEXC API
funding (2,000 events back to Apr-2025, through Aug-23), both interval-aware
(8h→1h regime switches handled), daily-summed and compared on identical windows:

| window | binance ann | mexc ann | spread |
|---|---|---|---|
| sweep's (mismatched: B ends Jul 31, M ends Aug 23) | −26.4% | −216.9% | **+190%/yr ≈ the "199%"** |
| matched 90d ending Jul 31 | −26.7% | −26.7% | **−0.01%/yr** |
| matched 180d | −9.8% | −9.9% | +0.07%/yr |
| full common window (333d) | −3.3% | −7.7% | +4.4%/yr |

Monthly aligned funding matches to ≤4bp/yr in 8 of 10 common months (e.g. Jul-26:
−330.3% vs −330.2%/yr). The whole full-window +4.4%/yr comes from **two crash
months**: Oct-25 (+25.2%/yr) and Nov-25 (+22.4%/yr), when MEXC funding ran more
negative during the alt-crash. The sweep's "90% monthly sign persistence" was
persistence of ~0-4bp/yr dust plus those two months — statistically real,
economically nothing next to 3.6%/yr 4-leg costs.

**The 199%/yr was 100% window artifact**: Binance's local archive ends Jul 31,
MEXC's series ends Aug 23, and COTI funding collapsed to −768%/yr (MEXC, Aug) in
the gap. Same failure mode the sweep itself flagged on KAITO (122%→12%), but
total here.

## Part 2 — why the funding itself is huge (both venues): broken peg, real cause

- **COTI V1→V2 chain migration endgame.** V1 sunset is slated for end of Q3 2026;
  the Treasury migration window ran Aug 11-18, 2026 (announced ≥30d sunset
  notice pending). COTI crashed to $0.0072 on Jul 20, rallied +63% on Jul 28,
  now $0.012 — a chaotic migration repricing.
- **Perp pinned below index on BOTH venues:** Binance premium index (its own
  funding driver) averaged −0.14% in Jul and −0.69%/h in Aug (worst day −2.4%);
  MEXC perp-vs-index −0.39% Jul, −1.0% Aug; live now: MEXC perp 2.2% under
  index, funding −0.26%/hour (≈ −2,290%/yr annualized).
- **The spot leg is what's broken:** Binance-vs-MEXC SPOT prices, which agreed
  to ~0.3% for 10 months, diverged to −6.4% mean / −16.9% max in Aug (MEXC spot
  below Binance spot) — migration-frozen deposits/withdrawals mean spot venues
  can't arbitrage each other. Meanwhile the two PERPS track each other to
  ±0.12% even in Aug. So the giant negative funding is genuine compensation for
  the untradeable/dislocated spot leg of a short-perp-long-spot basis trade —
  it is NOT harvestable perp-vs-perp, because every perp venue prices the same
  dislocation and pays (nearly) the same funding.
- **August cross-venue check without Binance funding data:** MEXC vs Gate
  (both series current): full-overlap spread +21%/yr; Aug-1..23 spread +72.6%/yr
  (MEXC −778% vs Gate −705%). Real spreads DO open between perp venues — but
  only during the broken-peg crisis itself, ~70%/yr for ~3 weeks ≈ 4% of
  notional, against 17% spot dislocation risk, clamp/cap divergence risk, and
  3.6%/yr costs. Not a carry trade; an event trade with venue risk.
- **Drawdown profile of the sweep's implied position** (short Binance perp /
  long MEXC perp): funding-only cum +4.0% over 11 months (all of it Oct-Nov 25),
  maxDD ≈ 1bp; adding cross-venue perp MtM (daily closes Jun-Aug): end −0.04%,
  maxDD −0.52%. It never converges violently because it never diverges — there
  is simply nothing there.

## Part 3 — is the MEXC book fake? (not obviously, for COTI)
MEXC: $5.1M/day vol, $10.6M OI (vol/OI 0.48 — not washy), ~17k trades/day,
median print $17, 1% round-lot share. Binance: $6.9M OI (Aug-20 metrics), ~119k
trades/day, median print $30, 2.9% round-lot. MEXC claims 1.5x Binance's OI on
a coin where it does half the volume — mildly inflated-looking but the print
pattern is organic. The catch on COTI is the window artifact + broken peg, not
fake volume.

## Part 4 — generalize: top-20 restricted-venue spreads audited the same way
`reports/coti_anatomy.csv`: per pair, snapshot spread vs aligned matched-90d and
full-overlap spread (Binance legs truncated at Jul 31; Gate/MEXC pairs to Aug 23),
monthly sign persistence, vol/OI wash flags, capacity-heuristic $ estimates.

- **Median spread shrinks 16.5x on alignment** (median shrink factor 0.06).
- **14/20 MIRAGE, 5/20 survive, 1 data-hole-ish** (DEXE: no common months).
  All five survivors are Binance-Gate pairs: HOME (−16%/yr aligned — sign
  FLIPPED vs snapshot), AKE (+28%), KOMA (+19%), PIPPIN (+11%), LA (+7%).
  Caveat: survivors rest on only 3-4 common months (Gate cache depth 117-140d)
  — anecdote-grade, not confirmed carry.
- The monster spreads (DEXE 359%, LAB 284%, COTI 199%, GWEI 145%) are ALL
  artifacts: aligned values +6.7%, −6.2%, −0.01%, +9.8%/yr — and LAB/GWEI flunk
  sign persistence. Every one involved the same mechanism: a migration/delist/
  crash event inside the unmatched 3-week window.
- **Dollar calibration:** snapshot restricted-lane estimate = $363k/yr over 90
  pairs (the backlog's "$325k" figure, recomputed). The audited top-20 carry
  $281k of it (77%); aligned they carry **$27k/yr**, of which genuine survivors
  are **$14k/yr**. Extrapolating the shrink to the unaudited tail, the real
  restricted-lane total is plausibly **$40-90k/yr, i.e. ~75-90% of the headline
  estimate is a data mirage** — and what survives is small-spread (7-35%/yr),
  short-history, Gate-side inventory.

## VERDICT: DEAD — the COTI 199%/yr spread is a pure window artifact (aligned spread −0.01%/yr; the funding is real but identical on both venues, pricing a broken V1→V2-migration spot peg), and the same audit kills 14 of the top-20 restricted-venue spreads, shrinking the lane's $363k/yr estimate to ~$27k (top-20 aligned) / ~$14k confirmed.

## Follow-ups
1. When data.binance.vision posts 2026-08 fundingRate, verify Binance's realized
   Aug funding vs MEXC's −778%/yr — funding-cap/clamp differences during the
   crisis are the one place a real (event) spread could hide.
2. The five Binance-Gate survivors (AKE, HOME, KOMA, LA, PIPPIN) need deeper
   Gate history (API supports longer from/to paging) before believing 4-month
   sign persistence.
3. "Migration/delist funding events" as a deliberate event strategy: MEXC-Gate
   COTI spread hit +73%/yr for 3 weeks; a catalog of past token migrations
   (perp funding + basis around sunset dates) would show if the pattern repeats
   and which leg pays.
4. The sweep's remaining 110 unaudited restricted pairs (spreads 6-27%/yr) are
   smaller and mostly liquid — they may survive alignment BETTER than the top-20;
   auditing the $50k-$83k mid-tail would pin the lane total.

Sources (COTI migration): [Sunset of COTI V1 (COTI Medium)](https://cotinetwork.medium.com/sunset-of-coti-v1-essential-steps-to-secure-your-v2-tokens-5f33ff3e07f2),
[COTI V1 Migration Deadline (CoinMarketCal)](https://coinmarketcal.com/event/coti-v1-migration-deadline-21158605-2),
[COTI July 2026 analysis (Cryptonomist)](https://en.cryptonomist.ch/2026/07/28/coti-crypto-analysis-rsi-market/),
[COTI docs: swap V1→V2](https://docs.coti.io/coti-documentation/coti-bridge/swap-coti-v1-funds-to-coti-v2).

# Kalshi vs Polymarket NON-crypto cross-book arb

**Date:** 2026-08-23. Code: `research/event_arb.py` (subcommands: `kalshi` / `pm` /
`match` / `sports` / `pairs` / `tob` / `hist` / `analyze`).
Report: `reports/event_arb.csv` (338 strike-verified identical pairs, live top-of-book
scan). Raw: `data/raw/event_arb/` (both full market universes, candidates, verified
pairs, 265 settled-game minute panels).

## Hypothesis
The classic small-capacity lane: the same real-world event trades on both Kalshi and
Polymarket; find contract-identical pairs, and standing or transient sum-of-sides < $1
after fees is riskless P&L. The crypto version died on non-complementarity
(polymarket-updown.md); this study verifies contract equivalence from rules text FIRST.

## 1. Matching pipeline (universe as of 2026-08-23)
- **Kalshi:** 11,544 open non-parlay events / 99,625 markets (the /markets endpoint is
  99.8% KXMVE parlay shards — pull via `/events?with_nested_markets=true` instead).
  13,386 series with category, fee_type/multiplier, and settlement_sources metadata.
- **Polymarket:** ~132k active markets via gamma (offset cap ~2,500 per query — dodge
  with recursive end-date windows; last few % of stale-dated markets abandoned, does
  not affect live pairs). **PM now charges taker fees on nearly everything**:
  `fee = rate·p·(1−p)`, rate 0.05 sports/econ/culture/weather, 0.04
  politics/finance/tech/mentions, 0.07 crypto; maker 0 (docs confirmed). Kalshi:
  `fee_multiplier·0.07·p(1−p)`; multiplier 1 for almost all series but **0.5 for
  KXMLBGAME** (0.035·p(1−p)).
- **Candidates:** IDF-weighted token similarity (Kalshi event title+subtitle vs PM
  question) + close-date blocking → **17,820 candidate pairs across 448 Kalshi series**.
  Plain-token matching misses US major-league games entirely (city vs nickname);
  a dedicated team-code matcher on `KXMLBGAME-26AUG25…CHCAZ` vs `mlb-chc-ari-2026-08-25`
  slugs fixes that (40 MLB + 29 NFL games matched live, 93% match rate on settled
  Aug MLB games).

## 2. Agent-graded equivalence (rules-text review, top-48 templates by PM volume + code-matched families)
**Verified IDENTICAL (settlement source + threshold + date check out), 380 market pairs built mechanically:**
| family | pairs | evidence |
|---|---|---|
| MLB/NFL moneylines | 138 | both settle on official game result; minor divergence: postponed >2d → Kalshi "fair price" vs PM waits for makeup |
| 2028 D/R nominee (per person) | 72 | near-verbatim identical "wins and accepts the nomination", official party sources both |
| US Open M/W winner (per player) | 38 | official tournament result both |
| F1 driver + constructor (per name) | 31 | official F1 standings both |
| UCL / EPL champion (per team) | 48 | official league result both |
| TIME Person of the Year (per name) | 21 | same announcement; PM adds joint-award tie-break priority list (minor) |
| Pokemon card price up/down | 18 | **same source (Collectr), same date — but only 1/18 strikes equal** (each venue snapshots its own baseline) |
| Fed decision (per meeting outcome) | 3 | same FOMC upper-bound change; "no change"/"25 cut" map 1:1 |
| U-3 unemployment exact buckets | 7 | same BLS one-decimal print |
| party 2028, Rotten Tomatoes (strike+date aligned) | 4 | party: K=inauguration vs PM=AP/Fox/NBC call w/ inauguration fallback (rare-path divergence) |
Also identified as identical but not joined here: esports **map-N winners** (KXLOLMAP /
KXCS2MAP vs PM "Game N Winner") and esports match winners, Emmy category winners,
CA billionaire-tax; weekly strait-traffic ladders are same-source/same-week but the
two venues' strike grids did not overlap on a single threshold this week.

**Similar-but-NOT-identical (the trap list — would burn a naive matcher):**
- **Daily temperature ladders** (large recurring family): Kalshi = NWS climate report
  station (e.g. CLINYC Central Park, via The Weather Company); PM = **NOAA LaGuardia
  hourly readings**. Different station AND different max-extraction method.
- **Trump approval**: Kalshi = RealClearPolitics 11AM ET; PM = Silver Bulletin. Different aggregators.
- **WTI high/low**: Kalshi = set of front-month **settle** prints (ICE); PM = any
  1-min candle touch, Pyth feed. Touch-vs-settle, different source.
- **Esports match vs game**: Kalshi KXLOLGAME = match winner; PM game-N markets = per-game.
- **"Announce a run" vs "first listed to announce" vs "win nomination"** (2028 candidacy family).
- **AOC Senate**: Kalshi unconditional "runs before Apr 2028"; PM "which office does she announce FIRST by Dec 2027".
- **Anthropic IPO**: Kalshi "announce before date" vs PM "Anthropic-vs-OpenAI first".
- Hormuz weekly transit ladder vs PM monthly "7-day-MA back to normal".
- 17/18 Pokemon pairs (identical underlying, unequal strikes).
Bottom line: of 448 candidate templates, only ~20 families (~380 of 17,820 candidate
pairs, ≈2%) survive strict verification. **The naive title-matcher's output is ~98% not-arbitrageable** —
similarity is anti-correlated with equivalence in exactly the families (weather,
approval, commodities-touch) where gaps look juiciest (weather "gaps" of 5-15c are
two different thermometers, not mispricing).

## 3. Live top-of-book scan (338 verified pairs with two-sided books, 2026-08-23 ~04:15 UTC)
Sum-of-sides after both taker fees, best direction:
| family | n | median | min | n<1.00 |
|---|---|---|---|---|
| moneyline MLB | 80 | 1.031 | 1.017 | 0 |
| moneyline NFL | 58 | 1.040 | 1.007 | 0 |
| nominee 2028 | 72 | 1.000 | 0.983 | 36 |
| US Open | 35 | 1.006 | 0.995 | 4 |
| UCL / EPL | 45 | 1.008 | 0.994 | 3 |
| F1 | 12 | 1.009 | 0.988 | 2 |
| Fed decision | 3 | 1.026 | 0.987 | 1 |
| TIME / party / U3 / RT / pokemon(same-strike) | 33 | 1.02-1.09 | 0.988 | 1 |
- **47 pairs stand below $1.00.** Total lockable profit at top-of-book depth:
  **≈ $5,600 one-shot**. But it is concentrated in 0.05-0.35c edges on 2028-expiry
  nominee longshots (e.g. 0.09c on 1.2M resting contracts): capital is locked ~2.2
  years, so annualized return ≈ **0.04%/yr**. Counting a 5%/yr T-bill hurdle,
  **$0.16 of the $5,600 survives**. Best short-dated: Fed-Dec no-change 1.3c edge ×
  139 contracts ($1.80, 4.4%/yr); US Open 0.1-0.5c × small depth.
- Cross-venue **mid gap** on identical contracts is tiny: median 0.2c (nominees),
  0.5c (MLB, US Open), 1c (NFL, Fed, EPL). The venues are already coupled.
- Moneylines can never arb at these fee levels: 0.035-0.07·p(1−p) + 0.05·p(1−p) + two
  spreads ≈ 3-4c structural floor at p≈0.5, and the scan shows exactly that (median 1.031/1.040).

## 4. Historical: 265 settled MLB moneyline pairs, Aug 1-22 2026 (71,583 overlap minutes)
Kalshi 1-min bid/ask candles (executable quotes) vs PM prices-history mid (~1-min
snapshots; charged 0.5c half-spread + 0.05·p(1−p) fee; PM placeholder head trimmed).
PM median game volume $415k, Kalshi real books — this is the deepest recurring family.
- Median |mid gap| ≈ **0.0-0.2c**; p95 = 1.3c. Pre-game dislocations >2c net: **zero**.
- Minutes with net sum-of-sides < 0.98: **198 of 71,583 (0.3%)**, in 130/265 games,
  186 distinct episodes, **median duration 1 minute (= sampling resolution), 100%
  in-game**. Mean apparent edge 5.9c; naive capture at $500/leg ≈ $5.4k/22d.
- **This is almost certainly the same snapshot artifact that killed the crypto
  version**: 25 episodes show ≥10c apparent edge — a standing 10c riskless gap on a
  $415k market does not survive minutes in reality; direction is symmetric (PM rich
  47.5% / Kalshi rich 52.5%), consistent with one venue's snapshot lagging in-play
  jumps (home runs), not systematic mispricing. The PM side is a mid snapshot, not a
  quote; in-play PM spreads exceed the assumed 1c; and the tape-verified lesson from
  polymarket-updown.md (fills arrive exactly when the stale side was right —
  -$586 on $12k) applies one-to-one. Executable residual after those effects:
  consistent with ≈ zero; proving otherwise needs synchronized sub-second book
  recording on both venues, not 1-min snapshots.

## 5. Ops reality (if one still wanted the residual)
- **Two collateral pools** (Kalshi USD / PM USDC-Polygon), no cross-margin: every
  locked pair ties up ~$1/contract until settlement; return = edge/horizon. All
  meaningful standing edges sit in 2028-expiry markets → sub-T-bill.
- **Settlement-timing risk is real but small for sports** (same night, PM typically
  ~45 min earlier: e.g. 02:57 vs 03:44 UTC closes); real for edge cases: postponed
  MLB games >2 days (Kalshi "fair price" vs PM waits), party-2028 media-call vs
  inauguration, TIME joint awards, PM UMA dispute windows on non-sports markets.
  These turn "riskless" pairs into small-basis trades exactly when something unusual
  happens.
- **Honest capacity:** standing arb ≈ $5.6k one-shot, ~$0 annualized-viable.
  Transient in-game MLB dislocations ≈ $5.4k/22d **upper bound under mid-execution
  assumptions known to be optimistic at this venue**; realistic capture needs
  sub-second infra on both books and survives adverse selection only if you are the
  fastest — that is an HFT lane, not a solo-engineer lane. The one structural
  positive: PM maker rebates (15-25%) + Kalshi maker 0 mean a **cross-venue passive
  market-making** strategy (quote both venues inside each other's mid) is the version
  of this trade that the fee schedules still permit — untested here, needs live book
  recording.

VERDICT: DEAD — after strict rules-text verification (only ~2% of 17,820 title-matched candidate pairs are truly identical contracts; the rest include traps like different weather stations, different approval aggregators, and touch-vs-settle oil), the 47 standing sub-$1 sum-of-sides total ≈$5.6k one-shot but only $0.16 clears a T-bill hurdle once 2028 capital lockup is counted, and the 198 minutes of >2c historical MLB dislocations are 1-minute in-game snapshot artifacts of the type already tape-falsified in the crypto study.

## Follow-ups
1. **Cross-venue passive MM (P2, the only live door):** PM taker-fee rebate regime
   (maker 0 + 15-25% rebate) vs Kalshi maker 0 supports quoting one venue hedged
   against the other's book on verified-identical families (MLB, Fed, nominees).
   Needs the live recorder extended to paired Kalshi+PM books at 1s cadence.
2. **Esports map-winner pairs** (KXLOLMAP/KXCS2MAP vs PM Game-N): joinable identical
   family not scanned here; books are thin but the audience overlap is small —
   check whether the coupling bots cover it.
3. **Fed/CPI event weeks:** the 3 live Fed pairs showed the largest identical-contract
   gaps (2-4c mid). A recorder capturing decision-day order books on both venues
   would measure whether release-second dislocations are executable.
4. **Strike-grid watch:** Kalshi and PM ladders (straits, cards, RT) share sources but
   rarely share strikes today; a daily job diffing new listings for strike collisions
   would catch genuinely lockable pairs when they appear.

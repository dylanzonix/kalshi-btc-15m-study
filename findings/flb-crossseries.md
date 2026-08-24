# Kalshi-wide favorite-longshot bias survey (cross-series, wave 8) — INTERIM

**Date:** 2026-08-23. Code: `research/flb_crossseries.py` (subcommands `markets` /
`candles` / `candles2` / `tapes` / `analyze` / `tape_analyze`).
Report: `reports/flb_crossseries.csv` (sections `fees`, `calibration`, `longshot`;
`tape_flb` + `maker_sketch` pending). Generalizes `findings/kalshi-flb-maker.md`
(KXBTC15M maker ladder, ALIVE).

**STATUS: PIPELINE MID-FLIGHT.** The candle pull (4,852-market stratified sample,
one request per market at 0.33s spacing, shared politely with recorder2 +
kalshi-fine) was at 599/4,852 when this session had to report. The puller is
resumable/running (`nohup`, done-file `xs_candles/done.txt` in session scratchpad);
`tapes` (744-market tape subsample) and `candles2` (mentions full-life candles) have
NOT run yet. Everything below marked FINAL is complete and load-bearing; everything
marked PARTIAL is from the first 599 markets (= the full 520-market MLB sample + 79
WNBA).

## Hypothesis
The 3-20c longshot overpricing that pays makers on KXBTC15M is the classic
favorite-longshot bias and should appear exchange-wide (sports in-play, econ
releases, weather ladders, politics) — unless it is a crypto-lottery quirk.

## Universe (FINAL — settled listings pulled today)
Retention: the settled-markets listing, candles and tapes all cut off at
**close >= 2026-06-17** (~9.5 weeks, exactly the crypto study's window). 9,760
settled binary markets across 27 series / 11 buckets:

| category | series (settled n, total volume) |
|---|---|
| sports moneylines | KXMLBGAME (1744, 4.1B) KXATPMATCH (1742, 2.2B) KXWNBAGAME (350, 684M) KXNFLGAME (62, 208M) KXUFCFIGHT (252, 440M) |
| sports outrights | KXPGATOUR (1538, 1.5B) KXNASCARRACE (753, 55M) |
| economics | KXFEDDECISION (10, 102M) KXFED (22, 6.5M) KXCPIYOY (42, 3.0M) KXCPI (19, 2.0M) KXPAYROLLS (28, 1.2M) KXU3 (24, 0.8M) KXGDP (9, 0.3M) |
| weather (daily high ladders) | KXHIGHNY/CHI/MIA/DEN/AUS/PHIL/LAX (402 each, 3.4-40M each) |
| politics | KXAPRPOTUS (80, 2.2M) KXAPRPOTUSD (54, 0.2M) |
| mentions | KXTRUMPSAY (283, 22M) KXTRUMPSAYMONTH (50, 4.0M) |
| entertainment | KXSPOTIFYGLOBALD (240, 51k) KXTOPMOVIE (20, 94k) |

Close-time semantics verified per series (matters for anchor validity): econ
markets close 8:25-8:29am ET, i.e. **before** the 8:30 release (KXFED* 1:55pm ET,
before the 2pm statement) — pre-close anchors are genuinely pre-release. Weather
closes ~00:59 ET the next day — T-10m anchors are post-outcome; the informative
anchors are morning-of/midday (13:00/16:00 UTC event day), which the script
samples. Mentions can close early on occurrence — actual-close-relative anchors
are outcome-timing-biased there; `candles2` pulls full-life candles for unbiased
open+1d/open+3d anchors instead.

## Result 1 (FINAL): the fee map — Kalshi has already responded to maker harvesting
Per `/series/{t}` + `/series/fee_changes` today:

| fee reality | series |
|---|---|
| **maker fees ON** (`quadratic_with_maker_fees`) | ALL major sports moneylines — KXMLBGAME (since 2025-10-04; fee_multiplier cut 1→**0.5** on 2026-08-07), KXWNBAGAME (2025-10-04), KXNFLGAME (2026-01-01), KXATPMATCH (2025-11-15), KXPGATOUR, KXNASCARRACE — and **ALL econ series** (KXCPI, KXCPIYOY, KXPAYROLLS, KXU3, KXFED, KXFEDDECISION, KXGDP) |
| **maker fee = 0** (plain `quadratic`) | KXUFCFIGHT, all 7 weather cities, KXAPRPOTUS/KXAPRPOTUSD, KXTRUMPSAY*, KXSPOTIFYGLOBALD, KXTOPMOVIE — and **KXBTC15M (re-verified today)** |

Across the full 13,386-series dump: 133 maker-fee series (the flb-maker study's
"only 2" was against a much smaller filtered list — the footprint is now large and
concentrated exactly on the highest-volume non-crypto series). Maker fee formula
`ceil(0.0175·C·P·(1−P))` (= 25% of taker; ~0.19-0.22c/ct at 11-17c) per multiple
third-party mirrors of the fee schedule (sailgp.com/prediction-markets/kalshi/fees,
marketmath.io/platforms/kalshi, pm.wiki/learn/kalshi-fees-explained); the
kalshi.com fee-schedule PDF itself is Vercel-challenge-blocked from this box even
via DC/resi proxy (same caveat as prior waves). Implication: **on sports/econ a
maker ladder pays ~0.2c/ct where the crypto ladder pays zero** — small vs a 3c
edge, but the direction of travel (fees added to every big non-crypto series
within the last year, MLB taker cut to 0.5x) says Kalshi actively tunes fees on
exactly the series a harvester would target.

## Result 2 (PARTIAL — MLB full 520-market sample, both sides of each market)
Longshot zone 3-20c, candle bid/ask mid anchors, win rate vs price
(event-clustered t):

| anchor | n sides | mean p | win% | buyer EV | maker EV net of maker fee | t |
|---|---|---|---|---|---|---|
| T-10m (in-game, endgame) | 208 | 8.8c | 2.4% | **−6.3c/ct** | **+6.2c/ct** | −5.8 |
| T-1h (mid/late game) | 233 | 10.6c | 14.6% | **+4.0c/ct** | −4.2c/ct | +1.8 |

Split-half: T-10m buyer EV −6.4c (H1) / −6.3c (H2) — stable. So in MLB the classic
in-play pattern appears: **endgame longshots (trailing team, final minutes) are
badly overpriced — buyers lose 6c on 9c contracts — while mid-game longshots were,
in this window, slightly UNDERpriced** (sign opposite to crypto's 5-15min band).
Caveat: T-10m is 10 minutes before *actual* game end, a timing the trader doesn't
know ex ante; it is a calibration statement (prices near game end are too high),
not yet a tradable rule. Pregame anchors + other categories + tape fill-weighting
(the adverse-selection test) are in the incomplete part of the run. WNBA n so far
too small to report honestly (28 sides).

## What remains to finish (pipeline is written and resumable)
1. `candles` completes the remaining ~4,250 markets (~95 min at current pace).
2. `candles2` (mentions full-life, ~330 req) and `tapes` (744 markets: 109 MLB,
   109 ATP, 44 WNBA, 32 UFC, 8 NFL, 255 weather, 143 econ, 44 politics).
3. `analyze` (full calibration + longshot sections regenerate the CSV in place)
   and `tape_analyze` (fill-weighted maker EV per category/band + per-market
   maker sketch at 10% queue share, sections `tape_flb`, `maker_sketch`).

## Honesty / caveats
1. Everything in Result 2 beyond MLB is unfinished; no category verdicts yet for
   econ/weather/politics/tennis/UFC/outrights.
2. Maker-fee RATE (0.0175 coefficient) is from third-party mirrors, not the
   primary PDF (blocked from this box); the API's fee_type/multiplier fields are
   primary and verified.
3. Anchors conditional on actual close embed outcome timing for early-close
   series (sports game end, mentions); treated per category as described.
4. Both sides of each market enter the calibration (YES at p, NO at 100−p);
   t-stats cluster at event level (a game's two markets are complementary).
5. Window is one summer (~9.5 weeks), one sports season mix; MLB fee regime
   changed mid-window (mult 1→0.5 on Aug 7) — taker-net numbers use current fees.

## VERDICT: MIXED — the fee map alone answers half the question (Kalshi has put maker fees on every high-volume non-crypto series a longshot-harvester would target — the crypto binaries are among the last maker-fee-free venues on the exchange), and the completed MLB slice shows the classic in-play FLB (endgame longshots overpriced by 6c/ct, t=5.8, stable across halves; mid-game slightly underpriced) — but the cross-category calibration and the tape-based adverse-selection/maker-EV measurements are still mid-pipeline and unreported.

## Follow-ups (ranked)
1. Resume/finish this pipeline (steps above) — all code, caches and done-files
   are in place; ~3h of polite API time remains.
2. If sports endgame overpricing survives fill-weighting: the ops replacement for
   the crypto T-minus-N cancel is a *game-state* trigger (score differential ×
   innings/quarter clock from a free sports feed), since informed in-game flow
   arrives on TV latency, not at a fixed time-to-expiry.
3. Watch `/series/fee_changes` on KXBTC15M monthly — the fee map shows Kalshi
   adds maker fees to series once maker flow concentrates; the crypto ladder's
   zero-maker-fee assumption has a shelf life.

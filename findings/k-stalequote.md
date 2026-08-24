# k-stalequote — seconds-scale stale-quote / index-lead test on KXBTC15M

**Date:** 2026-08-24. Study `k-stalequote`.
Code: `research/k_stalequote.py` (parse+merge), `_analyze.py` (response + executable),
`_leadlag.py` (cross-correlation + event study), `_power.py` (drift + power).
Report: `reports/k_stalequote.csv`. Zero Kalshi API calls (read local fine books +
public Bybit archive only; recorder daemons untouched).

## Hypothesis
Does Kalshi's quoted KXBTC15M book lag the live BTC index enough, for long enough,
after a BTC move of size X, to be picked off net of the ~1.75c ATM taker fee? If so,
a $20/mo low-latency VM would be worth something. Prior work killed this at 1-min
granularity (`findings/kalshi-backtest.md`: delay0 vs delay1 differ ~0.2c); this
study is the **seconds-scale** test using the fine 5s books.

## Data
- **Kalshi quotes:** `data/kalshi-fine/` full-book snapshots (another study's daemon,
  read-only), **5s cadence** on the active market. Best YES bid = max(yes_dollars);
  YES ask = 100 − max(no_dollars). Window 08-23 08:00Z → 24:00Z.
- **BTC index proxy:** Bybit BTCUSDT perp 1s bars, built from the public T+1 tick
  archive (`BTCUSDT2026-08-23.csv.gz`, 62,000/86,400 real seconds). Bybit is the
  freshest free BRTI-correlated feed (k-basis: 0.68s mean staleness, differenced
  basis ~0.72bps). Level basis is irrelevant to a lead/lag test.
- **Settlement:** `data/kalshi_corpus/markets.parquet` (result, strike, close_ts).
- **Sample:** the fine recorder only started 08-23 08:04Z and the Bybit archive for
  08-24 is not yet published (T+1), so the clean overlap is **one UTC day = 64
  markets, 9,282 active snapshots** (8,400 in the tte∈[120,840]s trading window).
  Small-n by construction; a power analysis is given below.

## Result 1 — the quote reprices contemporaneously; no exploitable lag (the core kill)
Lead-lag cross-correlation, pooled 45,036 obs across 64 markets:
`corr( Kalshi mid change[t,t+5s] , BTC return[t+k, t+k+5s] )`

| lag k (s) | −10 | **−5** | **0** | **+5** | +10 | +20 | +30 |
|---|---|---|---|---|---|---|---|
| corr | .016 | **.334** | **.360** | **.024** | −.001 | .001 | −.002 |

Peak at **k=0 (contemporaneous)**, strong at k=−5 (Kalshi's [t,t+5] change reflects
BTC's *prior* 5s), and **collapses to ~0.02 by k=+5 and ~0 beyond**. Exploiting a
stale quote requires a BTC move at t to predict a Kalshi mid change *after* t — i.e.
positive-lag structure. There is none: the reaction is complete within the 5s
snapshot resolution.

Response regression (`future mid change[t,t+h]` on trailing r_w and future BTC
return, cents per bp):

| h | catch-up coef (trailing) | t | contemporaneous coef (future) | t |
|---|---|---|---|---|
| 5s | +0.031 | 2.0 | **+1.35** | 60.6 |
| 10s | +0.023 | 1.3 | **+1.37** | 75.8 |
| 30s | +0.060 | 2.2 | **+1.40** | 89.6 |

The predictable catch-up from a completed move is **~2% of the contemporaneous
response** (0.03–0.06 c/bp): even after a large 15bp move the quote drifts only
~0.5–0.9c further — below the 1c spread you'd cross to trade it.

## Result 2 — event study around large BTC moves confirms full repricing
77 events (|BTC 10s move| ≥ 8bp), 24 markets. Signed avg Kalshi mid (c) toward the
move direction, relative to move-end t=0:

| offset (s) | −20 | −10 | −5 | **0** | +5 | +15 | +30 |
|---|---|---|---|---|---|---|---|
| mid (c) | −9.4 | −9.3 | −4.9 | **0.0** | −0.4 | +0.1 | −1.4 |

The mid rises ~9c **during** the move and is fully repriced by move-end. **Post-move
catch-up is ≈0, and slightly adverse** (−1.4c over the next 30s). Clustered
post-move drift is zero or negative at every threshold:

| BTC move | drift +5s | +15s | +30s |
|---|---|---|---|
| ≥5bp (289 ev) | +0.12c (t 0.6) | +0.19c (t 0.6) | **−0.46c** (t −1.1) |
| ≥8bp (76 ev) | −0.35c (t −0.6) | +0.09c (t 0.1) | **−1.39c** (t −2.5) |

(The lone +2.5c cell is thr=12bp/+15s, n=22 events / 8 markets — noise; it reverses
to −0.7c by +30s.)

## Result 3 — executable taker-to-settlement test: no robust edge
Model-free: after trailing BTC move ≥ thr, buy the favored side at the **actual
standing ask**, hold to settlement, net of un-ceiled taker fee. Market-clustered:

| window | thr | n | mkts | gross | net | t(net) |
|---|---|---|---|---|---|---|
| 5s | 3bp | 483 | 58 | +0.97c | −0.03c | −0.03 |
| 10s | 3bp | 1037 | 62 | +0.75c | −0.27c | −0.28 |
| 10s | 5bp | 291 | 50 | −0.33c | −1.28c | −0.54 |
| 30s | 5bp | 1137 | 59 | +4.30c | **+3.28c** | 2.21 |
| 30s | 8bp | 353 | 43 | −1.19c | −2.10c | −0.67 |
| 30s | 12bp | 108 | 21 | −6.14c | −7.01c | −1.12 |

The short windows (5–10s), where a stale-quote edge would live, are flat/negative.
The one positive cell (30s/5bp, +3.28c t=2.21) is **not a quote-lag effect** — it is
30s-BTC-momentum predicting the 15-min settlement — and it is not credible: it is
**non-monotone in threshold** (flips to −2.10c at 8bp, −7.01c at 12bp, the signature
of noise), it is one UTC day / 64 markets, and 1-min BTC-momentum-vs-quote was
already killed OOS in `findings/kalshi-backtest.md`.

## Power
Per-bet net P&L std ~34c (binary settlement), per-market ~28c (the cluster unit),
~5 qualifying bets/market. To detect a true +2c/ct settlement edge at t=2 needs
~766 markets (~8 days); +1c needs ~32 days. **The settlement test (Result 3) is
underpowered on one day** — but the DEAD verdict does **not** rest on it. The
lead-lag / response tests (Results 1–2) pool 45k 5s-observations and are decisively
powered: they measure the stale-quote *mechanism* directly and reject it (catch-up
~2% of contemporaneous, corr 0.02 at +5s vs 0.36 at 0).

## Honesty / caveats
1. **5s book cadence bounds resolution.** I cannot rule out a sub-5s (1–2s) pickoff
   window. But (a) full contemporaneous repricing within 5s means the makers already
   reprice that fast — a sub-5s edge is a *race against them*, not a stale quote;
   (b) it requires genuine co-location/HFT, not a $20 VM; (c) you still pay the 1c
   spread + ~1.75c fee, and the post-move drift is adverse. The cadence limit
   cannot resurrect an edge whose post-move catch-up is already ≈0.
2. **One UTC day, one vol regime** (08-23; ~40bp realized 15-min moves typical).
   The mechanism result (contemporaneous repricing) is structural and unlikely to be
   regime-dependent, but the settlement test needs weeks to be powered.
3. Bybit perp as BRTI proxy; clocks aligned to ~1s. Basis level cancels in a
   lead/lag test; the k=0 correlation peak confirms alignment is good.
4. Depth is real: median ask/bid depth at best ~2,700 contracts, spread 1.0c — so an
   edge, if it existed, would be capacity-real. It does not exist.

## VERDICT: DEAD — at 5–30s scale the KXBTC15M quote reprices essentially contemporaneously with BTC (lead-lag corr peaks at lag 0 = 0.36 and is 0.02 by +5s; predictable post-move catch-up is ~2% of the contemporaneous response, ≈0.03–0.06 c/bp, and the raw post-move mid drift is 0-to-adverse, −1.4c/30s after ≥8bp moves), so there is no stale quote to pick off after a BTC move net of the 1c spread + 1.75c fee; the only positive executable cell (30s-momentum→settlement, +3.3c t=2.2) is non-monotone single-day noise. A $20/mo low-latency VM buys nothing here — the makers already reprice within the 5s book cadence.

## Follow-ups (ranked)
1. **Sub-5s corroboration via the trade tape:** the corpus `trades.parquet`
   (µs stamps) + Bybit ticks — test whether informed taker-buys already lift the ask
   within 1–2s of a BTC move (i.e. the pickoff is competed away sub-5s, confirming
   DEAD-by-competition). Doesn't need the fine books.
2. **Accrue the fine books:** re-run this once ≥8 days of overlapping fine-book +
   Bybit-archive data exist to power the settlement test; but the mechanism result
   already answers the VM question.
3. If ever pursued, the only place seconds-scale value could hide is the **last 2
   min** (excluded here as tte<120s for endgame mechanics) — but `findings/
   cancel-overlay.md` already showed the endgame is anticipation, not a latency race.

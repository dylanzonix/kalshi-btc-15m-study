# kc-endgame — the endgame taker using the accumulating settlement average

**Date:** 2026-08-24. **Study type:** P&L hypothesis (the one window the campaign
never traded: tau < 2 min, taker side). **Code:** `research/kc_endgame.py` (terminal
model + tape-indexing validation), `research/kc_endgame_pnl.py` (walk-forward policy
grid), `research/kc_endgame_diag.py` (decisive diagnostics), `research/kc_endgame_fine.py`
(inside-window fine-book cross-check). **Report:** `reports/kc_endgame.csv` (full grid).

Read-only public data. No orders. Recorder heartbeats untouched.

## Hypothesis
`findings/kalshi-flb-maker.md` measured that takers who lift the 11-17c maker ladder
in the final 2-4 minutes win 22.5% vs a 15.3% quoted base rate and earn **+8.4c/ct**
against the maker — informed endgame flow the campaign has never tried to BE. `k-basis`
§9 gives the mechanism: settlement is the mean of 60 one-second BRTI prints, so at T-s
the estimate `est = [Σ prints already inside the window + s·P(T-s)]/60` has a residual
sigma that collapses deterministically as s falls. Question: can we, armed with the
Bybit 1s proxy, price P(settle>strike) each second well enough to take the quoted side
profitably after the taker fee?

## Method
- **Terminal model, validated exactly.** For each of 6,332 markets I recomputed, from
  `btc_1s.parquet` using ONLY the tape up to T-tau, the differenced move
  (proxy estimate of the settle leg minus the strike-window average — no basis
  constant, tape-vs-tape, exactly k-basis §9). Sign-accuracy vs the official outcome:
  **tau=60s 0.9537 (err_std 2.657bps), tau=120 0.9168 (5.324), tau=180 0.8809 (6.987)**
  — reproduces k-basis §9 to the third decimal (95.4% / 91.7% at 60/120s). Correlation
  of my full-window move with the corpus's precomputed avg60 move = 0.9999999.
- **P(settle>strike) = Φ(proxy_move / σ_tau)**, with σ_tau fit **walk-forward** (half 1
  fits, half 2 evaluates, and reverse) — martingale ⇒ unbiased, slope 1.
- **Real quotes** from `candles.parquet` at min_to_close 1/2/3 = T-60/120/180
  (yes_bid_close/yes_ask_close, cents). 1-min resolution limits this to the window
  *boundary*; the accumulating advantage lives inside the last 60s (see fine-book note).
- **Pre-registered grid:** margin ∈ {0,1,2,3,5}c × tau ∈ {60,120,180} × moneyness band
  {longshot 11-17, lowtail 3-25, mid 25-45, atm 45-55, all}. Take the higher-edge side
  when `100·P_model − exec_price − fee > margin`; **taker fee = 7·P·(1−P) c** at the
  executed price. **Realized outcomes** drive P&L (model only drives the decision).
  Market-clustered t; **BH** across the 75 cells with ≥30 markets.

## Result 1 — no cell survives multiplicity correction; the sign inverts the wrong way
- **0 of 75 cells survive BH at FDR 5%.** Best cell (tau=120, longshot, margin=1):
  +2.14c/ct, t=1.02, n=322 — not significant, and **not robust**: split-half gives
  +3.39c (t=1.19) in one half, +0.39c (t=0.13) in the other (`kc_endgame_diag` test 1).
- **The diagnostic sign pattern.** The longshot band at **tau=60 — where the proxy is
  MOST accurate (95.4%) — is the WORST loser: −6.3 to −7.2c/ct, t = −2.8 to −3.2**,
  while tau=120 longshot is mildly positive. A real proxy edge would *strengthen* as
  the proxy sharpens toward expiry, not invert. ATM cells at tau=60/120 lose −2 to −7c.
  This is the winner's-curse / label-noise signature (k-basis: 100% of proxy errors sit
  within 2bps of strike), not an edge: near the strike the proxy is wrong exactly where
  the longshot decisions live, and the counterparty's quote is right.

## Result 2 — the root cause: the quote is a strictly better forecaster than our proxy
Model Brier vs quote-mid Brier, OOS walk-forward (`kc_endgame_diag` test 3):

| tau | model Brier | quote Brier | diff | ATM(0.15-0.85) model | ATM quote | ATM diff |
|---|---|---|---|---|---|---|
| 180 | 0.0942 | 0.0811 | **+0.0131** | 0.2177 | 0.2089 | +0.0088 |
| 120 | 0.0694 | 0.0573 | **+0.0121** | 0.2091 | 0.1956 | +0.0136 |
| 60  | 0.0364 | 0.0268 | **+0.0096** | 0.2066 | 0.1856 | **+0.0211** |

The market's quote beats our proxy **at every horizon, and the gap WIDENS at ATM and at
tau=60** — precisely where any trade must happen. And "**proxy-confident (|move|>3σ,
~100% accurate) but quote-uncertain (0.10<qmid<0.90)**" essentially never occurs:
**1-2 cases in 6,325** at each tau (`diag` test 2). The counterparty is never uncertain
when the proxy is sure; when the two disagree, it is our proxy that is noisy.

## Result 3 — inside the window (the never-traded seconds): efficient, and un-runnable with disk data
The accumulating-average advantage materialises only inside the final 60s, which the
1-min candles cannot resolve. The 5-10s fine books (`data/kalshi-fine`, Aug23-24) can —
but the valid Bybit 1s proxy ends **Aug23 00:00** (archive T+1) and the fine books start
**Aug23 08:03**: **zero overlap**, so the proxy inside-window P&L cannot be run honestly
on disk. (This is exactly the gap the new BRTI 1s recorder closes going forward.)
As the strongest available substitute I tested the **quote's own** late mid as a taker
signal — an upper bound on any proxy, since Result 2 proves the proxy is the worse
forecaster (`kc_endgame_fine.py`, n=66 markets):

| tau | n | taker net_c | t | med spread | mid dir-acc |
|---|---|---|---|---|---|
| 150s | 66 | +2.61 | 1.05 | 0.1c | 0.939 |
| 90s | 58 | +2.10 | 1.06 | 0.1c | 0.983 |
| 45s | 37 | +2.33 | 0.75 | 0.1c | 0.973 |
| 20s | 20 | −5.31 | −1.33 | 0.1c | 0.900 |
| 10s | 13 | +2.48 | 1.14 | 1.0 | 1.000 |

The mid is already 94-100% directionally correct inside the window (it has the same
information), the spread is ~0.1c (crossing is near-free), and following it as a taker
is **not significant at any tau** (|t|<1.4, n=13-66, sign flips at tau20). Two days is
anecdote, but it points the same way: the window is efficient.

## Reconciliation with the maker study's +8.4c endgame taker profit
The +8.4c is real — but it is earned by takers with the **real, licensed BRTI feed**,
who lift the maker's stale 11-17c ladder the instant the true 60s-average crosses.
Result 2 is the quantitative reason we cannot be them: our Bybit proxy carries σ_d≈0.74bps
of irreducible book-vs-trade construction error (k-basis §6), and the DLP counterparty
that sets the quote prices off the actual index, so **its quote dominates our proxy as a
forecaster at every horizon**. The endgame edge exists; it is gated behind the BRTI feed,
not behind the averaging math (which we reproduce exactly). This is the exact case the
new BRTI recorder was stood up to test — and until it has a synchronized 1s BRTI tape
overlapping live sub-minute quotes, the inside-window taker is **undecidable, leaning
DEAD** given Result 2.

## Honesty / caveats
1. No look-ahead: tape used only to T-tau; σ_tau fit walk-forward; realized outcomes
   drive all P&L. Fee = 7·P·(1−P)c per contract at the executed price.
2. Candle quotes are 1-min "close" values (~T-60/120/180), so the boundary result
   cannot see the intra-window accumulation; that limitation is the whole reason for
   Result 3, which is in turn blocked by the proxy/fine-book time gap.
3. Label-noise floor (k-basis §6): 2% of markets, all within 2bps of strike, are
   miscalled by the proxy — and that is exactly the ATM region where the policy's
   disagreements with the quote concentrate. Result 2 shows this is not a nuisance but
   the mechanism killing the trade.
4. One underlying, one venue, ~10 weeks (candles) / 2 days (fine), one vol regime.
5. Bull-tape drift: the fine-book window happened to sit in an up-tape; the +2c cells
   there are buying near-certain favorites, i.e. calibration/drift, not a taker edge.

## VERDICT: DEAD — the endgame taker cannot be run profitably from a proxy. The averaging-aware terminal model reproduces k-basis §9 exactly (95.4% sign-accuracy at T-60s), but 0 of 75 pre-registered policy cells survive BH; the longshot band loses most where the proxy is sharpest (−6.3c/ct, t=−3.2 at T-60s, the winner's-curse signature); and the root cause is decisive — the counterparty's quote is a strictly better forecaster than our proxy at every horizon (Brier gap +0.010 to +0.021, widening at ATM and near expiry), with proxy-confident/quote-uncertain cases occurring 1-2 times in 6,325. The maker study's +8.4c endgame taker profit is real but reachable only with the licensed BRTI feed, not a trade tape proxy; the inside-the-final-60s window is undecidable on disk (Bybit proxy ends Aug23 00:00, fine books start Aug23 08:03 — zero overlap) and is the precise thing the new BRTI recorder must resolve.

## Follow-ups
1. **Re-run this exact model on the live BRTI 1s recorder** once it has ≥2-3 weeks
   overlapping the 5-10s fine books. That is the only way to settle the inside-window
   taker; the math is built and validated, only the feed is missing.
2. If BRTI-armed Result 2 flips (model Brier < quote Brier at tau<60s ATM), the
   tradeable policy is: lift the 11-17c longshot ask when the accumulating BRTI average
   has already crossed — the mirror of `kalshi-flb-maker`'s −8.4c endgame band.
3. Extend the fine-book recorder cadence to 1-2s inside the last 60s so queue/latency
   for a taker cross can be measured, not assumed.

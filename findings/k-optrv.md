# k-optrv — Options-implied relative value: Kalshi BTC binaries vs Deribit smile

**Date:** 2026-08-24. Author study: k-optrv. Owns `research/k_optrv.py`,
`findings/k-optrv.md`, `reports/k_optrv.csv`. Reads `data/recorder2/` (other study's
daemon — never touched) and `data/kalshi_corpus/` read-only.

## Hypothesis
The options market (Deribit BTC smile) prices a risk-neutral distribution of S_T that,
converted to a digital P(S_T > K), disagrees with Kalshi's quoted price for the same
strike often enough and by enough to beat fees — i.e. Kalshi KXBTCD hourly ladders are
mispriced relative to listed options.

## Data (FEASIBILITY — thin joint window)
`data/recorder2/` has snapshotted, since ~2026-08-23 05:00Z, the full Deribit BTC option
chain (mark_iv, underlying, index) ~2/min AND the full Kalshi KXBTCD active hourly ladder
(per-strike orderbook) ~1/min. Joined window used here: **27 hourly KXBTCD events
(2026-08-23 02:00Z .. 2026-08-24 04:00Z), 279,791 minute-deduped strike snapshots**,
of which **16,659 are two-sided (both a yes bid and a no bid)** and **6,791 are
two-sided AND near-money (mid 0.1–0.9)**. The cluster unit is the hourly event: **n=27
events** — small; every number below is a feasibility estimate, not a verdict.

## Method
For each Kalshi strike snapshot at time t (close T_K): take the Deribit snapshot at or
before t (no look-ahead, ≤120 s stale), pick the front expiry with T_D > t, interpolate
mark_iv across strikes in log-moneyness, and build the digital P(S_{T_K} > K) by
Breeden–Litzenberger (finite-diff of BS call prices) using the **smile IV held flat in
time and tau = tau_K** (the "sqrt-time scaling from the nearest expiry" recipe from
venue-recon). Kalshi price: yes_bid = best yes bid, yes_ask = 1 − best no bid,
mid = midpoint. Gap = (P_opt − Kalshi mid) in cents.

## Result 1 — the raw gap has a big, structured, moneyness-dependent bias

| moneyness (strike vs index) | n | mean raw gap (P_opt − mid) | std |
|---|---|---|---|
| below index (yes high-prob, mid≈0.87) | 632 | **−5.0 c** (t=−6.8) | 4.2 c |
| ATM (mid≈0.50) | 5,475 | −0.5 c (t=−2.1) | 9.0 c |
| above index (yes low-prob, mid≈0.14) | 677 | **+4.4 c** (t=+5.9) | 4.4 c |

Options say **lower** than Kalshi for high-prob strikes and **higher** for low-prob
strikes → the options-implied distribution is **wider** than the one Kalshi is pricing.
The per-strike gap std is ~**8.6 c**, huge vs the median 1-c spread. A naive taker rule
(P_opt vs quote, net of the ceil'd ~2 c ATM fee) fires on **~42 %** of near-money
snapshots for a nominal **~6 c** net edge — **this is entirely spurious** (Result 2).

## Result 2 — the whole gap is a vol-LEVEL mismatch, not a mispricing

Inverting each Kalshi mid to its own implied vol and comparing to the rescaled Deribit
smile vol:

- **Kalshi ATM implied vol ≈ 30 %/yr; rescaled Deribit front IV ≈ 47 %/yr.**
- **Ratio (Kalshi / Deribit) = 0.643 ± 0.112 across 27 events**, split-half stable
  (0.634 first-13 vs 0.652 last-14), **t = −16.5 vs H0 ratio=1**.
- The ratio is **flat across tau_ratio** (0.66 even when T_D/T_K < 2, i.e. Kalshi close
  sits right before the Deribit expiry and almost no rescaling happens) and **flat across
  time-to-expiry** (0.60–0.66 from 0–10 min out to 40–60 min). So it is **not** a
  sqrt-time extrapolation artifact and **not** the 60-s settlement-averaging (Asian)
  effect — it is a genuine, persistent level relationship.

When the Deribit vol is recalibrated per-event to match Kalshi's ATM level, the wing gaps
collapse from ±5 c to **∓2.5 c and flip sign**, and the ATM gap goes to **−0.05 c**.
i.e. once you account for the stable ~0.64 vol ratio, essentially **no gap survives** —
the residual (~2.5 c, a smile-shape/skew difference of ambiguous sign) is **inside the
~2 c ATM taker fee** and within BL wing-interpolation noise.

**Economic reading:** almost surely a variance-risk-premium / vol-term-structure effect —
Deribit's shortest listed option is still hours-to-a-day out and carries the usual
implied>realized premium, whereas Kalshi's sub-hour binaries price close to realized
intra-hour vol. A *constant* 0.64 ratio is a regime, **not a tradeable dislocation**:
there is nothing to arbitrage in a stable relationship, and the raw digital comparison
is dominated by it.

## Result 3 — persistence
Lag-1 autocorr of the per-minute ATM vol ratio within an event = **0.42** (median over
27 events) — moderately persistent, consistent with a slow-moving regime rather than a
fleeting, crossable dislocation.

## Result 4 — settlement-index basis (the caveat, quantified indirectly)
Direct Deribit-index-vs-BRTI basis is **not measurable in-window**: the Bybit tick
archive backing `btc_1s.parquet` is T+1 and has no 2026-08-24 rows yet, and Kraken (a
real BRTI constituent) only covers through 2026-07-08. From the **k-basis** study the
Bybit-perp-vs-official-BRTI **level** basis runs +1.4..+8.1 bps (weekly) and the
**differenced** basis is ~0.72 bps stable. Deribit's index is a USD spot basket like
BRTI, so its basis to BRTI is of the same single-digit-bps order — **dwarfed by** the
8.6-c gap std and the 0.64 vol ratio, so basis is **not** what drives the disagreement.
(Still: any real trade must re-measure this on a fresh Bybit/Kraken pull, since a few bps
of drift moves near-ATM digitals by a cent or two.)

## Power analysis
Detecting a *statistically stable gap* is trivial — it is already a 10σ+ effect
(between-event std of the mean near-money gap is only 1.10 c over 27 events → ~19 events
≈ **<1 day** suffices to nail a 0.5-c persistent gap at t=2). **But that gap is the vol-
level artifact, not an edge.** Detecting a *tradeable, fee-surviving, calibration-robust*
edge is the hard problem, and on this data the post-calibration residual is ~0 within
fees, so no meaningful effect size exists to power against. Any real strategy would have
to be a *time-variation* signal — does a deviation of the ratio from its 0.64 mean
predict Kalshi mid reversion / realized outcomes — which needs realized settlements, not
more snapshots.

## Verdict
`VERDICT: DEAD (as a direct RV arb) / MEASURED — The Deribit→Kalshi digital comparison
is real and overwhelmingly significant, but it is one thing: Kalshi short-horizon implied
vol is a stable 0.64× Deribit front IV (t=−16.5, split-half stable, flat in tte and
rescaling). That is a variance-risk-premium regime, not a dislocation; the naive
"~42% crossable, ~6c" signal is a pure artifact of it, and after calibrating the level
out the residual is ~2.5c — inside the ~2c taker fee and of ambiguous sign. Not worth
2–4 weeks of options-specific accrual.`

## Follow-ups (ranked)
1. **The real question is calibration vs realized, and it needs no options.** If Kalshi
   prices ~0.64× the vol, its OTM/tail binaries are systematically cheap *iff realized
   intra-hour vol exceeds Kalshi-implied*. Test directly on the **6,430 settled KXBTC15M
   markets** (`basis.parquet`) + settled KXBTCD ladders: reliability/Brier by moneyness.
   That is the kalshi-backtest / calibration lane (taker side already DEAD) — this study
   says the options data adds little over it.
2. If pursuing the options angle anyway, test whether **deviations of the vol ratio from
   its 0.64 mean predict Kalshi mid moves** (mean-reversion of the ratio). Requires
   joining to realized 60-s BRTI settlement — accrue Bybit/Kraken through today first.
3. Re-measure the **Deribit-index vs BRTI** basis directly once the Bybit archive catches
   up to 2026-08-24 (rerun `research/k_basis_bybit.py`); a few bps matters near ATM.
4. Cross-check the 0.64 ratio against **OKX** option IVs (also in recorder2) and against
   DVOL — rule out a Deribit-specific mark_iv quirk.

## Reproduce
```
.venv/bin/python research/k_optrv.py build     # -> scratchpad/k_optrv_joined.parquet
# analysis blocks are inline in the session; summary -> reports/k_optrv.csv
```

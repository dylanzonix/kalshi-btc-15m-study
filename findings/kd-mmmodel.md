# kd-mmmodel — reverse-engineering the KXBTC15M DLP pricing model

**Date:** 2026-08-24. **Study type:** model identification + conditional blind-spot hunt.
**Code:** `research/kd_mmmodel.py` (panel), `kd_mmfit.py` (implied-vol fit), `kd_mmavg.py`
(averaging-awareness), `kd_mmblind.py` (conditional calibration grid), `kd_mmtrade.py`
(tradeability + decay). **Data:** `reports/kd_mmmodel_panel.parquet`,
`reports/kd_mmmodel.csv`. Read-only over `data/kalshi_corpus/`. No orders.

Premise (wave B4): one subsidised DLP holds a 1-tick spread in 95.8% of snapshots, so the
quote is essentially **one bot's model output**, not a market consensus. This study fits
that model, then hunts where it diverges from reality.

## Method
Panel = every market×minute candle quote (`yes_bid_close`/`yes_ask_close`) joined to BTC
spot at the bucket end (Bybit 1s `close_ff`, de-biased to BRTI with the per-market level
basis from `basis.parquet`), the published `floor_strike`, seconds-to-close `tau`, and
trailing realized vol over 5m/15m/60m/4h/12h windows (causal, from `btc_1s.parquet`).
102,777 rows / 6,327 markets after gating on quote validity and `spot_stale<=120s`.

Invert each quote to implied prob `p=mid/100`, then to an implied instantaneous vol via
`p = Phi(ln(S/K)/(sigma*sqrt(tau)))`.

## Finding 1 — THE FITTED MODEL (durable deliverable)

The DLP quote is reproduced by a **Gaussian (Bachelier/BS-style) map of log-moneyness with
a TWAP-aware effective time**:

    p_YES  =  Phi( ln(S/K) / ( sigma_eff * sqrt(tau - a) ) )
    sigma_eff = k * (trailing 15-minute realized vol, per sqrt-second)
    k = 1.07     a = 52 s

- **Vol input = trailing ~15-minute realized vol.** Of five candidate windows, rv15m best
  explains implied sigma (log-log R2=0.676, corr=0.82; rv5m 0.65, rv60m 0.62, rv4h 0.50).
  It is scaled up ~7% (k=1.07) — a small, persistent variance-risk premium.
- **The model is averaging-aware (models the 60-second settlement TWAP).** Backing out the
  quote's effective variance with no tau assumption, `effvar = sigma^2*(tau - a)` fits with
  **R2=0.994** across 15 tau-bins, intercept implying **a = 52 s**. Naive point-terminal
  pricing would give a=0; the theoretical time-removed for a 60s trailing average is ~40s.
  a≈52 (slightly beyond the pure-averaging value) confirms the DLP **prices the TWAP and is
  if anything slightly conservative about it** — settling the k-basis open question (naive
  vs averaging-aware differ 8.2pp vs 1.8pp at ATM; the DLP is on the aware side).
- Stable: weekly a ∈ [41,77]s, k ∈ [0.97,1.18]. k has drifted **up** June→Aug (0.97→1.18),
  i.e. the vol premium is *widening* even as the harvestable edge dies (see Finding 3) —
  the pricing is not the thing that decayed.

This model is offered as the baseline fair-value every future KXBTC15M study can use in
place of a hand-rolled one.

## Finding 2 — THE BLIND-SPOT HUNT: model is good, one known cell only

The model provably uses *trailing* vol, so its exploitable error is where **forward vol
diverges from trailing**. Diagnosis confirms the mechanism exists: `1.07*rv15m/forward_rv`
rises from 0.90 (calm) to 0.82 (after a spike, volsig=log(rv5m/rv60m) top quintile) — the
model over-states vol after spikes, predictably (mean reversion).

But this does **not** become a calibration edge. Pre-registered 28-cell conditional
calibration of the DLP mid at T−10min (clustered by day, BH q=0.05), testing rv15m
quintiles, vol-spike quintiles, hour-of-day, weekend, price/moneyness bands, and vol×wing
interactions: **exactly one cell survives BH** — the **10–25c YES band, overpriced by
−4.37c (t=−4.05)**. That is the pre-existing favorite-longshot bias (P3/flagship),
rediscovered from the model angle. Every other conditional divergence is null:
- vol-regime, vol-spike, time-of-day, weekend cells: all calibrated (|t|<1.8).
- vol-spike × wing interaction: ~0c — the mean-reversion blind spot is **not** harvestable.
- deep tails (5–10c, 90–95c): calibrated (|t|<1.1) — **no fat-tail edge**; the Gaussian map
  is adequate in the tails.

## Finding 3 — the one cell is the dying flagship, not a new edge

Tradeability of the surviving cell (SELL YES as a **taker** hitting `yes_bid`, net of the
quadratic taker fee), by decision time:

| decision | net edge | clustered t | reading |
|---|---|---|---|
| T−10min | **+2.33c/ct** | 2.10 | marginal, not multiplicity-robust; last week −8.66c |
| T−5min  | −3.20c/ct | −2.21 | sign flipped |
| T−3min  | −6.14c/ct | −3.78 | strongly negative |

The sign reversal into expiry is exactly the **endgame adverse selection** k-basis §9
predicted (a tape observer knows the outcome ~20s before settlement). Weekly mid-calibration
in the band trends **+0.53c/week toward zero** and the most recent week (Aug 17–23) flipped
to +6.6c (YES *under*priced). This independently reproduces wave B's three-way decay
verdict from a fourth, orthogonal method (model calibration rather than census/panel/GWU).

## VERDICT: DEAD (edge) / DONE (model delivered)
The DLP runs a Gaussian log-moneyness model on ~1.07× trailing-15m realized vol with a
TWAP-aware effective time `tau−52s` (R2=0.994; a=0 naive is decisively rejected). It is
well-calibrated everywhere the pre-registered grid looked: no vol-regime, vol-mean-reversion,
time-of-day, weekend, or fat-tail blind spot survives BH. The **only** conditional
divergence is the 10–25c longshot band (−4.37c), which is the already-known flagship — now
shown to be marginal at its best decision point (T−10, net +2.33c, t=2.10), decaying
(+0.53c/week, last week flipped sign), and reversing to strongly negative into expiry
(−6.14c at T−3, endgame adverse selection). No tradeable edge; the market maker's model is
essentially correct.

## Follow-ups
1. The fitted model (k=1.07, a=52s, rv15m) is a ready fair-value baseline — hand to any
   future study instead of a hand-rolled BS.
2. Rising k (0.97→1.18) is a widening vol premium concurrent with a dying edge: worth
   watching after the DLP contract terminates 2026-08-31 (does k/a jump when the subsidised
   provider leaves?). That structural break is the one genuinely new thing left here.

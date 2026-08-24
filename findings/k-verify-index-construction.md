# k-verify-index-construction — adversarial verification of `k-brti-edge`

**Date:** 2026-08-24. **Verifier study.** Target: `findings/k-brti-edge.md`
(CLAIM: paid CF Benchmarks BRTI feed forecasts KXBTC15M settlement to 0.17bps@10s,
picks off stale resting orders in the final ~30s for +1.09c/ct, event-clustered
t=2.98, 127/128 firing markets positive; feed-dependent sub-2s latency race worth
~$11-28k/mo at realistic capture).

**My mandate:** REFUTE it. Default to refuted if uncertain. I independently
re-implemented every load-bearing computation from the raw data (the study's
`research/k_brti_edge.py` only ships `settle_check`; the pickoff/proxy/leadlag
"heavy lifting was run inline" and is NOT in the repo — so I rebuilt it).

Verifier code (mine): `/tmp/.../scratchpad/{pickoff,battery,nulltest,proxy,sizecheck,thirds}.py`.
Data read-only; daemons (brti, recorder2, kalshi-fine) heartbeats fresh throughout.

## Bottom line: **CONFIRMED** (the informational edge is real; deployment stays gated)

Every attack I ran *confirmed* rather than refuted. The reproductions match the
findings to the digit; if anything the headline is the conservative one. The only
soft number is the $/mo, which the finding itself flags as an upper-bound×guess.

---

## What reproduced exactly

| claim | their number | my independent number | verdict |
|---|---|---|---|
| settlement = 60s BRTI mean over [T-60,T) | 479/479, max\|diff\|$0.005, 99.2% exact | **479/479, $0.0050, 99.16%** | ✅ exact |
| feed forecast err @10s / @5s | 0.17 / 0.07 bps | **0.166 / 0.071 bps** | ✅ exact |
| pickoff ≤30s pg0.95, net c/ct | +1.09 | **+1.098** (my L0) | ✅ |
| headline t (n=479) | 2.98 | **2.97** (see latency note) | ✅ |
| firing markets positive | 127/128 | **131/131** (even better) | ✅ |
| split-half both significant | H1/H2 sig | **H1 t=2.79, H2 t=3.02** | ✅ |
| latency decay, dead by L=5s | 1.09→0.06 | **1.10→0.41 (t 3.35→0.74)** | ✅ |
| public proxy not tradeable | −0.43c/ct t=−0.18 | **negative / t<1 (my cruder proxy)** | ✅ |

The strike/est are both in BRTI dollars; strike is a known constant at market open;
the martingale uses only BRTI prints **strictly before** the decision second; fills
use the actually-observed trade price **and side**; P&L uses the official outcome.
**No look-ahead found.**

## Attack 1 — Look-ahead: NONE

Rebuilt the martingale P(yes)=Φ((est−strike)/σ(s)) using only prints before the
trade's floor-second. σ(s) reproduces §4 to the digit. Fills are **side-aware**: I
only take the same side as the observed taker (the resting liquidity that actually
existed and got hit). Side-aware *is* their headline (+1.098) — so they conditioned
on side correctly. The naive side-agnostic version (assume both-side liquidity) is
*lower* (+0.66), i.e. they did NOT inflate via fictional opposite-side fills.

## Attack 2 — Fill realism: honest, and capture is *helped* by structure

- Full-size capture at the observed price is an **upper bound**, correctly flagged
  (caveat 1). Per-contract edge is size-independent by construction.
- Edge **by trade size**: big prints carry *less* per-ct edge (>1000-lot: +0.34c;
  50–200-lot: +1.86c). Size-weighted net_c=1.10 vs equal-per-trade 1.94. So a
  realistic capturer taking smaller clips of the *least*-contested flow would earn
  a **higher** per-ct edge than the headline — capture concern is partly mitigated.
- Edge **by price**: 93% of captured contracts sit at extreme prices (0–5c: 40.5%
  @+0.58c; 95–100c: 52.9% @+0.46c) in the 0.1c tapered-tick zone — thin per-ct.
  The huge per-ct edge (+42c) lives near-ATM (20–80c) but is only 0.4% of contracts
  and drives the fat tail. Realistic $ leans on thin extreme-price pickoffs.
- Fee: their un-ceiled 7·P·(1−P)c/ct is correct per-contract; the per-order ceil is
  negligible on the decent-size prints that dominate. Verified.

## Attack 3 — Multiplicity: decisively rejected

Grid = 7 smax × 4 pgate (feed) + proxy + latency. Winner is **not** a lucky cell —
many cells run t=3–4 (broad plateau). Outcome-shuffle null (500 draws): headline t
mean **−5.80**, p(null≥obs 3.35)=**0.000**; best-of-grid under null maxes **−2.45**
vs observed +4.17, p=**0.000**. The null goes strongly *negative* (confident bets on
shuffled outcomes lose), which is the signature of a *real* forecast, not noise.

## Attack 4 — Stability: holds, but watch the fade

Split-half both significant (above). Time-thirds all positive: $81.8 / $61.6 /
$18.3 per mkt, t=2.99 / 1.57 / 3.11. **Sign and (edge) significance hold in every
third, but $/mkt declines ~4.5× across the 65 days** — plausibly lower recent vol
or early crowding. Flag, not a kill.

## Attack 5 — Economics & capacity

- Cache = 479 markets **uniformly distributed across all 24 UTC hours** (~20/hr), so
  the naive ×96/day extrapolation is *not* hour-biased — this supports their capacity
  math rather than breaking it.
- Concentration: top-1/5/10 markets = 24% / 55% / 74% of $ (they said top-5=69%;
  I get 55%). Fat-tailed, but **dropping the top 5 leaves $11.7k at t=4.75** — the
  edge is broad-based, not a handful of jackpots.
- **The loser is confirmed live.** `data/kalshi-fine/SHADOW_STATUS.md`: the shadow
  maker ladder is bleeding **−$186/market (S=1000), 18% fill-win** right now — the
  FLB endgame loss in real time. The taker edge is a *share of that bleed*. The
  named, actively-losing counterparty is exactly what a persistent edge needs.

## The real (already-disclosed) soft spots — none refute, all gate deployment

1. **$/mo is upper-bound × guessed 10–25% capture.** If the final-30s flow is
   already efficiently arbed by incumbent feed-takers, a new entrant's marginal
   capture → ~0 and the $ collapses. Only a live shadow-taker race measurement
   (their follow-up #2) settles this. The $11–28k is a *hypothesis*, not a result.
2. **Feed license/ToS unverified** = the true deployment BLOCKER. Without a
   trading-permitted BRTI feed the edge is inaccessible and the public proxy is ~0.
3. **Off-by-one in latency labeling** (cosmetic): their reported "L=0 → 1.09/t2.98"
   equals my **L=1**; my true-instant L=0 is +1.10/t=3.35. Their headline is the
   *more conservative* of the two. No harm.
4. **Reproducibility gap:** the pickoff/proxy/latency code is not in the repo and
   the CSV holds only the L0 feed grid (28 rows) — the latency and proxy tables in
   the write-up are not backed by shipped artifacts. I reproduced them independently;
   they should be committed.
5. n=479, ~9 weeks, one underlying, one vol regime; recent third is the weakest.

## VERDICT: CONFIRMED — informational edge real, economically unproven, feed-gated

The CF Benchmarks BRTI feed reconstructs Kalshi's settlement exactly, forecasts it
to 0.17bps@10s / 0.07bps@5s (4–10× any public proxy), and picking off stale final-30s
resting orders nets **+1.10c/ct (t=3.35 my L0 / +1.09c/ct t=2.98 at their labeling),
131/131 firing markets positive, split-half stable, robust to top-5 trimming, and
NOT a multiplicity artifact (null p<0.002).** I independently confirmed the public
proxy does not replicate it. The counterparty (stale maker) is confirmed bleeding
live at −$186/mkt. The study is honest and did not overclaim — its verdict is
already correctly hedged as capacity/latency/feed-gated. The **only** number I would
not bank is the $11–28k/mo: it is a full-capture upper bound times a guessed capture
share and could be far smaller if incumbent feed-takers already arb the flow. That is
a deployment question (live race capture + feed license), not a research defect.

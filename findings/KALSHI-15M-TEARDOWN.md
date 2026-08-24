# KALSHI BTC 15-MINUTE MARKET — THE COMPLETE TEARDOWN

**Everything there is to know about `KXBTC15M` (and its `KXBTCD`/`KXBTC` hourly siblings).**

Definitive synthesis, 2026-08-24. Written from the full campaign: ~40 tested angles across
two research waves, three exhaustive corpora (6,534 markets / 127.4M trade prints / 6.05M
1-second BTC bars), and three adversarial verifications. Supersedes the interim teardown.

> **ONE-LINE ANSWER.** The market is efficient and the fee schedule is hostile. Of every
> angle tried, **exactly one positive-expectancy edge survives adversarial verification**:
> a final-30-seconds stale-quote pickoff that requires a *licensed real-time CF Benchmarks
> BRTI feed* and wins a sub-2-second latency race (+1.09c/contract, event-clustered
> t=2.98, ~$11–28k/mo at optimistic capture; `findings/k-brti-edge.md`). The former
> flagship — the maker favorite-longshot ladder — was **real for eight weeks in
> Jun–Jul 2026 and has decayed to baseline / does not replicate on the full corpus**; it
> is no longer deployable. Everything else is dead, and dead for structural reasons that
> will not change without a fee cut, a tick change, or a licensed index feed.

---

## 0. HOW TO READ THIS DOCUMENT

- **Section 1** — the mechanics from first principles. If you read nothing else, read this
  and Section 4; together they explain *why* almost everything dies.
- **Section 2** — the complete angle map: every hypothesis, its number, its verdict, and
  the one-sentence reason it lives or dies, grouped by family.
- **Section 3** — what actually survives, with corrected economics, capacity, execution
  requirements, decay risk, and honest confidence.
- **Section 4** — the structural "why it is hard" (fee math, queue/adverse selection,
  counterparties).
- **Section 5** — what would reopen a dead angle, and the leading indicators to monitor.
- **Section 6** — sample sizes, retention, the depth-data gap, and what we could not test.

Every claim below cites the study file that backs it. Numbers are stated gross **and** net
of the correct fee, with sample size (n = markets, the cluster unit) and t-stat.

---

## 1. HOW THE MARKET WORKS (first principles)

### 1.1 The contract

`KXBTC15M` is a **15-minute binary on BTC-USD**. One market opens every quarter hour
(:00/:15/:30/:45), ~96/day. At open the contract's **strike (`floor_strike`)** is fixed to
the CF Benchmarks BRTI settlement print of the *previous* interval. Fifteen minutes later
it settles YES if the new BRTI settlement print is **≥ strike**, NO otherwise. Because the
strike equals the prior settlement, each market is very nearly a **coin flip on the sign of
a 15-minute BTC move**: over 6,534 markets the outcome is 3,261 YES / 3,273 NO = 49.91%
(0.15 s.e. from 50%) (`findings/k-corpus.md`). Median volume ~$1.37M–$2M notional per
market; ~$2M × 96/day ≈ ~$190M/day traded on this one series.

The **hourly siblings** settle on the *same* BRTI print family: `KXBTCD` is an ~188-strike
above/below ladder ($100 grid), `KXBTC` is the matching range-bucket ladder. A `KXBTC15M`
market closing at the top of an hour settles on the identical 60-second BRTI print as that
hour's `KXBTCD` ladder — a venue-guaranteed identity, verified on 100% of 10,890 + 41,708
settled observations (`findings/kb-xsec.md`, `findings/k-ladders.md`).

### 1.2 The settlement: a 60-second average, and what it implies mathematically

Settlement is **not** a point price. It is the **simple average of the sixty 1-second CF
Benchmarks BRTI prints in `[T−60s, T)`**, where T is the scheduled quarter hour
(`rules_primary`, verified). This "congealing" / TWAP mechanic is the single most important
mathematical fact about the instrument, and it has three consequences:

1. **The terminal payoff is a time-average, not a spot.** For Brownian motion, the variance
   of the settlement estimate at time-to-close τ is `σ²·(τ − Δ + Δ/3)` for an averaging
   window Δ=1 min, i.e. an **effective time `τ_eff = τ − 2/3 min`**. Independent
   reverse-engineering of the market maker's own quotes recovers essentially this constant:
   backing the effective variance out of the DLP quote curve gives `effvar = σ²·(τ − a)`
   with **a ≈ 52 s** at R²=0.994 — the market prices the averaging mechanic, and if
   anything is slightly conservative about it (`findings/kd-mmmodel.md`).

2. **Settlement information "saturates" before expiry.** As the 60-second window fills, part
   of the average is *locked*. The fraction of markets whose outcome is already determined
   by the tape rises **83.7% at 5 min → 95.4% at 60 s → 97.8% by 20 s** to close
   (`findings/k-basis.md` §9). This is the mechanical engine of the endgame: the last four
   minutes are where the coin becomes readable, which is exactly where informed flow
   concentrates and where naive makers get run over.

3. **A licensed feed can read the locking in real time.** Kalshi's own key serves the exact
   1-second BRTI stream and the accumulating `last_60s_windowed_average_15min` via
   `/cfbenchmarks/values?id=BRTI` and a `cfbenchmarks_value` WebSocket. The captured stream
   reproduces the official `expiration_value` to **0.0006 bps** (`findings/kc-brti-recorder.md`,
   `findings/kb-literature.md`). This is the fuel for the one surviving edge (Section 3).

**The settlement basis is small and characterised.** A 60-second offshore average
(Bybit/Kraken) reproduces the official comparison with a **differenced basis σ_d = 0.742
bps**, stable across all 10 weeks (0.651–0.883) and both split-halves; it calls **97.84% of
outcomes correctly**, and 100% of the 137 errors sit within 2 bps of strike
(`findings/k-basis.md`). So a proxy-based backtest inherits a **2.16% label-noise floor,
concentrated entirely in the near-ATM 16% of markets and exactly zero in the 84% that
finish >2 bps from strike.** The *level* basis is larger and drifts (BRTI −4.5 bps under
Binance perp on average, swinging +1.4 to +8.1 bps week to week), so any spot proxy must
use a **ratio/differenced** construction that cancels it, corrected by a trailing median.

### 1.3 The fee structure — and what it does to every strategy

This is the second load-bearing fact. Fees on this series are **asymmetric between maker and
taker, and the taker fee is a parabola in probability**:

- **Maker fee = 0.** Verified three ways: `/series/KXBTC15M` returns `fee_type: "quadratic",
  fee_multiplier: 1` (not `quadratic_with_maker_fees`, which only KXBTCMAX125/150 carry);
  `/series/fee_changes` is empty; and the help centre confirms maker fees exist only on
  select series. A resting order that gets hit pays nothing.
- **Taker fee = `ceil(0.07·C·P·(1−P))` cents**, now **empirically confirmed from a real
  fill on our own account**: a 1,000-contract taker fill at P=0.25 was charged
  `fee_cost = $13.125 = 0.07·1000·0.25·0.75` exactly (`findings/kd-api-surface.md`). The
  long-standing "published but unverified from this box" caveat is **closed**.
- **Rounding correction** (`findings/kb-feegeo.md`): the fee rounds up to the next
  **centi-cent** ($0.0001), *not* the next cent as earlier studies assumed. A 1-contract
  deep-wing order pays 0.01c, not 1c (a 143× overstatement in the old model). The binding
  small-order tax is instead a **~0.5c per-*order* balance residue**, which makes minimum
  efficient order size scale as `1/(p(1−p))` — ~250× larger in the deep wing than ATM.

What the parabola does to economics:

| price | taker fee c/ct | fee as bps of capital at risk | breakeven edge |
|---|---|---|---|
| 0.1c | 0.007 | **699** | 57.0% of price |
| 5c | 0.333 | 665 | 7.7% |
| 15c | ~0.89 | ~505 | ~6% |
| 50c | 1.750 | 350 | 4.5% |
| 90c | 0.630 | 70 | 1.26% |
| 99.9c | 0.007 | **0.7** | 0.057% |

Three killer implications, each independently fatal to a family of ideas:

1. **The wings are cheaper *per contract* but the mispricing shrinks just as fast.** The
   "moat" a taker must cross (`fee + spread`) falls **4.8× from ATM to the 3–9c wing** — and
   the market's actual pricing error falls with it. Maker-edge / moat **never exceeds 0.64**
   anywhere on the price axis (`findings/kb-feegeo.md` §4). There is no price where the
   error is bigger than the cost of correcting it. This is *the* reason every taker angle
   dies and every edge is maker-only.
2. **Round-tripping costs the fee twice.** Break-even `2·fee + tick` is 4.5c at 50c. Hold-to-
   settlement is not a modelling convenience; it is forced by the schedule.
3. **The fee is `0.07·Var(payoff)`, so it is strictly super-additive under decomposition.**
   Replicating one digital from ladder legs costs **1.0–9.8× the direct fee** plus extra
   spreads; the venue-guaranteed `KXBTC[A,B] ≡ KXBTCD(A) − KXBTCD(B)` identity costs
   **29–256% of the bucket's price** to arbitrage. Every multi-leg / relative-value / no-arb
   structure is dead on fee arithmetic before you even look at prices.

### 1.4 Tick structure

`KXBTC15M` is `tapered_deci_cent`: **1c ticks in 10–90c, 0.1c ticks below 10c and above
90c.** `KXBTCD` hourly is `linear_cent` (1c everywhere) on the same underlying, print, and
fee schedule — a clean natural experiment. The taper creates a real but un-harvestable
**4.8× spread cliff** at exactly 10c and 90c (mean spread 1.04c just inside → 0.21c just
outside) and a "sweet spot" where directional exposure is ~27% cheaper per unit delta at
5–9c / 91–95c — which does **not** exist on the 1c-tick ladder (`findings/kb-feegeo.md` §6,
`findings/kd-boundary.md`). Whole-cent price clustering is a real, drift-robust calibration
artifact but sits **below the fee** (`findings/kd-boundary.md`).

### 1.5 Lifecycle

Measured over 6,432 markets × 16 one-minute candles (`findings/k-lifecycle.md`,
`findings/kalshi-flb-maker.md`):

- **Spread tightens monotonically** into expiry: 1.05c at open (T−14) → 0.10c at close. No
  death-time widening, no liquidity withdrawal.
- **Open interest builds monotonically** 68k → 427k; **volume is U-shaped**; **clip size
  ~triples** into the close (65 → 183 contracts/print); taker-YES flow stays flat 50–52%.
- **Depth *rises* into the final minute** (`findings/kb-ecology.md`), the opposite of a
  market that gets thin when it matters.
- Opening quotes already price the concurrent BTC move (spot coefficient t=0.67 beyond the
  quote); there is no farmable convergence drift and no death panic.

### 1.6 Who is on the other side

The ecology is **disclosed, not inferred** (`findings/kb-ecology.md`, `findings/kc-lip.md`):

- **Exactly one Designated Liquidity Provider (DLP)** on the crypto 15-min family, contract
  listed to terminate **8/31/26** — but this is a program-wide, recurring incentive roll
  date (nearly every non-sports series shares it), Kalshi has already amended/extended LIP
  to Jan-2027 and re-filed on 2026-08-04, and the umbrella program is authorized to Dec 2027.
  The modal 9/1 outcome is **no observable change** (`findings/kd-catalyst.md`).
- The DLP quotes a **one-tick spread 95.8% of the time and never widens**; its pricing is a
  Gaussian TWAP-aware map (`p = Φ(ln(S/K)/(σ_eff·√(τ−52s)))`, k=1.07 vol premium) fit at
  R²>0.99 (`findings/kd-mmmodel.md`).
- KXBTC15M carries **no** liquidity-incentive subsidy; the sibling commodity 15-min series
  (Gold/WTI/Silver) each pay a **$20/market LIP** pot (target 300, DF 0.50).
- **The passive side wins ~+0.187c/contract** aggregate (bootstrap t=5.05, +$17.8M over 70
  days) — but that is the *aggregate* resting side, and it is decaying (H1 +0.31c → H2
  +0.11c). **Takers lose that plus ~1.04c/ct in fees**; Kalshi collects ~$98.8M in taker
  fees on this series over 70 days (~1.04% of traded notional, ~$1.4M/day).
- **The account used for API access has live trading history** (real fills and a
  12,453-contract sell order on record) and access to a `/orders/{id}/queue-position`
  endpoint — meaning the queue assumptions every maker study had to model can now be
  *measured* directly (`findings/kd-api-surface.md`).

---

## 2. THE COMPLETE ANGLE MAP

Every angle tested, grouped by family. Verdict codes: **DEAD** (killed), **ALIVE**
(survives, see §3), **MIXED** (real effect, not tradeable), **DONE** (infrastructure /
calibration deliverable, no P&L claim). Post-verification status noted where an adversarial
pass ran.

### Family A — PREDICTION (can any model beat the quoted mid?)

| # | angle | what was tested | number | verdict | why it dies |
|---|---|---|---|---|---|
| A1 | Trailing-vol taker model | Φ(moneyness/σ√τ_eff), walk-forward, fit on train | market Brier 0.185 beats model at every τ; policy **−0.8 to −2.7c/ct net** OOS, all margins | **DEAD** | market is calibrated; +0.5c gross max vs 1.75c fee (`kalshi-backtest.md`) |
| A2 | Machine learning | 8 model families, 118 features, 6 embargoed folds, 4,287 OOS markets | best model **+0.00019 nats** over mid (t=0.56); 7/8 worse; MDE ≈1.45c **< 1.75c fee** | **DEAD** | features over-fit; residual GBM lands 2.5σ *below* a random-feature null (`kb-ml.md`) |
| A3 | Congealing / terminal-minute | exact averaging-aware `E[settle]` model at 1s resolution | market Brier strictly lower at every τ; honest taker **+0.13c/ct, t=0.97** | **DEAD** | market fully prices the locked partial average; the "+2–4c edge" was pure fill-timing look-ahead (`terminal-minute` study, `kc-endgame.md`) |
| A4 | Conditional calibration | Brier by vol/session/volume/moneyness/momentum regime, FDR + split-half | calibrated in every clean regime (2/246 FDR cells); only defect = shrink-to-50 tilt (slope 1.074, t=4.0) | **MIXED** | the tilt is the known favorite-longshot bias; taker version +1.72c/ct (t=2.06) at τ=10 but decays to ~0 by τ=5 and is dominated by the maker version (`k-condcalib.md`; **verified MIXED/WEAKENED**) |
| A5 | Own-microstructure signals | autocorrelation, order-book imbalance, impulse response, effective spread | mean-reversion real at 6s (t=−8.6), vanishes at 1min; OB imbalance predicts next 6s (t=7.3) but half-life <6s on 10-contract stubs | **DEAD** | best decile long-short +0.85c gross vs 0.79c spread + 1.75c fee = **−2.8c net** (`kb-micro.md`) |
| A6 | Seconds-scale stale quote | Kalshi 5s book vs Bybit 1s, lead-lag + event study | cross-corr peaks at lag 0 (0.36); post-move catch-up **0.03–0.06c/bp**, sub-spread | **DEAD** | quotes reprice contemporaneously; no positive-lag structure to pick off (`k-stalequote.md`) |
| A7 | DLP model reverse-engineering | fit the maker's quote curve | Gaussian TWAP-aware, R²>0.99, one known blind cell (the dying flagship) | **DONE**/DEAD | delivered as a fair-value baseline; no new edge (`kd-mmmodel.md`) |

**Family A verdict: the mid is efficient.** No realized-vol model, no ML, no
own-microstructure signal, and no averaging-aware terminal model beats the quoted mid out of
sample after fees. The market's Brier (0.185 at 10 min) is a hard ceiling.

### Family B — MAKER / FLOW (harvest the favorite-longshot bias)

| # | angle | what was tested | number | verdict | why it dies / lived |
|---|---|---|---|---|---|
| B1 | **FLB maker ladder (the flagship)** | rest asks at 11–17c both sides, cancel T−6, honest cross-through fills, 953-market sample | **+3.01c/ct on 54M contracts, market-clustered t≈2.0**; +$64–90/market | **was ALIVE → now DEAD** | see B2/B3: does not replicate on the full corpus and has decayed to baseline |
| B2 | Exhaustive maker grid | 2,048 side×band×start×cancel cells on the **full 6,431-market corpus**, identical honest fills | **0/2,048 cells positive-significant**; 65.7% significantly negative; flagship replicates to **−$0.24/mkt (t=−0.01)** | **DEAD** | the +$90/t=2.0 was a ~2σ sampling fluke on 1/6.7 of the data; per-market P&L std $1,544 from crossing catastrophes (`k-makergrid.md`) |
| B3 | Decay / catalyst analysis | full-life FLB curve back to inception (2025-12-10, n=19,354) | **no significant time trend (−0.005c/day, t=−0.64)**; Jun–Jul peak +2.21c, Feb–May baseline +0.55c, Aug +0.44c | **DEAD** | the "real edge that decayed" was a window artifact anchored on a local peak; honest picture is "small, noisy, ~+0.5c baseline that had a good two months" — below queue reality (`DECAY-VERIFIED.md`, `kd-catalyst.md`) |
| B4 | Live shadow ladder | forward paper-trade of the exact flagship policy, measured queue | **−$36 to −$219/market over 76–92 markets**, fill-win 18–21% vs 10.4% modelled | **DEAD (live)** | real queue + amend-loses-priority rule make it worse than backtest; the counterparty out-quotes you (`kalshi-fine-rec.md`, `kd-api-surface.md`) |
| B5 | Order-flow toxicity overlay | tape triggers (large prints, cumulative volume) to time cancels | best trigger +$6.9–12.6/mkt vs a plain **T−8 time cutoff at +$16.9/mkt** at matched participation | **DEAD** | no tape overlay beats a fixed time cutoff; direction is fully impounded in price (`flow-informed` study) |
| B6 | Cancel-on-spot overlay | cancel threatened side on adverse BTC move, latency 0–5s | negative in all 60 cells even at 0 latency; latency dimension flat (<$5/mkt) | **DEAD** | winning fills carry no prior spot signature (~5/6 of the move is *after* the fill); it's anticipation, not latency (`cancel-overlay.md`) |
| B7 | Symmetric two-sided MM | quote both sides at touch±k, honest cross-through | **−1.0 to −2.7c/ct in all 24 cells** (t=−21 to −44) | **DEAD** | +0.45c half-spread swamped 3–5× by adverse selection; ceiling of a never-run-over maker is +0.3c, physically unreachable (`k-mm.md`) |
| B8 | Counterparty / ecology | who wins, MM withdrawal, spread information | passive +0.187c/ct (decaying); no MM withdrawal to trade against; spread carries no info | **DEAD** | the counterparty is a permanently-present subsidised DLP; nothing behavioural survives proper weighting (`kb-ecology.md`) |
| B9 | LIP subsidy (siblings) | get *paid* to make markets on Gold/WTI/Silver 15M ($20/mkt) | LIP **+2c/ct** (measured) − **6.68c/ct adverse selection** = **−4.7c/ct net**; even sole-LP ceiling 6.67c < 6.68c AS | **DEAD** | subsidy is deliberately calibrated below the cost of the flow; AS is whole-window trend, not dodgeable by cancel (`kc-lip.md`) |
| B10 | DR-AS cancel trigger | `s²·√V` order-flow toxicity family as cancel rule | 0/48 cells survive BH; best −$8/mkt | **DEAD** | detectable (t≈5) but not tradeable; DLP pins one-tick spread so there's no AS-spread signal (`kc-dras.md`) |
| B11 | Surprise-vs-drift filter | does FLB edge depend on *how* price reached 11–17c? | not robust to lookback; isolates a tiny toxic sliver | **DEAD** | not a deployable free filter (`kc-surprise-drift.md`) |

**Family B verdict: the maker favorite-longshot bias is REAL but not harvestable by an
outsider.** It existed at ~+2c/ct for eight weeks, but (a) the full-corpus grid shows zero
significant cells, (b) it has no time trend over the full life and is back at a ~+0.5c
baseline, (c) the +0.5c baseline does not survive the measured queue (the DLP is ahead of
you and repricing forfeits priority), and (d) it lives inside its own fee+spread moat
(edge/moat = 0.64, an equilibrium, not an anomaly). The passive side wins in aggregate
because it *is* the subsidised DLP plus fast re-quoters, not because a polling retail maker
can capture it.

### Family C — SETTLEMENT MECHANICS & INDEX

| # | angle | what was tested | number | verdict | why |
|---|---|---|---|---|---|
| C1 | Settlement basis reverse-engineering | reconstruct BRTI from constituents, find the window | differenced basis **0.742 bps**, 60s window centred ~32s pre-expiry, constituent leads by ~1–2s | **DONE** | calibration substrate; 97.84% outcome accuracy from a 60s offshore average (`k-basis.md`) |
| C2 | **BRTI-feed final-30s pickoff** | licensed 1s BRTI → lift stale resting orders in final ≤30s | **+1.09c/ct net, event-clustered t=2.98**, 127/128 firing markets positive, both halves significant | **ALIVE** | the feed forecasts settlement to 0.17 bps @10s / 0.07 bps @5s vs a 0.71 bps public-proxy plateau; **verified CONFIRMED** (`k-brti-edge.md`, `k-verify-index-construction.md`) — see §3 |
| C3 | BRTI forward recorder | capture the exact settlement feed live | reproduces official value to **0.0006 bps** | **DONE** | removes the 0.74 bps proxy error and the 2% ATM label-noise floor for forward data (`kc-brti-recorder.md`) |
| C4 | Settlement-window manipulation | is BTC anomalous in the 60s window? does flow lead the residual? | window is the **quietest** minute (16–25% less range); no near-ATM concentration; pre-window flow has **zero** predictive power (t=0.43) | **DEAD** (as anomaly) | the settlement window is not exploitable; MM hedging *cannot* exist ($788M delta per $1M at T−60s). **Defensive finding: never rest/lift near 50c in the final 60s off a proxy** — 11.1pp fair-value error (`kb-settlewin.md`) |

### Family D — CROSS-MARKET RELATIVE VALUE

| # | angle | what was tested | number | verdict | why |
|---|---|---|---|---|---|
| D1 | Term structure (15m vs hourly) | implied vol from ladder curves, same-expiry gap, VRP | same-expiry gap +0.13pp (no arb); both series carry a common VRP (implied/realized 1.08–2.17) | **DEAD** | one common variance risk premium, not a relative mispricing; taker net −0.19 to −1.0c (`k-termstruct.md`) |
| D2 | Options-implied (Deribit) | Breeden-Litzenberger digitals vs Kalshi mids | Kalshi vol = **0.643× Deribit** (t=−16.5, split-half stable); residual gap ~2.5c inside 2c fee | **DEAD** | a stable VRP regime constant is not arbitrageable; raw +6c gap is a pure vol-level artifact (`k-optrv.md`, `dvol-vrp.md`) |
| D3 | Cross-sectional / joint CDF | is deviation from a joint risk-neutral fit predictive? rich/cheap map? | joint fit is a *worse* forecaster than the raw quotes (Brier 0.0944 vs 0.0918); deviation unpredictive (t=−0.09); −2.3 to −2.7c in all 12 cells | **MIXED** | two genuine riskless arbs exist but total **$0.3–2.5k/mo** vs a real-time dual-book build; portfolio is serially independent (117 effective bets/day, quarter-Kelly $37k) (`kb-xsec.md`) |
| D4 | Cross-asset RV (ETH/SOL/etc.) | implied vs realized vol ratios across five 15M series | implied ratios inside realized day-to-day dispersion → no relative-vol trade; joint tail 46,861× excess | **DEAD** | no relative-vol edge; the five-coin book is one trade in the tail (`kb-xsec.md`, `eth-vrp.md`) |

### Family E — INTERNAL NO-ARB & STRUCTURES

| # | angle | what was tested | number | verdict | why |
|---|---|---|---|---|---|
| E1 | Ladder monotonicity | crossable YES(K1)+NO(K2) locks on KXBTCD | 13 net-positive of 87,625 event-min curves (1.5e-4), max +1.18c; **0 crossings in 1,510 live book sweeps** | **DEAD** | the phantom snapshot crossings are 1-min candle-close timing artifacts that never coexist in the real book; **verified CONFIRMED** (`ladder-noarb`, `k-structures.md`, `k-verify-combos-structures.md`) |
| E2 | Bucket↔ladder identity | `KXBTC[A,B] ≡ KXBTCD(A) − KXBTCD(B)` quote arb | settlement identity exact; 0.48% of 41,708 with a crossing, 199/202 at zero staleness | **DEAD** | fee is super-additive: 3-leg cost is 29–256% of the bucket price (`kb-feegeo.md`, `kb-xsec.md`) |
| E3 | Combos / parlays | crypto binaries ARE eligible parlay legs (KXMVECROSSCATEGORY) | combined markets have volume/OI = 0, empty books | **DEAD** (capacity) | novel structural finding, no resting combo liquidity anywhere (`k-structures.md`) |

### Family F — MICROSTRUCTURE & VENUE SEAMS

| # | angle | what was tested | number | verdict | why |
|---|---|---|---|---|---|
| F1 | Data-channel latency (WS vs REST) | which channel is fastest, CDN staleness | WS beats REST by median **27ms (worth 0c)**; the `/markets` summary object is **10s+ stale** (median 5.8–12.8s old, 1–3c off) | **DEAD** | no channel seam is an edge. **Practice change: never read a quote from `/markets` or `/markets/{ticker}`** (`kb-feedrace.md`) |
| F2 | Fee geometry attack | can the wings / multi-leg / tick taper rescue a taker? | moat/mispricing ratio ≤0.64 everywhere; net negative in 28/30 price buckets over 9.5e9 contracts; 0/48 model cells + 0/50 fav-grid cells survive BH | **DEAD** | the mispricing shrinks as fast as the fee; multi-leg is strictly more expensive (`kb-feegeo.md`) |
| F3 | Boundary effects | tick taper cliff, round-number strikes, settlement ties | spread cliff is mechanical (tick rule); whole-cent clustering real but sub-fee; tie rule never fires | **DEAD** | all three detectable, none tradeable (`kd-boundary.md`) |

### Family G — CORPUS & INFRASTRUCTURE (deliverables, no P&L)

- `k-corpus.md` — exhaustive KXBTC15M corpus (6,534 markets, 127.4M prints, 100% coverage,
  tape reconciles to venue volume exactly on 6,431/6,431 markets). **DONE.**
- `k-ladders.md` — KXBTCD/KXBTC hourly-ladder corpus (584k markets, 1,593 expiries) + full
  BTC-series census (13,389 series → 3 intraday-relevant). **DONE.**
- `k-basis.md` — 6.05M-row 1-second BTC corpus + settlement calibration. **DONE.**
- `kb-literature.md` — external research sweep; **discovered the `/historical/*` tier**
  (full corpus to inception 2025-12-10, ~23,900 markets / 257 days, vs 6,534/70 on disk).
  GWU CER 2026-001 independently confirms the FLB sign on 313,972 disjoint contracts. **DONE.**
- `kd-api-surface.md` — full API inventory; **fee formula empirically confirmed**; account
  has live balance and a queue-position endpoint; crypto shard migration flagged. **DONE.**
- `kalshi-fine-rec.md` / `kc-brti-recorder.md` — live forward recorders. **DONE.**

---

## 3. WHAT SURVIVES

After ~40 angles and three adversarial verifications, **one** positive-expectancy edge
remains, and it is heavily gated.

### 3.1 THE ONE SURVIVOR — BRTI-feed final-30-seconds stale-quote pickoff

**Source:** `findings/k-brti-edge.md`, adversarially **CONFIRMED** in
`findings/k-verify-index-construction.md` (reproduced from raw data to the digit: +1.10c/ct
t=3.35 independent, 131/131 firing markets positive, outcome-shuffle null p<0.002).

**The mechanism.** A subscriber to the *licensed* real-time CF Benchmarks BRTI feed can
compute a martingale forecast of the 60-second settlement average that is far sharper than
any public proxy: **0.17 bps error at 10s to close, 0.07 bps at 5s**, versus a public-proxy
plateau of **0.71 bps** — and that plateau sits exactly where near-ATM pickoffs live. In the
final ~30 seconds, some resting Kalshi orders are stale relative to what the feed already
knows the settlement will be; lifting them (taker, but the fee is small because these fires
are off-ATM and the edge is large relative to it) is profitable.

**Corrected economics.**
- **+1.09c/contract net of fee** at ≤30s to close, event-clustered **t=2.98**, n=479
  markets. Both split-halves significant; all three time-thirds positive; dropping the top-5
  markets still leaves the edge at t=4.75 (broad-based, not tail-driven).
- Decays with reaction latency: +0.91c/ct at 1s, **→ ~0 by 5s latency**. This is a
  **sub-2-second race**.
- The public-proxy version does **not** replicate (−0.43c/ct, t=−0.18) — the paid feed is
  load-bearing, not incidental.

**Capacity.** ~$11–28k/month at *optimistic* capture — but this is an **upper bound × a
guessed 10–25% capture fraction**, and it is the one soft number the study itself flags. The
final-30s flow is already contested by informed takers; if incumbent feed-subscribers
already arb it, realistic capture could collapse toward zero.

**Execution requirements (all gates, not niceties):**
1. A **licensed CF Benchmarks BRTI real-time feed** — the license and ToS are *unverified*.
   This is the primary deployment gate; it may be legally or commercially unavailable to a
   solo operator.
2. **Sub-2-second end-to-end latency** (feed → decision → order at the exchange). Not HFT
   co-location, but a low-latency VM and a tight order path.
3. A **live shadow-taker** to measure real race outcomes (do the stale asks survive the
   ~0.9s to arrival?) — the capture assumption is the biggest unknown.

**Decay risk.** Moderate-to-high. It is a latency race on public order flow; more feed
subscribers competing for the same stale orders erodes it directly. The losing counterparty
is confirmed live and bleeding (the kalshi-fine shadow maker is the mirror image of this
taker), so the edge exists *today* — but it is precisely the kind of edge that gets competed
away as others acquire the feed.

**Honest confidence:** the *research* is high-confidence (independently reproduced,
null-tested, no look-ahead). The *deployability* is low-confidence: it hinges on a feed
license we have not confirmed and a capture fraction we have only bounded from above.

### 3.2 WHAT WAS ALIVE AND IS NOW DEAD — the maker FLB flagship

The flagship (`kalshi-flb-maker.md`, +3.01c/ct, t≈2.0) was the campaign's one prior ALIVE.
It is **retracted**. Three independent lines kill it:

- **Full-corpus grid** (`k-makergrid.md`): 0/2,048 cells positive-significant; the flagship
  policy replicates to −$0.24/mkt (t=−0.01). The original +$90/t=2.0 was a ~2σ fluke on
  1/6.7 of the data.
- **Full-life trend** (`kd-catalyst.md`, `DECAY-VERIFIED.md`): no significant time trend
  over 19,354 markets; the "edge" is a ~+0.5c baseline that peaked in Jun–Jul and is back at
  baseline. +0.5c does not survive the queue.
- **Live shadow** (`kalshi-fine-rec.md`): −$36 to −$219/market, fill-win ~2× the modelled
  rate — the real queue (you rest behind the DLP; repricing forfeits priority) is the killer.

The bias itself is real (it appears in GWU CER 2026-001 on 313,972 disjoint contracts). It
is simply not capturable by an outsider who cannot hold DLP-grade queue priority.

### 3.3 The weakened residual — FLB taker tilt

`k-condcalib.md`'s +1.72c/ct taker version of the FLB tilt (τ=10, t=2.06) is real against a
calibrated null (p=0.0002) but **verified WEAKENED**: bootstrap CI [+0.07, +3.31] (lower
bound ~0), significance collapses to t=0.88 when July is dropped, and — decisively — as a
taker you pay the spread+fee to the very maker earning the +3c, so it is **strictly
dominated and not an independent edge**. Not deployable.

**Everything else in Section 2 is DEAD or a no-P&L deliverable.**

---

## 4. WHY IT IS HARD (the structural reasons)

Four reinforcing walls. Any one would be a serious obstacle; together they explain why 39 of
40 angles die.

1. **The fee is a parabola that tracks the mispricing.** The taker fee is `0.07·Var(payoff)`
   — largest exactly where the market is most uncertain (ATM) and smallest where outcomes are
   near-certain (deep wings). The market's *pricing error* has the same shape. The moat
   (`fee + spread`) never falls below 0.64× the error anywhere on the price axis
   (`kb-feegeo.md`). There is no corner of the board where you can cross the spread, pay the
   fee, and keep a profit. This forces every edge to be **maker-only** — and the maker seat
   is taken.

2. **The maker seat is occupied and structurally protected.** One subsidised DLP quotes a
   one-tick spread ~96% of the time and never withdraws. Kalshi's **amend rule forfeits
   queue priority on any price change or size increase** (`kd-api-surface.md`), so an
   outsider who reprices to follow the mid always drops behind. You rest *behind* the DLP,
   get filled *only* when the book crosses through you (i.e. when you are adversely
   selected), and cannot re-queue without losing your place. The live shadow (−$73/mkt) is
   the exact mechanical signature of this.

3. **Adverse selection is fundamental, not an endgame accident.** The 60-second averaging
   makes the outcome progressively readable (83.7% at 5 min → 97.8% at 20s). A resting quote
   is *always* left holding the side the market moved away from. On KXBTC15M the toxicity is
   endgame-concentrated (the last 4 min flip the sign to −8.4c/ct); on the LIP siblings it is
   a whole-window trend (−6.7c/ct, un-dodgeable by cancel). Either way, the passive edge and
   the adverse selection are two sides of one coin, and the coin nets to ~0 for anyone
   without a real-time index feed to know *which* side is about to win.

4. **The counterparties are faster and better-informed at exactly the moment it matters.**
   The market is well-calibrated *because* this flow keeps the mid honest. Direction is fully
   impounded in price (`flow-informed`, `kb-ml`); the mid beats every model; ML lands below a
   random-feature null. The only informational advantage that exists is the licensed BRTI
   feed in the final seconds (§3.1) — and that is a race, not a structural moat.

**What would have to change for an outsider edge to exist:** either the fee has to fall
(shrinking the moat faster than the mispricing), or the maker seat has to open (the DLP
withdraws or a maker rebate arrives), or a data asymmetry has to appear that an outsider can
access cheaply. Section 5 enumerates these precisely.

---

## 5. WHAT WOULD CHANGE THE ANSWER

### 5.1 Venue / fee / tick changes that reopen a dead angle

| change | what it reopens | monitor via |
|---|---|---|
| **Maker fee introduced on KXBTC15M** (already live on KXBTCMAX125/150 as `quadratic_with_maker_fees`) | would *kill* the FLB maker edge outright — the canary to watch even though the edge is already dead | `/series/fee_changes?series_ticker=KXBTC15M`; watch KXBTCMAX150 as leading indicator |
| **Taker fee multiplier cut, or tick taper extended into 10–90c** | shrinks the `fee+spread` moat at 11–17c from 1.83c toward ~0.8c; could flip the buy-the-favorite near-miss cell (`kb-feegeo.md` §9a: +1.68c/ct, t=3.06, but 0/50 survive BH today) to a real edge | `/series/{s}` `fee_multiplier` and `price_level_structure` |
| **DLP contract lapses (8/31/26 or later)** and is *not* renewed | opens the maker seat; the FLB baseline (~+0.5c) might become capturable if the spread widens and queue priority is available | `/incentive_programs`; Provider Count in the LP table. **Base rate is renewal** (`kd-catalyst.md`) — low probability |
| **Crypto migrates to `exchange_index: 2` shard** (changelog dated 2026-08-24) | collateral siloes per shard; breaks any offset against non-crypto legs (crypto-vs-crypto arbs survive) | `/exchange/status`, `exchange_index` on live markets |
| **A liquidity-incentive subsidy arrives on KXBTC15M** (siblings already pay $20/mkt) | would still likely be below AS (the sibling LIP nets −4.7c/ct) — but worth re-measuring | `/incentive_programs` census |

### 5.2 Data accrual that would sharpen or reopen a verdict

1. **Acquire/confirm the licensed BRTI feed** — this is the single highest-value action; it
   is the deployment gate for the only surviving edge (§3.1) and it removes the 0.74 bps
   proxy error from every other test.
2. **Use the `/orders/{id}/queue-position` endpoint** (`kd-api-surface.md`) — replace every
   modelled queue assumption (opt/pro-rata/pess, D=1,700) with a *measured* preceding-size
   series. This directly settles whether any maker variant is capturable.
3. **Ingest the `/historical/*` tier** (`kb-literature.md`) — the corpus extends to
   2025-12-10 (~23,900 markets / 257 days, 3.7× more data). Every marginal effect (the FLB
   trend, the calibration tilt, the wing cells) gets a real out-of-sample decade of quarter
   hours. This is a URL change to `k_corpus.py`.
4. **Accrue overlapping fine-book + BRTI-feed days** — the sub-5s and inside-final-60s tests
   are currently underpowered (one clean overlap day); ~8+ days would power them.
5. **Finish the Kraken USD tick pull** — the only USD tick source; would separate "Bybit
   leads by 2s" from "BRTI lags all trade tapes" and tighten the differenced basis
   (`k-basis.md`).

### 5.3 Leading indicators to monitor (weekly)

- `/series/fee_changes?series_ticker=KXBTC15M` — a maker fee is the campaign-ending event.
- KXBTCMAX150 `fee_type` — the venue's own canary for maker fees on crypto.
- `/incentive_programs` — DLP Provider Count and termination dates.
- `price_level_structure` on KXBTC15M — a tick-taper change reshapes the moat.
- `/exchange/status` — the crypto shard migration.
- **Re-pull the corpus weekly** — live retention is a hard rolling ~68 days (~96 markets/day
  age out of the *live* tier); the historical tier backstops it but should be captured too.

---

## 6. CONFIDENCE AND LIMITS

### 6.1 What we are confident about (high)

- **The market is efficient and well-calibrated.** OOS Brier 0.185 at 10 min; the mid beats
  every model (vol, ML, congealing, joint-CDF) at every horizon; ML lands *below* a
  random-feature null. This is established across 6,431 markets, 127.4M prints, 8 model
  families, and multiple independent methods. n and clustering are correct throughout
  (markets are the cluster unit, event-clustered t-stats, split-half or walk-forward on
  every claimed effect).
- **The fee formula and maker=0.** Now empirically confirmed from a real fill
  (`kd-api-surface.md`), no longer inferred.
- **The settlement mechanic.** 60-second BRTI average, reproduced to 0.0006 bps; window
  location and lead-lag confirmed by multiple methods.
- **The two internal no-arb families are clean** (verified: 0 crossings in live books).
- **The BRTI-feed pickoff is a real information edge** (independently reproduced, null-tested).

### 6.2 What we are honestly uncertain about

- **The capacity of the one surviving edge.** $11–28k/mo is an upper bound × a *guessed*
  10–25% capture. Real capture depends on winning a sub-2s race against incumbent feed
  subscribers, which we have not measured live. Could be materially less, even ~0.
- **The BRTI feed license/ToS** — unverified. The edge may be legally/commercially out of
  reach for a solo operator. This is the binding gate.
- **Break-vs-trend on the FLB decay** — 10 weeks (live tier) is a short panel; the full-life
  extension (`kd-catalyst.md`) resolves the *trend* question (there is none) but the shadow
  ladder's live losses are the decisive evidence, and those are n≈90/day, weeks not months.

### 6.3 The depth-data gap (the recurring caveat)

Almost every maker economics number leans on **displayed depth**, and the historical corpus
has **quotes, not size**. The original flagship depth input was **3 hours of one day** (7
markets, D≈1,700). The live recorder (`data/kalshi-fine/`) now accrues real full-depth books
(11,615 snapshots, 78 markets as of the last read) and shows depth 1.3–2.3× the flagship
assumption and *rising* into expiry — which makes maker economics *worse*, not better. The
`/orders/queue-position` endpoint (unused so far) is the clean fix. Until depth and queue
position are measured over weeks, every maker $/month figure is an estimate with a wide band;
fortunately the maker verdict is DEAD by multiple depth-independent arguments (the moat, the
full-corpus grid, the live shadow), so the gap does not rescue anything.

### 6.4 What we could NOT test, and why

- **Inside the final 60 seconds from disk.** The Bybit proxy archive ends where the fine
  books begin (zero overlap), so the seconds that most decide the settlement are only
  resolvable with the forward BRTI recorder (now running) — not on historical disk data
  (`kc-endgame.md`).
- **KXBTC range-bucket quotes.** No intraday KXBTC candle/book history on disk; the
  bucket↔ladder quote arb is bounded by fee arithmetic (hopeless) but not directly measured
  on quotes (`k-structures.md`, `kb-feegeo.md`).
- **Combo/parlay pricing.** No historical combo data exists anywhere (empty books); the
  Fréchet-bound combo arb is capacity-blocked, not tested (`k-structures.md`).
- **Sibling 15M series (ETH/SOL/etc.) as out-of-sample replication.** The structural results
  (tick sweet spot, minimum-tick overpricing, direction-DEAD) should replicate there; not
  yet pulled (`kb-feegeo.md`, `flow-informed`).
- **Options-realized calibration forward.** The Deribit vol-ratio (0.643) is a snapshot of
  27 events; a forward accrual would confirm it is a stable regime vs a window artifact
  (`k-optrv.md`).

### 6.5 Single-regime caveats

Everything is **one underlying (BTC), one venue (Kalshi), one ~10-week live window
(Jun–Aug 2026), one vol regime** (BTC $58k–$79k, trending up ~36%). Every deep-wing result
is reported drift-neutral to guard against the uptrend. The historical tier (to 2025-12-10)
would add a genuine second regime; it has not yet been ingested. The GWU CER 2026-001 paper
provides the one true out-of-sample confirmation we have (favorite-longshot sign on 313,972
disjoint contracts, Crypto the largest of eight category coefficients) — and it agrees.

---

## APPENDIX — study index

Prediction: `kalshi-backtest.md`, `kb-ml.md`, `k-condcalib.md`, `kc-endgame.md`,
`kb-micro.md`, `k-stalequote.md`, `kd-mmmodel.md` (+ `terminal-minute`/`k_congeal` study).
Maker/flow: `kalshi-flb-maker.md`, `k-makergrid.md`, `DECAY-VERIFIED.md`, `kd-catalyst.md`,
`kalshi-fine-rec.md`, `cancel-overlay.md`, `k-mm.md`, `kb-ecology.md`, `kc-lip.md`,
`kc-dras.md`, `kc-surprise-drift.md` (+ `flow-informed`/`spread-mm` studies).
Settlement/index: `k-basis.md`, `k-brti-edge.md`, `kc-brti-recorder.md`, `kb-settlewin.md`.
Cross-market RV: `k-termstruct.md`, `k-optrv.md`, `kb-xsec.md`, `dvol-vrp.md`, `eth-vrp.md`.
No-arb/structures: `k-structures.md`, `ladder-noarb`.
Microstructure/venue: `kb-feedrace.md`, `kb-feegeo.md`, `kd-boundary.md`, `k-lifecycle.md`.
Corpus/infra/recon: `k-corpus.md`, `k-ladders.md`, `kb-literature.md`, `kd-api-surface.md`,
`venue-recon.md`.
Verifications: `k-verify-index-construction.md` (ALIVE confirmed),
`k-verify-calibration-regimes.md` (MIXED/weakened), `k-verify-combos-structures.md` (DEAD).

**BOTTOM LINE:** One edge survives, and it is a licensed-feed latency race, not an
outsider's mispricing trade. The KXBTC15M market is, for a solo operator without the BRTI
feed and DLP-grade queue priority, **efficiently priced and fee-walled — a rigorous DEAD.**

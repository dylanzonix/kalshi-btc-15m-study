# kb-literature — external research sweep: academic, practitioner, venue-official, competitor

**Date:** 2026-08-24. **Study type:** literature/recon + six live API verification probes.
**Code:** `research/kb_literature.py` (READ-ONLY; imports the GET-only
`research/kalshi_client.py`, 0.35 s spacing, aborts if either live recorder's
heartbeat goes stale — both stayed fresh throughout; ~90 signed GETs total).
**Reports:** `reports/kb_literature.csv` (64 claims, tagged),
`reports/kb_literature_probe{,2,3,6}.json.gz` + `probe{4,5}.json` (raw probe
responses; `probe3.json.gz` carries 9,000 historical KXBTC15M settlement records
back to 2026-03-20 as a by-product — usable immediately).

No P&L claim is made here. The deliverable is a tagged inventory of mechanisms and
a set of testable hypotheses. **Three of the probes overturn documented assumptions
in our own corpus README and findings**; those are stated first because everything
else is downstream of them.

---

## 0. THE THREE THINGS THAT CHANGE THE CAMPAIGN

### 0.1 The 68-day retention wall is not a wall — the full corpus goes back to series inception (2025-12-10), 3.7× more markets

`data/kalshi_corpus/README.md` §2 states: *"Retention is a hard rolling window of
~68-69 days. A market that ages out returns HTTP 404 on `/markets/{ticker}`,
`/markets/trades` **and** `/candlesticks`… Anything not captured here is gone for
good."* That is true of the **live** endpoints and false of the exchange.

Kalshi partitions data into a live tier and a **historical tier**
(`docs.kalshi.com/getting_started/historical_data`; split introduced 2026-02-19).
Probed directly (`reports/kb_literature_probe5.json`), on
`KXBTC15M-26MAR201100-00` (closed 2026-03-20, five months old, *far* past the wall):

| endpoint | result |
|---|---|
| `GET /markets/KXBTC15M-26MAR201100-00` | **HTTP 404** (the documented wall) |
| `GET /markets/trades?ticker=…` | **0 trades** (the documented wall) |
| `GET /historical/markets/KXBTC15M-26MAR201100-00` | **200** — full market object |
| `GET /historical/markets/{t}/candlesticks?period_interval=1&start_ts&end_ts` | **200 — 15 one-minute candles with `yes_bid`/`yes_ask` OHLC** |
| `GET /historical/trades?ticker=…` | **200 — tick tape**, `count_fp`, `taker_side`, `taker_book_side`, `trade_id` |

Schemas are identical to the live tier (`volume_fp`, `floor_strike`,
`expiration_value`, `price_ranges`, `open_interest_fp`, …), so the existing
`k_corpus.py normalize` path should ingest them with only a URL change.
`GET /historical/cutoff` returns the boundary: `market_settled_ts =
2026-06-24T00:00:00Z` (four separate cutoffs for markets/trades/orders/positions).
Note `/historical/markets/{t}/candlesticks` **requires** `start_ts`+`end_ts`
(400 without them), unlike the live path, and the live
`/series/{s}/markets/{t}/candlesticks` shape 404s on the historical tier.

**Depth, measured by exhausting the cursor** (`probe3` + follow-up walk):

| tier | span | markets |
|---|---|---|
| live (`/markets`) | 2026-06-24 → 2026-08-24 | ~5,800 |
| historical (`/historical/markets`) | **2025-12-10T22:00Z → 2026-06-23T23:45Z** | **18,062** (cursor exhausted — this is series inception) |
| **total available** | **2025-12-10 → 2026-08-24 (~257 days)** | **≈ 23,900** |
| corpus today | 2026-06-16 → 2026-08-24 (70 days) | 6,534 |

`GET /historical/markets?series_ticker=KXBTCD` also returns 200 (page 1 covers
2026-06-23 17:00→23:00, 1,000 rows), so the hourly ladders extend too — at
~4,400 markets/day that is a >1M-market pull, but the *settlement* records alone
(one page per 6 hours) are cheap.

Caveat that must be carried: **the series was much thinner early.** The March-20
market printed `volume_fp = 149,862` against a June–August median of ~1.4M and a
current median of **$2.40M** (probe6). Any pooled result across the full panel must
be split by volume regime; the early period is a genuinely different market, which
is itself the point (see §0.1 hypotheses below).

*Note:* `min_close_ts` / `max_close_ts` are silently ignored by
`/historical/markets` (probe2/probe4 returned identical newest-first pages for
four different values). Paginate by cursor only, or the pull will be wrong in a way
that looks fine — the same class of trap as the `/markets` truncation documented in
corpus README §II.5.2.

### 0.2 The exact BRTI settlement tape is free on our own API key — the 0.74 bps proxy error is removable

`findings/k-basis.md` builds a 6M-second BTC corpus from Bybit/Kraken/Coinbase/
Bitstamp because *"BRTI history is not free (api.cfbenchmarks.com does not answer
from this box)"*, and lands at σ_d = 0.74 bps with a 2.16 % label-noise floor.

Kalshi proxies CF Benchmarks. Verified working with our existing key:

```
GET /trade-api/v2/cfbenchmarks/values?id=BRTI  -> 200
{"data":{"serverTime":"2026-08-24T03:33:38.770Z","payload":[
  {"value":"77493.21","time":1787538819000},
  {"value":"77497.05","time":1787538820000}, … ]}}
```

That is the **one-second BRTI print series itself** — the exact quantity KXBTC15M
settles on — returned as a rolling window, at 50 read-tokens/request (4 req/s at
Basic tier, per `docs.kalshi.com/cfbenchmarks/rest-passthrough`).

There is also a **WebSocket channel `cfbenchmarks_value`**
(`docs.kalshi.com/websockets/cfbenchmarks-value`), ~1 msg/s per index, subscribe by
`index_ids: ["BRTI"]` or `["all"]`. Each message carries:

- `msg.data` — the raw CF Benchmarks tick;
- `msg.avg_60s_data` — the **trailing 60-second average**, `[t−60s, t)`, with
  `window_size`, `window_start_ts_ms`, `window_end_ts_exclusive`;
- `msg.last_60s_windowed_average_15min` — **present only during the final minute
  before a quarter-hour close** (`:00 :15 :30 :45`), i.e. the *partial* KXBTC15M
  settlement average as it accumulates, with the count of prints so far.

This is the mechanical explanation for `k-basis.md` §9 and for the flagship's
endgame bleed: the settlement average is **published live, field-labelled, to every
API key**, so any taker in the last 60 seconds knows the settlement value to within
the remaining seconds' variance. Our studies inferred that curve from a Bybit proxy
at 4.2 bps basis; the actual participants read it exactly.

`GET /cfbenchmarks/history/values` exists but **400s on every parameter guess
tried** (`id`+`timespan`+`timestamp` in ISO and epoch forms, `id` alone). CF
Benchmarks' own doc says the caller must be entitled to `STREAM_HISTORICAL_VALUES`.
Open item — if it opens, the entire 257-day panel gets exact labels and an exact
underlying; if it does not, a forward recorder on the WS channel builds the same
thing going forward at 1 Hz.

### 0.3 KXBTC15M carries no liquidity incentive — but three structurally identical 15-minute siblings do

`GET /incentive_programs?status=active` (3,130 active programs scanned across 4
pages, 251 distinct series):

- **crypto series: zero.** No `KXBTC15M`, `KXBTCD`, `KXETH15M`, `KXSOL15M`… entry.
- **`KXGOLD15M`, `KXWTI15M`, `KXSILVER15M` each carry a `series_lip` liquidity
  program on every 15-minute market**, e.g.

```json
{"incentive_type":"liquidity","incentive_description":"series_lip",
 "market_ticker":"KXGOLD15M-26AUG232345-45",
 "start_date":"2026-08-24T03:30:00Z","end_date":"2026-08-24T03:45:00Z",
 "period_reward":200000,          // centi-cents = $20.00 per 15-min market
 "target_size_fp":"300.00",       // depth needed per side for the snapshot to count
 "discount_factor_bps":5000}      // DF = 0.50 per tick away from the reference price
```

`$20 × 96 markets/day = $1,920/day/series`; across the three commodity series
≈ **$5.8k/day ≈ $175k/month of pot**, split pro-rata by score among all eligible
LPs (designated MMs and Kalshi affiliates are excluded — CFTC filing, §3.2 below).
`KXUSDJPY` and `KXEURUSD` also appear in the active list.

Those three series are the *same instrument class* as the flagship:
`fee_type = quadratic, fee_multiplier = 1` (⇒ **maker fee 0**, same
`ceil(0.07·C·P·(1−P))` taker), `frequency = fifteen_min`,
`price_level_structure = tapered_deci_cent`, running 24/7. What differs is the
settlement source — **Pyth (Gold / WTI / Silver), not CF Benchmarks** — and the
size: median settled volume $109k (GOLD), $33k (SILVER), $30k (WTI) versus
**$2.40M (KXBTC15M)** and $103k (KXETH15M).

So: 20–80× thinner, subsidised to rest, zero maker fee, and never tested by this
campaign.

---

## 1. ACADEMIC — prediction-market efficiency, favorite–longshot bias, calibration

### 1.1 Bürgi, Deng & Whelan (2026), *"Makers and Takers: The Economics of the Kalshi Prediction Market"* (GWU CER WP 2026-001 / UCD)

The single most relevant paper found. 46,282 Kalshi contracts / 12,403 events /
**313,972 contract-prices**, 2021 → April 2025, transaction-level with Kalshi's
**explicit maker/taker flag** (no Lee-Ready classification error).

| finding | number |
|---|---|
| average post-fee return, all contracts | **−20 %** |
| contracts priced ≤ 10 c | lose **> 60 %** of stake |
| contracts priced > 50 c | small, **statistically significant positive** return |
| average return, **Makers** | **−9.64 %** |
| average return, **Takers** | **−31.46 %** (difference rejected at extreme significance) |
| Makers buying ≥ 50 c | **+2.6 %** |
| Makers buying ≤ 10 c | significantly negative on 5 of 6 pre-close days |
| Maker share of contracts, 1–10 c band | 43.5 % (rises monotonically to 56.5 % in 90–99 c) |
| MZ regression slope ψ on price, all | 0.034*** (n=156,986) |
| **ψ, Crypto category** | **0.058*** — the largest of the eight categories (n=8,150)** |
| ψ by year | 0.041 / 0.023 / 0.036 / 0.048 / **0.021*** (2025 — some decay) |
| ψ by volume quintile | 0.045 → 0.032 — **bias survives in the highest-volume quintile** |
| ψ by mean transaction size | largest quintile has the **largest** ψ (0.043) |

**[ALREADY-TESTED — and independently confirmed]** "Buy the favorite ≥ 50 c as a
maker" is *the same trade* as `findings/kalshi-flb-maker.md`'s "sell the longshot at
11–17 c". Two entirely independent datasets (theirs: 300k contracts, all categories,
2021–2025; ours: 54.1M contracts, KXBTC15M, Jun–Aug 2026) agree on sign and rough
magnitude. Their +2.6 % on a ≥50 c contract ≈ +1.3 to +2.6 c/contract; our
+3.0 c/contract at 11–17 c. Our t≈2.0 result is much less lonely than it looked.
Their year-by-year decay (ψ 0.048 → 0.021) is the honest counterweight.

**[TESTABLE-NOW]** Their sample deliberately **excludes** hourly/15-minute crypto
("markets that re-set every hour… we do not analyze these"). Our corpus is exactly
the excluded population. Replicating their Table 4 MZ regression
(profit = α + ψ·price, clustered on event) on the 23,900-market KXBTC15M panel and
on the 292,270-market KXBTCD ladder gives the first estimate of ψ for
sub-hourly crypto — the category with the largest ψ in their cross-section.

**[TESTABLE-NOW]** Their §6 asks why the bias survives and offers three answers:
small volumes, "proper risk aversion" (Samuelson 1963 / Pratt-Zeckhauser 1987 — a
CRRA agent who rejects one such gamble rejects N of them), and lack of information.
The third is a decay clock we can measure: the paper was published Jan/Feb 2026 and
our panel now starts 2025-12-10. **A pre/post-publication break test on ψ in
KXBTC15M is available and was not before.**

**[NOT-APPLICABLE, and a live risk]** The paper's sample stops at April 2025
because *"Kalshi began to charge fees on Makers after April 2025."* Cross-check with
`findings/flb-crossseries.md` (maker fees now on every high-volume non-crypto
series) and with probe1 (`KXBTC15M.fee_type = "quadratic"`, not
`"quadratic_with_maker_fees"`): the crypto binaries are a **surviving pocket of a
fee regime the exchange has already withdrawn elsewhere.** `/series/fee_changes` and
`fee_type` remain the canary; this is the single largest regime risk to the flagship.

### 1.2 Page (2012), *"It ain't over till it's over: Yogi Berra bias on prediction markets"* (Applied Economics 44(1))

InTrade sports: calibration is only mildly biased for most of a contract's life but
**deteriorates sharply in the final minutes**, with the losing side systematically
overpriced. Named precedent for exactly our 11–17 c overpricing.

**[ALREADY-TESTED — with an important sign flip]** In KXBTC15M the endgame runs the
*other* way: `kalshi-flb-maker.md` Result 2 finds the 11–17 c overpricing is
strongest at 5–15 min and **reverses in the last 4 minutes** (fills win 22.5 % vs a
15.3 % quoted base rate, −8.4 c/ct to makers). `k-basis.md` §9 supplies the
mechanism and §0.2 above supplies the delivery channel: a sports endgame reveals no
mechanical information, whereas the BRTI 60-second averaging window reveals the
settlement value on a published feed. **Yogi Berra requires an unobservable
terminal state; KXBTC15M's terminal state is broadcast.**

### 1.3 Other calibration / efficiency work

- Page & Clemen (2013), InTrade: longshots overpriced only >10 days out; **no
  significant deviation close to close**. **[NOT-APPLICABLE]** — every market in
  our universe lives 15 minutes or 1 hour.
- Berg & Rietz (2019), IEM: **no** FLB. Whelan (2024/2026), Betfair/fixed-odds:
  FLB from risk aversion + probability overweighting. Consistent with §1.1's model
  (β = 0.09 overweighting, σ = 0.107 disagreement, θ = 0.6 reproduces Kalshi's
  maker/taker curves; β = 0 does not).
- Diercks, Katz & Wright (2026), *"Kalshi and the Rise of Macro Markets"* (FEDS
  2026-010). Macro contracts are well calibrated; **notes Kalshi "is supported by
  market makers such as Susquehanna."** **[NOT-APPLICABLE]** to BTC 15M pricing,
  but names a counterparty: SIG is the affiliated/designated MM, and designated MMs
  are excluded from the liquidity incentive pool (§0.3, §3.2).
- Clinton & Huang (2025), 2,500 political markets: 78 % directional accuracy on
  Kalshi vs 67 % Polymarket vs 93 % PredictIt; cross-exchange price divergence,
  weak/negative daily autocorrelation, arbitrage peaking in the final two weeks.
  **[NOT-APPLICABLE]** — political, multi-week.
- Angelini, De Angelis & Singleton, *"Informational efficiency and behaviour within
  in-play prediction markets"* (IJF 2022) and the Betfair literature: in-play
  markets show a **reverse** FLB, and mispricing **widens when news is a surprise**
  (a longshot scoring late). Reported gross ROI 51.9 % on 175 bets years later.
  **[TESTABLE-NOW — high value, see A3]** this predicts the FLB ladder's edge is
  *conditional on how the longshot got there*: slow drift (stale, overpriced) vs
  sharp jump (surprise, possibly *under*priced). Our ladder currently treats both
  identically.

---

## 2. ACADEMIC — settlement mechanics, TWAP, binaries, market making

### 2.1 Dai, Jia & Yu (2026), *"Settlement Manipulation in Prediction Markets"* (arXiv 2606.31675, Stanford/SMU)

Models and measures manipulation of asset-price-settled binaries. Empirics: after
Polymarket's **five-minute** BTC contract launched (12 Feb 2026), settlement-time
spot order flow spikes and **large post-settlement price reversals** follow;
manipulators capture large profits, mostly from retail. Crucially:
**"Manipulation is largely absent in the fifteen-minute contracts: lengthening the
contract horizon removes it."** Their 15-minute test is a
difference-in-differences on overlapping vs non-overlapping 5-minute closes
(netting out the round-time algo flow that clusters on :00/:15/:30/:45), and the
15-minute settlement increment is small on every metric, including conditional on
moneyness (their Appendix C.2).

**[ALREADY-ANSWERED — kills an angle before we spend on it]** "Does the $2.4M of
KXBTC15M open interest bend BTC spot into the settlement window?" is answered *no*
for the 15-minute horizon, on Polymarket, by a well-identified design. Kalshi's
version is additionally protected: BRTI is a **book-based, partitioned,
manipulation-resistant index** (CME CF methodology: a single large trade or cluster
in any one partition has limited effect), and the settlement is a 60-second average,
not a point print — versus Polymarket's Chainlink Data Streams **point print at the
exact close**. **Do not spend a wave on settlement manipulation of KXBTC15M.**
The residual testable piece is the *mirror image* (§B4).

Structural difference worth recording: Polymarket's 5m/15m up/down settle on a
Chainlink median-of-medians **point** print sampled at the close, and their strike
is the open print. Kalshi's is a 60-second BRTI mean at both legs. `findings/
polymarket-updown.md` and any future cross-venue work must model that as a real
economic difference, not a basis nuisance.

### 2.2 Volatility in Prediction Markets: A Structural Approach (arXiv 2607.08199)

Fits **880,000 hourly Kalshi observations, Aug 2021 → Apr 2026, 17 categories
including Crypto**, to a two-channel conditional variance:

**h² = p(1−p)/τ  +  K·ν(V)·s²/4**

— a Wright-Fisher *deadline-resolution* term (uncertainty must resolve in shrinking
τ) plus a Glosten-Milgrom *order-flow* term in spread `s` and activity `ν(V)`, with
**√V beating linear V**. Reported: **34 % lower interval-scoring forecast error than
GARCH(1,1)**; adding GARCH on top adds only 9 %.

**[TESTABLE-NOW — a genuinely new cancel-trigger family]** `findings/
cancel-overlay.md` killed cancel triggers built on **spot moves** (60 cells,
negative even at zero latency) and got ≈ 0 from a **moneyness** trigger. It never
tested a trigger built on the **book's own state**. The DR-AS model says
`s²·√V` predicts jumps *independently of the deadline clock* — i.e. exactly the
orthogonal signal the overlay was missing, and it needs no spot pipeline, no
co-location, and no external feed. Our `candles.parquet` has per-minute
`yes_bid_close`/`yes_ask_close`/`volume` on 103,673 rows and `trades.parquet` has
127M prints, so the trigger is computable today.

### 2.3 Digital-option and market-making theory

- Digital/binary pricing: `F_yes = e^{−rτ}Φ(d₂)`; the maker's cost-of-hedging spread
  scales as `σ√τ·φ(d₂)` (hangukquant, *Digital Option Market Making on Prediction
  Markets*; vol methodology paywalled). **[ALREADY-TESTED]** —
  `kalshi-backtest.md` is precisely this pricer with EWMA σ and the τ−2/3 TWAP
  variance correction, and it loses to the market's own mid (Brier 0.1878 vs
  0.1847 at τ=10).
- Pin risk / delta-gamma blow-up at the strike near expiry, over-hedging with a
  bull spread. **[NOT-APPLICABLE as stated]** — we never delta-hedge; the binary's
  loss is capped at $1 and the ladder is inventory-limited. **[TESTABLE-NOW as a
  re-framing]** the same maths says a KXBTCD **call-spread** (long strike K, short
  K+$100) is the natural hedge for a KXBTC15M directional fill, and both live on
  the same exchange and same BRTI print (§B5).
- Avellaneda–Stoikov (2008): reservation price skewed by inventory, spread from
  risk aversion γ and horizon. Stoikov (2017) microprice; order-flow imbalance is
  near-linearly related to short-horizon returns; blending reservation price with
  microprice reduces adverse selection. Practitioner adaptations to Kalshi
   15-minute markets exist publicly (kalshibacktest.com publishes an A-S framework
  for **KXDOGE15M** with inventory penalty and backtest).
  **[TESTABLE-NOW]** our ladder is a *static* price grid with no inventory term and
  no re-quoting. A-S says the optimal quote skews away from inventory; our sim's
  worst market (−$6,020, all 7 levels swept on one side) is exactly the
  inventory-blowup A-S is designed to damp.
- Glosten-Milgrom: spreads compensate for adverse selection; in prediction markets
  the informed edge is **bounded in time** by a known resolution date.
  **[ALREADY-TESTED]** — `k-basis.md` §9 measures that bound exactly (call accuracy
  53.4 % at T−900 s → 95.4 % at T−60 s → saturating at 97.8 % by T−20 s).

---

## 3. KALSHI-SPECIFIC — official docs, filings, programs, infrastructure

### 3.1 Fee regime (re-verified)

`GET /series/KXBTC15M` → `fee_type: "quadratic"`, `fee_multiplier: 1`,
`category: "Crypto"`, `frequency: "fifteen_min"`,
`settlement_sources: [{"name":"CF Benchmarks"}]`,
`contract_url: assets.kalshi.com/regulatory/product-certifications/CRYPTO15M.pdf`.
Same for `KXETH15M`, `KXGOLD15M`, `KXWTI15M`, `KXSILVER15M`.
**Maker fee 0 stands.** The public fee-schedule PDF
(`kalshi.com/docs/kalshi-fee-schedule.pdf`, "Fee Schedule for July 2026 – 7.7.26
Update") is still **429/Cloudflare-blocked** from this box, so the taker formula
remains "published standard, page unverified" — but the GWU paper independently
states it verbatim (`$0.07·P·(1−P)`, rounded up per order) and computes 1.77 %
of price at 50 c for a 100-lot, matching our model.

Adjacent fee facts:
- **Perpetual futures fee schedule** (CFTC filing 2026-06-24): taker **12.0 bps at
  tier 0 → 2.6 bps at tier 10**, maker **5.0 bps → 0.6 bps**, tiers on *30-day
  trailing perps **+ prediction** volume*. Prediction-market volume therefore buys
  down perp fees.
- **Block Trade Rebate Program** (filing 2026-05-01): all non-Sports markets,
  rebates **all** maker+taker fees on block trades ≥ **100,000 contracts**, through
  2026-09-01. **[NOT-APPLICABLE]** — our corpus contains **0 block trades in
  127,423,354 prints**.
- **Insurance Hedging Rebate** (2026-01-30): sports only. **[NOT-APPLICABLE]**.

### 3.2 Liquidity Incentive Program — full mechanics (CFTC filing 2025-09-08, Appendix A)

Verbatim mechanics, because the payoff is computable and nobody in this campaign has
modelled it:

- A **Snapshot** of the book is taken **once per second**, at a *uniformly random
  instant within the second* (anti-flicker).
- Per side: walk down from the best bid (**Reference Yes Price**) accumulating size
  until **Qualifying Total Size ≥ Target Size**. If the book never reaches Target
  Size, **there are no qualifying bids at all that snapshot** — everyone scores 0.
  *A yes ask counts as a bid for no.*
- `Score(bid) = DiscountFactor^(ReferencePrice − Price(bid)) × Size(bid)`, in ticks;
  normalised within the snapshot; a user's snapshot score is the sum over both
  sides (so ≤ 2.0 if sole LP).
- `Payout = (Σ your snapshot scores / Σ all snapshot scores) × TimePeriodReward`,
  ≥ $1.00 to be paid, rounded down.
- Bounds: Time Period ≤ 31 days; Target Size ∈ (100, 20,000); DF ≤ 1.00;
  Time Period Reward ∈ [$10, $1,000] **per calendar day**.
- Ineligible: Kalshi affiliates, **anyone with a Market Maker Agreement**, IBs/FCMs
  and their customers. Non-US users get no rewards.
- Practitioner colour (ufoholdings/fiftycentdollars Substack; blondiepredicts
  Substack): Polymarket pays ~$300k/month in comparable incentives supporting
  "six figures a month" for individual teams; a ~0.1 s flicker quote captures ~10 %
  of what a consistently-resting quote does; "top 1,000 shares often capture the
  bulk."
- Sibling program: **volume incentive pools** ("Green Diamond") — pools $300–$10,000,
  eligible trades between $0.03 and $0.97, **capped at $0.005/contract**, paid
  pro-rata on volume share. Queryable as `type=volume`.

Observed live parameters on the commodity 15M series: `target_size_fp = 300`,
`discount_factor_bps = 5000` (DF = 0.50 — score **halves per tick** away from the
reference price), `period_reward = 200000` centi-cents = **$20 per 15-minute
market**.

### 3.3 API surface we are not using (all from `docs.kalshi.com/llms.txt` + changelog)

| capability | why it matters here |
|---|---|
| `GET /portfolio/orders/queue_positions` and `/orders/{id}/queue_position` — *"queue position represents the number of contracts that need to be matched"* | **Kalshi is price-time priority and it will tell you your rank.** `kalshi-flb-maker.md` models fills pro-rata against a 3-hour median depth and calls that its weakest input; this replaces the model with a measurement in the live harness. |
| `post_only` orders; `PostOnlyCrossCancel` reject reason | a maker ladder can be guaranteed never to pay taker fees; also, the *cancel reason* tells you the book crossed you — a free adverse-selection tag. |
| `GET /markets/orderbooks` (multi-market batch) | full 188-strike KXBTCD ladder snapshots at a fraction of the token cost. |
| `GET /incentive_programs` | §0.3 — subsidy discovery, and a decay monitor. |
| `GET /historical/*` | §0.1. |
| `cfbenchmarks_value` WS + `/cfbenchmarks/values` | §0.2. |
| `pyth_value` WS channel (dedup'd Pyth prices by underlying ticker) | the **settlement source for KXGOLD15M/KXWTI15M/KXSILVER15M**, free on the same connection — no external data pipeline needed to run §0.3's lane. |
| `settlement_sources` on the events API | machine-readable settlement provenance per event. |
| exchange sharding: **Crypto = shard 2**, Exotics/Combos = 1, Sports = 3, everything else = 0; *"programmatic traders must preallocate collateral on a given exchange shard"*; auto-routing costs extra latency | direct operational constraint on the flagship's 15-minute collateral recycling; also means crypto's matching capacity is now isolated. |
| multivariate/combo markets, RFQ, tapered sub-cent combo ticks ($0.0001 below $0.01) | an untouched instrument class (§B7). |
| `GET /events/{e}/forecast_percentile_history` | venue-published forecast history. |
| rate limits: token buckets, 5 tiers, **batch endpoints charge per item** (25 orders = 250 tokens); CFB passthrough = 50 tokens/request | sizing the pull in §0.1. |

Infrastructure: the public REST/WS hosts sit behind CloudFront; **the matching
engine is AWS us-east-2 (Ohio)**, ~10 ms RTT from Chicago over FIX with sub-ms
jitter (quantvps/tradox measurements). **[ALREADY-TESTED]** —
`cancel-overlay.md` Result 2 shows the latency dimension is flat (<$5/market from
5 s → 0 s), so this is a hosting note, not an edge.

### 3.4 Capital carry (unmodelled, and it is a positive)

Kalshi pays interest on **cash *and* open positions**, accruing daily on net
portfolio value and paid monthly: announced at 4.05 %, reported at **3.75–4.00 %**
through 2026; $250 minimum, Kalshi Klear funding required. The Perpetuals margin
account separately pays **3.25 %**.

**[TESTABLE-NOW / model correction]** the flagship locks ≤ $12k of collateral per
market on a ~$24.5k full-Kelly bankroll. At ~3.75 % on the *whole* balance
including collateral, the cost of carry for the ladder is **negative** (≈ +$900/yr
on a $24.5k book, ≈ +$1.9k on the half-Kelly $50k). Every P&L in this campaign has
implicitly assumed zero carry; it should be a line item.

### 3.5 Regulatory / operational risk found

- **June–July 2026 Michigan episode:** a state court TRO ordered Michigan users'
  trades *"voided, cancelled and refunded"*; facing $120k/day penalties Kalshi filed
  an emergency rule to **force-liquidate** those positions at CLOB value. On
  2026-07-14 the CFTC **stayed** the rule and directed Kalshi to honour all trades
  under CEA §8a(9). Outcome favourable, but the mechanism — a state action reaching
  through to open positions — is now demonstrated. Relevant to a US-person book.
- Kalshi's co-founder has publicly said the **in-house market-making arm is "not
  profitable"** and is <6 % of sports making volume. Weak evidence that professional
  making on this venue is hard, and that the affiliated MM is not the wall.

---

## 4. COMPETITOR / ADJACENT VENUES

| venue | BTC product | settlement | reachable? | note |
|---|---|---|---|---|
| **Kalshi** | KXBTC15M (15 m up/down), KXBTCD (hourly ladder), KXBTC (hourly buckets) | **BRTI 60 s mean** | yes | our universe |
| **DraftKings Predictions / Railbird (DKeX)** | hourly BTC strike ladders, `DKP2-CCB{HH}{M}{DD}` | **"1-minute TWAP of the CME CF BRTI"** — *the same index and the same averaging construction as Kalshi* | untested | **trading stops 1 minute before the price calculation**, i.e. the entire settlement-averaging window is untradeable — the opposite of Kalshi. CFTC-licensed DCM (DraftKings acquired Railbird Oct 2025). |
| **Polymarket** | 5 m / 15 m / 4 h up/down + hourly | Chainlink Data Streams **point print** at close; strike = open print | yes | different economics (point vs mean); already studied in `polymarket-updown.md` |
| **Crypto.com / CDNA** | Bitcoin event contract certified Apr 2026 | per filing | `api.crypto.com` open per CONTEXT.md | unexplored |
| **Robinhood** | routes Kalshi markets | n/a | — | same book, no arb |
| **Limitless / Myriad / Azuro / PolyBet** | hourly & daily crypto binaries | on-chain oracles | Limitless **prohibits US users** | <4 % of Polymarket volume (May 2026); Myriad "sometimes prices meaningfully differently" |

**[TESTABLE-NOW — the cleanest cross-venue idea this sweep produced]** DKP/Railbird
hourly BTC contracts settle on the **identical published number** as Kalshi's
KXBTCD hourly ladder (BRTI 1-minute TWAP at the top of the hour). Not "similar
index" — the same index, the same window. A Kalshi `YES ≥ K` against a DKP
`NO ≥ K′` for `K′ ≥ K` is a **basis-free, settlement-risk-free** dominance trade if
the two prices sum below 100 c net of both venues' fees. The only unknowns are
DKP's fee schedule, its strike grid, and whether it has a public API. Nothing else
in this campaign has zero settlement basis.

Also from §2.1: Nasdaq and Cboe filed with the SEC in March 2026 to list binary
fixed-payout options on equity indices — the instrument class is about to get much
bigger, and Kalshi already lists `KXUSDJPY`/`KXEURUSD` with liquidity incentives.

Polymarket arbitrage scale, for calibration of how much is left on the table in
this asset class: Saguillo et al. (2025), *"Unravelling the Probabilistic Forest"*
(AFT 2025 / arXiv 2508.03474) measure **≈ $40M of realised intra-market
("rebalancing") and inter-market ("combinatorial") arbitrage profit** on Polymarket
over Apr 2024 – Apr 2025 across 86M bets and 7,000+ markets. The Kalshi analogue of
"rebalancing arbitrage" is the KXBTC ↔ KXBTCD identity already documented in corpus
README §II.1 and the strike-ladder monotonicity/butterfly conditions.

---

## 5. PRACTITIONER — what people say they do

Signal is thin; most content is SEO for bot-rental services. What is substantive:

- **Consensus failure mode:** "buy 90–99 c right before expiry" is repeatedly named
  as the popular strategy and repeatedly called negative-EV — paying 96 c to win
  4 c needs ~24 wins per loss, and short-horizon BTC gaps. **[ALREADY-TESTED]** —
  this is the taker side of our maker ladder, and `kalshi-flb-maker.md` measures it
  losing exactly where they say (final 4 minutes) and *winning* where they don't
  look (5–15 min).
- **kalshibacktest.com** sells a read-only API over a rolling **31-day** window of
  Kalshi crypto up/down markets with **~100 ms orderbook snapshots** open→settle,
  and publishes an **Avellaneda-Stoikov framework adapted to KXDOGE15M** with
  inventory penalty and backtest. Their guidance: quote both YES and NO, re-quote
  every **1–5 s**, manage inventory toward zero. Site 403s to automated fetching;
  content known only from search snippets. **Implication: a commercial vendor is
  selling the exact data our recorders are building, and at least one public A-S
  implementation targets the 15-minute crypto series. This lane has competitors.**
- Their settlement page is titled *"How Kalshi BTC Markets Settle: BRRNY, Reference
  Prices, and Edge Cases"* — **BRRNY** (the 4pm-NY CF reference *rate*) is a
  different index from **BRTI** (the real-time index). Worth confirming which Kalshi
  BTC series use which; `settlement_sources` only says "CF Benchmarks".
- CF Benchmarks' own blog says Kalshi crypto event contracts settle on RTIs using a
  *"one-minute window of per-second observations at expiry"* with **"trimmed
  averaging: excludes top and bottom 20 % of observations on certain markets."**
  Our `rules_primary` for KXBTC15M says *simple* average, and `k-basis.md` §3
  empirically confirms an untrimmed 60 s mean (width-60 uniquely minimises
  dispersion at 0.717 bps). **But "on certain markets" is unresolved for the other
  assets** — a live check for `flb-multicoin`'s ETH/SOL/XRP/DOGE work.
- Ops facts worth keeping: matching engine in AWS us-east-2; FIX for order entry;
  Kalshi accepts BTC deposits; sub-accounts max 63; order groups auto-cancel on
  rolling contract limits (a native kill-switch for the ladder).

---

## 6. CLAIM LEDGER SUMMARY

Full row-by-row ledger in `reports/kb_literature.csv` — **64 claims**, columns
`section, claim_id, source, claim, tag, test_or_reason`. Counts:

| tag | n | headline items |
|---|---|---|
| **TESTABLE-NOW** | 29 | historical-tier corpus extension; exact BRTI feed; commodity-15M subsidised ladder; DKP same-index arb; DR-AS `s²·√V` cancel trigger; surprise-vs-drift FLB conditioning; MZ regression on sub-hourly crypto; interest carry; queue-position measurement; combos/RFQ |
| **ALREADY-TESTED / ALREADY-ANSWERED** | 8 | FLB maker/taker sign (GWU, independent confirmation); realized-vol digital pricer; latency irrelevance; endgame information bound; "buy 95 c" retail failure mode; 15-min settlement manipulation absent |
| **CONTEXT** | 13 | model priors, ops primitives, venue landscape |
| **NOT-APPLICABLE** | 7 | block-trade rebates (0 blocks in 127M prints); insurance-hedging rebate (sports); Page-Clemen >10-day FLB; long-horizon Polymarket mean-reversion; pin-risk delta hedging as stated; Limitless (US-blocked) |
| **RISK** | 3 | maker fees already imposed elsewhere; Michigan/state-action precedent; a commercial vendor sells this exact data |
| **CONFIRMED / CONFIRMED-NEGATIVE / BLOCKED** | 4 | `fee_type=quadratic` re-verified; no crypto incentive program; fee PDF still Cloudflare-blocked; CFB history passthrough 400s |

## VERDICT: DONE (recon delivered; three corpus assumptions overturned, no P&L claim) — the literature independently confirms the flagship's sign on 313,972 non-overlapping Kalshi contracts (Bürgi-Deng-Whelan 2026: makers earn −9.64 % vs takers −31.46 %, +2.6 % on contracts ≥50 c, and Crypto carries the largest favorite-longshot coefficient of eight categories, ψ=0.058), while three live API probes overturn documented assumptions in our own corpus: (1) `/historical/*` returns markets, 1-minute bid/ask candles AND the full tick tape for markets that 404 on the live endpoints, with the cursor exhausting at 2025-12-10 — **≈23,900 KXBTC15M markets over 257 days are available versus the 6,534/70 days on disk**; (2) `GET /cfbenchmarks/values?id=BRTI` and the `cfbenchmarks_value` WebSocket serve the exact one-second BRTI prints, the trailing 60-second average, and the accumulating quarter-hour settlement average on our existing key, removing the 0.74 bps proxy error and explaining the endgame adverse selection as a published feed rather than an inference; and (3) KXBTC15M carries no liquidity incentive but `KXGOLD15M`/`KXWTI15M`/`KXSILVER15M` — identical 15-minute binaries, `fee_type=quadratic`, maker fee 0, Pyth-settled, 20-80× thinner — each pay a `series_lip` pot of **$20 per 15-minute market** (target size 300, discount factor 0.50), ≈$175k/month across the three.

## Follow-ups (ranked — full hypothesis list in `new_angles`)

1. **Extend the corpus through the historical tier.** ~18,000 extra KXBTC15M
   markets, candles and tapes, cursor-paginated only (`min/max_close_ts` are
   ignored), candles need explicit `start_ts`/`end_ts`. Then re-run
   `kalshi-flb-maker.md` on 3.7× the sample with a pre-registered split on the
   volume regime. This is the cheapest available multiplier on every t-statistic in
   the campaign.
2. **Start a `cfbenchmarks_value` recorder immediately** (1 msg/s, both the
   trailing-60 s field and the final-minute partial average), and keep probing
   `/cfbenchmarks/history/values` for the right parameter form. Forward data cannot
   be backfilled; the WS channel is the exact settlement quantity.
3. **Reconnaissance on the commodity 15-minute lane** (`KXGOLD15M`, `KXWTI15M`,
   `KXSILVER15M`): pull their corpora, measure the FLB band, and simulate the ladder
   **with the LIP payout modelled from the filed formula** — the subsidy is paid on
   resting size whether or not you are filled, which is a different objective
   function from anything tested so far.
4. **DKP/Railbird recon**: is there a public API, what is the strike grid, what are
   the fees? Same-index, same-window settlement against KXBTCD is the only
   zero-basis cross-venue structure this campaign has found.
5. **DR-AS cancel trigger** (`s²·√V` on the book's own state) as the third family in
   `cancel-overlay.md`'s framework — no external data, orthogonal to both families
   already killed.

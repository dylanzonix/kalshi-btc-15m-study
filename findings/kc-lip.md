# kc-lip — get PAID to make markets: the Liquidity Incentive Program on the 15-minute commodity siblings

**Date:** 2026-08-24. **Study type:** program verification + forward book recorder +
payout simulation + adverse-selection measurement + net economics.
**Angle:** wave B's genuinely-new idea — instead of needing a pricing edge, get
*subsidised* to provide liquidity. KXBTC15M carries no incentive, but the
structurally-identical 15-minute commodity binaries `KXGOLD15M` / `KXWTI15M` /
`KXSILVER15M` each carry a `series_lip` program paying $20/market. Does the
subsidy exceed the adverse selection of actually resting the size?

**Code (all mine):** `research/kc_lip_verify.py` (program/API verification),
`research/kc_lip_recorder.py` (forward book+tape recorder, `data/lip-books/`),
`research/kc_lip_histpull.py` (settled-market candle+tape puller),
`research/kc_lip_sim.py` (LIP payout sim on recorded books),
`research/kc_lip_as.py` (net on live books), `research/kc_lip_as_hist.py`
(adverse selection on the 357-market historical sample).
**Reports:** `reports/kc_lip.csv` (headline numbers),
`reports/kc_lip_verify.json`, `reports/kc_lip_active_full.json.gz` (full 2,971
active-program census).
**Data:** `data/lip-books/` (my recorder's books/trades/lip streams +
`hist/` the 360-market candle+tape sample). READ-ONLY signed GETs throughout,
0.40s pacing, both neighbour recorders' heartbeats watched (stayed fresh, my
n429=0 the whole run).

---

## 1. Program terms — VERIFIED from primary sources

Verified three ways: the live `/incentive_programs` endpoint, the Kalshi help
centre (help.kalshi.com/en/articles/13823851), and the CFTC filing
(rules09082530054, Aug-2025 LIP). All agree; one correction to wave B below.

| term | value | source |
|---|---|---|
| reward | **$20.00** per 15-min market (`period_reward` 200000 centi-cents) | endpoint (WTI/Gold/Silver, live) |
| target size | **300** contracts per side (`target_size_fp`) | endpoint |
| discount factor | **0.50** (`discount_factor_bps` 5000) — score halves per tick below reference | endpoint |
| snapshot | **once/second, at a uniformly random instant in the second** | help + CFTC |
| **Reference Price** | walking DOWN from best bid, first level where cumulative resting size reaches **one-fifth of Target Size** (=60) | help + CFTC |
| qualifying rule | a side scores only if its total resting size ≥ Target Size; else no order on that side qualifies that snapshot | help + CFTC |
| score | `size × 1.0` at/above reference, `size × DF^(ticks below reference)` below it | help + CFTC |
| normalization | each order ÷ total raw score of qualifying orders **on that side**; sides scored separately; a snapshot is worth ≤ 2.0 across all participants | help + CFTC |
| payout | `(Σ your snapshot scores / Σ all snapshot scores) × Reward × (non-excluded/total snapshots)`, rounded down, **min $1** | help + CFTC |
| eligibility | US persons only; **excludes** Kalshi affiliates/employees, anyone with a Market-Maker Agreement, IBs/FCMs & their customers | help + CFTC |

**Correction to wave B / kb-literature §3.2:** the Reference Price is *not*
"walk down accumulating until Qualifying Total ≥ Target Size." It is the level
where cumulative size reaches **Target/5 (=60 contracts)**. This puts the
reference right at the top of book, so the discount factor bites almost
immediately below the touch — which *raises* the value of resting at the very
best bid and is the reason a 300-lot captures a large payout share (§3).

**Census (task 4 input):** 2,971 active programs across 237 series
(`next_cursor` pagination — wave B's "3,130/251/4 pages" used the pre-cursor
count; the endpoint silently ignores `series_ticker` and `status` filters, so
pull all and filter client-side). Every program is `discount_factor_bps 5000`.
2,135 are `series_lip`. **Crypto 15M carries zero** (confirmed). The commodity
15M trio each carry exactly one program per live market.

## 2. The forward recorder (task 2)

`data/lip-books/` daemon records the active market's full-depth orderbook
(`/markets/{t}/orderbook`, ~12s), incremental trade tape, market listing and
live LIP program for all three commodity series. Book payload is under
`orderbook_fp` → `yes_dollars` / `no_dollars` (bid ladders; a NO bid == a YES
ask). It ran clean (n429=0) alongside the two existing recorders.

**Key structural facts it measured (overnight, 08-24 07:30–08:15 UTC):**
- The commodity books are **NOT thin/empty** — median **11,000–16,000 contracts
  resting per side**, 20–53× the 300 target. The $20 pot is already heavily
  contested (the excluded DLP + others rest thousands).
- Top-of-book (single best-bid level) is thin: median **116–373** contracts.
- Both sides reach the 300 target in 74–96% of snapshots.
- Settled commodity markets are genuine coin-flips (≈50/50 yes/no), median
  15-min |move| 7.7 bps (Gold) / 10.5 (WTI) / 14.2 (Silver) — i.e. the *same
  instrument class as KXBTC15M*, not pinned lottery tickets.

## 3. LIP payout, simulated exactly against recorded books (task 3a)

Resting `my_size` at the best bid on each side, computing the filed payout on the
recorded book (which already includes every incumbent LP — the honest,
competition-inclusive accounting):

| my_size | tick below best | payout $/market | payout c/contract |
|---|---|---|---|
| 300 | 0 | **$5.6–6.1** (≈30% of $20) | ~2.0c |
| 300 | 1 / 2 / 3 | $4.6 / $3.6 / $3.0 | 1.5 / 1.2 / 1.0c |
| 1000 | 0 | $9.9 | 1.0c |
| 3000 | 0 | $14.0 | 0.5c |

Per-contract payout **falls with size** (the pot is capped at $20): the
theoretical ceiling is $20/300 = **6.67c/contract**, reachable only as a *sole*
LP — impossible here, the books carry 11–16k competing contracts. Live sample is
small (n=9 completed markets); direction is robust, magnitude is an upper bound
(overnight books are thinner than daytime → daytime payout share is lower).

## 4. Adverse selection — the cost of actually resting the size (task 3b)

357 settled commodity markets (120 each Gold/WTI, 117 Silver), stratified across
the ~68-day retention window, candles + full tape. Strategy = the LIP quote:
rest `my_size` as a YES bid at the opening `yes_bid` and `my_size` as a NO bid at
the opening `yes_ask`, hold to settlement. Honest fills (same model as
`kalshi-flb-maker.md`): a cross-through sweeps my full size; a print at my level
fills pro-rata behind the measured top-of-book depth; maker fee 0; mark to the
official settlement.

| series | fillPnL $/market (mean / median) | c/contract | % markets losing |
|---|---|---|---|
| KXGOLD15M | −$18.7 / −$102 | −6.24c | 56% |
| KXSILVER15M | −$14.8 / −$96 | −4.92c | 55% |
| KXWTI15M | −$26.7 / −$99 | −8.88c | 61% |
| **POOLED (n=357)** | **−$20.05 / −$99** | **−6.68c** | **57%** |

Market-clustered **t = −2.65**; split-half **−$31.6 / −$8.6** (both negative,
sign stable). **Robustness that kills the obvious escapes:**
- **Resting deeper doesn't help:** AS is −$22 (tick 0) → −$13 (tick 8) mean, but
  payout falls faster; net stays negative at every tick.
- **Early cancellation doesn't help:** cancelling at T−2 / T−5 / **T−10 min**
  leaves AS at −$22 to −$24. The loss is the market *trending through a static
  quote across the whole window*, not an endgame effect (unlike the flagship,
  whose AS was endgame-concentrated). You cannot dodge it without a directional
  edge — which this whole campaign has shown does not exist here.
- **Scale-invariant:** −6.68c/contract at 100 / 300 / 1000 lots (crossings sweep
  the full size every time).

Mechanism: a passive two-sided quote is *always* left holding the side the market
moved away from. When fair drifts up, takers lift the offer → you are long NO
into a rising, yes-settling market; when fair drifts down, your YES bid fills into
a falling, no-settling market. The worst markets are uniformly "quote around a
strong favourite, favourite wins, the expensive swept side (NO bid at 71–76c)
loses ~$220."

## 5. NET — the subsidy does NOT exceed adverse selection (task 3d)

Per contract: **+2.0c subsidy − 6.68c adverse selection = −4.68c/contract.**
Direct same-market measurement on the 6 live markets with both a recorded book
and a settlement: **LIP +$6.4, fill P&L −$75.5, NET −$69/market (median −$73).**

Even the *theoretical maximum* subsidy — being the sole LP and taking the entire
$20 pot — is 6.67c/contract, still **below** the 6.68c/contract adverse
selection. There is no size, tick distance, or cancel window at which the LIP
subsidy covers the cost of resting the size. Kalshi pays you ~2–6c/contract to
absorb ~6.7c/contract of informed flow; the subsidy is calibrated *below* the
service's cost. The incumbents resting 11–16k are either the excluded
MM-agreement parties or firms fast enough to re-price ahead of the flow (dodging
the AS a polling retail quoter eats) — the same wall wave B documented.

## 6. Hedging (task 3c)

No practical retail hedge exists. Gold/Silver/WTI have CME/COMEX micro futures
(MGC 10oz ≈$35k, SIL 1000oz, MCL 100bbl ≈$6k) trading ~23h/day, but the LIP
inventory is a few hundred dollars of delta for 15 minutes — the smallest micro
future over-hedges by 20–100× and its round-trip cost/commission dwarfs the
exposure. ETFs (GLD/SLV/USO) trade market-hours only while the binaries run 24/7.
The binary is unhedgeable at this scale and horizon (same conclusion as
`kb-settlewin.md` for BTC). AS must be borne, not hedged — only inventory
skew/cancellation can damp it, and §4 shows cancellation doesn't rescue the net.

## 7. Other LIP series (task 4 — ranking)

Ranked by structural favourability for a subsidised quoter. Adverse selection is
only *measured* for the commodity trio; for the rest it is argued from structure
(the commodity trio is the cleanest case and it is DEAD, so nothing ranks above
it).

| rank | series class | freq | target | settle | why | verdict |
|---|---|---|---|---|---|---|
| 1 | **KXGOLD/WTI/SILVER15M** | 15-min | 300 | Pyth price | frequent, price-settled, low target, AS window capped at 15 min | **DEAD (measured −4.7c/ct net)** |
| 2 | KXEURUSD / KXUSDJPY | daily | 1000 | ICE price | price-settled but daily → AS window 24× longer, target 1000 → 3.3× capital/exposure | worse than #1 → DEAD a fortiori |
| 3+ | Financials / Economics / Sports / Politics / Mentions / Entertainment (KXFEDFUNDSYEAR, KXHEADLINE, KXMLBPLAYOFFS, KXTRUMPMENTION, …) | weekly→annual→one-off | 1000 | **event/news** | event-settled ⇒ *informed-trader* AS (someone always knows the news first); horizon days–year locks capital; target 1000 | structurally hostile — worse AS than any price feed |

The intuition "the exchange is on your side" is false: across every LIP series
the reward is set to *attract* liquidity into flow that extracts more than the
reward pays. The price-settled 15-min series are the least-bad case and they lose.

## VERDICT: DEAD — the LIP subsidy does not exceed adverse selection. On the three subsidised 15-minute commodity series (verified $20/market, target 300, DF 0.50), an uninformed quoter resting the target size on both sides earns a LIP payout of ~2c/contract (measured $5.6–6.1/market ≈ 30% of the $20 pot on recorded books; ceiling 6.67c/ct only as an impossible sole LP) but pays −6.68c/contract of adverse selection (357 settled markets, mean −$20/market, median −$99, market-clustered t=−2.65, 57% of markets losing, both split-halves negative), for a NET of −4.7c/contract, or −$69/market measured directly on the same markets. The loss is a whole-window trend running through a static quote, so it survives resting up to 8 ticks deep and cancelling up to 10 minutes early; the binary is unhedgeable at retail scale. Every other LIP series is structurally worse (longer horizon, target 1000, and — for the news/politics/sports majority — event settlement with informed-trader adverse selection). Being paid to make markets here means being paid ~2c to absorb ~7c of informed flow.

## Follow-ups (ranked)
1. **Let `data/lip-books/` accrue a full 24h before final archival** — the live
   payout sample (n=9) is overnight-only and thin; daytime books are thicker
   (more competition → *lower* payout share), which only strengthens DEAD, but
   the payout magnitude deserves a proper day/night split. (Recorder stopped at
   end of this study to spare the shared API budget; relaunch line in the file
   header.)
2. **Measure incumbent re-quote latency** (queue-position endpoint /
   cancel-reason tags) to confirm the AS is captured by faster LPs — the
   mechanism behind why the subsidy is set below cost.
3. If ever revisited: the ONLY way this flips is a genuine short-horizon
   directional edge on the commodity underlying (to cancel before adverse
   sweeps) — i.e. it reduces to the same "find an edge" problem the LIP was
   supposed to avoid.

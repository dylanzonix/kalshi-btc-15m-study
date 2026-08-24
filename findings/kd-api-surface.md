# kd-api-surface — exhaustive Kalshi API + rulebook feature inventory

**Study:** kd-api-surface (recon). **Date:** 2026-08-24. **Author agent:** kd.
**Method:** read docs.kalshi.com (order endpoints, rate_limits, exchange_sharding,
market_settlement, RFQ, FIX, changelog) + **live probing of our own signed key**
(`research/kalshi_client.py`, GET-only). No P&L claim. This is a "are we solving
the wrong problem with the wrong tools?" pass over every mechanical feature.

Tags: **[CHANGES-ECONOMICS]** = alters the EV/risk of a campaign strategy ·
**[NEUTRAL]** = exists, changes nothing here · **[UNAVAILABLE-TO-US]** = gated,
not on our tier/product.

---

## 0. THREE THINGS THAT ARE NOT WHAT THE CAMPAIGN ASSUMED

**(a) The maker ladder's queue problem is a hard rule, not bad luck — and it is
measurable.** Amend semantics (docs, confirmed): **amending an order preserves
queue/time priority ONLY when it *decreases* size. Any price change or size
*increase* forfeits queue position and sends the order to the back.** Cancel ==
decrease-to-zero. So "reprice the ladder to follow the mid" *always* loses
queue. The live shadow's "-$73/market, fill-win 20.9% vs 10.4% modelled" is the
mechanical signature of resting behind the DLP and re-queueing on every reprice.
**AND there is a dedicated endpoint to measure it:**
`GET /orders/{order_id}/queue-position` → `queue_position_fp` = "number of
preceding shares before the order." Every fill-model queue assumption in
`kalshi-flb-maker.md` (opt/pro-rata/pess, D=1,700) can now be replaced with a
*measured* preceding-size series. This is the single most useful endpoint the
campaign never used.

**(b) Collateral for KXBTC15M and KXBTCD is shared TODAY but is being siloed as
of TODAY.** Both series live on **`exchange_index = 0` (Default)** right now
(verified on live open markets, our own fills, and settlements — all
`exchange_index: 0`). Collateral is **siloed per shard**, not netted across.
But the changelog dated **2026-08-24** reads *"Crypto, Tennis, and Baseball
moving to dedicated exchange instances,"* and `/exchange/status` already lists a
live **`exchange_index: 2 "Crypto"`** shard. When BTC binaries migrate to shard
2, their collateral becomes a **separate silo** requiring pre-allocation via the
Intra-Account Transfer API (auto-rebalance runs only every 10 s and only for
opted-in institutional accounts). The 15m↔hourly diversification result (J1) and
the KXBTC-bucket = KXBTCD(A)−KXBTCD(B) arb survive the move (both are crypto, so
both land on shard 2 together), but any offset against a non-crypto leg breaks.

**(c) Our account has LIVE KXBTC15M trading history — this is not a pure
read-only research account.** `/portfolio/{orders,fills,settlements}` return
real activity: e.g. a **sell/ask 12,453.66-contract** order on
`KXBTC15M-26AUG232300-00`, a **1,000-contract taker fill** (`fee_cost $13.125`),
Balance redacted, all
on `subaccount_number 0`, `exchange_index 0`. Flagged factually, not acted on
(my mandate is read-only recon). Two consequences: (i) the **taker fee formula
`ceil(0.07·C·P·(1−P))` is now empirically confirmed** from a real fill
(0.07·1000·0.25·0.75 = 13.125 exactly); (ii) our own order/fill/queue-position
tape is a live, ground-truth data source for the queue and fill-race studies the
teardown lists as "cannot see it yet."

---

## 1. ORDER ENTRY — `CreateOrderV2` (`POST /portfolio/events/orders`)

Full request-field inventory (V2 uses `side ∈ {bid,ask}` + single `price`; the
old yes/no-price V1 at `/portfolio/orders` is deprecated no earlier than
2026-05-06).

| field | values | tag | why |
|---|---|---|---|
| `ticker` | market ticker | [NEUTRAL] | — |
| `side` | `bid` / `ask` | [NEUTRAL] | bid=buy-yes, ask=sell-yes |
| `count` | fixed-point, 2 dp | [NEUTRAL] | fractional contracts allowed |
| `price` | fixed-point dollars | [NEUTRAL] | tick 1c, tapered 0.1c <10c/>90c on KXBTC15M |
| `time_in_force` | `fill_or_kill` · `immediate_or_cancel` · `good_till_canceled` | [NEUTRAL] | GTC is the ladder default; FOK/IOC are taker-only tools |
| `expiration_time` | unix s (with GTC) | [CHANGES-ECONOMICS: mild] | server-side GTD auto-expiry → resting orders self-cancel at T−4 without a client round-trip; removes the "crash between cancel calls leaves stale quotes" risk in the FLB sim's ops section |
| **`post_only`** | bool | **[CHANGES-ECONOMICS]** | **the maker ladder's safety primitive.** A post-only order is rejected (not crossed) if it would take — eliminates the accidental-taker-fee tail and lets you quote aggressively at the touch. Caveat (changelog 2026-08-22): repeated post-only crossing attempts can draw crossing-specific rate limits |
| **`self_trade_prevention_type`** | `taker_at_cross` · `maker` | **[CHANGES-ECONOMICS: for two-sided quoting]** | quoting BOTH sides of the FLB ladder (11–17c bid + ask) risks self-match; STP makes two-sided resting safe. `taker_at_cross` cancels the incoming taker; `maker` cancels the resting side and keeps matching |
| **`reduce_only`** | bool | **[CHANGES-ECONOMICS: collateral]** | order can only *reduce* an existing position → guarantees a flattening/exit order never accidentally opens the opposite side; useful for the T−4 unwind and collateral recycling |
| **`subaccount`** | int ≥0 (0=primary, 1–63) | [NEUTRAL for us] | routing; see §4 |
| **`order_group_id`** | string | **[CHANGES-ECONOMICS: risk]** | see §3 — a per-group rolling-15s contract cap that auto-cancels the whole group; the campaign's "stop at T−4 / crash-safe" kill-switch, native |
| `cancel_order_on_pause` | bool | [CHANGES-ECONOMICS: mild] | auto-cancel resting orders if the exchange pauses — matters because unhedgeable binaries at T−60 must not sit resting through a halt |
| `exchange_index` | int | [CHANGES-ECONOMICS after migration] | which shard's collateral to spend; today 0, tomorrow 2 for crypto |
| `client_order_id` | string | [NEUTRAL] | idempotency / reconciliation |

**Order types available:** limit + market (`market` = IOC/FOK marketable). FIX
exposes the same set (`OrdType=2` limit only over FIX; TIF Day/GTC/IOC/FOK/GTD;
`ExecInst=6` post-only). **No stop / trailing / conditional order type exists on
the binary book** — the campaign's stop-loss overlay (already found EV-negative)
cannot be a resting server-side order anyway.

---

## 2. ORDER MODIFICATION & CANCEL

| feature | endpoint | tag | why |
|---|---|---|---|
| **Amend** | `PUT /portfolio/orders/{id}/amend` (V2) | **[CHANGES-ECONOMICS: DECISIVE]** | **preserves queue priority ONLY on a size *decrease*; any price change or size increase → back of queue.** This is *the* reason cancel-replace can't fix the ladder's queue-position problem. Repricing to chase the mid is structurally penalised |
| **Decrease** | `POST /portfolio/orders/{id}/decrease` | [CHANGES-ECONOMICS] | shrink resting size **without losing queue** — the only priority-preserving mutation. Lets you bleed size off a ladder level as it fills adversely, keeping the remainder's queue slot |
| **Cancel** | `DELETE /portfolio/orders/{id}` | [NEUTRAL] | == decrease-to-zero; 2 tokens (cheaper than the 10-token create) |
| **Batch create** | `POST /portfolio/events/orders/batched` | **[CHANGES-ECONOMICS]** | quote the whole 7-level × 2-side ladder in one call; **NOT atomic** (per-item errors possible) and **no token discount** (10/order). Reduces round-trips/leg-risk but does not remove partial-fill leg risk in the cross-market arbs (B7) — each leg can still individually reject |
| **Batch cancel** | `POST /portfolio/orders/batched` cancel / mass-cancel | [CHANGES-ECONOMICS: risk] | pull the whole ladder at T−4 in one shot |
| **Mass cancel** | FIX session-level | [UNAVAILABLE-TO-US unless FIX] | cancel all orders for the session |
| **Queue position** | `GET /orders/{id}/queue-position` | **[CHANGES-ECONOMICS: measurement]** | `queue_position_fp` = preceding shares; converts every modelled queue assumption into a measured one |

---

## 3. ORDER GROUPS — native risk kill-switch  **[CHANGES-ECONOMICS: risk]**

`POST /portfolio/order-groups`: `contracts_limit(_fp)` over a **rolling 15-second
window**; when hit, **all orders in the group auto-cancel and no new orders place
until reset.** Scoped per (subaccount, exchange_index); **do not work across
exchange instances** (so post-migration a crypto group can't police a Default
leg). This is exactly the crash-safe / runaway-protection the FLB ops section
hand-rolled. It bounds worst-case exposure (the sim's −$6,020 sweep tail) at the
matching-engine level rather than in client code. Up to 100,000 groups/account.

---

## 4. SUBACCOUNTS  **[NEUTRAL for a solo operator; enabling for scale]**

Up to **63 subaccounts** (numbers 1–63; 0 = primary). Subaccount creation needs
**Advanced API access** (direct members; changelog 2026-05-12). API keys can be
**scoped to a single subaccount** (restricted keys see only their subaccount,
can open WS, can batch — changelog Jul/Aug). Balances are **local to a
(shard, subaccount)** pair (verified: `/portfolio/subaccounts/balances` → one row,
subaccount 0, shard 0, balance redacted). Uses: strategy isolation, separate risk
budgets, separate rate-limit accounting per key. For one operator running one
ladder, this changes nothing; it matters only if we split the FLB ladder from
the ladder-tail (§D9) into independently-capped books. The `subaccount_number`
field seen in the fills data is simply this.

---

## 5. EXCHANGE SHARDING & COLLATERAL  **[CHANGES-ECONOMICS: live event today]**

Shards (live `/exchange/status`): **0 Default · 1 Combos(Exotics) · 2 Crypto ·
3 Tennis&Baseball.** Collateral is **siloed per shard — never netted across.**
Free margin per shard = balance − value of resting orders, recomputed every 10 s;
programmatic traders must **pre-allocate collateral on a shard before placing.**
Movement: Intra-Account Transfer API (manual), UI, or opt-in auto-rebalance
(institutional, {Default:80,Combos:20}-style targets, every 10 s).

**Where BTC lives:** every KXBTC15M / KXBTCD market object, order, fill, and
settlement we pulled is `exchange_index: 0` **today**. But changelog 2026-08-24
says crypto is **migrating to shard 2 now.** Implications, pre-registered:
- 15m ↔ hourly collateral offset **survives** (both are crypto → both to shard 2).
- The KXBTC-bucket / KXBTCD no-arb (B7) **survives** (same shard).
- Any offset with a **non-crypto** hedge (a Default-shard position) **breaks** —
  you'd have to double-fund. Relevant if C8 (options/other-venue hedge) ever
  used a Kalshi non-crypto leg.
- **Kalshi Perps (§8) are on shard 0** and *event↔margin transfer is "not yet
  available in production,"* so a Perp hedge can't share collateral with a binary
  today regardless.
- **Nothing should be deployed across the migration date without re-checking
  `exchange_index` on a live market and re-testing collateral pre-allocation.**

Binary collateral math (unchanged, re-confirmed): selling side at p locks
(1−p)·count; a two-sided FLB ladder locks ≤ ~$12k/market, recycled every 15 min.
`reduce_only` + `decrease` let you recycle without opening offsetting exposure.

---

## 6. RATE LIMITS & TIERS  **[UNAVAILABLE-TO-US above Advanced; NEUTRAL for our load]**

Token-bucket model (since 2026-04-23), separate read/write budgets. Create=10
tok, cancel=2 tok, get-quote=2 tok, most reads=10 tok. **Batch bills per item, no
discount.**

| tier | read tok/s | write tok/s | how obtained |
|---|---|---|---|
| Basic (**us**) | 200 | 100 | signup |
| Advanced | 300 | 300 | API upgrade endpoint (self-serve) |
| Expert | 600 | 600 | earned by volume |
| Premier | 1,000 | 1,000 | earned by volume |
| Paragon | 2,000 | 2,000 | earned by volume |
| Prime | 4,000 | 4,000 | earned by volume |
| Prestige | 10,000 | 8,000 | earned/assigned |

**Not purchasable — higher tiers are earned from trading-volume share** (Earn/Keep
thresholds; requirements halved 2026-06-25). Basic = 100 write tok/s ⇒ **10 order
creates/s or 50 cancels/s**. The FLB ladder (≤14 rests + ≤14 cancels/market, 96
markets/day, one at a time) is **~0.3% of the Basic write budget** — tier is not
a constraint for this strategy. **Upgrading to Advanced (free, self-serve) is
worth doing only for subaccount creation and the 3× write headroom**, not for
throughput. No `x-ratelimit-*` headers or `Retry-After`; 429s are the only signal
(matches `kb-feedrace.md`). Higher tiers buy nothing an idle-most-of-the-time
15-minute ladder needs.

---

## 7. RFQ / COMMUNICATIONS  **[UNAVAILABLE-TO-US in practice for KXBTC15M]**

`POST /communications/rfqs` (request size on a ticker) + `create-quote` +
accept/confirm. Two-step lock: accept then **confirm within 30 s** (2 s in a
High-Volatility Market). Quotes durable only after acceptance; retention 7 days.
This is a **block-negotiation channel** for size that doesn't want to cross the
lit book. Relevance: KXBTC15M has **0 block trades in 127.4M prints** and a
15-minute life — RFQ is not how this market trades. It matters only if we ever
wanted to move size in the thin **hourly ladder tail** (§D9) without walking the
book; even there the 30 s/2 s confirm clock and MM-discretion make it unreliable
for a fast strategy. Note for completeness: combo-RFQ quoters get a fee
adjustment when matching briefly-resting (<5 s) orders (changelog 2026-08-22).

---

## 8. FIX API & KALSHI PERPS

**FIX** (`docs.kalshi.com/fix`): full order entry (limit only, TIF Day/GTC/IOC/
FOK/GTD, post-only `ExecInst=6`, STP, order groups via `SecondaryClOrdID`,
session mass-cancel, RFQ). **[NEUTRAL]** — the campaign already proved
colocation/latency buys nothing here (cancel overlay loses at 0 latency; WS leads
REST 27 ms worth 0c). FIX is a throughput/latency tool for a race this market
isn't won by.

**Perps / margin** (`/margin/*`) **[CHANGES-ECONOMICS: potential — new angle]**:
Kalshi now lists live perpetual futures — `/margin/markets` returns real markets
with `leverage_estimate ≈ 2.9` (up to ~4.4× long at small size),
`liquidation_mark_price`, `open_interest`, `contract_size 0.01`, on shard 0. If a
**BTC perp** trades here, it is a **same-venue delta hedge** — a direct assault on
the campaign's load-bearing "binaries are unhedgeable ($788M delta/$1M at T−60)"
finding (kb-settlewin). Two caveats kill it *today*: (i) **event↔margin collateral
transfer is "not yet available in production,"** so you'd double-fund; (ii) a
2.9× perp cannot neutralise the *convex, exploding* gamma of a binary at T−60 —
it hedges the linear delta of a *held-to-expiry directional* position, not the
terminal pin. Still: this is the first same-venue hedge instrument to appear and
warrants a dedicated study (see new_angles).

---

## 9. MARKET LIFECYCLE

| event | field/behaviour | tag |
|---|---|---|
| open | `open_time`; KXBTC15M opens the instant the prior market closes | [NEUTRAL] |
| close | `close_time`; trading window exactly 15 min | [NEUTRAL] |
| `can_close_early` | **`true`** on live KXBTC15M/KXBTCD | [NEUTRAL] | flag exists but settlement is a fixed 60 s BRTI average at the scheduled close, so early-close is not exercised in practice; do not model it as an exit |
| expected vs latest expiration | `expected_expiration_time` = close+5min; `latest_expiration_time`/`expiration_time` = **close + 7 days** | [NEUTRAL] | the market can, in principle, stay unresolved up to +7d if the data source is delayed — a small settlement-timing/collateral-lock tail, never observed on this series |
| settlement | net positions settle to $1/0; **settlement fee 0** for yes/no; payouts rounded to whole cents | [NEUTRAL] | re-confirms J6/fee model |
| suspend/pause | `cancel_order_on_pause`, `exchange_active` per index | [CHANGES-ECONOMICS: risk] | pauses are a real state; use pause-cancel so unhedgeable positions don't sit through a halt |
| maintenance | Thu 03:00–05:00 UTC (`/exchange/schedule`) | [NEUTRAL] | matches the corpus gap; no markets exist then |
| void | positions refunded (rulebook) | [NEUTRAL] | not observed on KXBTC15M |

---

## 10. FEES, INCENTIVES, REBATES (API-visible)

- **KXBTC15M/KXBTCD: `fee_type: quadratic`, `fee_multiplier: 1`, maker 0**;
  `/series/fee_changes` empty. **Taker `ceil(0.07·C·P·(1−P))` now confirmed by a
  real fill** ($13.125 on 1,000 ct at P=0.25). [NEUTRAL — re-confirmed]
- **133 series carry maker fees** (`quadratic_with_maker_fees`), incl.
  `KXBTCMAX125/150` — the standing canary that Kalshi ships maker fees on crypto.
  [CHANGES-ECONOMICS if it arrives on KXBTC15M — would erase the +0.187c passive edge]
- **No Liquidity Incentive Program on KXBTC15M** (`/incentive_programs` — zero
  crypto entries); the commodity 15M siblings (KXGOLD/WTI/SILVER15M) pay ~$20/mkt.
  [CHANGES-ECONOMICS — the largest untested lane, already in the ledger as B17]
- **Margin maker-volume incentive programs** with per-account reward caps
  (changelog 2026-08-20) — **perps only**, not binary crypto. [UNAVAILABLE-TO-US
  for KXBTC15M]
- **Volume-tier rate-limit upgrades** are the only "reward for volume"; no fee
  rebate tier on binaries beyond the block-trade rebate (≥100k ct, through
  2026-09-01) which is N/A (0 block trades ever).

---

## 11. WEBSOCKET (execution channels)

Push channels (from kb-feedrace + docs): `orderbook_delta` (per-tick book),
`ticker`/`ticker_v2` (coalesced ~1 Hz, ~41 ms behind book), `trade` (tape),
`fill` (our fills, real-time), order updates (V2 mutating endpoints stamp
`ts_ms`), `market_lifecycle`, `cfbenchmarks_value` (raw BRTI 1s tick + `avg_60s`
+ terminal `last_60s_windowed_average_15min` — free on our key, the exact index).
[CHANGES-ECONOMICS: the fill + queue-position + cfbenchmarks combo is the
real-time stack the FLB deployment gate needs; all present, none require an
entitlement we lack except historical index backfill (`STREAM_HISTORICAL_VALUES`,
which 400s).]

---

## VERDICT

**DONE (recon).** No P&L. The API/rulebook surface is now fully enumerated. The
reading did **not** find a hidden order type or fee rebate that resurrects a dead
angle, and it **confirmed** the mechanism behind the flagship's live failure:
**amend/cancel-replace forfeits queue priority on any reprice (only size
*decreases* keep it)** — the maker ladder is penalised by rule for chasing the
mid, which is exactly what the −$73/market shadow shows. The genuinely new,
economics-changing surface is: (1) `post_only` + `self_trade_prevention` +
`decrease` + `order_group_id` make a *safe, priority-aware, kill-switched*
two-sided ladder buildable — if any positive edge existed to harvest; (2) the
**`queue-position` endpoint** turns the campaign's biggest modelled unknown into a
measurement; (3) **crypto is being sharded off Default today**, siloing its
collateral — a dated, pre-registerable structural break; (4) **Kalshi Perps are
live**, the first same-venue delta hedge, though collateral-isolated and
too-low-leverage to touch terminal gamma today.

## new_angles (testable hypotheses this reading surfaces)

1. **Queue-position ground truth.** Replace the FLB fill model's assumed
   D=1,700 / opt-pro-pess queue with the *measured* `queue_position_fp` series
   from our own resting orders (the account is already live). Re-estimate fill
   probability and adverse-selection by measured queue depth per (level, τ). This
   is the deployment gate the teardown said "we cannot see."
2. **Priority-preserving `decrease`-only management.** Does a ladder that *only
   ever shrinks* (never reprices) — `post_only` rests, `decrease` to bleed
   adverse size, GTD auto-expiry at T−4 — beat the reprice-chasing shadow? The
   amend rule predicts it should recover much of the −$73. Backtestable against
   the tape with a corrected (no-requeue) fill model.
3. **Shard-migration natural experiment (dated 2026-08-24 →).** Snapshot spread,
   depth-within-5c, DLP ladder signatures, and passive c/ct **before vs after**
   KXBTC15M moves to `exchange_index 2`. Collateral siloing may thin the book if
   participants must pre-fund a new shard; the DLP contract also ends 2026-08-31.
   Two structural breaks inside 8 days — pre-register both.
4. **Kalshi Perp as a binary hedge (C8, same-venue).** Does a BTC perp exist in
   `/margin/markets`? If so, measure basis vs BRTI and test whether a delta hedge
   on a *held-directional* binary (not the terminal pin) isolates any residual
   edge — accepting that collateral is double-funded until event↔margin transfer
   ships, and that 2.9× leverage can't touch T−60 gamma.
5. **`order_group_id` as the exposure governor for the −$6,020 tail.** Re-run the
   FLB per-market P&L distribution with a rolling-15s contract cap that
   auto-cancels the group; does bounding the sweep tail improve Kelly-scaled
   growth even if mean EV is unchanged?
6. **Advanced-tier self-upgrade + subaccounts** to split the FLB ladder from the
   §D9 hourly-tail maker into independently-capped, independently-rate-limited
   books — only worth it if either book is independently ALIVE (neither is yet).
7. **Fee/shard/incentive monitor** (extend the teardown dashboard): watch
   `KXBTC15M` `exchange_index` (migration), `fee_type` (maker-fee canary),
   `/incentive_programs` (LIP arrival = objective-function flip), and the DLP
   provider-count/termination — the four dated triggers that would reopen or
   close the whole book.

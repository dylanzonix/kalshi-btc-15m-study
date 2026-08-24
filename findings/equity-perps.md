# Equity / pre-IPO / TradFi perp funding pockets on Gate + MEXC (+ Binance joined)

**Date:** 2026-08-23. Code: `research/equity_perps.py`. Outputs:
`reports/equity_perps.csv` (786 Gate/MEXC contracts + 145 Binance, pocket stats +
weekend/session splits + settlement-index metadata), `reports/equity_perps_comove.csv`
(cross-venue daily-funding co-movement per underlying). Raw caches in scratchpad
`vfs_cache/{gate,mexc,gateidx,binance_stock}` (~re-pullable in ~1h).

**RESEARCH-ONLY.** Gate and MEXC bar US persons; every conclusion here is ecology
mapping, not an executable trade for this operation. Binance data is from its
unrestricted public archive.

## Hypothesis
The equity/pre-market perp class found by `findings/venue-funding-sweep.md`
(SKHYNIX +59%/yr etc.) is a structurally new pocket family: perps on stocks and
pre-IPO names where crypto-native hedging is impossible, so funding should be
persistently rich across the whole class.

## Universe (venue-native metadata, not name-guessing)
- **Gate**: `contract_type` field → 365 stocks + 16 indices + 12 metals + 3
  commodities + 3 forex = **399 live non-crypto USDT perps**; `is_pre_market` ∩
  stocks → 8 pre-IPO names (OPENAI, ANTHROPIC, ANDURIL, NEURALINK, KALSHI,
  POLYMARKET, KIMI, QNTX).
- **MEXC**: `type == 2` (stock/index/commodity class) USDT-settled live → 380,
  plus 7 commodity perps MEXC types as crypto (SILVER/XAU/XAUT/COPPER/PAXG/XPT/XPD)
  = **387**.
- **Binance** joined the class Jan–Apr 2026 (unnoticed by prior scans because the
  local archive predated it): 145 stock/index/commodity USDT perps matched to the
  same underlyings, funding archives downloaded from data.binance.vision.
- **Correction to the prior sweep:** TRUMPOFFICIAL and BTW are *not* equity perps
  — MEXC metadata shows they are crypto tokens (TRUMP memecoin; BTW). Excluded.
- 742 contracts had ≥60 funding payments (318 gate / 298 mexc / 126 binance);
  189 too young. Same pocket math as the venue sweep incl. the per-row
  funding-interval fix. Vol/OI = single 24h ticker snapshot (same caveat as sweep).

## Results

### 1. Ecology: the "richness" splits into three very different regimes

| venue+category | n | med ann90 | share neg | med $vol/day |
|---|---|---|---|---|
| gate stocks | 276 | **+10.8%** | 1.4% | $5.5k (!) |
| mexc stocks | 281 | +0.4% | 44% | $109k |
| binance stocks | 116 | +6.7% | 24% | n/a |
| gate pre-IPO | 8 | +2.4% | 0% | — |
| mexc commodities | 12 | +4.6% | 33% | $519k |

**(a) Gate's richness is mostly a mechanical floor.** Median 81% of Gate stock-perp
funding payments are *exactly* +0.01% per interval (74% mean), i.e. the clamp
default → +10.95%/yr at 8h, +21.9%/yr at 4h. 77% of Gate non-crypto contracts sit
within ±3%/yr of that baseline. 98.6% of Gate stock perps have positive 90d funding
— longs pay the floor. This is a real, extremely sign-consistent carry, but it is
the venue's formula, not equity-borrow economics. MEXC's baseline is 0.00%.

**(b) Genuine pockets concentrate in one hot sector, not across the class.**
Excess over the Gate baseline is large only for the 2026 memory/Korea-semi theme
and a few specials (top single-leg pockets, est = min(1% vol, 2% OI) × (|ann90|−2%)):

| contract | venue | ann90 | sign cons | t | vol/day | est $/yr |
|---|---|---|---|---|---|---|
| SKHYNIX | gate | +58.7% | 0.87 | 9.8 | $23M | **$132k** |
| SNDK | gate | +10.3% | 0.76 | 3.2 | $64M | $53k |
| MUSTOCK | mexc | +12.7% | 0.45 | 4.8 | $148M | $42k |
| SOXL | mexc | +14.2% | 0.42 | 3.8 | $60M | $41k |
| XAU | mexc | +3.5% | 0.36 | 6.8 | $277M | $41k |
| CXMT | gate | **−131.9%** | 0.77 | −18.7 | $2.9M | $38k |
| SKHYNIXSTOCK | mexc | +54.3% | 0.56 | 7.0 | $6.6M | $35k |
| SAMSUNGSTOCK | mexc | +33.5% | 0.45 | 4.2 | $4.9M | $15k |

Same names on all three venues (mexc≈binance SKHYNIX +62-64%, SAMSUNG +43-45%,
MU +23%, DRAM +22%). CXMT (ChangXin Memory) is the mirror image: shorts pay
~130%/yr — crowded short into a hot Chinese IPO, only 1.3 months of history.

**(c) Pre-IPO perps are funding-FLAT — the theory inverts.** Gate's pre-IPO names
print +2.4%/yr (and OPENAI = ANTHROPIC = ANDURIL = KALSHI = POLYMARKET at an
identical +0.0241 — administratively pinned, funding_rate metadata 0.000001);
Binance OPENAI/ANTHROPIC ≈ +5.5%/yr. Where hedging is *totally* impossible there
is no funding pocket: with no arbitrage channel to any underlying, funding is set
by two-sided speculation and the venue keeps it near zero by construction.
Richness appears where a real anchor exists *and* retail demand is one-sided
(memory supercycle names), i.e. funding tracks directional retail flow, **not**
borrow cost. (Direct borrow-fee data is unavailable from this box; the group
comparison — mega-caps ~0-7%, hot semis 25-60%, lev-ETFs ~14-18%, pre-IPO ~0 — is
the proxy evidence.)

### 2. Venue co-movement: MEXC is a Binance satellite; Gate is its own regime
Daily annualized funding, same underlying (`equity_perps_comove.csv`):

| pair | n unders | med corr (level) | med corr (Δ) | med spread |
|---|---|---|---|---|
| mexc–binance | 102 | **0.99** | 0.99 | +0.0%/yr |
| gate–binance | 108 | 0.15 | 0.14 | +6.6%/yr |
| gate–mexc | 174 | 0.04 | 0.06 | +8.5%/yr |

MEXC stock-perp funding is payment-level near-identical to Binance's (MU: 36% of
prints exactly equal, max diff 2.5bp) — MEXC's settlement index *is* largely the
Binance futures price (`indexOrigin` field), so premium and funding are inherited.
Economically Gate+MEXC is not "two venues with a shared MM": it is Binance leading,
MEXC mirroring, and Gate running an idiosyncratic +0.01%-floor regime ~8%/yr above
both. The prior sweep's "Gate-MEXC SKHYNIX spread ~4%/yr — they co-move" was right
for the level but for the wrong reason.

### 3. Funding while the underlying is closed
- Funding prints 24/7 on all 742 contracts (weekend share of payments = 28% ≈ 2/7).
  Weekend vs weekday median ann funding +5.5% vs +5.7%, |ann| 0.110 vs 0.125,
  same sign in 77% of contracts — the carry does NOT switch off when the stock
  market closes.
- The index keeps moving on weekends: Gate `index_TSLAX` mean |1h move| 0.29%
  weekday vs 0.08% weekend (zero-move hours ~2%); SKHYNIX 0.68% vs 0.14%. Weekend
  price discovery happens entirely on the crypto venues' own books. Pre-IPO
  ANTHROPIC index moves identically weekend vs weekday (0.27% vs 0.30%) — it has
  no underlying market at all.
- US mega-cap subset (n=50): median in-session funding +4.0%/yr vs off-session
  +5.7%/yr — off-hours prints are modestly richer, consistent with the perp
  drifting off a stale anchor, but the difference is small.

### 4. Settlement mechanics (API evidence + docs)
- **Gate** publishes index constituents per contract: for stocks, median **27%**
  of index weight is real-market feeds (Massive = ex-Polygon, Infoway, GateTradFi);
  **20% of stock perps have ZERO TradFi weight** — their index is 100% *other
  crypto venues' perps of the same synthetic* (BinanceFutures/BybitFutures/
  BitgetFutures...). SKHYNIX and SNDK — the biggest pockets — are in that
  fully self-referential group. Gate metals/commodities: median 0% TradFi.
  Indices (SPX500 etc.): 90% TradFi.
- **MEXC** `indexOrigin`: 79% of stock contracts include ≥1 real-data feed (Pyth,
  Kaiko, InfowayStock, iTick, AllTick), the rest are pure crypto-venue baskets;
  MUSTOCK's sole index source is `BINANCE_FUTURE`.
- Docs (Gate help 22069; MEXC stock-futures guide): US stock quotes feed indices
  across pre-market/regular/after-hours/overnight sessions with acknowledged gap
  risk at reopen; MEXC states 24/7 trading with "low-liquidity periods" where
  "index prices may pause", and corporate actions handled by "early settlement or
  position adjustments". Pre-IPO contracts industry-wide (OKX/Coinbase/crypto.com
  list the same names) mark to secondary-market valuation references and rebase
  on S-1 disclosure.
- Net: when the underlying is closed or halted, these perps settle to *each
  other*. A liquidation cascade on one venue propagates into every other venue's
  index — the class's systemic quirk, and the reason weekend funding stays sane.

### 5. Class sizing (conservative heuristic)
- Single-leg pockets: **$0.69M/yr total** across 14 pockets >$10k/yr
  (stocks+pre-IPO $0.54M; commodities/indices $0.15M). CAVEAT: the heuristic
  assumes a hedged carry; the hedge here needs real equity access (non-US broker
  or Gate's tiny xStocks spot books) plus weekend basis risk — for most names it
  cannot actually be built, so these figures are an upper bound on a mostly
  unharvestable pocket.
- The venue-neutral version (short Gate perp / long MEXC perp, same underlying —
  no equity leg, collects Gate's floor): 72 pairs with net spread > 0 after the
  3.6%/yr 4-leg cost convention and thin-leg vol ≥ $100k, but only **~$34k/yr
  aggregate** — Gate's stock books outside the top names are dead (median stock
  perp does $5.5k/day; 75th pct $262k).

## VERDICT: MIXED — the class is real, bigger than the sweep saw (931 contracts incl. Binance's Jan-2026 entry, ~$0.7M/yr by the standard heuristic), but the "no hedge ⇒ rich funding" theory fails: richness is a Gate mechanical +0.01%/interval floor plus one hot-sector cluster (memory/Korea semis ±30-130%/yr), pre-IPO perps are funding-flat, MEXC just mirrors Binance, and both the equity hedge and the venues are inaccessible — the US-accessible extraction from this study is $0.

## Follow-ups
1. **CXMT −132%/yr** (shorts pay, t=−18.7, 1.3mo): watch whether it persists past
   the IPO lockup; the one case where the *short* side pays for a hedgeable-in-HK
   underlying spread across Gate/MEXC/Binance.
2. Binance stock perps now have vol/OI in the standard archive going forward —
   fold them into the monthly carry scan once 2026-08 monthlies post (kills this
   study's no-capacity gap for the Binance leg).
3. Memory-sector funding vs actual borrow: KRX short-sale balance data for SK
   hynix / Samsung is public; test whether the +30-60% funding tracks reported
   short interest (real borrow-parity test this box couldn't do).
4. Self-referential index fragility: 20% of Gate stock perps settle to pure
   crypto-venue baskets — an event study around any single-venue outage/flash
   move would quantify contagion.
5. Coinbase/crypto.com now list pre-IPO perps (US-accessible variants of the
   flat-funding group) — only worth revisiting if their funding deviates from ~0.

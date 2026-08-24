# Venue connectivity + public-data recon (hypothesis 9)

**Date:** 2026-08-23, from this US datacenter IP. Public market-data endpoints only —
no accounts, no auth, no orders. Samples under `data/samples/<venue>/`.
Re-runnable probes: `research/venue_recon.py` (`probe | kalshi_settled | deribit_chain`).

## Hypothesis
Enough venues are reachable and expose enough free historical data from this box to
support cross-venue studies (esp. options-implied pricing of Kalshi BTC binaries).

## Connectivity matrix

| Venue | Endpoint | Status | Free historical data | Notes |
|---|---|---|---|---|
| **Kalshi** | api.elections.kalshi.com/trade-api/v2 | **OPEN** (200, ~0.2s) | Settled markets w/ official settlement print + result; 1-min candlesticks (price+bid+ask OHLC); tick-level trades. Depth: back to ~2026-06-16 for BTC 15-min series | No auth for any market data. 20 rapid GETs → all 200, no throttle observed. No rate-limit headers |
| **Polymarket** | gamma-api.polymarket.com | **OPEN** | Market metadata, volumes, `clobTokenIds` | Also has **5-min BTC up/down** markets (`btc-updown-5m-<ts>` slugs) |
| **Polymarket** | clob.polymarket.com | **OPEN** | `prices-history` (up to 1m fidelity), live `book` | Book depth thin on longshots (6 bids/64 asks on sample) |
| **Deribit** | www.deribit.com/api/v2/public | **OPEN** | Live chain + mark/bid/ask **IV** + greeks; candles (`get_tradingview_chart_data`, works on options); DVOL index history; recent trades | **Expired instruments return empty** — no free historical options data; must snapshot forward (or pay Tardis). Documented public limit ~20 req/s |
| **Kraken** | api.kraken.com/0/public | **OPEN** | **Full tick-by-tick trade history** via `Trades?since=0` pagination (free, all pairs); OHLC only last 720 bars | US-friendly. ~1 req/s per endpoint documented; spot only (futures.kraken.com not tested) |
| **Bybit live** | api.bybit.com | **BLOCKED (403)** | — | Geo-block of US IPs, same class as Binance fapi |
| **Bybit archive** | public.bybit.com | **OPEN** | **Daily tick-by-tick trades per symbol** (BTCUSDT = 2.1M trades/72MB gz per day, current through yesterday), plus `premium_index/`, `spot_index/`, `spot/`, MT4 klines | Plain HTTP dir listing, no auth, no observed throttle. Live quotes still blocked — archive is T+1 |
| **OKX** | www.okx.com/api/v5 | **OPEN** | 1m candles + `history-candles`; funding-rate history; **`public/opt-summary` = full options IV surface** (894 BTC opts: bid/ask/mark vol + greeks, free) | Second free IV source to cross-check Deribit. Documented 20 req/2s per endpoint |
| **Gate** | api.gateio.ws/api/v4 | **OPEN** | Futures candles, funding-rate history (paginated) | 200/10s public documented |
| **MEXC** | api.mexc.com + contract.mexc.com | **OPEN** | Spot klines; contract funding (incl. current + history endpoint) | Both spot and contract APIs answer from this IP |
| **dYdX** | indexer.dydx.trade/v4 | **OPEN** | Candles (1MIN+), `historicalFunding`, markets/oracle prices | Fully open, but BTC-USD vol24h only ~$4.8M — thin |

Previously established (CONTEXT.md): Hyperliquid OPEN, data.binance.vision OPEN,
Binance live API and Coinbase Exchange BLOCKED.

## SPECIAL FOCUS 1 — Deribit BTC options chain → implied distribution

- 1,038 live BTC options, expiries **23AUG26, 24AUG26, 25AUG26 (dailies), 26AUG26, 28AUG26,
  4SEP26, 11SEP26, 25SEP26, 30OCT26, 25DEC26, 26MAR27, 25JUN27**. Dailies expire 08:00 UTC.
- One call (`get_book_summary_by_currency?currency=BTC&kind=option`) returns the whole
  chain with `mark_iv`, `underlying_price`, `open_interest`, bid/ask — 460KB, <1s.
  Per-instrument `ticker` adds bid_iv/ask_iv/greeks (sample: BTC-24AUG26-76000-C
  mark_iv 44.1, bid_iv 39.7, ask_iv 46.6 — note the ~7-vol-pt bid/ask IV width ATM-daily).
- **Implied distribution recipe** (implemented + verified in
  `research/venue_recon.py deribit_chain`): interpolate mark_iv across strikes,
  price BS calls C(K, sigma(K)), then P(S_T > K) = -dC/dK (Breeden–Litzenberger;
  equals N(d2) − vega·dsigma/dK). Output on live chain (S=76,201, 2.6h to expiry) is a
  clean monotone digital curve: P(>75.5k)=.899, P(>76k)=.642, P(>76.5k)=.258, P(>77k)=.073.
  These are exactly the quantities needed to price Kalshi KXBTCD strike ladders.
- **Caveats:** (a) settlement basis — Kalshi settles on CF Benchmarks BRTI 60s average,
  Deribit on its own BTC index (different exchange baskets, usually within bps but check);
  (b) Kalshi hourly expiries (top of each hour EDT) ≠ Deribit expiry (08:00 UTC daily) —
  need to rescale IV to the Kalshi horizon (sqrt-time from nearest daily, or use DVOL
  term structure); (c) no free historical chain — to backtest, **start a snapshot cron
  now** (one book_summary call/minute ≈ 0.7GB/day uncompressed, ~50MB gzipped).

## SPECIAL FOCUS 2 — Kalshi BTC 15-min / hourly series

- **Exact series tickers:** `KXBTC15M` (15-min up/down vs prior 15-min BRTI mark),
  `KXBTCD` (hourly above/below, ~40-strike ladder $100 apart), `KXBTC` (hourly range
  buckets). Same pattern for ETH/SOL/XRP/DOGE: `KXETH15M`, `KXETHD`, `KXSOL15M`,
  `KXSOLD`, `KXXRP15M`, `KXDOGE15M`, etc. (273 crypto series total, saved in scratch).
- **Settlement source:** CF Benchmarks BRTI — simple average of the 60 one-second RTI
  prints before expiry (from `rules_primary`). Settled markets expose that official
  print in `expiration_value` — e.g. KXBTC15M-26AUG230115-15 → no @ 76,140.89.
- **Historical settlement data: YES, downloadable free** via
  `GET /markets?series_ticker=KXBTC15M&status=settled` + cursor pagination:
  result (yes/no), settlement print, volume, OI per market. Earliest retained:
  **2026-06-16** (15M) / **2026-06-19** (KXBTCD); nothing before mid-June 2026 —
  ~68 days ≈ 6,500 15-min markets available. Also free: 1-min **candlesticks**
  (`/series/{s}/markets/{t}/candlesticks`, period_interval=1/60/1440) with price,
  yes_bid AND yes_ask OHLC — i.e., historical spread data — and tick trades
  (`/markets/trades`).
- **Liquidity is real:** each 15-min BTC market prints ~$1.9–2.7M notional volume;
  live book showed ~$1.5–4.5k resting per cent level near mid, 1-cent-wide market
  (0.1-cent ticks in the tapered <10c/>90c ranges, `price_level_structure:
  tapered_deci_cent`).
- **Fee schedule URL: blocked from this box** — kalshi.com returns 429 (Cloudflare) and
  trading-api.readme.io 403 for datacenter IPs; API itself has no fee endpoint. The
  standard published formula is fees = ceil(0.07 × contracts × P × (1−P)) cents
  (maker 0.0175 on some series) — **verify from a residential IP before any P&L math**;
  at P=0.5 that is 1.75c/contract taker, which dominates most naive edges.

## Verdict
`VERDICT: ALIVE — 10 of 11 endpoints open from this box (only Bybit's live API is geo-blocked, its T+1 tick archive is open), and the two special-focus items both cleared: free Deribit chain with IVs → working implied-distribution pricer, and ~68 days of free Kalshi BTC 15-min/hourly settlement + bid/ask candle history.`

## Follow-ups (ranked)
1. **Kalshi vs options-implied pricing study:** pull all ~6.5k settled KXBTC15M/KXBTCD
   markets + their 1-min bid/ask candles; test calibration of market prices vs
   realized outcomes (Brier/log score) and vs Deribit/OKX implied digitals at the
   same timestamps. Fees 1.75c ATM must be beaten.
2. **Start Deribit + OKX chain snapshot cron today** — the only data that can't be
   backfilled later.
3. Bybit tick archive → cross-venue lead/lag vs Binance 1m klines already on disk.
4. Polymarket 5-min BTC up/down vs Kalshi 15-min: same-underlying binaries on two
   venues, `prices-history` free on both — direct cross-venue mispricing scan.
5. Kraken `Trades?since=0` gives full free tick history for US-tradable spot — the
   missing spot-hedge leg for the funding-carry basket (check pair overlap with the
   top-20 carry basket).

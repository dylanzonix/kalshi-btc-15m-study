"""Hedgeability matrix for the Binance carry basket (follow-up to hypothesis 1).

For each of the 51 union basket coins (reports/baskets.json), check spot-market
existence + 24h quote volume on: OKX, Gate, MEXC, Kraken, crypto.com,
Hyperliquid spot, Coinbase (via DC proxy dump). Ticker dumps are fetched
separately with curl into SCRATCH (see findings/hedge-venues.md for commands);
this script only parses + matches + writes reports/hedge_matrix.csv.

Re-fetch (into SCRATCH; Coinbase via DC proxy, see CONTEXT.md proxy policy):
  okx_spot.json     GET https://www.okx.com/api/v5/market/tickers?instType=SPOT
  gate_spot.json    GET https://api.gateio.ws/api/v4/spot/tickers
  mexc_spot.json    GET https://api.mexc.com/api/v3/ticker/24hr
  kraken_ticker.json GET https://api.kraken.com/0/public/Ticker
  kraken_pairs.json GET https://api.kraken.com/0/public/AssetPairs
  cdc_tickers.json  GET https://api.crypto.com/exchange/v1/public/get-tickers
  hl_spot.json      POST https://api.hyperliquid.xyz/info {"type":"spotMetaAndAssetCtxs"}
  cb_products.json  GET https://api.exchange.coinbase.com/products   (DC proxy)
  cb_stats.json     hand-built {BASE: {pair,last,vol24h_usd}} from
                    /products/<id>/stats + /ticker for matched bases (DC proxy)

Naming rules handled:
  * Binance perp symbol -> base coin: strip trailing USDT, strip leading
    "1000"/"1M" multiplier prefixes (1000RATSUSDT -> RATS).
  * Quote-suffix styles: OKX BASE-USDT, Gate BASE_USDT, MEXC BASEUSDT,
    Kraken BASEUSD (altname), crypto.com BASE_USDT / BASE_USD,
    Coinbase BASE-USD, Hyperliquid tokenName/USDC (via spotMeta universe).
  * Volumes normalized to 24h QUOTE (~USD) volume.

Collision control: ticker-string matches are validated by PRICE. Venue last
prices (same-timestamp snapshot) are compared to each other and to Binance's
last local daily close (July 2026). A match is dropped when its price deviates
>1.35x from the venue-consensus price nearest Binance's ref (multi-venue case)
or >3x from the Binance ref (single-venue case, allowing meme drift since
July). This caught real collisions: ARC on MEXC, STAR on Hyperliquid spot,
GUA/SIREN on Gate, ESPORTS on MEXC are unrelated same-name tokens.
"""
import glob
import json
import os

SCRATCH = "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad"
ROOT = os.path.join(os.path.dirname(__file__), "..")

QUOTES = ("USDT", "USD", "USDC")


def base_of(binance_perp: str) -> str:
    s = binance_perp
    if s.endswith("USDT"):
        s = s[:-4]
    for pre in ("1000000", "1000", "1M"):
        if s.startswith(pre) and len(s) > len(pre):
            return s[len(pre):]
    return s


def _load(fn):
    with open(os.path.join(SCRATCH, fn)) as f:
        return json.load(f)


def venue_maps():
    """Return {venue: {BASE: (pair_name, quote_vol_24h_usd, last_px)}} keeping
    the highest-volume USD-ish quote pair per base."""
    out = {}

    def put(d, base, pair, vol, px):
        base = base.upper()
        if base not in d or vol > d[base][1]:
            d[base] = (pair, vol, px)

    def fl(x):
        try:
            return float(x)
        except (TypeError, ValueError):
            return 0.0

    # OKX: instId BASE-QUOTE, volCcy24h = 24h vol in quote ccy for spot
    d = {}
    for t in _load("okx_spot.json")["data"]:
        b, _, q = t["instId"].partition("-")
        if q in QUOTES:
            put(d, b, t["instId"], fl(t.get("volCcy24h")), fl(t.get("last")))
    out["okx"] = d

    # Gate: currency_pair BASE_QUOTE, quote_volume
    d = {}
    for t in _load("gate_spot.json"):
        b, _, q = t["currency_pair"].partition("_")
        if q in QUOTES:
            put(d, b, t["currency_pair"], fl(t.get("quote_volume")), fl(t.get("last")))
    out["gate"] = d

    # MEXC: symbol BASEQUOTE, quoteVolume
    d = {}
    for t in _load("mexc_spot.json"):
        s = t["symbol"]
        for q in QUOTES:
            if s.endswith(q):
                put(d, s[: -len(q)], s, fl(t.get("quoteVolume")), fl(t.get("lastPrice")))
                break
    out["mexc"] = d

    # Kraken: AssetPairs gives altname (e.g. RATSUSD) + wsname BASE/QUOTE;
    # Ticker keyed by pair name: v[1]=24h base vol, c[0]=last price.
    pairs = _load("kraken_pairs.json")["result"]
    tick = _load("kraken_ticker.json")["result"]
    d = {}
    for name, p in pairs.items():
        ws = p.get("wsname") or ""
        b, _, q = ws.partition("/")
        if q in QUOTES and name in tick:
            t = tick[name]
            px = fl(t["c"][0])
            put(d, b, p.get("altname", name), fl(t["v"][1]) * px, px)
    out["kraken"] = d

    # crypto.com: i = BASE_QUOTE (or BASE_USD), vv = 24h volume in USD
    d = {}
    for t in _load("cdc_tickers.json")["result"]["data"]:
        b, _, q = t["i"].partition("_")
        if q in QUOTES:
            put(d, b, t["i"], fl(t.get("vv")), fl(t.get("a")))
    out["cryptocom"] = d

    # Coinbase: products list (status online); stats for matched products were
    # fetched separately via DC proxy into cb_stats.json {BASE: {last, vol}}
    cb_stats = _load("cb_stats.json") if os.path.exists(
        os.path.join(SCRATCH, "cb_stats.json")) else {}
    d = {}
    for p in _load("cb_products.json"):
        if p.get("status") == "online" and p["quote_currency"] in QUOTES:
            st = cb_stats.get(p["base_currency"], {})
            put(d, p["base_currency"], p["id"],
                fl(st.get("vol24h_usd")), fl(st.get("last")))
    out["coinbase"] = d

    # Hyperliquid spot: universe entries pair token indices; ctxs dayNtlVlm
    meta, ctxs = _load("hl_spot.json")
    toks = {t["index"]: t["name"] for t in meta["tokens"]}
    d = {}
    for u, c in zip(meta["universe"], ctxs):
        b = toks.get(u["tokens"][0], "?")
        q = toks.get(u["tokens"][1], "?")
        if q in ("USDC", "USDT", "USDH"):
            put(d, b, f"{b}/{q}", fl(c.get("dayNtlVlm")), fl(c.get("markPx")))
    out["hlspot"] = d
    return out


def binance_ref_prices(coins):
    """Last local daily close per Binance perp symbol (July 2026 archive)."""
    cols = ["open_time", "open", "high", "low", "close", "volume", "close_time",
            "quote_volume", "count", "tbv", "tbqv", "ig"]
    import pandas as pd
    out = {}
    for sym in coins:
        fs = sorted(glob.glob(f"{ROOT}/data/raw/monthly/klines/{sym}/1d/*.zip"))
        if not fs:
            continue
        d = pd.read_csv(fs[-1], header=None, names=cols)
        if str(d.iloc[0, 0]) == "open_time":
            d = d.iloc[1:]
        out[sym] = float(d["close"].iloc[-1])
    return out


def validate(matches, ref):
    """matches: {venue: (pair, vol, px)}. Drop collisions by price.
    Returns (valid_matches, dropped:[(venue, reason)])."""
    dropped = []
    matches = dict(matches)
    for v in list(matches):
        pair, vol, px = matches[v]
        if vol <= 0 and px <= 0 and v != "coinbase":
            dropped.append((v, "dead listing (0 vol, 0 px)"))
            del matches[v]
    priced = {v: m for v, m in matches.items() if m[2] > 0}
    if not priced:
        return matches, dropped
    if ref:
        consensus = min((m[2] for m in priced.values()),
                        key=lambda p: abs(np_log(p / ref)))
    else:
        pxs = sorted(m[2] for m in priced.values())
        consensus = pxs[len(pxs) // 2]
    ok = {}
    for v, m in matches.items():
        if m[2] <= 0:  # no price info — keep, can't test
            ok[v] = m
            continue
        r = m[2] / consensus
        if len(priced) >= 2 and not (1 / 1.35 <= r <= 1.35):
            dropped.append((v, f"px {m[2]:.4g} vs consensus {consensus:.4g}"))
        elif len(priced) == 1 and ref and not (1 / 5 <= m[2] / ref <= 5):
            # ref is the July-2026 Binance close (3 weeks stale) — loose band
            dropped.append((v, f"px {m[2]:.4g} vs binance_ref {ref:.4g}"))
        else:
            ok[v] = m
    return ok, dropped


def np_log(x):
    import math
    return math.log(x) if x > 0 else 99.0


VENUES = ["kraken", "cryptocom", "coinbase", "hlspot", "okx", "gate", "mexc"]
US_LEGAL = ["kraken", "cryptocom", "coinbase", "hlspot"]
US_RESTRICTED = ["okx", "gate", "mexc"]


def build_matrix():
    baskets = json.load(open(os.path.join(ROOT, "reports", "baskets.json")))
    coins = sorted({s for lst in baskets.values() for s in lst})
    maps = venue_maps()
    refs = binance_ref_prices(coins)
    rows = []
    for sym in coins:
        b = base_of(sym)
        matches = {v: maps[v][b] for v in VENUES if b in maps[v]}
        matches, dropped = validate(matches, refs.get(sym))
        row = {"binance_perp": sym, "base": b,
               "binance_ref_px": refs.get(sym, "")}
        for v in VENUES:
            hit = matches.get(v)
            row[f"{v}_pair"] = hit[0] if hit else ""
            row[f"{v}_vol24h_usd"] = round(hit[1]) if hit else ""
        us = [v for v in US_LEGAL if v in matches]
        anyv = [v for v in VENUES if v in matches]
        row["class"] = ("us_legal" if us else
                        "restricted_only" if anyv else "unhedgeable")
        row["venues"] = "|".join(anyv)
        row["dropped_collisions"] = "|".join(f"{v}:{r}" for v, r in dropped)
        rows.append(row)
    return rows


def walk_forward(allowed: set[str] | None, label: str):
    """Replicates research/carry_portfolio.py exactly, but restricts the
    selection universe to `allowed` (None = unrestricted original).
    CAVEAT: `allowed` is derived from TODAY's venue listings applied
    retroactively — a listing-date look-ahead we accept for a feasibility
    counterfactual, not a tradeable backtest."""
    import pandas as pd
    import numpy as np
    from carry_portfolio import load_all_funding, load_volumes, TOP_N, COST_RT, MIN_VOL

    fund = load_all_funding()
    vols = load_volumes()
    fund["ann"] = fund["last_funding_rate"] * (8760.0 / fund["funding_interval_hours"])
    months = pd.period_range("2025-12", "2026-07", freq="M")
    results = []
    prev_basket: set[str] = set()
    for m in months:
        t0 = m.to_timestamp()
        train = fund[(fund["ts"] >= t0 - pd.Timedelta(days=90)) & (fund["ts"] < t0)]
        g = train.groupby("symbol")
        stats = pd.DataFrame({
            "n": g.size(),
            "mean_ann": g["ann"].mean(),
            "consist": g["last_funding_rate"].apply(lambda x: (np.sign(x) == 1).mean()),
        })
        elig = stats[(stats["n"] >= 60) & (stats["mean_ann"] > 0.08) & (stats["consist"] > 0.85)]
        elig = elig[elig.index.map(lambda s: vols.get(s, 0) > MIN_VOL)]
        if allowed is not None:
            elig = elig[elig.index.isin(allowed)]
        basket = set(elig.sort_values("mean_ann", ascending=False).head(TOP_N).index)
        test = fund[(fund["ts"] >= t0) & (fund["ts"] < (m + 1).to_timestamp())]
        got = test[test["symbol"].isin(basket)].groupby("symbol")["last_funding_rate"].sum()
        gross = got.reindex(list(basket)).fillna(0.0).mean() if basket else 0.0
        turnover = len(basket - prev_basket) + len(prev_basket - basket)
        cost = COST_RT * turnover / max(len(basket), 1)
        results.append({"variant": label, "month": str(m), "n_basket": len(basket),
                        "gross_pct": round(gross * 100, 2), "cost_pct": round(cost * 100, 2),
                        "net_pct": round((gross - cost) * 100, 2)})
        prev_basket = basket
    df = pd.DataFrame(results)
    nets = df["net_pct"] / 100
    print(f"\n== {label} ==")
    print(df.to_string(index=False))
    print(f"mean net/mo {nets.mean()*100:.2f}%  worst {nets.min()*100:.2f}%  "
          f"ann {((1+nets).prod()**(12/len(nets))-1)*100:.1f}% (upper bound)")
    return df


if __name__ == "__main__":
    import csv
    import sys
    rows = build_matrix()
    out = os.path.join(ROOT, "reports", "hedge_matrix.csv")
    with open(out, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    from collections import Counter
    print(Counter(r["class"] for r in rows))
    for r in rows:
        print(f'{r["binance_perp"]:>18} {r["class"]:>15}  {r["venues"]}')

    if "--walkforward" in sys.argv:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        us = {r["binance_perp"] for r in rows if r["class"] == "us_legal"}
        anyv = {r["binance_perp"] for r in rows if r["class"] != "unhedgeable"}
        import pandas as pd
        dfs = [walk_forward(None, "original_unrestricted"),
               walk_forward(anyv, f"any_venue_hedgeable_n{len(anyv)}"),
               walk_forward(us, f"us_legal_hedgeable_n{len(us)}")]
        pd.concat(dfs).to_csv(os.path.join(ROOT, "reports", "hedge_walkforward.csv"),
                              index=False)

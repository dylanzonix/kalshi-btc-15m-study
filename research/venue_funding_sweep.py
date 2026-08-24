"""Funding-rate pocket sweep on 4 more venues + all-venue spread matrix.

Extends hypotheses 3/4 (Binance carry scan, HL carry scan, Binance-vs-HL spread):
  1. Pull >=90d funding history for the liquid perps on Gate, MEXC, dYdX and
     crypto.com (all reachable direct from this box, no auth, per venue-recon).
  2. Compute the same pocket stats as reports/carry_scan.csv per contract:
     mean annualized funding (all pulled / last 90d), sign consistency, t-stat,
     capacity = min(1% daily vol, 2% OI), est extraction net of 2%/yr haircut.
  3. Merge with existing Binance (reports/carry_scan.csv) and Hyperliquid
     (reports/hl_carry_scan.csv) into an all-venue coin x venue matrix, compute
     max pairwise 90d funding spread per coin, label venue US-accessibility.
  4. For the top spreads, monthly-mean spread sign persistence from the cached
     raw histories (Binance monthly series recomputed from local archive; HL
     monthly series pulled on demand for the shortlist only).

Usage:
  .venv/bin/python research/venue_funding_sweep.py pull gate|mexc|dydx|cdc
  .venv/bin/python research/venue_funding_sweep.py analyze

Politeness: sequential requests + sleeps well under each venue's documented
public limit; every response cached to the scratchpad so reruns are free.

Annualization: per-venue funding interval varies (1h/4h/8h, and can change over
a contract's life), so events/year is derived from the observed median spacing
of consecutive payments (MEXC also carries collectCycle per row; dYdX and
crypto.com are hourly; Gate is 8h/4h/1h per contract).

Capacity caveat vs the Binance scan: daily volume here is a single 24h ticker
snapshot, not a median over months — noisier, same order of magnitude.
"""
import glob
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
RAW = os.path.join(ROOT, "data", "raw")
OUT = os.path.join(ROOT, "reports")
CACHE = os.environ.get(
    "VFS_CACHE",
    "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad/vfs_cache",
)
os.makedirs(OUT, exist_ok=True)

HAIRCUT_ANN = 0.02
NOW_S = int(time.time())
NOW_MS = NOW_S * 1000
HOURS_YR = 8760.0

VENUE_ACCESS = {  # research-only labels; per study brief
    "binance": "restricted",
    "gate": "restricted",
    "mexc": "restricted",
    "hyperliquid": "gray",
    "dydx": "us-ok",
    "cryptocom": "us-ok",
}


def get(url: str, retries: int = 5, timeout: int = 25):
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "research/0.1"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except Exception as e:
            if attempt == retries - 1:
                raise
            time.sleep(2.0 * (attempt + 1))


def cache_path(venue: str, name: str) -> str:
    d = os.path.join(CACHE, venue)
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, re.sub(r"[^A-Za-z0-9_.-]", "_", name) + ".json")


def cached(venue: str, name: str, fn):
    p = cache_path(venue, name)
    if os.path.exists(p):
        with open(p) as f:
            return json.load(f)
    v = fn()
    with open(p, "w") as f:
        json.dump(v, f)
    return v


def normalize_coin(base: str) -> str:
    """Map venue base symbols to a common coin key (1000PEPE/kPEPE/PEPE -> PEPE)."""
    s = base.upper()
    s = re.sub(r"^(1000000|100000|10000|1000|1M)(?=[A-Z])", "", s)
    return s


# ---------------------------------------------------------------- pocket stats

def per_row_interval(ts_s: np.ndarray, given: np.ndarray | None) -> np.ndarray:
    """Interval (hours) attributed to each payment. Contracts switch 8h<->4h<->1h
    mid-history, so a single median mis-scales mixed regimes. Use the venue's own
    per-row interval when it exists (MEXC collectCycle), else the spacing to the
    previous payment snapped to the nearest standard interval."""
    if given is not None:
        return given.astype(float)
    stds = np.array([1.0, 2.0, 4.0, 8.0])
    dt = np.diff(ts_s) / 3600.0
    dt = np.concatenate([[dt[0] if len(dt) else 8.0], dt])
    snapped = stds[np.abs(np.log(np.clip(dt, 0.1, None))[:, None]
                          - np.log(stds)[None, :]).argmin(axis=1)]
    return snapped


def pocket_stats(ts_s: np.ndarray, rate: np.ndarray,
                 interval_row: np.ndarray | None = None) -> dict | None:
    """ts_s: payment unix seconds ascending; rate: per-interval funding rate.

    Annualized funding = realized sum of period rates / elapsed years (robust to
    interval regime changes); per-payment stats (t, sign) on per-row annualized
    contributions."""
    if len(ts_s) < 60:
        return None
    order = np.argsort(ts_s)
    ts_s, rate = ts_s[order], rate[order]
    if interval_row is not None:
        interval_row = interval_row[order]
    days = (ts_s[-1] - ts_s[0]) / 86400.0
    if days < 20:
        return None
    iv = per_row_interval(ts_s, interval_row)
    interval_h = float(np.median(iv))
    ann_i = rate * (HOURS_YR / iv)
    mean_ann = float(rate.sum() / (days / 365.0))
    m90 = ts_s >= ts_s[-1] - 90 * 86400
    if m90.sum() < 30:
        return None
    d90 = (ts_s[-1] - ts_s[m90][0]) / 86400.0
    mean_ann_90 = float(rate[m90].sum() / (d90 / 365.0)) if d90 > 20 else None
    if mean_ann_90 is None:
        return None
    sign_cons = float((np.sign(rate) == np.sign(rate.mean())).mean())
    tstat = float(ann_i.mean() / (ann_i.std() / np.sqrt(len(ann_i)))) \
        if ann_i.std() > 0 else 0.0
    return {
        "months": round(days / 30.4, 1),
        "n_payments": int(len(rate)),
        "interval_h": round(interval_h, 2),
        "ann_funding_all": round(mean_ann, 4),
        "ann_funding_90d": round(mean_ann_90, 4),
        "sign_consistency": round(sign_cons, 2),
        "tstat": round(tstat, 1),
    }


def monthly_ann(ts_s: np.ndarray, rate: np.ndarray,
                interval_row: np.ndarray | None = None) -> pd.Series:
    """Calendar-month mean annualized funding (months with >=60% coverage),
    per-row interval-aware."""
    order = np.argsort(ts_s)
    ts_s, rate = ts_s[order], rate[order]
    if interval_row is not None:
        interval_row = interval_row[order]
    iv = per_row_interval(ts_s, interval_row)
    idx = pd.to_datetime(ts_s, unit="s")
    ann_i = pd.Series(rate * (HOURS_YR / iv), index=idx)
    per = ann_i.index.to_period("M")
    g = ann_i.groupby(per)
    cnt, mean = g.count(), g.mean()
    # expected payments per month from THAT month's own median interval
    # (contracts switch 1h<->4h<->8h regimes mid-history)
    iv_month = pd.Series(iv, index=idx).groupby(per).median()
    expected = 30 * 24 / iv_month
    keep = cnt >= 0.6 * expected
    return mean[keep].astype(float)


# ---------------------------------------------------------------- venue pulls

def pull_gate(top_n: int = 250, days: int = 120, sleep: float = 0.12):
    tickers = cached("gate", "_tickers", lambda: get(
        "https://api.gateio.ws/api/v4/futures/usdt/tickers"))
    contracts = cached("gate", "_contracts", lambda: get(
        "https://api.gateio.ws/api/v4/futures/usdt/contracts"))
    meta = {c["name"]: c for c in contracts}
    rows = []
    for t in tickers:
        c = meta.get(t["contract"])
        if not c or c.get("in_delisting"):
            continue
        vol = float(t.get("volume_24h_settle") or 0)
        oi = float(t.get("total_size") or 0) * float(c.get("quanto_multiplier") or 0) \
            * float(t.get("mark_price") or 0)
        rows.append((t["contract"], vol, oi))
    rows.sort(key=lambda x: -x[1])
    univ = rows[:top_n]
    print(f"gate: {len(rows)} live contracts, pulling top {len(univ)} by 24h vol")
    for i, (name, vol, oi) in enumerate(univ):
        def fetch(name=name):
            out = []
            end = NOW_S
            for _ in range(4):  # 4 x 35d chunks ~ 140d
                start = end - 35 * 86400
                u = (f"https://api.gateio.ws/api/v4/futures/usdt/funding_rate"
                     f"?contract={urllib.parse.quote(name)}&limit=1000"
                     f"&from={start}&to={end}")
                chunk = get(u)
                time.sleep(sleep)
                out.extend(chunk)
                end = start - 1
                if end < NOW_S - days * 86400:
                    break
            return {"vol24_usd": vol, "oi_usd": oi, "hist": out}
        cached("gate", name, fetch)
        if (i + 1) % 25 == 0:
            print(f"  gate {i+1}/{len(univ)}")


def pull_mexc(top_n: int = 250, sleep: float = 0.35):
    tick = cached("mexc", "_ticker", lambda: get(
        "https://contract.mexc.com/api/v1/contract/ticker"))["data"]
    detail = cached("mexc", "_detail", lambda: get(
        "https://contract.mexc.com/api/v1/contract/detail"))["data"]
    meta = {d["symbol"]: d for d in detail}
    rows = []
    for t in tick:
        d = meta.get(t["symbol"])
        if not d or d.get("settleCoin") != "USDT" or d.get("state") != 0:
            continue
        vol = float(t.get("amount24") or 0)
        oi = float(t.get("holdVol") or 0) * float(d.get("contractSize") or 0) \
            * float(t.get("lastPrice") or 0)
        rows.append((t["symbol"], vol, oi))
    rows.sort(key=lambda x: -x[1])
    univ = rows[:top_n]
    print(f"mexc: {len(rows)} live USDT contracts, pulling top {len(univ)}")
    for i, (name, vol, oi) in enumerate(univ):
        def fetch(name=name):
            hist = []
            for page in range(1, 7):  # 1h-cycle contracts: 1000 rows = 41d, so page
                u = (f"https://contract.mexc.com/api/v1/contract/funding_rate/history"
                     f"?symbol={name}&page_num={page}&page_size=1000")
                r = get(u)
                time.sleep(sleep)
                chunk = r.get("data", {}).get("resultList", []) or []
                hist.extend(chunk)
                if len(chunk) < 1000:
                    break
                span_d = (hist[0]["settleTime"] - hist[-1]["settleTime"]) / 86400_000
                if span_d >= 220:
                    break
            return {"vol24_usd": vol, "oi_usd": oi, "hist": hist}
        cached("mexc", name, fetch)
        if (i + 1) % 25 == 0:
            print(f"  mexc {i+1}/{len(univ)}")


def pull_dydx(top_n: int = 200, days: int = 120, sleep: float = 0.25):
    mk = cached("dydx", "_markets", lambda: get(
        "https://indexer.dydx.trade/v4/perpetualMarkets?limit=500"))["markets"]
    rows = []
    for tkr, m in mk.items():
        if m.get("status") != "ACTIVE":
            continue
        vol = float(m.get("volume24H") or 0)
        oi = float(m.get("openInterest") or 0) * float(m.get("oraclePrice") or 0)
        rows.append((tkr, vol, oi))
    rows.sort(key=lambda x: -x[1])
    univ = [r for r in rows[:top_n] if r[1] > 1000]  # skip totally dead books
    print(f"dydx: {len(rows)} active markets, pulling top {len(univ)} (vol24>$1k)")
    for i, (name, vol, oi) in enumerate(univ):
        def fetch(name=name):
            out, before = [], None
            for _ in range(4):  # 4 x 1000 hourly rows ~ 166d
                u = f"https://indexer.dydx.trade/v4/historicalFunding/{name}?limit=1000"
                if before:
                    u += f"&effectiveBeforeOrAt={before}"
                chunk = get(u)["historicalFunding"]
                time.sleep(sleep)
                if not chunk:
                    break
                out.extend(chunk)
                before = chunk[-1]["effectiveAt"]
                oldest = pd.Timestamp(before).timestamp()
                if oldest < NOW_S - days * 86400 or len(chunk) < 1000:
                    break
            return {"vol24_usd": vol, "oi_usd": oi, "hist": out}
        cached("dydx", name, fetch)
        if (i + 1) % 25 == 0:
            print(f"  dydx {i+1}/{len(univ)}")


def pull_cdc(top_n: int = 120, days: int = 100, sleep: float = 0.15):
    inst = cached("cryptocom", "_instruments", lambda: get(
        "https://api.crypto.com/exchange/v1/public/get-instruments"))["result"]["data"]
    tick = cached("cryptocom", "_tickers", lambda: get(
        "https://api.crypto.com/exchange/v1/public/get-tickers"))["result"]["data"]
    tmap = {t["i"]: t for t in tick}
    rows = []
    for i0 in inst:
        if i0.get("inst_type") != "PERPETUAL_SWAP" or not i0.get("tradable", True):
            continue
        t = tmap.get(i0["symbol"])
        if not t:
            continue
        vol = float(t.get("vv") or 0)
        last = float(t.get("a") or 0)
        oi = float(t.get("oi") or 0) * last
        rows.append((i0["symbol"], i0["base_ccy"], vol, oi))
    rows.sort(key=lambda x: -x[2])
    univ = rows[:top_n]
    print(f"cryptocom: {len(rows)} tradable perps, pulling top {len(univ)}")
    for i, (name, base, vol, oi) in enumerate(univ):
        def fetch(name=name, base=base):
            out, end = [], NOW_MS
            for _ in range(9):  # ~14d/page hourly -> 9 pages > 100d
                u = ("https://api.crypto.com/exchange/v1/public/get-valuations"
                     f"?instrument_name={name}&valuation_type=funding_hist"
                     f"&count=500&end_ts={end}")
                chunk = get(u)["result"]["data"]
                time.sleep(sleep)
                if not chunk:
                    break
                out.extend(chunk)
                end = chunk[-1]["t"] - 1
                if end < NOW_MS - days * 86400 * 1000:
                    break
            return {"base": base, "vol24_usd": vol, "oi_usd": oi, "hist": out}
        cached("cryptocom", name, fetch)
        if (i + 1) % 20 == 0:
            print(f"  cryptocom {i+1}/{len(univ)}")


# ---------------------------------------------------------------- parse caches

def _extract(venue: str, name: str, d: dict, hist: list):
    """-> (ts_seconds, rate, per_row_interval_or_None, base_symbol)."""
    iv = None
    if venue == "gate":
        ts = np.array([h["t"] for h in hist], float)
        r = np.array([float(h["r"]) for h in hist])
        base = name.replace("_USDT", "")
    elif venue == "mexc":
        ts = np.array([h["settleTime"] / 1000 for h in hist], float)
        r = np.array([float(h["fundingRate"]) for h in hist])
        iv = np.array([float(h.get("collectCycle") or 8) for h in hist])
        base = name.replace("_USDT", "")
    elif venue == "dydx":
        ts = np.array([pd.Timestamp(h["effectiveAt"]).timestamp() for h in hist])
        r = np.array([float(h["rate"]) for h in hist])
        base = name.replace("-USD", "")
    elif venue == "cryptocom":
        ts = np.array([h["t"] / 1000 for h in hist], float)
        r = np.array([float(h["v"]) for h in hist])
        base = d.get("base") or name.replace("USD-PERP", "")
    elif venue == "hyperliquid":
        ts = np.array([h["time"] / 1000 for h in hist], float)
        r = np.array([float(h["fundingRate"]) for h in hist])
        base = name
    else:
        raise ValueError(venue)
    return ts, r, iv, base


def parse_venue(venue: str) -> pd.DataFrame:
    """Rows of pocket stats per contract from the cache."""
    recs = []
    for p in sorted(glob.glob(os.path.join(CACHE, venue, "*.json"))):
        name = os.path.basename(p)[:-5]
        if name.startswith("_"):
            continue
        with open(p) as f:
            d = json.load(f)
        hist = d.get("hist", [])
        if not hist:
            continue
        ts, r, iv, base = _extract(venue, name, d, hist)
        # de-dup (pagination overlap) and sort
        _, idx = np.unique(ts, return_index=True)
        ts, r = ts[idx], r[idx]
        iv = iv[idx] if iv is not None else None
        st = pocket_stats(ts, r, iv)
        if st is None:
            continue
        vol, oi = d.get("vol24_usd"), d.get("oi_usd")
        edge = max(abs(st["ann_funding_90d"]) - HAIRCUT_ANN, 0.0)
        deployable = est = None
        if vol and oi and edge > 0:
            deployable = min(0.01 * vol, 0.02 * oi)
            est = deployable * edge
        recs.append({
            "venue": venue, "contract": name, "coin": normalize_coin(base), **st,
            "day_vol_usd": round(vol) if vol else None,
            "oi_usd": round(oi) if oi else None,
            "deployable_usd": round(deployable) if deployable else None,
            "est_extract_usd_yr": round(est) if est else 0,
        })
    return pd.DataFrame(recs)


def monthly_series(venue: str, contract: str) -> pd.Series | None:
    p = cache_path(venue, contract)
    if not os.path.exists(p):
        return None
    with open(p) as f:
        d = json.load(f)
    hist = d.get("hist", [])
    if not hist:
        return None
    ts, r, iv, _ = _extract(venue, contract, d, hist)
    _, idx = np.unique(ts, return_index=True)
    return monthly_ann(ts[idx], r[idx], iv[idx] if iv is not None else None)


def binance_monthly(symbol: str) -> pd.Series | None:
    files = sorted(glob.glob(f"{RAW}/monthly/fundingRate/{symbol}/*.zip"))
    if not files:
        return None
    parts = []
    for f in files:
        try:
            parts.append(pd.read_csv(f))
        except Exception:
            pass
    if not parts:
        return None
    df = pd.concat(parts, ignore_index=True)
    ts = df["calc_time"].to_numpy(float) / 1000
    r = df["last_funding_rate"].to_numpy(float)
    iv = df["funding_interval_hours"].to_numpy(float) \
        if "funding_interval_hours" in df.columns else None
    return monthly_ann(ts, r, iv)


def pull_hl_monthly(coin: str, months: int = 8, sleep: float = 1.1) -> pd.Series | None:
    """HL hourly funding for one coin (cached), for persistence stats only."""
    def fetch():
        out, start = [], NOW_MS - months * 30 * 86400_000
        for _ in range(30):
            body = json.dumps({"type": "fundingHistory", "coin": coin,
                               "startTime": start}).encode()
            chunk = None
            for attempt in range(6):
                try:
                    req = urllib.request.Request(
                        "https://api.hyperliquid.xyz/info", data=body,
                        headers={"Content-Type": "application/json"})
                    with urllib.request.urlopen(req, timeout=25) as resp:
                        chunk = json.load(resp)
                    break
                except Exception:
                    time.sleep(5.0 * (attempt + 1))
            if chunk is None:
                raise RuntimeError(f"HL fundingHistory failed for {coin}")
            time.sleep(sleep)
            if not chunk:
                break
            out.extend(chunk)
            nxt = chunk[-1]["time"] + 1
            if nxt <= start or len(chunk) < 2:
                break
            start = nxt
            if start > NOW_MS - 3600_000:
                break
        return {"hist": out}
    cached("hyperliquid", coin, fetch)
    return monthly_series("hyperliquid", coin)


# ---------------------------------------------------------------- analyze

BIN_PREFIX = re.compile(r"^(1000000|100000|10000|1000|1M)(?=[A-Z0-9])")


def load_existing() -> pd.DataFrame:
    """Binance + HL scans reshaped to the sweep's row schema."""
    b = pd.read_csv(os.path.join(OUT, "carry_scan.csv"))
    b = b[b["symbol"].str.endswith("USDT")].copy()
    b["coin"] = [normalize_coin(s[:-4]) for s in b["symbol"]]
    b_rows = pd.DataFrame({
        "venue": "binance", "contract": b["symbol"], "coin": b["coin"],
        "months": b["months"], "interval_h": b["interval_h"],
        "ann_funding_all": b["ann_funding_all"], "ann_funding_90d": b["ann_funding_90d"],
        "sign_consistency": b["sign_consistency"], "tstat": b["tstat"],
        "day_vol_usd": b["med_daily_vol_usd"], "oi_usd": b["oi_usd"],
        "deployable_usd": b["deployable_usd"],
        "est_extract_usd_yr": b["est_extract_usd_yr"].fillna(0),
    })
    h = pd.read_csv(os.path.join(OUT, "hl_carry_scan.csv"))
    h["coin_n"] = [normalize_coin(re.sub(r"^k(?=[A-Z])", "", c)) for c in h["coin"]]
    h_rows = pd.DataFrame({
        "venue": "hyperliquid", "contract": h["coin"], "coin": h["coin_n"],
        "months": h["months"], "interval_h": 1.0,
        "ann_funding_all": h["ann_funding_all"], "ann_funding_90d": h["ann_funding_90d"],
        "sign_consistency": h["sign_consistency"], "tstat": h["tstat"],
        "day_vol_usd": h["med_daily_vol_usd"], "oi_usd": h["oi_usd"],
        "deployable_usd": h["deployable_usd"],
        "est_extract_usd_yr": h["est_extract_usd_yr"].fillna(0),
    })
    return pd.concat([b_rows, h_rows], ignore_index=True)


def analyze():
    new = pd.concat([parse_venue(v) for v in ("gate", "mexc", "dydx", "cryptocom")],
                    ignore_index=True)
    old = load_existing()
    allv = pd.concat([old, new], ignore_index=True)
    allv.to_csv(os.path.join(OUT, "venue_funding_pockets.csv"), index=False)

    print("\n=== pocket counts (est extraction > $10k/yr, 2%/yr haircut) ===")
    for v, g in allv.groupby("venue"):
        n10 = (g["est_extract_usd_yr"] > 10_000).sum()
        n50 = (g["est_extract_usd_yr"] > 50_000).sum()
        print(f"  {v:12s} scanned {len(g):4d}  >$10k/yr: {n10:4d}  >$50k/yr: {n50:4d}")

    # ---- coin x venue matrix on 90d annualized funding
    # one contract per (venue, coin): keep the highest-volume one
    allv = allv.sort_values("day_vol_usd", ascending=False) \
               .drop_duplicates(["venue", "coin"], keep="first")
    piv = allv.pivot_table(index="coin", columns="venue", values="ann_funding_90d",
                           aggfunc="first")
    venues = [v for v in ("binance", "hyperliquid", "gate", "mexc", "dydx", "cryptocom")
              if v in piv.columns]
    piv = piv[venues]
    nven = piv.notna().sum(axis=1)
    piv = piv[nven >= 2].copy()
    volpiv = allv.pivot_table(index="coin", columns="venue", values="day_vol_usd",
                              aggfunc="first").reindex(piv.index)

    rows = []
    for coin, r in piv.iterrows():
        have = r.dropna()
        hi_v, lo_v = have.idxmax(), have.idxmin()
        spread = float(have.max() - have.min())
        pair = sorted([hi_v, lo_v])
        acc = [VENUE_ACCESS[v] for v in pair]
        if all(a in ("us-ok", "gray") for a in acc):
            us_class = "both-usish"
        elif any(a in ("us-ok", "gray") for a in acc):
            us_class = "one-usish"
        else:
            us_class = "restricted-pair"
        minvol = float(np.nanmin([volpiv.loc[coin, v] for v in pair]))
        rows.append({"coin": coin, "n_venues": int(len(have)),
                     **{f"ann90_{v}": (round(r[v], 4) if pd.notna(r[v]) else None)
                        for v in venues},
                     "max_spread_ann": round(spread, 4),
                     "spread_hi_venue": hi_v, "spread_lo_venue": lo_v,
                     "pair_us_class": us_class,
                     "pair_min_day_vol_usd": round(minvol) if np.isfinite(minvol) else None})
    mat = pd.DataFrame(rows).sort_values("max_spread_ann", ascending=False)

    # ---- persistence stats for the top spreads (monthly-mean spread sign)
    LIQ_FLOOR = 250_000  # ignore pairs whose thinner leg trades <$250k/day
    top_global = mat[mat["pair_min_day_vol_usd"] >= LIQ_FLOOR].head(30)
    top_usish = mat[(mat["pair_us_class"] == "both-usish")
                    & (mat["pair_min_day_vol_usd"] >= 100_000)].head(15)
    top = pd.concat([top_global, top_usish]).drop_duplicates("coin")
    contract_of = {(r["venue"], r["coin"]): r["contract"] for _, r in allv.iterrows()}

    def series_for(venue, coin):
        c = contract_of.get((venue, coin))
        if c is None:
            return None
        try:
            if venue == "binance":
                return binance_monthly(c)
            if venue == "hyperliquid":
                return pull_hl_monthly(c)
            return monthly_series(venue, c)
        except Exception as e:
            print(f"  persistence: {venue}/{coin}: {type(e).__name__}: {e}",
                  file=sys.stderr)
            return None

    pers = []
    for _, r in top.iterrows():
        a, b = r["spread_hi_venue"], r["spread_lo_venue"]
        sa, sb = series_for(a, r["coin"]), series_for(b, r["coin"])
        n = mspread = cons = None
        if sa is not None and sb is not None:
            common = sa.index.intersection(sb.index)
            if len(common) >= 2:
                d = (sa[common] - sb[common]).astype(float)
                n = int(len(d))
                mspread = float(d.mean())
                cons = float((np.sign(d) == np.sign(d.mean())).mean())
        pers.append({"coin": r["coin"], "n_common_months": n,
                     "monthly_spread_mean": round(mspread, 4) if mspread is not None else None,
                     "monthly_sign_persist": round(cons, 2) if cons is not None else None})
    pers = pd.DataFrame(pers)
    mat = mat.merge(pers, on="coin", how="left")
    mat.to_csv(os.path.join(OUT, "venue_funding_matrix.csv"), index=False)

    print(f"\nmatrix: {len(mat)} coins on >=2 venues "
          f"({(mat['n_venues'] >= 3).sum()} on >=3, {(mat['n_venues'] >= 4).sum()} on >=4)")
    with pd.option_context("display.width", 250, "display.max_columns", 30):
        print("\nTop 25 by max pairwise 90d spread (liquidity-floored rows have persistence):")
        cols = ["coin", "n_venues", "max_spread_ann", "spread_hi_venue", "spread_lo_venue",
                "pair_us_class", "pair_min_day_vol_usd", "n_common_months",
                "monthly_spread_mean", "monthly_sign_persist"]
        print(mat[cols].head(25).to_string(index=False))
        usish = mat[(mat["pair_us_class"] == "both-usish")
                    & (mat["pair_min_day_vol_usd"].fillna(0) >= LIQ_FLOOR)]
        print("\nTop both-usish pairs (liquid legs):")
        print(usish[cols].head(15).to_string(index=False))


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "analyze"
    if cmd == "pull":
        {"gate": pull_gate, "mexc": pull_mexc, "dydx": pull_dydx,
         "cdc": pull_cdc}[sys.argv[2]]()
    elif cmd == "analyze":
        analyze()
    else:
        raise SystemExit(f"unknown cmd {cmd}")

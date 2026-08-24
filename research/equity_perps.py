"""Equity / pre-market / TradFi perp funding pockets on Gate + MEXC.

Follow-up to findings/venue-funding-sweep.md follow-up #1. RESEARCH-ONLY:
both venues bar US persons; this maps the pocket ecology, no execution intent.

Universe definition (venue-native metadata, not name guessing):
  Gate:  /futures/usdt/contracts field `contract_type` in
         {stocks, indices, commodities, forex, metals}; `is_pre_market` flags
         pre-IPO names (ANTHROPIC, OPENAI, ANDURIL, NEURALINK, KALSHI, ...).
  MEXC:  /contract/detail field `type == 2` (stock/index/commodity class),
         USDT-settled, state==0; plus a manual add-list of commodity perps
         that MEXC types as crypto (SILVER, XAU, XAUT, COPPER, PAXG, XPT, XPD).
         `indexOrigin` per contract records the settlement index sources.

Stats: same pocket math as research/venue_funding_sweep.py (imported), incl.
the per-row funding-interval fix. Extras here:
  - weekend vs weekday funding (does funding keep printing / stay rich while
    the underlying market is closed?)
  - US-session vs off-session payments for an unambiguous US-stock subset
  - Gate vs MEXC same-underlying daily funding co-movement (corr of daily
    annualized funding, levels and diffs)
  - category ecology (listed stock / pre-IPO / lev-ETF / index / metal / ...)
  - capacity sizing with the standard min(1% vol, 2% OI) heuristic.

Usage:
  .venv/bin/python research/equity_perps.py pull gate|mexc
  .venv/bin/python research/equity_perps.py analyze
"""
import json
import os
import sys
import time

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import venue_funding_sweep as vfs  # noqa: E402  (reuse get/cached/stats/cache)

OUT = os.path.join(HERE, "..", "reports")
CACHE = vfs.CACHE
NOW_S = int(time.time())

MEXC_EXTRA_COMMODITY = ["SILVER_USDT", "XAU_USDT", "XAUT_USDT", "COPPER_USDT",
                        "PAXG_USDT", "XPT_USDT", "XPD_USDT"]

# unambiguous US-listed mega/large caps for the session-hours test
US_TICKERS = {"AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "TSLA", "NFLX",
              "AMD", "COIN", "HOOD", "MSTR", "PLTR", "CRCL", "ORCL", "AVGO",
              "INTC", "MU", "SPY", "QQQ", "APP", "ARM", "UBER", "SNOW", "SOFI"}

# Gate name -> underlying overrides (xStocks X-suffix and specials). Trailing-X
# stripping is NOT safe (RTX, VRTX, FCX, LRCX, TJX are real tickers), so the
# xStock aliases are explicit.
GATE_UNDER = {
    "AAPLX": "AAPL", "AMZNX": "AMZN", "GOOGLX": "GOOGL", "METAX": "META",
    "NVDAX": "NVDA", "TSLAX": "TSLA", "MSTRX": "MSTR", "COINX": "COIN",
    "HOODX": "HOOD", "CRCLX": "CRCL", "ORCLX": "ORCL", "PLTRX": "PLTR",
    "QQQX": "QQQ", "SPYX": "SPY", "TQQQX": "TQQQ", "SPCX": "SPCX",
    "DFDVX": "DFDV",
}


def _fresh(venue, name, fn, max_age_h=24):
    p = vfs.cache_path(venue, name)
    if os.path.exists(p) and NOW_S - os.path.getmtime(p) < max_age_h * 3600:
        with open(p) as f:
            return json.load(f)
    v = fn()
    with open(p, "w") as f:
        json.dump(v, f)
    return v


# ---------------------------------------------------------------- universes

def gate_universe() -> pd.DataFrame:
    contracts = _fresh("gate", "_contracts", lambda: vfs.get(
        "https://api.gateio.ws/api/v4/futures/usdt/contracts"))
    tickers = _fresh("gate", "_tickers", lambda: vfs.get(
        "https://api.gateio.ws/api/v4/futures/usdt/tickers"))
    tmap = {t["contract"]: t for t in tickers}
    rows = []
    for c in contracts:
        ct = c.get("contract_type")
        if ct not in ("stocks", "indices", "commodities", "forex", "metals"):
            continue
        if c.get("in_delisting"):
            continue
        t = tmap.get(c["name"], {})
        vol = float(t.get("volume_24h_settle") or 0)
        oi = float(t.get("total_size") or 0) * float(c.get("quanto_multiplier") or 0) \
            * float(t.get("mark_price") or 0)
        base = c["name"].replace("_USDT", "")
        cat = "preipo" if (c.get("is_pre_market") and ct == "stocks") else ct
        rows.append({"venue": "gate", "contract": c["name"],
                     "under": GATE_UNDER.get(base, base), "category": cat,
                     "funding_interval_h": int(c.get("funding_interval") or 0) / 3600,
                     "create_time": int(c.get("create_time") or 0),
                     "day_vol_usd": vol, "oi_usd": oi})
    return pd.DataFrame(rows)


def mexc_universe() -> pd.DataFrame:
    detail = _fresh("mexc", "_detail", lambda: vfs.get(
        "https://contract.mexc.com/api/v1/contract/detail"))["data"]
    tick = _fresh("mexc", "_ticker", lambda: vfs.get(
        "https://contract.mexc.com/api/v1/contract/ticker"))["data"]
    tmap = {t["symbol"]: t for t in tick}
    rows = []
    for d in detail:
        sym = d["symbol"]
        is_class = (str(d.get("type")) == "2")
        if not (is_class or sym in MEXC_EXTRA_COMMODITY):
            continue
        if d.get("settleCoin") != "USDT" or d.get("state") != 0:
            continue
        t = tmap.get(sym, {})
        vol = float(t.get("amount24") or 0)
        oi = float(t.get("holdVol") or 0) * float(d.get("contractSize") or 0) \
            * float(t.get("lastPrice") or 0)
        disp = (d.get("displayNameEn") or sym).split("_")[0]
        under = disp
        if sym in ("SPX500_USDT", "NAS100_USDT", "US30_USDT", "JP225_USDT",
                   "HK50_USDT", "GER40_USDT", "UK100_USDT", "KR200_USDT"):
            cat = "indices"
        elif sym in ("USOIL_USDT", "UKOIL_USDT", "NGAS_USDT", "ALUMINUM_USDT",
                     "USO_USDT") or sym in MEXC_EXTRA_COMMODITY:
            cat = "commodities"
        else:
            cat = "stocks"
        rows.append({"venue": "mexc", "contract": sym, "under": under,
                     "category": cat, "funding_interval_h": np.nan,
                     "create_time": int(d.get("createTime") or 0) // 1000,
                     "day_vol_usd": vol, "oi_usd": oi,
                     "index_origin": ";".join(d.get("indexOrigin") or [])})
    return pd.DataFrame(rows)


# ---------------------------------------------------------------- pulls

def pull_gate(sleep: float = 0.12):
    uni = gate_universe()
    print(f"gate: {len(uni)} non-crypto contracts")
    for i, r in enumerate(uni.itertuples()):
        name, ct = r.contract, r.create_time
        def fetch(name=name, ct=ct):
            base = ("https://api.gateio.ws/api/v4/futures/usdt/funding_rate"
                    f"?contract={name}&limit=1000")
            out, end, failed = [], NOW_S, 0
            for _ in range(12):  # 12 x 35d chunks ~ 420d max
                start = end - 35 * 86400
                try:
                    chunk = vfs.get(f"{base}&from={start}&to={end}", retries=2)
                except Exception:
                    failed += 1
                    chunk = []
                    if failed >= 2:
                        break
                time.sleep(sleep)
                out.extend(chunk)
                end = start - 1
                if end < ct or (not chunk and out):
                    break
            if not out:  # fallback: recent-window default (~30d)
                try:
                    out = vfs.get(base, retries=2)
                    time.sleep(sleep)
                except Exception:
                    out = []
            return {"vol24_usd": r.day_vol_usd, "oi_usd": r.oi_usd, "hist": out}
        vfs.cached("gate", name, fetch)
        if (i + 1) % 25 == 0:
            print(f"  gate {i+1}/{len(uni)}", flush=True)


def pull_gate_index(sleep: float = 0.25):
    """Index constituents per Gate contract (settlement-mechanics evidence)."""
    uni = gate_universe()
    for i, r in enumerate(uni.itertuples()):
        name = r.contract
        def fetch(name=name):
            try:
                d = vfs.get("https://api.gateio.ws/api/v4/futures/usdt/"
                            f"index_constituents/{name}", retries=2)
            except Exception as e:
                d = {"error": str(e)}
            time.sleep(sleep)
            return d
        vfs.cached("gateidx", name, fetch)
        if (i + 1) % 50 == 0:
            print(f"  gateidx {i+1}/{len(uni)}", flush=True)


def pull_mexc(sleep: float = 0.35):
    uni = mexc_universe()
    print(f"mexc: {len(uni)} equity-class contracts")
    for i, r in enumerate(uni.itertuples()):
        name = r.contract
        def fetch(name=name):
            hist = []
            for page in range(1, 8):
                u = ("https://contract.mexc.com/api/v1/contract/funding_rate/"
                     f"history?symbol={name}&page_num={page}&page_size=1000")
                resp = vfs.get(u)
                time.sleep(sleep)
                chunk = (resp.get("data") or {}).get("resultList") or []
                hist.extend(chunk)
                if len(chunk) < 1000:
                    break
            return {"vol24_usd": r.day_vol_usd, "oi_usd": r.oi_usd, "hist": hist}
        vfs.cached("mexc", name, fetch)
        if (i + 1) % 25 == 0:
            print(f"  mexc {i+1}/{len(uni)}", flush=True)


# ---------------------------------------------------------------- analyze

def _load(venue: str, contract: str):
    p = vfs.cache_path(venue, contract)
    if not os.path.exists(p):
        return None
    with open(p) as f:
        d = json.load(f)
    hist = d.get("hist", [])
    if not hist:
        return None
    ts, r, iv, _ = vfs._extract(venue, contract, d, hist)
    _, idx = np.unique(ts, return_index=True)
    ts, r = ts[idx], r[idx]
    iv = iv[idx] if iv is not None else None
    return ts, r, iv


def weekend_split(ts, r, iv):
    """Mean annualized funding for weekend (Sat/Sun UTC) vs weekday payments."""
    ivr = vfs.per_row_interval(ts, iv)
    ann = r * (vfs.HOURS_YR / ivr)
    dow = pd.to_datetime(ts, unit="s").dayofweek
    we, wd = ann[np.isin(dow, [5, 6])], ann[~np.isin(dow, [5, 6])]
    if len(we) < 10 or len(wd) < 10:
        return None
    return {"ann_weekend": float(we.mean()), "ann_weekday": float(wd.mean()),
            "n_weekend": len(we), "n_weekday": len(wd),
            "absann_weekend": float(np.abs(we).mean()),
            "absann_weekday": float(np.abs(wd).mean())}


def us_session_split(ts, r, iv):
    """Payments timestamped inside US cash session (13:30-20:00 UTC, Mon-Fri;
    a 16:00 or 20:00 UTC print covers an interval overlapping the session)."""
    ivr = vfs.per_row_interval(ts, iv)
    ann = r * (vfs.HOURS_YR / ivr)
    dt = pd.to_datetime(ts, unit="s")
    hour = dt.hour + dt.minute / 60
    in_sess = (~np.isin(dt.dayofweek, [5, 6])) & (np.asarray(hour) > 13.5) \
        & (np.asarray(hour) <= 20.0)
    a, b = ann[in_sess], ann[~in_sess]
    if len(a) < 10 or len(b) < 10:
        return None
    return {"ann_us_session": float(a.mean()), "ann_off_session": float(b.mean()),
            "n_sess": len(a), "n_off": len(b)}


def daily_ann(ts, r, iv) -> pd.Series:
    """Per-UTC-day funding: sum of rates that day * 365 (annualized)."""
    s = pd.Series(r, index=pd.to_datetime(ts, unit="s").normalize())
    return s.groupby(level=0).sum() * 365.0


TRADFI_FEEDS = {"MASSIVE", "INFOWAY", "GATETRADFI", "ITICK", "ALLTICK",
                "PYTH", "KAIKO", "INFOWAYSTOCK", "INFOWAYCOMMON"}


def gate_tradfi_weight(contract: str):
    """Share of Gate index weight on real-market data feeds (vs other crypto
    venues' perps of the same synthetic). None if constituents unavailable."""
    p = vfs.cache_path("gateidx", contract)
    if not os.path.exists(p):
        return None
    with open(p) as f:
        d = json.load(f)
    cons = d.get("constituents")
    if not cons:
        return None
    tw = tot = 0.0
    for c in cons:
        w = float(c.get("weight") or 0)
        tot += w
        if c.get("exchange", "").upper() in TRADFI_FEEDS:
            tw += w
    return tw / tot if tot > 0 else None


def mexc_has_tradfi(index_origin: str):
    if not index_origin:
        return None
    srcs = {s.strip().upper() for s in index_origin.split(";") if s.strip()}
    if not srcs:
        return None
    return bool(srcs & TRADFI_FEEDS)


BN_DIR = os.path.join(CACHE, "binance_stock")


def binance_stock_data():
    """{symbol: (ts, rate, iv)} from the downloaded Binance funding zips
    (stock/index/commodity perps Binance launched Jan-Apr 2026)."""
    import glob
    out = {}
    if not os.path.isdir(BN_DIR):
        return out
    syms = sorted({os.path.basename(p).split("-fundingRate-")[0]
                   for p in glob.glob(os.path.join(BN_DIR, "*.zip"))})
    for sym in syms:
        parts = []
        for p in sorted(glob.glob(os.path.join(BN_DIR, f"{sym}-fundingRate-*.zip"))):
            try:
                df = pd.read_csv(p)
                if "calc_time" not in df.columns:  # headerless variant
                    df = pd.read_csv(p, header=None, names=[
                        "calc_time", "funding_interval_hours", "last_funding_rate"])
                parts.append(df)
            except Exception:
                pass
        if not parts:
            continue
        df = pd.concat(parts, ignore_index=True)
        ts = df["calc_time"].to_numpy(float) / 1000
        rate = df["last_funding_rate"].to_numpy(float)
        iv = df["funding_interval_hours"].to_numpy(float) \
            if "funding_interval_hours" in df.columns else None
        order = np.argsort(ts)
        out[sym] = (ts[order], rate[order],
                    iv[order] if iv is not None else None)
    return out


def analyze():
    uni = pd.concat([gate_universe(), mexc_universe()], ignore_index=True)
    recs, series = [], {}
    for r in uni.itertuples():
        loaded = _load(r.venue, r.contract)
        row = {"venue": r.venue, "contract": r.contract, "under": r.under,
               "category": r.category,
               "day_vol_usd": round(r.day_vol_usd), "oi_usd": round(r.oi_usd),
               "index_origin": getattr(r, "index_origin", "") or ""}
        if loaded is None:
            row["status"] = "no_history"
            recs.append(row)
            continue
        ts, rate, iv = loaded
        st = vfs.pocket_stats(ts, rate, iv)
        if st is None:
            row["status"] = "too_young"
            row["n_payments"] = len(rate)
            recs.append(row)
            continue
        row["status"] = "ok"
        row.update(st)
        if r.venue == "gate":
            # Gate prints +0.01%/interval when premium ~ 0 (measured: median 81%
            # of stock-perp payments are exactly +0.0001). Excess over that
            # mechanical baseline isolates genuine positioning pressure.
            baseline = 0.0001 * vfs.HOURS_YR / st["interval_h"]
            row["ann90_excess_baseline"] = round(st["ann_funding_90d"] - baseline, 4)
        edge = max(abs(st["ann_funding_90d"]) - vfs.HAIRCUT_ANN, 0.0)
        deployable = min(0.01 * r.day_vol_usd, 0.02 * r.oi_usd)
        row["deployable_usd"] = round(deployable)
        row["est_extract_usd_yr"] = round(deployable * edge)
        ws = weekend_split(ts, rate, iv)
        if ws:
            row.update({k: (round(v, 4) if isinstance(v, float) else v)
                        for k, v in ws.items()})
        us = us_session_split(ts, rate, iv)
        if us and r.under in US_TICKERS:
            row.update({k: (round(v, 4) if isinstance(v, float) else v)
                        for k, v in us.items()})
        series[(r.venue, r.under)] = daily_ann(ts, rate, iv)
        if r.venue == "gate":
            row["tradfi_index_weight"] = gate_tradfi_weight(r.contract)
        else:
            row["index_has_tradfi"] = mexc_has_tradfi(row["index_origin"])
        recs.append(row)
    # ---- Binance leg (funding levels only; no vol/OI snapshot pulled)
    under_cat = {}
    for r in uni.itertuples():  # gate categories win where both exist
        under_cat.setdefault(r.under.upper(), r.category)
    for sym, (ts, rate, iv) in binance_stock_data().items():
        st = vfs.pocket_stats(ts, rate, iv)
        und = sym[:-4]
        row = {"venue": "binance", "contract": sym, "under": und,
               "category": under_cat.get(und, "stocks"), "index_origin": ""}
        if st is None:
            row["status"] = "too_young"
            row["n_payments"] = len(rate)
        else:
            row["status"] = "ok"
            row.update(st)
            ws = weekend_split(ts, rate, iv)
            if ws:
                row.update({k: (round(v, 4) if isinstance(v, float) else v)
                            for k, v in ws.items()})
            series[("binance", und)] = daily_ann(ts, rate, iv)
        recs.append(row)

    df = pd.DataFrame(recs)
    df = df.sort_values(["est_extract_usd_yr"], ascending=False)
    df.to_csv(os.path.join(OUT, "equity_perps.csv"), index=False)
    ok = df[df["status"] == "ok"].copy()

    print(f"universe: {len(uni)} contracts ({(uni.venue=='gate').sum()} gate, "
          f"{(uni.venue=='mexc').sum()} mexc); with stats: {len(ok)}")

    print("\n=== category ecology (contracts with >=60 payments) ===")
    g = ok.groupby(["venue", "category"]).agg(
        n=("contract", "size"),
        med_ann90=("ann_funding_90d", "median"),
        med_absann90=("ann_funding_90d", lambda s: s.abs().median()),
        share_neg=("ann_funding_90d", lambda s: (s < 0).mean()),
        med_vol=("day_vol_usd", "median"),
        n_pockets=("est_extract_usd_yr", lambda s: (s > 10_000).sum()),
        sum_extract=("est_extract_usd_yr", "sum"))
    print(g.round(3).to_string())

    print("\n=== top 25 by est extraction ===")
    cols = ["venue", "contract", "category", "months", "interval_h",
            "ann_funding_all", "ann_funding_90d", "sign_consistency", "tstat",
            "day_vol_usd", "oi_usd", "est_extract_usd_yr"]
    print(ok[cols].head(25).to_string(index=False))

    if "ann90_excess_baseline" in ok.columns:
        ge = ok[(ok.venue == "gate") & ok.ann90_excess_baseline.notna()]
        print("\n=== gate: excess funding over +0.01%/interval baseline ===")
        print(f"n={len(ge)}, median excess {ge.ann90_excess_baseline.median():+.3f}, "
              f"share within +-3%/yr of baseline: "
              f"{(ge.ann90_excess_baseline.abs() < 0.03).mean():.0%}")
        ex = ge.reindex(ge.ann90_excess_baseline.abs()
                        .sort_values(ascending=False).index)
        print(ex[["contract", "category", "interval_h", "ann_funding_90d",
                  "ann90_excess_baseline", "sign_consistency",
                  "day_vol_usd"]].head(15).to_string(index=False))

    print("\n=== weekend vs weekday (contracts with both splits) ===")
    w = ok.dropna(subset=["ann_weekend", "ann_weekday"]).copy()
    print(f"n={len(w)}; median ann weekday {w['ann_weekday'].median():+.3f} "
          f"vs weekend {w['ann_weekend'].median():+.3f}")
    print(f"median |ann| weekday {w['absann_weekday'].median():.3f} "
          f"vs weekend {w['absann_weekend'].median():.3f}")
    w["same_sign"] = np.sign(w.ann_weekend) == np.sign(w.ann_weekday)
    print(f"weekend/weekday same funding sign: {w['same_sign'].mean():.0%}")
    for cat, gg in w.groupby("category"):
        if len(gg) >= 5:
            print(f"  {cat:12s} n={len(gg):3d} wd {gg.ann_weekday.median():+.3f} "
                  f"we {gg.ann_weekend.median():+.3f} "
                  f"|wd| {gg.absann_weekday.median():.3f} |we| {gg.absann_weekend.median():.3f}")

    print("\n=== US session vs off-session (US mega-cap subset) ===")
    u = ok.dropna(subset=["ann_us_session"]) if "ann_us_session" in ok else pd.DataFrame()
    if len(u):
        print(u[["venue", "contract", "ann_funding_90d", "ann_us_session",
                 "ann_off_session", "n_sess", "n_off"]].to_string(index=False))
        print(f"median in-session {u.ann_us_session.median():+.3f} "
              f"vs off {u.ann_off_session.median():+.3f} (n={len(u)})")

    print("\n=== cross-venue co-movement (same underlying, daily ann funding) ===")
    rows = []
    for va, vb in (("gate", "mexc"), ("gate", "binance"), ("mexc", "binance")):
        ua = {k[1] for k in series if k[0] == va}
        ub = {k[1] for k in series if k[0] == vb}
        for und in sorted(ua & ub):
            a, b = series[(va, und)], series[(vb, und)]
            common = a.index.intersection(b.index)
            if len(common) < 30:
                continue
            aa, bb = a[common], b[common]
            lvl = float(np.corrcoef(aa, bb)[0, 1]) \
                if aa.std() > 0 and bb.std() > 0 else np.nan
            da, db = aa.diff().dropna(), bb.diff().dropna()
            dif = float(np.corrcoef(da, db)[0, 1]) \
                if da.std() > 0 and db.std() > 0 else np.nan
            rows.append({"pair": f"{va}-{vb}", "under": und, "n_days": len(common),
                         f"mean_ann_a": round(float(aa.mean()), 3),
                         f"mean_ann_b": round(float(bb.mean()), 3),
                         "spread_ann": round(float((aa - bb).mean()), 3),
                         "corr_level": round(lvl, 2), "corr_diff": round(dif, 2)})
    co = pd.DataFrame(rows)
    if len(co):
        co.to_csv(os.path.join(OUT, "equity_perps_comove.csv"), index=False)
        for pair, gg in co.groupby("pair"):
            print(f"  {pair}: n={len(gg)} unders, median corr_level "
                  f"{gg.corr_level.median():.2f}, median corr_diff "
                  f"{gg.corr_diff.median():.2f}, median spread (a-b) "
                  f"{gg.spread_ann.median():+.3f}, median |spread| "
                  f"{gg.spread_ann.abs().median():.3f}")
        hi = co[co.corr_level.abs() >= 0.5].sort_values("corr_level",
                                                        ascending=False)
        print(f"\n  unders with |corr_level|>=0.5 ({len(hi)}):")
        if len(hi):
            print(hi.to_string(index=False))

    print("\n=== settlement index composition ===")
    if "tradfi_index_weight" in ok.columns:
        gk = ok[ok.venue == "gate"].dropna(subset=["tradfi_index_weight"])
        for cat, gg in gk.groupby("category"):
            print(f"  gate {cat:12s} n={len(gg):3d} median tradfi index weight "
                  f"{gg.tradfi_index_weight.median():.2f} "
                  f"(share with ZERO tradfi: {(gg.tradfi_index_weight == 0).mean():.0%})")
    if "index_has_tradfi" in ok.columns:
        mk = ok[ok.venue == "mexc"].dropna(subset=["index_has_tradfi"])
        for cat, gg in mk.groupby("category"):
            print(f"  mexc {cat:12s} n={len(gg):3d} share of contracts w/ any "
                  f"tradfi feed in index: {gg.index_has_tradfi.mean():.0%}")

    print("\n=== class sizing ===")
    print(f"total est extraction (all): ${ok.est_extract_usd_yr.sum():,.0f}/yr "
          f"across {(ok.est_extract_usd_yr > 10_000).sum()} pockets >$10k/yr")
    stocks = ok[ok.category.isin(["stocks", "preipo"])]
    print(f"stocks+preipo only: ${stocks.est_extract_usd_yr.sum():,.0f}/yr "
          f"({(stocks.est_extract_usd_yr > 10_000).sum()} pockets >$10k)")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "analyze"
    if cmd == "pull":
        {"gate": pull_gate, "mexc": pull_mexc,
         "gateidx": pull_gate_index}[sys.argv[2]]()
    else:
        analyze()

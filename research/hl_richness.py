"""WHY does Hyperliquid funding run structurally rich — and will it decay?

Extends findings/xvenue_funding.md (HL richer vs Binance on 33/39),
kraken-futures.md (HL richer vs KF on 72% of 137). Four parts:
  1. mechanics  — HL vs Binance funding formula decomposition using HL's own
                  hourly premium (fundingHistory) + Binance premiumIndexKlines.
  2. demand     — OI / premium cross-section, HL-exclusive vs cross-listed.
  3. trend      — month-over-month spread panels vs Binance (11mo) and Kraken
                  Futures (12mo): per-coin + aggregate slopes, half-life.
  4. verdict    — assembled in findings/hl-richness.md.

Usage: .venv/bin/python research/hl_richness.py [pull|mech|demand|trend|all]
"""
import io
import json
import sys
import time
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import requests

ROOT = Path("/home/user/quant")
FUND_DIR = ROOT / "data/raw/monthly/fundingRate"
SCRATCH = Path("/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad")
HL_OLD = SCRATCH / "hl_funding"          # 40 coins, Feb..Jul-2026 (xvenue cache)
HL_JSON = SCRATCH / "hl_cache/funding"   # 177 coins json, Jan-25..Aug-23 2026
HL_EXT = SCRATCH / "hl_ext"              # NEW: Aug-2025..Jan-2026 extension
HLF_KF = SCRATCH / "kf_cache"            # hlfund_*.parquet (11 coins, 13mo) + fund_PF_*
PIK_DIR = SCRATCH / "premidx"            # Binance premiumIndexKlines 1h
OUT = SCRATCH / "hlrich"
for d in (HL_EXT, PIK_DIR, OUT):
    d.mkdir(parents=True, exist_ok=True)
REPORTS = ROOT / "reports"
API = "https://api.hyperliquid.xyz/info"

# ---- constants from docs (verified against data in mech step) ----
I8 = 0.0001          # interest rate per 8h, both venues (docs)
CLAMP = 0.0005       # clamp bound on (i - P), both venues (docs)
HOURS_YR = 8760.0
W8_YR = 1095.0

# xvenue overlap cache: binance_symbol <-> hl_name
OVERLAP = SCRATCH / "overlap.csv"

# coins for the mechanics deep-dive (Binance premiumIndexKlines pulled)
MECH_COINS = {  # hl_name -> binance symbol
    "BTC": "BTCUSDT", "ETH": "ETHUSDT", "SOL": "SOLUSDT", "ZRO": "ZROUSDT",
    "XMR": "XMRUSDT", "TAO": "TAOUSDT", "ZEC": "ZECUSDT", "WLD": "WLDUSDT",
    "NEAR": "NEARUSDT", "ONDO": "ONDOUSDT", "MON": "MONUSDT",
    "kBONK": "1000BONKUSDT", "kPEPE": "1000PEPEUSDT", "HYPE": "HYPEUSDT",
    "AAVE": "AAVEUSDT", "LINK": "LINKUSDT",
}
MECH_MONTHS = ["2026-02", "2026-03", "2026-04", "2026-05", "2026-06", "2026-07"]

EXT_START = int(pd.Timestamp("2025-08-01", tz="UTC").timestamp() * 1000)
EXT_END = int(pd.Timestamp("2026-02-01", tz="UTC").timestamp() * 1000)


def hl_post(payload, retries=6):
    for i in range(retries):
        try:
            r = requests.post(API, json=payload, timeout=30)
            if r.status_code == 200:
                return r.json()
            if r.status_code == 429:
                time.sleep(3 * (i + 1))
            else:
                time.sleep(1.5 * (i + 1))
        except requests.RequestException:
            time.sleep(2 * (i + 1))
    raise RuntimeError(f"HL API failed: {payload}")


# ---------------------------------------------------------------- pull
def pull():
    ov = pd.read_csv(OVERLAP)
    coins = list(ov.head(40).hl_name) + ["PURR", "LIT", "FARTCOIN", "PUMP"]
    coins = list(dict.fromkeys(coins))
    # 1. HL funding extension Aug-2025..Jan-2026
    for coin in coins:
        out = HL_EXT / f"{coin}.csv"
        if out.exists():
            continue
        recs, t0 = [], EXT_START
        while t0 < EXT_END:
            batch = hl_post({"type": "fundingHistory", "coin": coin,
                             "startTime": t0, "endTime": EXT_END})
            if not batch:
                break
            recs.extend(batch)
            last = batch[-1]["time"]
            if last <= t0:
                break
            t0 = last + 1
            if len(batch) < 500:
                break
            time.sleep(0.35)
        f = pd.DataFrame(recs)
        if len(f):
            f = f.drop_duplicates("time").sort_values("time")
        f.to_csv(out, index=False)
        print(f"HL ext {coin}: {len(f)}", flush=True)
        time.sleep(0.35)
    # 2. Binance premiumIndexKlines 5m (1h OHLC/4 biases the time-average;
    #    hourly mean of 5m closes tracks Binance's minute-sampled average)
    for hl, sym in MECH_COINS.items():
        for m in MECH_MONTHS:
            out = PIK_DIR / f"{sym}-5m-{m}.zip"
            if out.exists():
                continue
            url = (f"https://data.binance.vision/data/futures/um/monthly/"
                   f"premiumIndexKlines/{sym}/5m/{sym}-5m-{m}.zip")
            r = requests.get(url, timeout=60)
            if r.status_code == 200:
                out.write_bytes(r.content)
            else:
                print(f"MISS {sym} {m} {r.status_code}", flush=True)
            time.sleep(0.15)
    print("premidx done", flush=True)
    # 3. snapshots
    meta = hl_post({"type": "metaAndAssetCtxs"})
    (OUT / "meta_ctxs.json").write_text(json.dumps(meta))
    spot = hl_post({"type": "spotMetaAndAssetCtxs"})
    (OUT / "spot_ctxs.json").write_text(json.dumps(spot))
    # 4. re-pull corrupted Kraken XBT file
    try:
        pd.read_parquet(HLF_KF / "fund_PF_XBTUSD.parquet")
    except Exception:
        r = requests.get("https://futures.kraken.com/derivatives/api/v4/"
                         "historicalfundingrates?symbol=PF_XBTUSD", timeout=60)
        rows = r.json()["rates"]
        df = pd.DataFrame(rows)
        df["ts"] = pd.to_datetime(df["timestamp"])
        df = df[["ts", "relativeFundingRate"]]
        df.to_parquet(HLF_KF / "fund_PF_XBTUSD.parquet")
        print("KF XBT re-pulled:", len(df), flush=True)
    print("PULL COMPLETE", flush=True)


# ---------------------------------------------------------------- loaders
def load_hl(coin):
    """Merged HL hourly funding (+premium where available), Aug-2025..Aug-2026."""
    frames = []
    p = HL_EXT / f"{coin}.csv"
    if p.exists() and p.stat().st_size > 50:
        frames.append(pd.read_csv(p))
    p = HL_OLD / f"{coin}.csv"
    if p.exists() and p.stat().st_size > 50:
        frames.append(pd.read_csv(p))
    p = HL_JSON / f"{coin}.json"
    if p.exists():
        frames.append(pd.DataFrame(json.loads(p.read_text())))
    kf = HLF_KF / f"hlfund_{coin}.parquet"
    if kf.exists():
        try:
            d = pd.read_parquet(kf)
            d = d.rename(columns={"rate": "fundingRate"})
            d["time"] = pd.to_datetime(d["ts"]).astype("int64") // 10**6
            frames.append(d[["time", "fundingRate"]])
        except Exception:
            pass
    if not frames:
        return None
    d = pd.concat(frames, ignore_index=True)
    d["fundingRate"] = pd.to_numeric(d["fundingRate"])
    if "premium" in d:
        d["premium"] = pd.to_numeric(d["premium"])
    hr = 3600 * 1000
    d["t"] = ((d["time"] + hr // 2) // hr) * hr
    d = d.drop_duplicates("t").sort_values("t").reset_index(drop=True)
    d["ts"] = pd.to_datetime(d["t"], unit="ms", utc=True)
    return d


def load_bn(sym, start=None, end=None):
    frames = []
    fd = FUND_DIR / sym
    if not fd.exists():
        return None
    for z in sorted(fd.glob("*.zip")):
        with zipfile.ZipFile(z) as zf:
            raw = zf.read(zf.namelist()[0])
        d = pd.read_csv(io.BytesIO(raw))
        if "calc_time" not in d.columns:
            d = pd.read_csv(io.BytesIO(raw), header=None,
                            names=["calc_time", "funding_interval_hours",
                                   "last_funding_rate"])
        frames.append(d)
    d = pd.concat(frames, ignore_index=True)
    for c in d.columns:
        d[c] = pd.to_numeric(d[c])
    if start is not None:
        d = d[(d.calc_time >= start) & (d.calc_time < end)]
    hr = 3600 * 1000
    d["t"] = ((d["calc_time"] + hr // 2) // hr) * hr
    d = d.drop_duplicates("t").sort_values("t").reset_index(drop=True)
    d["ts"] = pd.to_datetime(d["t"], unit="ms", utc=True)
    return d


def load_pik(sym):
    """Binance premium index: hourly time-average from 5m kline closes."""
    frames = []
    for m in MECH_MONTHS:
        z = PIK_DIR / f"{sym}-5m-{m}.zip"
        if not z.exists():
            continue
        with zipfile.ZipFile(z) as zf:
            raw = zf.read(zf.namelist()[0])
        k = pd.read_csv(io.BytesIO(raw), header=None)
        if isinstance(k.iloc[0, 0], str) and not str(k.iloc[0, 0]).lstrip("-").isdigit():
            k = k.iloc[1:].reset_index(drop=True)
        k = k.apply(pd.to_numeric, errors="coerce")
        frames.append(k)
    if not frames:
        return None
    k = pd.concat(frames, ignore_index=True)
    k.columns = ["open_time", "open", "high", "low", "close", "v", "close_time",
                 "qv", "n", "tb", "tbq", "ig"][: len(k.columns)]
    k["hour"] = (k["open_time"] // 3600000) * 3600000
    g = k.groupby("hour")["close"].agg(["mean", "size"]).reset_index()
    g = g[g["size"] >= 10]
    g["ts"] = pd.to_datetime(g["hour"], unit="ms", utc=True)
    g = g.rename(columns={"mean": "p_bn"})
    return g[["ts", "p_bn"]]


def f8(p):
    """The documented 8h-equivalent funding function, both venues."""
    return p + np.clip(I8 - p, -CLAMP, CLAMP)


# ---------------------------------------------------------------- mech
def mech():
    rows = []
    for hl_name, sym in MECH_COINS.items():
        hl = load_hl(hl_name)
        if hl is None or "premium" not in hl:
            continue
        h = hl.dropna(subset=["premium"]).copy()
        h = h[(h.ts >= "2026-02-01") & (h.ts < "2026-08-01")]
        if len(h) < 1000:
            continue
        # verify HL formula: fundingRate == f8(premium)/8
        pred = f8(h["premium"].values) / 8.0
        err = np.abs(pred - h["fundingRate"].values)
        # Binance side: hourly premium index
        pik = load_pik(sym)
        bn = load_bn(sym, int(pd.Timestamp("2026-02-01", tz="UTC").timestamp()*1000),
                     int(pd.Timestamp("2026-08-01", tz="UTC").timestamp()*1000))
        if pik is None or bn is None:
            continue
        m = pd.merge(h[["ts", "premium", "fundingRate"]], pik[["ts", "p_bn"]],
                     on="ts", how="inner")
        if len(m) < 1000:
            continue
        # realized annualized funding, matched window
        iv = int(bn["funding_interval_hours"].mode().iloc[0])
        f_bn_ann = bn["last_funding_rate"].sum() / (len(bn) * iv) * HOURS_YR
        f_hl_ann = m["fundingRate"].mean() * HOURS_YR
        # validate Binance reconstruction: per-interval avg premium -> f8
        bnv = bn.copy()
        bnv["win"] = ((bnv["t"] - 1) // (iv * 3600 * 1000) + 1) * (iv * 3600 * 1000)
        pw = pik.copy()
        pw["t"] = pd.DatetimeIndex(pw["ts"]).as_unit("ms").asi8
        pw["win"] = ((pw["t"]) // (iv * 3600 * 1000) + 1) * (iv * 3600 * 1000)
        # Binance averages the premium index with linearly increasing weights
        # toward the funding time: P_avg = sum(k*P_k)/sum(k)
        pw = pw.sort_values("t")
        pw["rk"] = pw.groupby("win")["t"].rank()
        pw["wp"] = pw["rk"] * pw["p_bn"]
        pavg = (pw.groupby("win")["wp"].sum() / pw.groupby("win")["rk"].sum()
                ).rename("p_bn")
        bnv = bnv.set_index("win").join(pavg, how="inner")
        bn_pred = f8(bnv["p_bn"].values) * iv / 8.0
        bn_err = np.abs(bn_pred - bnv["last_funding_rate"].values)
        # decomposition on matched hourly premiums:
        # spread = f_HL - f_BN(cf hourly)  [demand: premium gap thru formula]
        #        + f_BN(cf hourly) - f_BN(actual)  [cadence/averaging residual]
        f_hl_cf = np.mean(f8(m["premium"].values)) / 8.0 * HOURS_YR
        f_bn_cf = np.mean(f8(m["p_bn"].values)) / 8.0 * HOURS_YR
        prem_gap_raw = (m["premium"].mean() - m["p_bn"].mean())  # 8h-rate units
        # pinned shares
        dz_hl = ((m["premium"] >= I8 - CLAMP) & (m["premium"] <= I8 + CLAMP)).mean()
        dz_bn = ((m["p_bn"] >= I8 - CLAMP) & (m["p_bn"] <= I8 + CLAMP)).mean()
        floor_hl = (np.abs(h["fundingRate"] - I8 / 8) < 1e-9).mean()
        floor_bn = (np.abs(bn["last_funding_rate"] - I8 * iv / 8) < 1e-9).mean()
        rows.append(dict(
            section="mech", coin=hl_name, binance_symbol=sym, n_hours=len(m),
            bn_interval_h=iv,
            hl_formula_medabs_err=float(np.median(err)),
            bn_recon_medabs_err=float(np.median(bn_err)),
            f_hl_ann=round(f_hl_ann, 4), f_bn_ann=round(f_bn_ann, 4),
            spread_ann=round(f_hl_ann - f_bn_ann, 4),
            f_hl_cf_ann=round(f_hl_cf, 4), f_bn_cf_ann=round(f_bn_cf, 4),
            demand_component=round(f_hl_cf - f_bn_cf, 4),
            cadence_component=round(f_bn_cf - f_bn_ann, 4),
            mean_prem_hl_bps=round(m["premium"].mean() * 1e4, 3),
            mean_prem_bn_bps=round(m["p_bn"].mean() * 1e4, 3),
            prem_gap_ann=round(prem_gap_raw * W8_YR, 4),
            prem_pos_share_hl=round((m["premium"] > 0).mean(), 3),
            prem_pos_share_bn=round((m["p_bn"] > 0).mean(), 3),
            deadzone_share_hl=round(dz_hl, 3), deadzone_share_bn=round(dz_bn, 3),
            floor_pin_share_hl=round(floor_hl, 3),
            floor_pin_share_bn=round(floor_bn, 3),
        ))
        print(f"mech {hl_name} done", flush=True)
    df = pd.DataFrame(rows)
    df.to_csv(OUT / "mech.csv", index=False)
    pd.set_option("display.width", 260)
    print(df.to_string())
    return df


# ---------------------------------------------------------------- demand
def demand():
    meta = json.loads((OUT / "meta_ctxs.json").read_text())
    universe, ctxs = meta[0]["universe"], meta[1]
    bn_bases = set()
    for d in FUND_DIR.iterdir():
        if not d.name.endswith("USDT"):
            continue
        b = d.name[:-4]
        for pref in ("1000000", "1M", "1000"):
            if b.startswith(pref) and len(b) > len(pref):
                b = b[len(pref):]
                break
        bn_bases.add(b.upper())
    rows = []
    for u, c in zip(universe, ctxs):
        if u.get("isDelisted"):
            continue
        name = u["name"]
        key = name[1:] if (name.startswith("k") and name[1:].isupper()) else name
        on_bn = key.upper() in bn_bases
        mark = float(c.get("markPx") or 0)
        oi_ntl = float(c.get("openInterest") or 0) * mark
        rows.append(dict(coin=name, on_binance=on_bn,
                         funding_hr=float(c.get("funding") or 0),
                         premium=float(c.get("premium") or 0) if c.get("premium") else np.nan,
                         oi_ntl=oi_ntl, day_vlm=float(c.get("dayNtlVlm") or 0),
                         mark=mark, oracle=float(c.get("oraclePx") or 0)))
    snap = pd.DataFrame(rows)
    # realized 7-month funding for all 177 from the json cache
    ann = {}
    for p in HL_JSON.glob("*.json"):
        try:
            d = pd.DataFrame(json.loads(p.read_text()))
            if len(d) < 24 * 30:
                continue
            fr = pd.to_numeric(d["fundingRate"])
            el_yr = (d["time"].max() - d["time"].min()) / (365.25 * 24 * 3600 * 1000)
            ann[p.stem] = fr.sum() / max(el_yr, 1e-9)
        except Exception:
            pass
    snap["ann_funding_7mo"] = snap["coin"].map(ann)
    snap["section"] = "demand_snapshot"
    snap.to_csv(OUT / "demand.csv", index=False)
    g = snap.dropna(subset=["ann_funding_7mo"]).groupby("on_binance")["ann_funding_7mo"]
    print(g.describe())
    from scipy import stats
    a = snap[snap.on_binance & snap.ann_funding_7mo.notna()]["ann_funding_7mo"]
    b = snap[~snap.on_binance & snap.ann_funding_7mo.notna()]["ann_funding_7mo"]
    print("exclusive vs cross-listed: t=", stats.ttest_ind(a, b, equal_var=False),
          " mannwhitney=", stats.mannwhitneyu(a, b))
    return snap


# ---------------------------------------------------------------- trend
def trend():
    ov = pd.read_csv(OVERLAP)
    ov = ov.head(40)
    kf_syms = {p.name[5:-8]: p for p in HLF_KF.glob("fund_PF_*.parquet")}
    rows_panel, rows_coin = [], []
    for _, r in ov.iterrows():
        coin, sym = r.hl_name, r.binance_symbol
        hl = load_hl(coin)
        if hl is None:
            continue
        hl = hl[(hl.ts >= "2025-09-01") & (hl.ts < "2026-09-01")].copy()
        hl["month"] = hl.ts.dt.to_period("M")
        # monthly HL ann funding (require >=600 hours in month)
        hm = hl.groupby("month").agg(f=("fundingRate", "mean"),
                                     n=("fundingRate", "size"))
        hm = hm[hm.n >= 600]
        hm["hl_ann"] = hm.f * HOURS_YR
        # Binance
        bn = load_bn(sym)
        bn = bn[(bn.ts >= "2025-09-01")]
        bn["month"] = bn.ts.dt.to_period("M")
        bm = bn.groupby("month").apply(
            lambda g: g.last_funding_rate.sum() / (g.funding_interval_hours.sum())
            * HOURS_YR, include_groups=False).rename("bn_ann")
        bcnt = bn.groupby("month").funding_interval_hours.sum().rename("bn_hours")
        bm = pd.concat([bm, bcnt], axis=1)
        bm = bm[bm.bn_hours >= 600]["bn_ann"]
        # Kraken
        base = coin[1:] if (coin.startswith("k") and coin[1:].isupper()) else coin
        kf_key = f"PF_{'XBT' if base == 'BTC' else base}USD"
        km = None
        if kf_key in kf_syms:
            try:
                k = pd.read_parquet(kf_syms[kf_key])
                k["ts"] = pd.to_datetime(k["ts"], utc=True)
                k = k[k.ts >= "2025-09-01"]
                k["month"] = k.ts.dt.to_period("M")
                kg = k.groupby("month").agg(f=("relativeFundingRate", "mean"),
                                            n=("relativeFundingRate", "size"))
                kg = kg[kg.n >= 600]
                km = kg.f * HOURS_YR
            except Exception:
                km = None
        j = hm[["hl_ann"]].join(bm, how="left")
        if km is not None:
            j = j.join(km.rename("kf_ann"), how="left")
        else:
            j["kf_ann"] = np.nan
        j["spread_bn"] = j.hl_ann - j.bn_ann
        j["spread_kf"] = j.hl_ann - j.kf_ann
        j["coin"] = coin
        j = j.reset_index()
        rows_panel.append(j)
        # per-coin slopes
        for col in ("spread_bn", "spread_kf", "hl_ann"):
            s = j.dropna(subset=[col])
            if len(s) < 8:
                continue
            x = np.arange(len(s), dtype=float)
            y = s[col].values
            b1, b0 = np.polyfit(x, y, 1)
            resid = y - (b0 + b1 * x)
            se = np.sqrt(np.sum(resid**2) / max(len(s) - 2, 1) /
                         np.sum((x - x.mean())**2))
            rows_coin.append(dict(section="trend_coin", coin=coin, series=col,
                                  n_months=len(s), mean=round(np.mean(y), 4),
                                  first3=round(np.mean(y[:3]), 4),
                                  last3=round(np.mean(y[-3:]), 4),
                                  slope_per_mo=round(b1, 5),
                                  slope_t=round(b1 / se, 2) if se > 0 else np.nan))
        print(f"trend {coin} done", flush=True)
    panel = pd.concat(rows_panel, ignore_index=True)
    panel.to_csv(OUT / "trend_panel.csv", index=False)
    pd.DataFrame(rows_coin).to_csv(OUT / "trend_coin.csv", index=False)
    # aggregate: equal-weight mean spread per month over coins with full panels
    agg_rows = []
    for col, minm in (("spread_bn", 10), ("spread_kf", 11), ("hl_ann", 11)):
        ok = panel.groupby("coin")[col].count()
        keep = ok[ok >= minm].index
        sub = panel[panel.coin.isin(keep)]
        a = sub.groupby("month")[col].mean().dropna()
        x = np.arange(len(a), dtype=float)
        y = a.values
        b1, b0 = np.polyfit(x, y, 1)
        resid = y - (b0 + b1 * x)
        se = np.sqrt(np.sum(resid**2) / max(len(a) - 2, 1) /
                     np.sum((x - x.mean())**2))
        half = np.nan
        if b1 < 0 and np.mean(y) > 0:
            half = (np.mean(y[-3:]) / 2) / (-b1)  # months to halve last-3 level, linear
        agg_rows.append(dict(section="trend_agg", series=col, n_coins=len(keep),
                             n_months=len(a),
                             months=" ".join(str(m) for m in a.index),
                             values=" ".join(f"{v:.4f}" for v in y),
                             mean=round(np.mean(y), 4),
                             slope_per_mo=round(b1, 5),
                             slope_t=round(b1 / se, 2) if se > 0 else np.nan,
                             linear_halflife_mo=round(half, 1) if half == half else np.nan))
    agg = pd.DataFrame(agg_rows)
    agg.to_csv(OUT / "trend_agg.csv", index=False)
    print(agg.to_string())
    return panel, agg


# ---------------------------------------------------------------- xsec
def xsec():
    """Cross-section: per-coin mean HL-BN spread vs OI ratio, Binance L/S
    ratio (2026-08-20 metrics day), and HL premium stats."""
    panel = pd.read_csv(OUT / "trend_panel.csv")
    sp = panel.groupby("coin")["spread_bn"].mean().rename("mean_spread_bn")
    ov = pd.read_csv(OVERLAP).head(40).set_index("hl_name")
    meta = json.loads((OUT / "meta_ctxs.json").read_text())
    hl_oi = {}
    for u, c in zip(meta[0]["universe"], meta[1]):
        if not u.get("isDelisted"):
            hl_oi[u["name"]] = float(c.get("openInterest") or 0) * float(c.get("markPx") or 0)
    rows = []
    for coin, spread in sp.items():
        if coin not in ov.index:
            continue
        sym = ov.loc[coin, "binance_symbol"]
        mfile = ROOT / f"data/raw/daily/metrics/{sym}/{sym}-metrics-2026-08-20.zip"
        bn_oi = bn_ls = bn_top_ls = np.nan
        if mfile.exists():
            with zipfile.ZipFile(mfile) as zf:
                md = pd.read_csv(io.BytesIO(zf.read(zf.namelist()[0])))
            bn_oi = md["sum_open_interest_value"].mean()
            bn_ls = md["count_long_short_ratio"].mean()
            bn_top_ls = md["sum_toptrader_long_short_ratio"].mean()
        # HL premium stats over Feb-Jul from merged history
        h = load_hl(coin)
        prem_mean = prem_pos = np.nan
        if h is not None and "premium" in h:
            hh = h.dropna(subset=["premium"])
            hh = hh[(hh.ts >= "2026-02-01") & (hh.ts < "2026-08-01")]
            if len(hh) > 1000:
                prem_mean = hh["premium"].mean() * 1e4
                prem_pos = (hh["premium"] > 0).mean()
        rows.append(dict(section="xsec", coin=coin, binance_symbol=sym,
                         mean_spread_bn=round(spread, 4),
                         hl_oi_ntl=round(hl_oi.get(coin, np.nan), 0),
                         bn_oi_val=round(bn_oi, 0),
                         oi_ratio_hl_bn=round(hl_oi.get(coin, np.nan) / bn_oi, 4)
                         if bn_oi == bn_oi and bn_oi > 0 else np.nan,
                         bn_ls_ratio=round(bn_ls, 3),
                         bn_toptrader_ls=round(bn_top_ls, 3),
                         hl_prem_mean_bps=round(prem_mean, 3),
                         hl_prem_pos_share=round(prem_pos, 3)))
    x = pd.DataFrame(rows)
    x.to_csv(OUT / "xsec.csv", index=False)
    v = x.dropna(subset=["mean_spread_bn", "oi_ratio_hl_bn"])
    from scipy import stats as st
    if len(v) > 5:
        r1 = st.spearmanr(v.mean_spread_bn, v.oi_ratio_hl_bn)
        print("spearman spread vs OI ratio:", r1)
    v2 = x.dropna(subset=["mean_spread_bn", "bn_ls_ratio"])
    if len(v2) > 5:
        print("spearman spread vs BN L/S:", st.spearmanr(v2.mean_spread_bn, v2.bn_ls_ratio))
    print(x.to_string())
    return x


if __name__ == "__main__":
    step = sys.argv[1] if len(sys.argv) > 1 else "all"
    if step in ("pull", "all"):
        pull()
    if step in ("mech", "all"):
        mech()
    if step in ("demand", "all"):
        demand()
    if step in ("trend", "all"):
        trend()
    if step in ("xsec", "all"):
        xsec()

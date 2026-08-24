"""Cross-venue funding spread: Binance vs Hyperliquid (hypothesis 4).

Trade priced: long perp on venue paying less funding / short perp on venue
paying more. Delta-neutral, no spot required. Spread = binance - hyperliquid
funding accrued per common 8h UTC window.

Usage: .venv/bin/python research/xvenue_funding.py [step]
  steps: overlap | pull | analyze | all
"""
import io
import json
import os
import sys
import time
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import requests

ROOT = Path("/home/user/quant")
FUND_DIR = ROOT / "data/raw/monthly/fundingRate"
KLINE_DIR = ROOT / "data/raw/monthly/klines"
SCRATCH = Path("/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad")
HL_CACHE = SCRATCH / "hl_funding"
HL_CACHE.mkdir(parents=True, exist_ok=True)
REPORTS = ROOT / "reports"
API = "https://api.hyperliquid.xyz/info"

# Common analysis window (Binance local archive ends 2026-07)
START_MS = int(pd.Timestamp("2026-02-01", tz="UTC").timestamp() * 1000)
END_MS = int(pd.Timestamp("2026-08-01", tz="UTC").timestamp() * 1000)

N_COINS = 40


def hl_post(payload, retries=5):
    for i in range(retries):
        try:
            r = requests.post(API, json=payload, timeout=30)
            if r.status_code == 200:
                return r.json()
            time.sleep(2 * (i + 1))
        except requests.RequestException:
            time.sleep(2 * (i + 1))
    raise RuntimeError(f"HL API failed: {payload}")


def binance_base(sym):
    """BTCUSDT -> (base, multiplier). Handles 1000/1000000/1M prefixes."""
    base = sym[:-4]  # strip USDT
    for pref, mult in (("1000000", 1_000_000), ("1M", 1_000_000), ("1000", 1000)):
        if base.startswith(pref) and len(base) > len(pref):
            rest = base[len(pref):]
            # avoid stripping numeric tickers like "1000X" wrongly? 1000XUSDT -> base "1000X"
            # Keep both interpretations; return stripped.
            return rest, mult
    return base, 1


def build_overlap():
    bin_syms = sorted(d.name for d in FUND_DIR.iterdir() if d.is_dir())
    meta = hl_post({"type": "metaAndAssetCtxs"})
    universe, ctxs = meta[0]["universe"], meta[1]
    hl = {}
    for u, c in zip(universe, ctxs):
        if u.get("isDelisted"):
            continue
        name = u["name"]
        # HL kX prefix = 1000x
        if name.startswith("k") and name[1:].isupper() and len(name) > 1:
            key, mult = name[1:], 1000
        else:
            key, mult = name, 1
        hl[key.upper()] = dict(hl_name=name, hl_mult=mult,
                               hl_day_vlm=float(c.get("dayNtlVlm", 0) or 0),
                               hl_oi_ntl=float(c.get("openInterest", 0) or 0) * float(c.get("markPx", 0) or 0))
    rows = []
    for sym in bin_syms:
        if not sym.endswith("USDT"):
            continue
        base, bmult = binance_base(sym)
        h = hl.get(base.upper())
        if h is None and bmult != 1:
            # try unstripped (e.g. Binance "1000X" is an actual ticker)
            h = hl.get(sym[:-4].upper())
            if h is not None:
                bmult = 1
        if h is None:
            continue
        rows.append(dict(binance_symbol=sym, base=base.upper(), bin_mult=bmult, **h))
    df = pd.DataFrame(rows)

    # Binance quote volume from Jul-2026 daily klines
    qvols = []
    for sym in df.binance_symbol:
        z = KLINE_DIR / sym / "1d" / f"{sym}-1d-2026-07.zip"
        qv = np.nan
        if z.exists():
            try:
                with zipfile.ZipFile(z) as zf:
                    raw = zf.read(zf.namelist()[0])
                k = pd.read_csv(io.BytesIO(raw), header=None)
                if isinstance(k.iloc[0, 0], str) and not str(k.iloc[0, 0]).isdigit():
                    k = k.iloc[1:].reset_index(drop=True)
                qv = pd.to_numeric(k[7]).mean()  # avg daily quote volume
            except Exception:
                pass
        qvols.append(qv)
    df["bin_day_qvol"] = qvols
    df["min_day_vlm"] = df[["bin_day_qvol", "hl_day_vlm"]].min(axis=1)
    df = df.sort_values("min_day_vlm", ascending=False).reset_index(drop=True)
    df.to_csv(SCRATCH / "overlap.csv", index=False)
    print(f"Binance USDT perps: {len(bin_syms)}, HL live perps: {len(hl)}, overlap: {len(df)}")
    print(df.head(45)[["binance_symbol", "hl_name", "bin_mult", "hl_mult",
                       "bin_day_qvol", "hl_day_vlm"]].to_string())
    return df


def pull_hl(df):
    top = df.head(N_COINS)
    for _, row in top.iterrows():
        coin = row.hl_name
        out = HL_CACHE / f"{coin}.csv"
        if out.exists():
            continue
        recs, t0 = [], START_MS
        while t0 < END_MS:
            batch = hl_post({"type": "fundingHistory", "coin": coin,
                             "startTime": t0, "endTime": END_MS})
            if not batch:
                break
            recs.extend(batch)
            last = batch[-1]["time"]
            if last <= t0:
                break
            t0 = last + 1
            if len(batch) < 500:
                break
            time.sleep(0.15)
        f = pd.DataFrame(recs)
        if len(f):
            f = f.drop_duplicates("time").sort_values("time")
        f.to_csv(out, index=False)
        print(f"{coin}: {len(f)} hourly funding recs")
        time.sleep(0.15)


def load_binance_funding(sym):
    frames = []
    for z in sorted((FUND_DIR / sym).glob("*.zip")):
        with zipfile.ZipFile(z) as zf:
            raw = zf.read(zf.namelist()[0])
        d = pd.read_csv(io.BytesIO(raw))
        if "calc_time" not in d.columns:  # headerless
            d = pd.read_csv(io.BytesIO(raw), header=None,
                            names=["calc_time", "funding_interval_hours", "last_funding_rate"])
        frames.append(d)
    d = pd.concat(frames, ignore_index=True)
    d["calc_time"] = pd.to_numeric(d["calc_time"])
    d["last_funding_rate"] = pd.to_numeric(d["last_funding_rate"])
    d = d[(d.calc_time >= START_MS) & (d.calc_time < END_MS)].sort_values("calc_time")
    return d


def analyze(df):
    top = df.head(N_COINS)
    results = []
    HOURS_YR = 8760.0
    for _, row in top.iterrows():
        sym, coin = row.binance_symbol, row.hl_name
        hf_path = HL_CACHE / f"{coin}.csv"
        if not hf_path.exists() or hf_path.stat().st_size < 50:
            continue
        hl = pd.read_csv(hf_path)
        hl["fundingRate"] = pd.to_numeric(hl["fundingRate"])
        bn = load_binance_funding(sym)
        if len(bn) < 30 or len(hl) < 200:
            continue
        # bucket into common 8h UTC windows (window END time as label).
        # Round timestamps to the nearest hour first: raw payment times carry
        # ms jitter (00:00:00.001 vs 16:00:00.000) that otherwise flips
        # boundary payments into the wrong window. A payment at exactly the
        # boundary belongs to the window it closes (funding pays for the
        # PRECEDING interval on both venues).
        w = 8 * 3600 * 1000
        hr = 3600 * 1000
        hl["t"] = ((hl["time"] + hr // 2) // hr) * hr
        bn["t"] = ((bn["calc_time"] + hr // 2) // hr) * hr
        hl["win"] = ((hl["t"] - 1) // w + 1) * w
        bn["win"] = ((bn["t"] - 1) // w + 1) * w
        hs = hl.groupby("win")["fundingRate"].agg(["sum", "count"])
        bs = bn.groupby("win")["last_funding_rate"].agg(["sum", "count"])
        m = hs.join(bs, lsuffix="_hl", rsuffix="_bn", how="inner")
        # keep only complete windows (HL should have 8 hourly payments;
        # Binance count = 8/interval_hours)
        iv = int(bn["funding_interval_hours"].mode().iloc[0])
        exp_bn = max(8 // max(iv, 1), 1)
        m = m[(m["count_hl"] == 8) & (m["count_bn"] == exp_bn)]
        if len(m) < 90:
            continue
        m["spread"] = m["sum_bn"] - m["sum_hl"]  # per-8h; + = binance pays more
        ann = 3 * 365  # 8h windows per year
        mean_spread_ann = m["spread"].mean() * ann
        bn_ann = m["sum_bn"].mean() * ann
        hl_ann = m["sum_hl"].mean() * ann
        sd = m["spread"].std()
        t = m["spread"].mean() / (sd / np.sqrt(len(m))) if sd > 0 else np.nan
        sign = np.sign(mean_spread_ann)
        sign_cons = (np.sign(m["spread"]) == sign).mean()
        # monthly persistence
        mm = m.copy()
        mm["month"] = pd.to_datetime(mm.index, unit="ms", utc=True).to_period("M")
        mo = mm.groupby("month")["spread"].mean()
        mo_persist = (np.sign(mo) == sign).mean()
        ac1 = m["spread"].autocorr(1)
        gross = abs(mean_spread_ann)
        net = gross - 0.036  # 30bps round trip monthly = 3.6%/yr
        results.append(dict(
            binance_symbol=sym, hl_name=coin, n_windows=len(m),
            months=len(mo),
            bin_funding_ann=round(bn_ann, 4), hl_funding_ann=round(hl_ann, 4),
            mean_spread_ann=round(mean_spread_ann, 4),
            gross_abs_ann=round(gross, 4), net_ann_after_fees=round(net, 4),
            t_stat=round(t, 2), sign_consistency=round(sign_cons, 3),
            monthly_sign_persist=round(mo_persist, 3), autocorr1=round(ac1, 3),
            bin_day_qvol=round(row.bin_day_qvol, 0), hl_day_vlm=round(row.hl_day_vlm, 0),
            hl_oi_ntl=round(row.hl_oi_ntl, 0),
            min_day_vlm=round(row.min_day_vlm, 0),
        ))
    out = pd.DataFrame(results).sort_values("net_ann_after_fees", ascending=False)
    REPORTS.mkdir(exist_ok=True)
    out.to_csv(REPORTS / "xvenue_funding.csv", index=False)
    pd.set_option("display.width", 250)
    print(out.to_string())
    return out


if __name__ == "__main__":
    step = sys.argv[1] if len(sys.argv) > 1 else "all"
    if step in ("overlap", "all", "pull", "analyze"):
        ov_path = SCRATCH / "overlap.csv"
        if step == "overlap" or not ov_path.exists():
            ov = build_overlap()
        else:
            ov = pd.read_csv(ov_path)
    if step in ("pull", "all"):
        pull_hl(ov)
    if step in ("analyze", "all"):
        analyze(ov)

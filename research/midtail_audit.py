"""Alignment audit of the mid-tail cross-venue funding pairs (all lane pairs).

Spawned by findings/coti-anatomy.md follow-up #4: the top-20 restricted spreads
were 14/20 window-artifact mirages; the 6-27%/yr mid-tail may survive better.
Job (data hygiene, no tuning):
  * For every pair in reports/venue_funding_matrix.csv recompute the spread on
    matched event timestamps with per-row funding intervals (reusing the
    coti_anatomy/venue_funding_sweep machinery).
  * Survivor requires >=4 common calendar months, |aligned 90d| >= 6%/yr,
    >=70% monthly sign persistence agreeing with the aligned sign.
  * Basis-dislocation flag: any leg's perp-vs-index basis or the cross-venue
    perp price disagreement > 1% (COTI broken-peg signature) => unharvestable.
  * Honest lane TOTAL: aligned est $/yr by venue-lane, vs snapshot estimate.

Usage:
  .venv/bin/python research/midtail_audit.py audit      # pass 1: aligned stats
  .venv/bin/python research/midtail_audit.py fetchprem  # binance premium files
  .venv/bin/python research/midtail_audit.py final      # verdicts + csv + totals

Outputs: reports/midtail_audit.csv (all lane pairs, band-labeled),
findings/midtail-audit.md (written by hand).
"""
import glob
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import zipfile

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

from coti_anatomy import (binance_funding, daily_funding, ann_spread,  # noqa: E402
                          monthly_ann_f)
from venue_funding_sweep import normalize_coin, VENUE_ACCESS  # noqa: E402

RAW = os.path.join(ROOT, "data", "raw")
OUT = os.path.join(ROOT, "reports")
SCRATCH = "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad"
CACHE = os.path.join(SCRATCH, "vfs_cache")
HL_FALLBACK = os.path.join(SCRATCH, "hl_cache", "funding")
MA = os.path.join(SCRATCH, "midtail_audit")
os.makedirs(MA, exist_ok=True)
os.makedirs(os.path.join(MA, "premidx"), exist_ok=True)

BV = "https://data.binance.vision"
COST_ANN = 0.036          # 4-leg taker roundtrip amortized (sweep/anatomy convention)
DISLOC_THRESH = 0.01
PREFIX = re.compile(r"^(1000000|100000|10000|1000|1M)(?=[A-Z])")


def lane_label(hi, lo):
    a = {VENUE_ACCESS[hi], VENUE_ACCESS[lo]}
    if "restricted" in a:
        return "restricted"
    if "gray" in a:
        return "gray"
    return "us-accessible"


def band_label(s):
    s = abs(s)
    if s < 0.06:
        return "sub-cost"
    if s <= 0.27:
        return "midtail"
    return "large"


def prefix_factor(contract_base):
    m = PREFIX.match(contract_base.upper())
    if not m:
        return 1.0
    g = m.group(1)
    return 1e6 if g == "1M" else float(g)


# ------------------------------------------------------------- contract maps

def contract_map():
    """(venue, coin) -> dict(contract, vol24, oi). Highest-vol contract wins."""
    cm = {}

    def put(venue, contract, base, vol, oi):
        coin = normalize_coin(re.sub(r"^k(?=[A-Z])", "", base))
        k = (venue, coin)
        if k not in cm or (vol or 0) > (cm[k]["vol24"] or 0):
            cm[k] = {"contract": contract, "vol24": vol, "oi": oi}

    for venue, suf in (("gate", "_USDT"), ("mexc", "_USDT"),
                       ("dydx", "-USD"), ("cryptocom", "USD-PERP")):
        for p in glob.glob(os.path.join(CACHE, venue, "*.json")):
            name = os.path.basename(p)[:-5]
            if name.startswith("_"):
                continue
            with open(p) as f:
                d = json.load(f)
            if not d.get("hist"):
                continue
            base = d.get("base") or name.replace(suf, "")
            put(venue, name, base, d.get("vol24_usd"), d.get("oi_usd"))

    b = pd.read_csv(os.path.join(OUT, "carry_scan.csv"))
    b = b[b.symbol.str.endswith("USDT")]
    for r in b.itertuples():
        put("binance", r.symbol, r.symbol[:-4], r.med_daily_vol_usd, r.oi_usd)

    h = pd.read_csv(os.path.join(OUT, "hl_carry_scan.csv"))
    for r in h.itertuples():
        put("hyperliquid", r.coin, r.coin, r.med_daily_vol_usd, r.oi_usd)
    return cm


# ------------------------------------------------------------- funding loaders

def snap_iv(ts):
    stds = np.array([1.0, 2.0, 4.0, 8.0])
    dt = np.diff(ts) / 3600.0
    dt = np.concatenate([[dt[0] if len(dt) else 8.0], dt])
    return stds[np.abs(np.log(np.clip(dt, 0.1, None))[:, None]
                       - np.log(stds)[None, :]).argmin(axis=1)]


def load_funding(venue, contract):
    """-> DataFrame(ts, rate, iv_h) hourly-rounded, deduped, or None."""
    if venue == "binance":
        return binance_funding(contract)
    p = os.path.join(CACHE, venue, contract + ".json")
    hist = None
    if os.path.exists(p):
        with open(p) as f:
            hist = json.load(f).get("hist")
    if venue == "hyperliquid" and not hist:
        p2 = os.path.join(HL_FALLBACK, contract + ".json")
        if os.path.exists(p2):
            with open(p2) as f:
                hist = json.load(f)
    if not hist:
        return None
    iv = None
    if venue == "mexc":
        ts = np.array([h["settleTime"] / 1000 for h in hist], float)
        r = np.array([float(h["fundingRate"]) for h in hist])
        iv = np.array([float(h.get("collectCycle") or 8) for h in hist])
    elif venue == "gate":
        ts = np.array([float(h["t"]) for h in hist])
        r = np.array([float(h["r"]) for h in hist])
    elif venue == "dydx":
        ts = np.array([pd.Timestamp(h["effectiveAt"]).timestamp() for h in hist])
        r = np.array([float(h["rate"]) for h in hist])
    elif venue == "cryptocom":
        ts = np.array([h["t"] / 1000 for h in hist], float)
        r = np.array([float(h["v"]) for h in hist])
    elif venue == "hyperliquid":
        ts = np.array([h["time"] / 1000 for h in hist], float)
        r = np.array([float(h["fundingRate"]) for h in hist])
    else:
        raise ValueError(venue)
    order = np.argsort(ts)
    ts, r = ts[order], r[order]
    if iv is not None:
        iv = iv[order]
    _, idx = np.unique(ts, return_index=True)
    ts, r = ts[idx], r[idx]
    iv = iv[idx] if iv is not None else snap_iv(ts)
    df = pd.DataFrame({"ts": pd.to_datetime(ts, unit="s").round("h"),
                       "rate": r, "iv_h": iv})
    return df.drop_duplicates("ts").reset_index(drop=True)


# ------------------------------------------------------------- snapshot basis

def basis_maps(cm):
    """(venue, coin) -> perp-vs-index basis; (venue, coin) -> normalized price."""
    basis, px = {}, {}

    with open(os.path.join(CACHE, "gate", "_tickers.json")) as f:
        for t in json.load(f):
            base = t["contract"].replace("_USDT", "")
            coin = normalize_coin(base)
            try:
                last, idx = float(t["last"]), float(t["index_price"])
            except (KeyError, ValueError):
                continue
            if idx > 0 and last > 0:
                basis[("gate", coin)] = last / idx - 1
                px[("gate", coin)] = last / prefix_factor(base)

    with open(os.path.join(CACHE, "mexc", "_ticker.json")) as f:
        for t in json.load(f)["data"]:
            base = t["symbol"].replace("_USDT", "")
            coin = normalize_coin(base)
            last, idx = t.get("lastPrice"), t.get("indexPrice")
            if last and idx:
                basis[("mexc", coin)] = last / idx - 1
                px[("mexc", coin)] = last / prefix_factor(base)

    with open(os.path.join(SCRATCH, "hl_ctxs.json")) as f:
        meta, ctxs = json.load(f)
        for u, c in zip(meta["universe"], ctxs):
            base = re.sub(r"^k(?=[A-Z])", "1000", u["name"])
            coin = normalize_coin(re.sub(r"^k(?=[A-Z])", "", u["name"]))
            try:
                mark, oracle = float(c["markPx"]), float(c["oraclePx"])
            except (KeyError, TypeError, ValueError):
                continue
            if oracle > 0:
                basis[("hyperliquid", coin)] = mark / oracle - 1
                px[("hyperliquid", coin)] = mark / prefix_factor(base)

    with open(os.path.join(CACHE, "cryptocom", "_tickers.json")) as f:
        for t in json.load(f)["result"]["data"]:
            i = t["i"]
            if not i.endswith("USD-PERP"):
                continue
            base = i.replace("USD-PERP", "")
            coin = normalize_coin(base)
            try:
                last = float(t["a"])
            except (TypeError, ValueError):
                continue
            px[("cryptocom", coin)] = last / prefix_factor(base)

    with open(os.path.join(CACHE, "dydx", "_markets.json")) as f:
        for name, mkt in json.load(f)["markets"].items():
            coin = normalize_coin(name.replace("-USD", ""))
            try:
                px[("dydx", coin)] = float(mkt["oraclePrice"])
            except (KeyError, TypeError, ValueError):
                pass

    # binance premium-index daily files fetched by fetchprem
    for p in glob.glob(os.path.join(MA, "premidx", "*.zip")):
        sym = os.path.basename(p).split("-1h-")[0]
        coin = normalize_coin(sym[:-4])
        try:
            with zipfile.ZipFile(p) as z:
                raw = z.read(z.namelist()[0])
            df = pd.read_csv(io.BytesIO(raw), header=None)
            if isinstance(df.iloc[0, 0], str):
                df = pd.read_csv(io.BytesIO(raw))
            vals = pd.to_numeric(df.iloc[:, 4], errors="coerce").dropna()
            if len(vals):
                basis[("binance", coin)] = float(vals.mean())
        except Exception:
            pass
    return basis, px


# ------------------------------------------------------------- pass 1: audit

def audit():
    mat = pd.read_csv(os.path.join(OUT, "venue_funding_matrix.csv"))
    lane = mat.dropna(subset=["max_spread_ann", "spread_hi_venue",
                              "spread_lo_venue"]).copy()
    cm = contract_map()
    try:
        top20 = set(pd.read_csv(os.path.join(OUT, "coti_anatomy.csv")).coin)
    except Exception:
        top20 = set()

    rows = []
    for r in lane.itertuples():
        hi, lo = r.spread_hi_venue, r.spread_lo_venue
        rec = {
            "coin": r.coin, "hi_venue": hi, "lo_venue": lo,
            "snapshot_spread": round(r.max_spread_ann, 4),
            "band": band_label(r.max_spread_ann),
            "venue_lane": lane_label(hi, lo),
            "pair_us_class": r.pair_us_class,
            "in_top20_audit": r.coin in top20,
        }
        legs = {}
        for v in (hi, lo):
            c = cm.get((v, r.coin))
            f = load_funding(v, c["contract"]) if c else None
            if f is None or len(f) < 30:
                legs = None
                break
            legs[v] = (c, f)
        if legs is None:
            rec["verdict"] = "DATA-HOLE"
            rows.append(rec)
            continue

        (chi, fhi), (clo, flo) = legs[hi], legs[lo]
        da, db = daily_funding(fhi), daily_funding(flo)
        t0 = max(da.index.min(), db.index.min())
        t1 = min(da.index.max(), db.index.max())
        overlap_d = (t1 - t0).days
        if overlap_d < 30:
            rec.update({"overlap_days": overlap_d, "verdict": "DATA-HOLE"})
            rows.append(rec)
            continue
        sp90 = ann_spread(da, db, max(t0, t1 - pd.Timedelta(days=90)), t1)
        spall = ann_spread(da, db, t0, t1)
        ma_, mb_ = monthly_ann_f(fhi), monthly_ann_f(flo)
        common = ma_.index.intersection(mb_.index)
        dmo = (ma_[common] - mb_[common]).astype(float)
        n_mo = int(len(dmo))
        mo_mean = float(dmo.mean()) if n_mo else np.nan
        persist = float((np.sign(dmo) == np.sign(mo_mean)).mean()) if n_mo >= 2 else np.nan

        # thin leg = lower-volume leg; conservative capacity on it
        thin = min((chi, clo), key=lambda c: c["vol24"] or 0)
        thin_vol, thin_oi = thin["vol24"] or 0, thin["oi"] or 0
        deploy = min(0.01 * thin_vol, 0.02 * thin_oi)
        est_snap = deploy * max(abs(r.max_spread_ann) - COST_ANN, 0)
        al = mo_mean if n_mo >= 2 else spall
        est_al = deploy * max(abs(al) - COST_ANN, 0) if not np.isnan(al) else np.nan

        rec.update({
            "aligned_90d_spread": round(sp90, 4) if not np.isnan(sp90) else None,
            "aligned_full_spread": round(spall, 4),
            "overlap_days": overlap_d,
            "n_common_months": n_mo,
            "monthly_spread_mean": round(mo_mean, 4) if n_mo else None,
            "sign_persist": round(persist, 2) if not np.isnan(persist) else None,
            "thin_leg_venue": hi if thin is chi else lo,
            "thin_vol_usd": round(thin_vol), "thin_oi_usd": round(thin_oi),
            "thin_vol_oi": round(thin_vol / thin_oi, 2) if thin_oi else None,
            "deployable_usd": round(deploy),
            "est_snapshot_usd_yr": round(est_snap),
            "est_aligned_usd_yr": round(est_al) if not np.isnan(est_al) else None,
        })
        rows.append(rec)

    df = pd.DataFrame(rows)
    df.to_csv(os.path.join(MA, "pass1.csv"), index=False)
    print(df.band.value_counts().to_string())
    print("data-holes:", (df.verdict == "DATA-HOLE").sum() if "verdict" in df else 0)
    need = df[(df.hi_venue == "binance") | (df.lo_venue == "binance")]
    need = need[(df.band != "sub-cost") | (df.aligned_90d_spread.abs() >= 0.05)]
    cmap = contract_map()
    syms = sorted({cmap[("binance", c)]["contract"] for c in need.coin
                   if ("binance", c) in cmap})
    with open(os.path.join(MA, "prem_symbols.txt"), "w") as f:
        f.write("\n".join(syms))
    print(f"binance premium symbols to fetch: {len(syms)}")


# ------------------------------------------------------------- premium fetch

def fetchprem():
    with open(os.path.join(MA, "prem_symbols.txt")) as f:
        syms = [s.strip() for s in f if s.strip()]
    ok = missing = have = 0
    for s in syms:
        got = False
        for day in ("2026-08-22", "2026-08-21", "2026-08-20"):
            dest = os.path.join(MA, "premidx", f"{s}-1h-{day}.zip")
            if os.path.exists(dest):
                have += 1
                got = True
                break
            url = f"{BV}/data/futures/um/daily/premiumIndexKlines/{s}/1h/{s}-1h-{day}.zip"
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "research/0.1"})
                with urllib.request.urlopen(req, timeout=30) as r:
                    blob = r.read()
                with open(dest + ".part", "wb") as fo:
                    fo.write(blob)
                os.replace(dest + ".part", dest)
                ok += 1
                got = True
                break
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    continue
                raise
            finally:
                time.sleep(0.06)
        if not got:
            missing += 1
    print(f"fetched {ok}, cached {have}, missing {missing} / {len(syms)}")


# ------------------------------------------------------------- final verdicts

def final():
    df = pd.read_csv(os.path.join(MA, "pass1.csv"))
    cm = contract_map()
    basis, px = basis_maps(cm)

    b_hi, b_lo, xpx, disloc = [], [], [], []
    for r in df.itertuples():
        bh = basis.get((r.hi_venue, r.coin))
        bl = basis.get((r.lo_venue, r.coin))
        # cross-venue price check only between same-minute snapshots: the HL
        # ctxs snapshot is ~20 min older than the others, and that skew alone
        # produces 1-2% false "dislocations" in a moving market. HL legs are
        # covered by their own same-instant mark-vs-oracle basis instead.
        cross = None
        if "hyperliquid" not in (r.hi_venue, r.lo_venue):
            ph, pl = px.get((r.hi_venue, r.coin)), px.get((r.lo_venue, r.coin))
            cross = (ph / pl - 1) if (ph and pl) else None
        vals = [abs(x) for x in (bh, bl, cross) if x is not None]
        flag = bool(vals and max(vals) > DISLOC_THRESH)
        b_hi.append(bh)
        b_lo.append(bl)
        xpx.append(cross)
        disloc.append(flag)
    df["basis_hi"] = [round(x, 4) if x is not None else None for x in b_hi]
    df["basis_lo"] = [round(x, 4) if x is not None else None for x in b_lo]
    df["cross_px_diff"] = [round(x, 4) if x is not None else None for x in xpx]
    df["disloc_flag"] = disloc

    verdicts = []
    for r in df.itertuples():
        if isinstance(getattr(r, "verdict", None), str) and r.verdict == "DATA-HOLE":
            verdicts.append("DATA-HOLE")
            continue
        sp90 = r.aligned_90d_spread
        n_mo = r.n_common_months
        persist = r.sign_persist
        mo = r.monthly_spread_mean
        have = sp90 is not None and not pd.isna(sp90) \
            and mo is not None and not pd.isna(mo)
        # survival: BOTH aligned estimators (matched-90d and full-window
        # monthly mean) clear the pre-registered 6%/yr band floor, same sign,
        # >=70% monthly sign persistence.
        core = (have and min(abs(sp90), abs(mo)) >= 0.06
                and np.sign(mo) == np.sign(sp90)
                and not pd.isna(persist) and persist >= 0.7)
        if pd.isna(n_mo) or n_mo < 4:
            # too short to confirm either way; call MIRAGE only on positive
            # evidence of collapse (aligned below floor or sign flip vs claim)
            collapsed = (sp90 is None or pd.isna(sp90) or abs(sp90) < 0.06
                         or np.sign(sp90) != np.sign(r.snapshot_spread)
                         or (not pd.isna(persist) and persist < 0.5))
            verdicts.append("MIRAGE" if collapsed else "SHORT-HISTORY")
        elif core and r.disloc_flag:
            verdicts.append("DISLOCATED")
        elif core:
            verdicts.append("SURVIVES")
        else:
            verdicts.append("MIRAGE")
    df["verdict"] = verdicts
    df["audit_gt3m"] = (df.band == "midtail") & (df.thin_vol_usd > 3e6)

    cols = ["coin", "hi_venue", "lo_venue", "band", "venue_lane", "audit_gt3m",
            "in_top20_audit", "snapshot_spread", "aligned_90d_spread",
            "aligned_full_spread", "monthly_spread_mean", "n_common_months",
            "sign_persist", "overlap_days", "thin_leg_venue", "thin_vol_usd",
            "thin_oi_usd", "thin_vol_oi", "deployable_usd", "basis_hi", "basis_lo",
            "cross_px_diff", "disloc_flag", "est_snapshot_usd_yr",
            "est_aligned_usd_yr", "verdict"]
    df = df[[c for c in cols if c in df.columns]]
    df.to_csv(os.path.join(OUT, "midtail_audit.csv"), index=False)

    with pd.option_context("display.width", 250, "display.max_columns", 30):
        mid = df[df.band == "midtail"]
        print("=== midtail verdicts ===")
        print(mid.verdict.value_counts().to_string())
        print("\n=== midtail survivors ===")
        print(mid[mid.verdict == "SURVIVES"].to_string(index=False))
        print("\n=== midtail dislocated ===")
        print(mid[mid.verdict == "DISLOCATED"].to_string(index=False))
        print("\n=== >3M/day subset ===")
        print(mid[mid.audit_gt3m].to_string(index=False))
        print("\n=== honest totals by venue-lane (full lane, all bands) ===")
        ok = df[df.verdict.isin(["SURVIVES", "MIRAGE", "SHORT-HISTORY", "DISLOCATED"])]
        surv_only = df[df.verdict == "SURVIVES"]
        g = ok.groupby("venue_lane").agg(
            n=("coin", "size"),
            snapshot_usd_yr=("est_snapshot_usd_yr", "sum"),
            aligned_usd_yr=("est_aligned_usd_yr", "sum"))
        g["survivors_usd_yr"] = surv_only.groupby("venue_lane").est_aligned_usd_yr.sum()
        g["n_survivors"] = surv_only.groupby("venue_lane").size()
        print(g.fillna(0).round(0).to_string())
        print("\nby lane x band, aligned est:")
        print(ok.pivot_table(index="venue_lane", columns="band",
                             values="est_aligned_usd_yr", aggfunc="sum")
              .fillna(0).round(0).to_string())
        print("\nsurvivors-only by lane x band:")
        print(surv_only.pivot_table(index="venue_lane", columns="band",
                                    values="est_aligned_usd_yr", aggfunc="sum")
              .fillna(0).round(0).to_string())


if __name__ == "__main__":
    {"audit": audit, "fetchprem": fetchprem, "final": final}[sys.argv[1]]()

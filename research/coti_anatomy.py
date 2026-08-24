"""Anatomy of the COTI Binance-MEXC "199%/yr" funding spread (+ top-20 restricted screen).

From findings/venue-funding-sweep.md: COTI showed a 199%/yr Binance-vs-MEXC 90d
funding spread with 90% monthly sign persistence — suspiciously large. Job: find
the catch.

Parts:
  fetch  — pull Binance archive extras (premiumIndexKlines 1h Sep25-Aug26,
           spot 1d klines, one day of futures aggTrades) + MEXC perp/index/spot
           daily klines + a MEXC deals snapshot. All public, direct, small.
  coti   — event-aligned Binance-vs-MEXC funding spread on the common window;
           matched-window 90d recompute; monthly table; funding-only and
           funding+MtM drawdown; basis-vs-index anatomy on both venues;
           volume/OI + trade-print comparison.
  screen — top-20 restricted-venue spread rows from reports/venue_funding_matrix.csv
           recomputed on aligned common windows; wash/vol-OI flags; survival verdicts.

Usage: .venv/bin/python research/coti_anatomy.py fetch|coti|screen
Outputs: reports/coti_anatomy.csv, findings/coti-anatomy.md (written by hand).
"""
import glob
import io
import json
import os
import sys
import time
import urllib.request
import zipfile

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
RAW = os.path.join(ROOT, "data", "raw")
OUT = os.path.join(ROOT, "reports")
SCRATCH = "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad"
CACHE = os.path.join(SCRATCH, "vfs_cache")          # sweep's funding caches
CA = os.path.join(SCRATCH, "coti_anatomy")          # this study's own cache
os.makedirs(CA, exist_ok=True)

BV = "https://data.binance.vision"
HOURS_YR = 8760.0

# ------------------------------------------------------------------ helpers

def get_json(url, timeout=25, retries=4):
    for a in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "research/0.1"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except Exception:
            if a == retries - 1:
                raise
            time.sleep(2 * (a + 1))


def get_bin(url, timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": "research/0.1"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def cached_json(name, fn):
    p = os.path.join(CA, name + ".json")
    if os.path.exists(p):
        with open(p) as f:
            return json.load(f)
    v = fn()
    with open(p, "w") as f:
        json.dump(v, f)
    return v


def fetch_zip(rel, dest):
    """Download one data.binance.vision zip to dest (skip if present/404)."""
    if os.path.exists(dest):
        return "have"
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    try:
        blob = get_bin(f"{BV}/{rel}")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return "404"
        raise
    with open(dest + ".part", "wb") as f:
        f.write(blob)
    os.replace(dest + ".part", dest)
    return "ok"


KLINE_COLS = ["open_time", "open", "high", "low", "close", "volume", "close_time",
              "quote_volume", "count", "taker_buy_volume", "taker_buy_quote_volume",
              "ignore"]


def read_kline_zip(path):
    with zipfile.ZipFile(path) as z:
        raw = z.read(z.namelist()[0])
    df = pd.read_csv(io.BytesIO(raw), header=None)
    if isinstance(df.iloc[0, 0], str):  # header row present
        df = pd.read_csv(io.BytesIO(raw))
        df.columns = KLINE_COLS[: len(df.columns)]
    else:
        df.columns = KLINE_COLS[: len(df.columns)]
    df = df.apply(pd.to_numeric, errors="coerce")
    # 2025+ spot archive files carry microsecond timestamps
    for c in ("open_time", "close_time"):
        if c in df.columns and df[c].iloc[0] > 1e14:
            df[c] = df[c] // 1000
    return df


# ------------------------------------------------------------------ funding loaders

def binance_funding(symbol):
    files = sorted(glob.glob(f"{RAW}/monthly/fundingRate/{symbol}/*.zip"))
    if not files:
        return None
    df = pd.concat([pd.read_csv(f) for f in files], ignore_index=True)
    df["ts"] = pd.to_datetime((df["calc_time"] // 1000) * 1000, unit="ms").dt.round("h")
    df = df.sort_values("ts").drop_duplicates("ts")
    return pd.DataFrame({"ts": df["ts"], "rate": df["last_funding_rate"].astype(float),
                         "iv_h": df["funding_interval_hours"].astype(float)})


def cache_funding(venue, contract):
    p = os.path.join(CACHE, venue, contract + ".json")
    if not os.path.exists(p):
        return None
    with open(p) as f:
        d = json.load(f)
    h = d.get("hist", [])
    if not h:
        return None
    if venue == "mexc":
        df = pd.DataFrame({"ts": pd.to_datetime([x["settleTime"] for x in h], unit="ms"),
                           "rate": [float(x["fundingRate"]) for x in h],
                           "iv_h": [float(x.get("collectCycle") or 8) for x in h]})
    elif venue == "gate":
        df = pd.DataFrame({"ts": pd.to_datetime([x["t"] for x in h], unit="s"),
                           "rate": [float(x["r"]) for x in h]})
        df = df.sort_values("ts")
        dt = df["ts"].diff().dt.total_seconds().div(3600).bfill()
        stds = np.array([1.0, 2.0, 4.0, 8.0])
        df["iv_h"] = stds[np.abs(np.log(dt.clip(lower=0.1).to_numpy())[:, None]
                                 - np.log(stds)[None, :]).argmin(axis=1)]
    else:
        raise ValueError(venue)
    df["ts"] = df["ts"].dt.round("h")
    return df.sort_values("ts").drop_duplicates("ts").reset_index(drop=True)


def venue_meta(venue, contract):
    p = os.path.join(CACHE, venue, contract + ".json")
    if not os.path.exists(p):
        return {}
    with open(p) as f:
        d = json.load(f)
    return {"vol24": d.get("vol24_usd"), "oi": d.get("oi_usd")}


def daily_funding(df):
    """Funding series -> daily summed rate (per-day funding paid by longs)."""
    s = df.set_index("ts")["rate"]
    return s.resample("D").sum()


def ann_spread(fa, fb, t0, t1):
    """Annualized (sum(a) - sum(b)) / years over [t0, t1]. Both daily series."""
    a = fa.loc[t0:t1].sum()
    b = fb.loc[t0:t1].sum()
    yrs = (t1 - t0).days / 365.0
    if yrs <= 0:
        return np.nan
    return (a - b) / yrs


def monthly_ann_f(df):
    """Calendar-month annualized funding, >=60% coverage months."""
    s = df.set_index("ts")
    ann_i = s["rate"] * (HOURS_YR / s["iv_h"])
    per = ann_i.index.to_period("M")
    g = ann_i.groupby(per)
    iv_m = s["iv_h"].groupby(per).median()
    keep = g.count() >= 0.6 * (30 * 24 / iv_m)
    return g.mean()[keep]


# ------------------------------------------------------------------ fetch

def fetch():
    # Binance premium index klines (perp-vs-index basis, official series)
    tasks = []
    for m in pd.period_range("2025-09", "2026-07", freq="M"):
        tasks.append((f"data/futures/um/monthly/premiumIndexKlines/COTIUSDT/1h/COTIUSDT-1h-{m}.zip",
                      f"{RAW}/monthly/premiumIndexKlines/COTIUSDT/1h/COTIUSDT-1h-{m}.zip"))
    for d in pd.date_range("2026-08-01", "2026-08-22"):
        ds = d.strftime("%Y-%m-%d")
        tasks.append((f"data/futures/um/daily/premiumIndexKlines/COTIUSDT/1h/COTIUSDT-1h-{ds}.zip",
                      f"{RAW}/daily/premiumIndexKlines/COTIUSDT/1h/COTIUSDT-1h-{ds}.zip"))
    # Binance spot 1d klines
    for m in pd.period_range("2025-09", "2026-07", freq="M"):
        tasks.append((f"data/spot/monthly/klines/COTIUSDT/1d/COTIUSDT-1d-{m}.zip",
                      f"{CA}/spot/COTIUSDT-1d-{m}.zip"))
    for d in pd.date_range("2026-08-01", "2026-08-22"):
        ds = d.strftime("%Y-%m-%d")
        tasks.append((f"data/spot/daily/klines/COTIUSDT/1d/COTIUSDT-1d-{ds}.zip",
                      f"{CA}/spot/COTIUSDT-1d-{ds}.zip"))
    # Binance perp 1d klines for August (extend the local Jun-Jul monthly files)
    for d in pd.date_range("2026-08-01", "2026-08-22"):
        ds = d.strftime("%Y-%m-%d")
        tasks.append((f"data/futures/um/daily/klines/COTIUSDT/1d/COTIUSDT-1d-{ds}.zip",
                      f"{CA}/perp1d/COTIUSDT-1d-{ds}.zip"))
    # one day of futures aggTrades for print-pattern comparison
    tasks.append(("data/futures/um/daily/aggTrades/COTIUSDT/COTIUSDT-aggTrades-2026-08-20.zip",
                  f"{CA}/COTIUSDT-aggTrades-2026-08-20.zip"))
    stats = {}
    for rel, dest in tasks:
        r = fetch_zip(rel, dest)
        stats[r] = stats.get(r, 0) + 1
        time.sleep(0.05)
    print("binance archive:", stats)

    # MEXC perp / index / spot daily klines + deals snapshot (public, tiny)
    t0, t1 = 1743465600, int(time.time())  # 2025-04-01 .. now
    cached_json("mexc_perp_1d", lambda: get_json(
        f"https://contract.mexc.com/api/v1/contract/kline/COTI_USDT?interval=Day1&start={t0}&end={t1}"))
    cached_json("mexc_index_1d", lambda: get_json(
        f"https://contract.mexc.com/api/v1/contract/kline/index_price/COTI_USDT?interval=Day1&start={t0}&end={t1}"))
    cached_json("mexc_spot_1d", lambda: get_json(
        "https://api.mexc.com/api/v3/klines?symbol=COTIUSDT&interval=1d&limit=500"))
    cached_json("mexc_deals", lambda: get_json(
        "https://contract.mexc.com/api/v1/contract/deals/COTI_USDT?limit=100"))
    cached_json("mexc_ticker_now", lambda: get_json(
        "https://contract.mexc.com/api/v1/contract/ticker?symbol=COTI_USDT"))
    # MEXC hourly perp+index klines for the dislocation window (Jul-Aug)
    t2 = 1751328000  # 2026-07-01
    cached_json("mexc_perp_1h_julaug", lambda: get_json(
        f"https://contract.mexc.com/api/v1/contract/kline/COTI_USDT?interval=Min60&start={t2}&end={t1}"))
    cached_json("mexc_index_1h_julaug", lambda: get_json(
        f"https://contract.mexc.com/api/v1/contract/kline/index_price/COTI_USDT?interval=Min60&start={t2}&end={t1}"))
    print("mexc pulls cached")


# ------------------------------------------------------------------ part 1+2: COTI

def coti():
    fb = binance_funding("COTIUSDT")
    fm = cache_funding("mexc", "COTI_USDT")
    print(f"binance funding rows {len(fb)}  {fb.ts.min()} .. {fb.ts.max()}")
    print(f"mexc    funding rows {len(fm)}  {fm.ts.min()} .. {fm.ts.max()}")

    db, dm = daily_funding(fb), daily_funding(fm)
    t0 = max(db.index.min(), dm.index.min())
    t1 = min(db.index.max(), dm.index.max())
    print(f"\ncommon window {t0.date()} .. {t1.date()} ({(t1-t0).days} d)")

    print("\n--- the sweep's numbers reproduced (mismatched windows) ---")
    for name, s in (("binance", db), ("mexc", dm)):
        w = s.loc[s.index.max() - pd.Timedelta(days=90):]
        print(f"  {name}: own-last-90d ann = {w.sum()/ (len(w)/365):+.3f}")
    print("  -> sweep spread (binance_90d_to_Jul31 minus mexc_90d_to_Aug23)")

    print("\n--- aligned recompute ---")
    for label, days in (("matched 90d (ending common end)", 90),
                        ("matched 180d", 180), ("full common window", None)):
        w0 = t0 if days is None else t1 - pd.Timedelta(days=days)
        sp = ann_spread(db, dm, w0, t1)
        yrs = (t1 - max(w0, t0)).days / 365
        ab = db.loc[w0:t1].sum() / yrs
        am = dm.loc[w0:t1].sum() / yrs
        print(f"  {label}: binance {ab:+.3f}  mexc {am:+.3f}  spread {sp:+.4f} /yr")

    mb, mm = monthly_ann_f(fb), monthly_ann_f(fm)
    common = mb.index.intersection(mm.index)
    tab = pd.DataFrame({"binance": mb[common], "mexc": mm[common]})
    tab["spread"] = tab.binance - tab.mexc
    print("\nmonthly annualized funding (common months):")
    print(tab.round(4).to_string())
    d = tab["spread"]
    print(f"monthly spread: mean {d.mean():+.4f}/yr  sign-persist "
          f"{(np.sign(d) == np.sign(d.mean())).mean():.0%}  n={len(d)}")
    ex = tab.drop(index=[p for p in tab.index if str(p) in ("2026-07",)], errors="ignore")
    print(f"excluding 2026-07 (migration month): mean spread {ex['spread'].mean():+.4f}/yr")

    # drawdown of the funding-collection position (short binance / long mexc,
    # collects f_bin - f_mexc each day) over the common window
    spr_daily = (db.loc[t0:t1] - dm.reindex(db.loc[t0:t1].index).fillna(0))
    cum = spr_daily.cumsum()
    dd = cum - cum.cummax()
    print(f"\nfunding-only cum spread PnL over common window: {cum.iloc[-1]:+.4f}"
          f"  maxDD {dd.min():+.4f} (frac of notional per leg)")

    # ---- MtM leg: perp price ratio binance vs mexc (daily closes)
    mp = json.load(open(f"{CA}/mexc_perp_1d.json"))["data"]
    mperp = pd.Series(mp["close"], index=pd.to_datetime(mp["time"], unit="s"), dtype=float)
    bfiles = sorted(glob.glob(f"{RAW}/monthly/klines/COTIUSDT/1d/*.zip") +
                    glob.glob(f"{CA}/perp1d/*.zip"))
    bk = pd.concat([read_kline_zip(f) for f in bfiles], ignore_index=True)
    bperp = pd.Series(bk["close"].to_numpy(),
                      index=pd.to_datetime(bk["open_time"], unit="ms")).sort_index()
    both = pd.DataFrame({"b": bperp, "m": mperp}).dropna()
    lr = np.log(both.m / both.b)  # long mexc short binance MtM per $1/leg
    mtm = lr - lr.iloc[0]
    fcum = spr_daily.reindex(both.index).fillna(0).cumsum()
    eq = fcum + mtm
    print(f"\nJun-Aug 2026 (binance 1d klines): venue perp px ratio "
          f"range {np.exp(lr.min())-1:+.4%} .. {np.exp(lr.max())-1:+.4%}")
    aug_lr = lr.loc["2026-08-01":]
    if len(aug_lr):
        print(f"  Aug only: mexc perp vs binance perp "
              f"{np.exp(aug_lr.min())-1:+.4%} .. {np.exp(aug_lr.max())-1:+.4%}, "
              f"last {np.exp(aug_lr.iloc[-1])-1:+.4%}")
    print(f"funding+MtM equity (short-bin/long-mexc): end {eq.iloc[-1]:+.4f}  "
          f"maxDD {(eq - eq.cummax()).min():+.4f}")

    # ---- basis anatomy
    print("\n--- basis vs index/spot ---")
    pfiles = sorted(glob.glob(f"{RAW}/monthly/premiumIndexKlines/COTIUSDT/1h/*.zip") +
                    glob.glob(f"{RAW}/daily/premiumIndexKlines/COTIUSDT/1h/*.zip"))
    prem = pd.concat([read_kline_zip(f) for f in pfiles], ignore_index=True)
    prem_s = pd.Series(prem["close"].to_numpy(),
                       index=pd.to_datetime(prem["open_time"], unit="ms")).sort_index()
    prem_d = prem_s.resample("D").mean()
    mi = json.load(open(f"{CA}/mexc_index_1d.json"))["data"]
    midx = pd.Series(mi["close"], index=pd.to_datetime(mi["time"], unit="s"), dtype=float)
    mbasis = (mperp / midx - 1).dropna()
    tabb = pd.DataFrame({"bin_prem_idx": prem_d, "mexc_perp_vs_idx": mbasis}).dropna()
    print("monthly mean perp-vs-index basis (both venues):")
    print(tabb.resample("MS").mean().round(4).to_string())

    spot_files = sorted(glob.glob(f"{CA}/spot/*.zip"))
    sk = pd.concat([read_kline_zip(f) for f in spot_files], ignore_index=True)
    bspot = pd.Series(sk["close"].to_numpy(),
                      index=pd.to_datetime(sk["open_time"], unit="ms")).sort_index()
    bspot = bspot[~bspot.index.duplicated()]
    ms = json.load(open(f"{CA}/mexc_spot_1d.json"))
    mspot = pd.Series([float(x[4]) for x in ms],
                      index=pd.to_datetime([x[0] for x in ms], unit="ms"))
    spots = pd.DataFrame({"bin_spot": bspot, "mexc_spot": mspot}).dropna()
    spots["disagree"] = spots.mexc_spot / spots.bin_spot - 1
    print("\nspot price agreement binance vs mexc (monthly mean, max abs):")
    g = spots["disagree"].resample("MS")
    print(pd.DataFrame({"mean": g.mean(), "maxabs": g.apply(lambda x: x.abs().max())})
          .round(4).to_string())

    # perp-vs-spot on binance for Jun-Aug (perp daily close vs spot daily close)
    pvs = pd.DataFrame({"perp": bperp, "spot": bspot}).dropna()
    pvs["basis"] = pvs.perp / pvs.spot - 1
    print("\nbinance perp-vs-spot daily basis Jun-Jul (describe):")
    print(pvs["basis"].describe().round(4).to_string())
    print("\nworst 8 days binance perp-vs-index premium (hourly mean):")
    print(prem_d.nsmallest(8).round(4).to_string())

    # August: is Binance dislocated like MEXC? premium index is the funding driver
    aug_b = prem_d.loc["2026-08-01":]
    aug_m_f = dm.loc["2026-08-01":]
    print(f"\nAugust: binance mean hourly premium {aug_b.mean():+.5f} "
          f"(~ann {aug_b.mean()*HOURS_YR/1:+.2f} if paid hourly uncapped)")
    print(f"August: mexc realized funding sum {aug_m_f.sum():+.4f} over "
          f"{len(aug_m_f)} d (~ann {aug_m_f.sum()/(len(aug_m_f)/365):+.2f})")

    # ---- August third-venue control: MEXC vs Gate, both series current
    fg = cache_funding("gate", "COTI_USDT")
    if fg is not None:
        dg = daily_funding(fg)
        g0 = max(dg.index.min(), dm.index.min())
        g1 = min(dg.index.max(), dm.index.max())
        for label, w0 in (("full gate overlap", g0),
                          ("Aug 1 - Aug 23", pd.Timestamp("2026-08-01"))):
            yrs = (g1 - w0).days / 365
            if yrs <= 0:
                continue
            am = dm.loc[w0:g1].sum() / yrs
            ag = dg.loc[w0:g1].sum() / yrs
            print(f"gate control [{label} .. {g1.date()}]: mexc {am:+.3f}  "
                  f"gate {ag:+.3f}  spread {ag - am:+.4f} /yr")

    # ---- volume / OI / prints
    print("\n--- volume, OI, prints ---")
    meta = venue_meta("mexc", "COTI_USDT")
    print(f"mexc snapshot: vol24 ${meta['vol24']:,.0f}  oi ${meta['oi']:,.0f}  "
          f"vol/oi {meta['vol24']/meta['oi']:.2f}")
    bvol = bk["quote_volume"].astype(float)
    print(f"binance Jun-Jul daily quote vol: median ${bvol.median():,.0f}  "
          f"mean ${bvol.mean():,.0f}")
    mfile = f"{RAW}/daily/metrics/COTIUSDT/COTIUSDT-metrics-2026-08-20.zip"
    if os.path.exists(mfile):
        met = pd.read_csv(mfile)
        print("binance metrics 2026-08-20 tail:")
        oi_col = [c for c in met.columns if "open_interest" in c.lower() or "sum_open" in c.lower()]
        print(met[["create_time"] + oi_col].tail(3).to_string(index=False))

    with zipfile.ZipFile(f"{CA}/COTIUSDT-aggTrades-2026-08-20.zip") as z:
        at = pd.read_csv(io.BytesIO(z.read(z.namelist()[0])), header=None,
                         names=["id", "price", "qty", "first", "last", "ts", "maker"])
    if isinstance(at.iloc[0, 0], str):
        at = at.iloc[1:].astype({"price": float, "qty": float})
    at["usd"] = at.price.astype(float) * at.qty.astype(float)
    deals = json.load(open(f"{CA}/mexc_deals.json"))["data"]
    dl = pd.DataFrame(deals)
    dl["usd"] = dl.p * dl.v  # v is in contracts; contractSize for COTI_USDT
    det = json.load(open(f"{CACHE}/mexc/_detail.json"))["data"]
    cs = next(d["contractSize"] for d in det if d["symbol"] == "COTI_USDT")
    dl["usd"] = dl.p * dl.v * cs
    span_s = (dl.t.max() - dl.t.min()) / 1000
    print(f"\nbinance aggTrades 2026-08-20: n={len(at):,}  median ${at.usd.median():.0f}  "
          f"p90 ${at.usd.quantile(.9):.0f}  round-qty share "
          f"{(at.qty.astype(float) % 100 == 0).mean():.1%}")
    print(f"mexc deals last {span_s:.0f}s: n={len(dl)}  median ${dl.usd.median():.0f}  "
          f"p90 ${dl.usd.quantile(.9):.0f}  implied trades/day "
          f"{86400/span_s*len(dl):,.0f}  round-vol share {(dl.v % 100 == 0).mean():.1%}")
    tick = json.load(open(f"{CA}/mexc_ticker_now.json"))["data"]
    print(f"mexc live: last {tick['lastPrice']} vs index {tick['indexPrice']} "
          f"({tick['lastPrice']/tick['indexPrice']-1:+.3%}), funding {tick['fundingRate']:+.5f}/1h "
          f"(~{tick['fundingRate']*8760:+.1f}/yr)")


# ------------------------------------------------------------------ part 3: screen

def screen():
    mat = pd.read_csv(f"{OUT}/venue_funding_matrix.csv")
    pk = pd.read_csv(f"{OUT}/venue_funding_pockets.csv")
    pk = pk.sort_values("day_vol_usd", ascending=False).drop_duplicates(["venue", "coin"])
    cmap = {(r.venue, r.coin): r for r in pk.itertuples()}

    top = mat[mat.pair_us_class == "restricted-pair"].nlargest(20, "max_spread_ann")
    rows = []
    for r in top.itertuples():
        hi, lo = r.spread_hi_venue, r.spread_lo_venue
        legs = {}
        ok = True
        for v in (hi, lo):
            c = cmap.get((v, r.coin))
            if c is None:
                ok = False
                break
            f = binance_funding(c.contract) if v == "binance" else cache_funding(v, c.contract)
            if f is None or len(f) < 30:
                ok = False
                break
            legs[v] = {"f": f, "meta": c}
        if not ok:
            rows.append({"coin": r.coin, "hi": hi, "lo": lo,
                         "snapshot_spread": r.max_spread_ann, "verdict": "DATA-HOLE"})
            continue
        da = daily_funding(legs[hi]["f"])
        db_ = daily_funding(legs[lo]["f"])
        t0 = max(da.index.min(), db_.index.min())
        t1 = min(da.index.max(), db_.index.max())
        overlap_d = (t1 - t0).days
        sp90 = ann_spread(da, db_, max(t0, t1 - pd.Timedelta(days=90)), t1)
        spall = ann_spread(da, db_, t0, t1)
        ma, mb2 = monthly_ann_f(legs[hi]["f"]), monthly_ann_f(legs[lo]["f"])
        common = ma.index.intersection(mb2.index)
        dmo = (ma[common] - mb2[common]).astype(float)
        persist = float((np.sign(dmo) == np.sign(dmo.mean())).mean()) if len(dmo) >= 2 else np.nan
        mo_mean = float(dmo.mean()) if len(dmo) else np.nan
        vo = []
        for v in (hi, lo):
            m = legs[v]["meta"]
            vo.append((m.day_vol_usd or np.nan) / (m.oi_usd or np.nan))
        thin_vol = min(x.day_vol_usd or 0 for x in (legs[hi]["meta"], legs[lo]["meta"]))
        thin_oi = min(x.oi_usd or 0 for x in (legs[hi]["meta"], legs[lo]["meta"]))
        deploy = min(0.01 * thin_vol, 0.02 * thin_oi)
        # verdict on the ALIGNED matched-window spread
        surv = (abs(sp90) >= 0.06) and (not np.isnan(persist)) and persist >= 0.7 \
            and np.sign(mo_mean) == np.sign(sp90)
        shrink = abs(sp90) / abs(r.max_spread_ann) if r.max_spread_ann else np.nan
        rows.append({
            "coin": r.coin, "hi": hi, "lo": lo,
            "snapshot_spread": round(r.max_spread_ann, 4),
            "aligned_90d_spread": round(sp90, 4),
            "aligned_full_spread": round(spall, 4),
            "overlap_days": overlap_d,
            "monthly_spread_mean": round(mo_mean, 4) if not np.isnan(mo_mean) else None,
            "n_months": int(len(dmo)),
            "sign_persist": round(persist, 2) if not np.isnan(persist) else None,
            "shrink_x": round(shrink, 3),
            "vol_oi_hi": round(vo[0], 2), "vol_oi_lo": round(vo[1], 2),
            "thin_vol_usd": round(thin_vol), "deployable_usd": round(deploy),
            "est_snapshot_usd_yr": round(deploy * max(abs(r.max_spread_ann) - 0.036, 0)),
            "est_aligned_usd_yr": round(deploy * max(abs(mo_mean if not np.isnan(mo_mean) else 0) - 0.036, 0)),
            "verdict": "SURVIVES" if surv else "MIRAGE",
        })
    df = pd.DataFrame(rows)
    df.to_csv(f"{OUT}/coti_anatomy.csv", index=False)
    with pd.option_context("display.width", 250, "display.max_columns", 30):
        print(df.to_string(index=False))
    print(f"\nsnapshot est sum: ${df.est_snapshot_usd_yr.sum():,.0f}/yr   "
          f"aligned (monthly-mean-based) est sum: ${df.est_aligned_usd_yr.sum():,.0f}/yr")
    print(f"survivors: {(df.verdict=='SURVIVES').sum()}/{len(df)}")


if __name__ == "__main__":
    {"fetch": fetch, "coti": coti, "screen": screen}[sys.argv[1]]()

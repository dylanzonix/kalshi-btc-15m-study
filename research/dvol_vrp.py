"""BTC volatility risk premium via Deribit DVOL (hypothesis 13).

Fetches full DVOL 1D history (public/get_volatility_index_data, retention =
index launch 2021-03-24), Deribit BTC-PERPETUAL 1D candles for same-venue
close-to-close RV over the full sample, and computes high-precision daily
realized variance from local Binance 1m BTCUSDT klines (Sep-2024..Aug-2026).

Outputs reports/dvol_vrp.csv (daily panel) and prints all stats used in
findings/dvol-vrp.md.

Honesty: VRP(t) = DVOL(t) - RV(t+1 .. t+30d). RV window starts the NEXT UTC
day, so no overlap between the signal day and the realization window.
Overlapping 30d windows -> Newey-West (lag 44) + non-overlapping subsamples.
"""
import gzip
import io
import json
import os
import sys
import time
import zipfile
import urllib.request

import numpy as np
import pandas as pd

ROOT = "/home/user/quant"
SCRATCH = "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad"
os.makedirs(SCRATCH, exist_ok=True)

DAY_MS = 86400000


def http_json(url, tries=5):
    for i in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=30) as r:
                return json.loads(r.read())
        except Exception as e:
            if i == tries - 1:
                raise
            time.sleep(1.5 * (i + 1))


def fetch_dvol_daily():
    cache = os.path.join(SCRATCH, "dvol_daily.json")
    if os.path.exists(cache):
        return json.load(open(cache))
    rows = []
    start = 1609459200000  # 2021-01-01, before launch, to find true first bar
    end_final = int(time.time() * 1000)
    step = 250 * DAY_MS
    t0 = start
    while t0 < end_final:
        t1 = min(t0 + step, end_final)
        url = ("https://www.deribit.com/api/v2/public/get_volatility_index_data"
               f"?currency=BTC&start_timestamp={t0}&end_timestamp={t1}&resolution=86400")
        res = http_json(url)["result"]["data"]
        rows.extend(res)
        t0 = t1
        time.sleep(0.25)
    # dedupe on timestamp
    seen, out = set(), []
    for r in rows:
        if r[0] not in seen:
            seen.add(r[0])
            out.append(r)
    out.sort()
    json.dump(out, open(cache, "w"))
    return out


def fetch_perp_daily():
    cache = os.path.join(SCRATCH, "perp_daily.json")
    if os.path.exists(cache):
        return json.load(open(cache))
    start = 1577836800000  # 2020-01-01: RV needs runway before DVOL launch
    end_final = int(time.time() * 1000)
    step = 250 * DAY_MS
    t0 = start
    acc = {"ticks": [], "close": []}
    while t0 < end_final:
        t1 = min(t0 + step, end_final)
        url = ("https://www.deribit.com/api/v2/public/get_tradingview_chart_data"
               f"?instrument_name=BTC-PERPETUAL&start_timestamp={t0}&end_timestamp={t1}&resolution=1D")
        res = http_json(url)["result"]
        if res.get("status") == "ok":
            acc["ticks"].extend(res["ticks"])
            acc["close"].extend(res["close"])
        t0 = t1
        time.sleep(0.25)
    df = pd.DataFrame(acc).drop_duplicates("ticks").sort_values("ticks")
    out = df.values.tolist()
    json.dump(out, open(cache, "w"))
    return out


def load_binance_1m_daily_rvar():
    """Daily realized variance from local Binance 1m BTCUSDT klines.

    rvar_day = sum of squared 1m log close returns within the UTC day
    (first return of the day uses previous day's last close). Returns a
    Series indexed by UTC date of daily realized variance (not annualized).
    """
    cache = os.path.join(SCRATCH, "binance_1m_daily_rvar.csv")
    if os.path.exists(cache):
        s = pd.read_csv(cache, index_col=0, parse_dates=True)
        if "rvar5" in s.columns:
            return s["rvar"], s["nbar"], s["rvar5"]
        os.remove(cache)
    paths = []
    mdir = f"{ROOT}/data/raw/monthly/klines/BTCUSDT/1m"
    ddir = f"{ROOT}/data/raw/daily/klines/BTCUSDT/1m"
    for d in (mdir, ddir):
        for f in sorted(os.listdir(d)):
            if f.endswith(".zip"):
                paths.append(os.path.join(d, f))
    frames = []
    for p in paths:
        with zipfile.ZipFile(p) as z:
            name = z.namelist()[0]
            raw = z.read(name)
        first = raw.split(b"\n", 1)[0]
        header = 0 if first.startswith(b"open_time") else None
        df = pd.read_csv(io.BytesIO(raw), header=header, usecols=[0, 4],
                         names=None if header == 0 else ["open_time", "close"])
        if header == 0:
            df = df[["open_time", "close"]]
        df.columns = ["open_time", "close"]
        frames.append(df)
    k = pd.concat(frames).drop_duplicates("open_time").sort_values("open_time")
    # some archives use microsecond timestamps
    ts = k["open_time"].astype(np.int64)
    ts = np.where(ts > 10**14, ts // 1000, ts)
    k["dt"] = pd.to_datetime(ts, unit="ms", utc=True)
    k = k.set_index("dt")
    lr = np.log(k["close"]).diff()
    day = lr.index.floor("D")
    rvar = lr.pow(2).groupby(day).sum()
    nbar = lr.groupby(day).count()
    # 5m-sampled realized variance (microstructure-robust middle ground)
    c5 = k["close"].resample("5min").last().ffill()
    lr5 = np.log(c5).diff()
    rvar5 = lr5.pow(2).groupby(lr5.index.floor("D")).sum().rename("rvar5")
    pd.DataFrame({"rvar": rvar, "nbar": nbar, "rvar5": rvar5}).to_csv(cache)
    return rvar, nbar, rvar5


def nw_tstat(x, lags):
    """Newey-West t-stat of mean(x) with given lag truncation."""
    x = np.asarray(x, float)
    x = x[~np.isnan(x)]
    n = len(x)
    m = x.mean()
    e = x - m
    g0 = (e @ e) / n
    s = g0
    for l in range(1, lags + 1):
        g = (e[l:] @ e[:-l]) / n
        s += 2 * (1 - l / (lags + 1)) * g
    se = np.sqrt(s / n)
    return m, se, m / se, n


def main():
    dvol = fetch_dvol_daily()
    perp = fetch_perp_daily()
    print(f"DVOL bars: {len(dvol)}, first={pd.to_datetime(dvol[0][0], unit='ms')}, "
          f"last={pd.to_datetime(dvol[-1][0], unit='ms')}")
    print(f"PERP bars: {len(perp)}, first={pd.to_datetime(perp[0][0], unit='ms')}")

    dv = pd.DataFrame(dvol, columns=["ts", "o", "h", "l", "c"])
    dv["date"] = pd.to_datetime(dv["ts"], unit="ms", utc=True).dt.floor("D")
    dv = dv.set_index("date")["c"].rename("dvol")

    pp = pd.DataFrame(perp, columns=["ts", "close"])
    pp["date"] = pd.to_datetime(pp["ts"], unit="ms", utc=True).dt.floor("D")
    pp = pp.set_index("date")["close"].rename("perp_close")
    lr = np.log(pp).diff().rename("lr")

    # ---- forward 30d close-to-close RV (annualized vol pts), window t+1..t+30
    ann = 365.0
    fwd_var = lr.pow(2).rolling(30).sum().shift(-30)  # sum over t+1..t+30
    rv30_c2c = np.sqrt(fwd_var / 30.0 * ann) * 100
    rv30_c2c.name = "rv30_c2c"
    # trailing 30d RV (t-29..t) for regime bucketing — trailing only, no lookahead
    trail_var = lr.pow(2).rolling(30).sum()
    rv30_trail = np.sqrt(trail_var / 30.0 * ann) * 100
    rv30_trail.name = "rv30_trail"
    ret30_trail = (np.log(pp) - np.log(pp).shift(30)).rename("ret30_trail") * 100

    # ---- Binance 1m realized variance
    rvar1m, nbar, rvar5m = load_binance_1m_daily_rvar()
    rvar1m.index = pd.to_datetime(rvar1m.index, utc=True)
    nbar.index = rvar1m.index
    rvar5m.index = pd.to_datetime(rvar5m.index, utc=True)
    # drop obviously incomplete days (<1300 of 1440 bars)
    good = nbar >= 1300
    print(f"1m days: {len(rvar1m)}, complete: {good.sum()}, "
          f"span {rvar1m.index[0].date()}..{rvar1m.index[-1].date()}")
    rvar1m = rvar1m.where(good)
    fwd_var_1m = rvar1m.rolling(30, min_periods=30).sum().shift(-30)
    rv30_1m = np.sqrt(fwd_var_1m / 30.0 * ann) * 100
    rv30_1m.name = "rv30_1m"
    rv1d_next = (np.sqrt(rvar1m * ann) * 100).shift(-1).rename("rv1d_next")
    rvar5m = rvar5m.where(good.values)
    fwd_var_5m = rvar5m.rolling(30, min_periods=30).sum().shift(-30)
    rv30_5m = np.sqrt(fwd_var_5m / 30.0 * ann) * 100
    rv30_5m.name = "rv30_5m"
    rv1d_next_5m = (np.sqrt(rvar5m * ann) * 100).shift(-1).rename("rv1d_next_5m")

    df = pd.concat([dv, pp, rv30_c2c, rv30_trail, ret30_trail, rv30_1m, rv30_5m,
                    rv1d_next, rv1d_next_5m], axis=1, sort=True)
    df = df[df["dvol"].notna()]
    df["vrp_c2c"] = df["dvol"] - df["rv30_c2c"]
    df["vrp_1m"] = df["dvol"] - df["rv30_1m"]
    df["vrp_5m"] = df["dvol"] - df["rv30_5m"]
    df["vrp1d"] = df["dvol"] - df["rv1d_next"]
    df["vrp1d_5m"] = df["dvol"] - df["rv1d_next_5m"]
    # variance risk premium (variance points, annualized, decimal^2)
    df["varp_c2c"] = (df["dvol"] / 100) ** 2 - (df["rv30_c2c"] / 100) ** 2

    out = df.reset_index().rename(columns={"index": "date"})
    out["date"] = out["date"].dt.date
    out.to_csv(f"{ROOT}/reports/dvol_vrp.csv", index=False, float_format="%.4f")
    print(f"wrote reports/dvol_vrp.csv rows={len(out)}")

    LINE = "=" * 70

    def block(name, x, lags=44):
        x = pd.Series(x).dropna()
        m, se, t, n = nw_tstat(x, lags)
        pos = (x > 0).mean() * 100
        print(f"{name:<28} n={n:5d} mean={m:+7.2f} med={x.median():+7.2f} "
              f"NW-t(l={lags})={t:+6.2f} %>0={pos:5.1f} sd={x.std():6.2f}")
        return m, t, n, pos

    print(LINE)
    print("Q1: 30d VRP = DVOL - subsequent 30d RV (annualized vol points)")
    print(LINE)
    full = df[df["vrp_c2c"].notna()]
    block("FULL c2c 2021-03..now", full["vrp_c2c"])
    block("FULL varprem (var pts)", full["varp_c2c"])
    loc = df[df["vrp_1m"].notna()]
    print(f"local 1m sample: {loc.index[0].date()}..{loc.index[-1].date()}")
    block("LOCAL 1m-RV", loc["vrp_1m"])
    block("LOCAL 5m-RV", loc["vrp_5m"].dropna())
    block("LOCAL c2c (same days)", loc["vrp_c2c"].dropna())

    # non-overlapping 30d subsamples: take every 30th day
    print("-- non-overlapping 30-day windows (every 30th obs), full sample --")
    for off in (0,):
        sub = full["vrp_c2c"].iloc[off::30]
        m, se, t, n = nw_tstat(sub, 0)  # independent windows -> plain t
        print(f"   offset {off}: n={n} mean={m:+.2f} t={t:+.2f} %>0={(sub>0).mean()*100:.1f}")
    # sensitivity across offsets
    ts = []
    for off in range(30):
        sub = full["vrp_c2c"].iloc[off::30]
        m, se, t, n = nw_tstat(sub, 0)
        ts.append(t)
    print(f"   t-stat across 30 offsets: min={min(ts):+.2f} med={np.median(ts):+.2f} max={max(ts):+.2f}")

    print(LINE)
    print("Yearly breakdown (c2c, full sample)")
    print(LINE)
    for y, g in full.groupby(full.index.year):
        m, se, t, n = nw_tstat(g["vrp_c2c"], 44)
        print(f"  {y}: n={n:3d} mean_dvol={g['dvol'].mean():5.1f} mean_rv={g['rv30_c2c'].mean():5.1f} "
              f"vrp={m:+6.2f} NW-t={t:+5.2f} %>0={(g['vrp_c2c']>0).mean()*100:5.1f}")

    print(LINE)
    print("Q2: regime dependence (trailing-info buckets only)")
    print(LINE)
    full2 = full[full["rv30_trail"].notna() & full["ret30_trail"].notna()]
    print("-- by trailing 30d RV quintile --")
    q = pd.qcut(full2["rv30_trail"], 5, labels=False)
    for i, g in full2.groupby(q):
        m, se, t, n = nw_tstat(g["vrp_c2c"], 44)
        print(f"  Q{int(i)+1} trailRV[{g['rv30_trail'].min():5.1f},{g['rv30_trail'].max():5.1f}] "
              f"n={n:4d} dvol={g['dvol'].mean():5.1f} vrp={m:+6.2f} NW-t={t:+5.2f} %>0={(g['vrp_c2c']>0).mean()*100:5.1f}")
    print("-- by trailing 30d return quintile (crash vs rally) --")
    q = pd.qcut(full2["ret30_trail"], 5, labels=False)
    for i, g in full2.groupby(q):
        m, se, t, n = nw_tstat(g["vrp_c2c"], 44)
        print(f"  Q{int(i)+1} ret30[{g['ret30_trail'].min():+6.1f}%,{g['ret30_trail'].max():+6.1f}%] "
              f"n={n:4d} dvol={g['dvol'].mean():5.1f} vrp={m:+6.2f} NW-t={t:+5.2f} %>0={(g['vrp_c2c']>0).mean()*100:5.1f}")
    print("-- by DVOL level quintile --")
    q = pd.qcut(full2["dvol"], 5, labels=False)
    for i, g in full2.groupby(q):
        m, se, t, n = nw_tstat(g["vrp_c2c"], 44)
        print(f"  Q{int(i)+1} dvol[{g['dvol'].min():5.1f},{g['dvol'].max():5.1f}] "
              f"n={n:4d} vrp={m:+6.2f} NW-t={t:+5.2f} %>0={(g['vrp_c2c']>0).mean()*100:5.1f}")

    print(LINE)
    print("Q4: 1-day analog: DVOL(t) vs next-day RV (1m, annualized)")
    print(LINE)
    d1 = df[df["vrp1d"].notna()]
    block("DVOL - next1dRV (1m)", d1["vrp1d"], lags=5)
    block("DVOL - next1dRV (5m)", df["vrp1d_5m"].dropna(), lags=5)
    # variance-space ratio: does 1d implied variance exceed realized on avg?
    iv_var = (d1["dvol"] / 100) ** 2 / ann
    rv_var = (d1["rv1d_next"] / 100) ** 2 / ann
    ratio = rv_var / iv_var
    print(f"   1d variance ratio rv/iv: mean={ratio.mean():.3f} med={ratio.median():.3f} "
          f"p95={ratio.quantile(.95):.2f} max={ratio.max():.1f}")
    q3 = pd.qcut(d1["dvol"], 3, labels=False)
    for i, g in d1.groupby(q3):
        xx = g["vrp1d"]
        print(f"   dvol T{int(i)+1} [{g['dvol'].min():.0f},{g['dvol'].max():.0f}] n={len(g)} "
              f"mean={xx.mean():+.2f} %>0={(xx>0).mean()*100:.1f}")
    # non-overlapping by construction (daily windows) -> plain t too
    m, se, t, n = nw_tstat(d1["vrp1d"], 0)
    print(f"   plain t (windows non-overlapping): {t:+.2f}")
    med_ratio = (d1["rv1d_next"] / d1["dvol"]).median()
    print(f"   median next1dRV/DVOL = {med_ratio:.3f}")


if __name__ == "__main__":
    main()

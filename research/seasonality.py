"""Hypothesis 5: time-of-day / day-of-week / funding-timestamp seasonality on majors.

Tests:
  (a) mean return / realized vol / volume by UTC hour and day-of-week
  (b) 'drift into funding': 60 min before vs after 00/08/16 UTC funding
      timestamps, conditioned on funding sign at the event (and, as the
      tradable variant, on the PREVIOUS event's sign — fully known in advance)
  (c) weekend vs weekday vol and drift

Honesty:
  * All returns are close-to-close log returns from 1m bars; no fills assumed
    better than bar closes.
  * Conditioning the pre-funding window on the event's own funding sign is
    mildly look-ahead (the rate settles at calc_time, though the predicted
    rate is public beforehand and rarely flips sign in the last hour).
    The prev-sign conditioning is the strictly tradable version; both shown.
  * Split-half consistency: klines split Sep24-Aug25 vs Sep25-Aug26; funding
    files only cover Sep25-Jul26, so (b) splits that window in half.
  * Costs: 14 bps round trip (taker 5 + slip 2, per side).
  * Multiple comparisons: 24 hour bins x 5 symbols -> expect several |t|>2
    by chance; only pooled + both-halves-consistent effects are taken
    seriously.
"""
import glob
import os

import numpy as np
import pandas as pd

RAW = os.path.join(os.path.dirname(__file__), "..", "data", "raw")
OUT = os.path.join(os.path.dirname(__file__), "..", "reports")
os.makedirs(OUT, exist_ok=True)

SYMS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "DOGEUSDT", "XRPUSDT"]
KCOLS = ["open_time", "open", "high", "low", "close", "volume", "close_time",
         "quote_volume", "count", "taker_buy_volume", "taker_buy_quote_volume", "ignore"]
COST_BPS = 14.0
SPLIT_TS = pd.Timestamp("2025-09-01")  # kline split point (two ~1y halves)


def read_klines(path):
    try:
        d = pd.read_csv(path)
        if "open_time" not in d.columns:
            d = pd.read_csv(path, header=None, names=KCOLS)
        return d
    except Exception:
        return None


def load_1m(sym):
    files = sorted(glob.glob(f"{RAW}/monthly/klines/{sym}/1m/*.zip")) + \
            sorted(glob.glob(f"{RAW}/daily/klines/{sym}/1m/*.zip"))
    parts = [d for f in files if (d := read_klines(f)) is not None]
    df = pd.concat(parts, ignore_index=True)
    df["ts"] = pd.to_datetime(df["open_time"].astype("int64"), unit="ms")
    df = df.drop_duplicates("ts").set_index("ts").sort_index()
    df = df[["close", "quote_volume"]].astype(float)
    df["r"] = np.log(df["close"]).diff()  # 1m log return, closes at ts+1m
    return df


def load_funding(sym):
    files = sorted(glob.glob(f"{RAW}/monthly/fundingRate/{sym}/*.zip"))
    parts = [pd.read_csv(f) for f in files]
    f = pd.concat(parts, ignore_index=True)
    # round calc_time (ms, sometimes +1ms) to the nearest minute
    f["ts"] = pd.to_datetime((f["calc_time"] / 60000).round().astype("int64") * 60000,
                             unit="ms")
    f = f.drop_duplicates("ts").sort_values("ts").reset_index(drop=True)
    return f[["ts", "funding_interval_hours", "last_funding_rate"]]


def tstat(x):
    x = np.asarray(x, dtype=float)
    x = x[~np.isnan(x)]
    n = len(x)
    if n < 2:
        return np.nan, n
    s = x.std(ddof=1)
    return (x.mean() / (s / np.sqrt(n)) if s > 0 else np.nan), n


rows = []  # -> reports/seasonality.csv


def add(section, sym, half, bucket, mean_bps, t, n, extra=""):
    rows.append(dict(section=section, symbol=sym, half=half, bucket=bucket,
                     mean_bps=round(float(mean_bps), 3) if np.isfinite(mean_bps) else np.nan,
                     t=round(float(t), 2) if np.isfinite(t) else np.nan,
                     n=int(n), extra=extra))


def halves(idx):
    return {"full": np.ones(len(idx), bool),
            "H1": idx < SPLIT_TS,
            "H2": idx >= SPLIT_TS}


hourly_all, daily_all, fund_all = [], [], []

for sym in SYMS:
    df = load_1m(sym)
    print(sym, len(df), df.index.min(), df.index.max())

    # ---- hourly aggregates (return = sum of 1m log rets; vol = std of 1m rets) ----
    g = df.groupby(pd.Grouper(freq="1h"))
    hr = pd.DataFrame({"ret": g["r"].sum(), "vol1m": g["r"].std(),
                       "qvol": g["quote_volume"].sum(), "nbar": g["r"].count()})
    hr = hr[hr["nbar"] >= 50]  # drop gappy hours
    hr["sym"] = sym
    hourly_all.append(hr)

    # ---- daily aggregates ----
    gd = df.groupby(pd.Grouper(freq="1D"))
    dd = pd.DataFrame({"ret": gd["r"].sum(),
                       "rv": gd["r"].apply(lambda x: np.sqrt(np.nansum(x**2))),
                       "qvol": gd["quote_volume"].sum(), "nbar": gd["r"].count()})
    dd = dd[dd["nbar"] >= 1200]
    dd["sym"] = sym
    daily_all.append(dd)

    # ---- funding events ----
    fu = load_funding(sym)
    # cumulative log price for O(1) window sums
    cum = np.log(df["close"])
    ev = []
    for _, row in fu.iterrows():
        t0 = row["ts"]
        pre_a, pre_b = t0 - pd.Timedelta("60min"), t0
        post_b = t0 + pd.Timedelta("60min")
        try:
            c0 = cum.asof(pre_a); c1 = cum.asof(pre_b); c2 = cum.asof(post_b)
        except Exception:
            continue
        if np.isnan(c0) or np.isnan(c1) or np.isnan(c2):
            continue
        ev.append(dict(ts=t0, rate=row["last_funding_rate"],
                       ivl=row["funding_interval_hours"],
                       pre=(c1 - c0) * 1e4, post=(c2 - c1) * 1e4))
    ev = pd.DataFrame(ev)
    ev["prev_rate"] = ev["rate"].shift(1)
    ev["sym"] = sym
    fund_all.append(ev)

hourly = pd.concat(hourly_all)
daily = pd.concat(daily_all)
fund = pd.concat(fund_all, ignore_index=True)
print("funding events:", len(fund), "intervals:", fund["ivl"].value_counts().to_dict())
print("funding hours:", sorted(fund["ts"].dt.hour.unique()))

# ================= (a) hour-of-day and day-of-week =================
for scope, sub in [("POOLED", hourly)] + [(s, hourly[hourly["sym"] == s]) for s in SYMS]:
    for half, mask in halves(sub.index).items():
        ss = sub[mask]
        for h in range(24):
            x = ss[ss.index.hour == h]
            t, n = tstat(x["ret"] * 1e4)
            add("hod_ret", scope, half, h, np.nanmean(x["ret"]) * 1e4, t, n,
                extra=f"vol1m_bps={np.nanmean(x['vol1m'])*1e4:.2f};qvol_musd={np.nanmean(x['qvol'])/1e6:.1f}")

for scope, sub in [("POOLED", daily)] + [(s, daily[daily["sym"] == s]) for s in SYMS]:
    for half, mask in halves(sub.index).items():
        ss = sub[mask]
        for dow in range(7):
            x = ss[ss.index.dayofweek == dow]
            t, n = tstat(x["ret"] * 1e4)
            add("dow_ret", scope, half, dow, np.nanmean(x["ret"]) * 1e4, t, n,
                extra=f"rv_bps={np.nanmean(x['rv'])*1e4:.0f};qvol_musd={np.nanmean(x['qvol'])/1e6:.0f}")

# ================= (b) funding drift =================
FUND_SPLIT = fund["ts"].min() + (fund["ts"].max() - fund["ts"].min()) / 2
print("funding split at", FUND_SPLIT)

def fhalves(ts):
    return {"full": np.ones(len(ts), bool), "H1": ts < FUND_SPLIT, "H2": ts >= FUND_SPLIT}

for cond_col, tag in [("rate", "eventsign"), ("prev_rate", "prevsign")]:
    for scope, sub in [("POOLED", fund)] + [(s, fund[fund["sym"] == s]) for s in SYMS]:
        for half, mask in fhalves(sub["ts"]).items():
            ss = sub[mask]
            for sign, sname in [(1, "pos"), (-1, "neg")]:
                x = ss[np.sign(ss[cond_col]) == sign]
                for win in ["pre", "post"]:
                    t, n = tstat(x[win])
                    add(f"funding_{tag}_{win}", scope, half, sname,
                        x[win].mean(), t, n,
                        extra=f"medrate_bps={x[cond_col].median()*1e4:.2f}")

# unconditional pre/post drift too
for scope, sub in [("POOLED", fund)] + [(s, fund[fund["sym"] == s]) for s in SYMS]:
    for half, mask in fhalves(sub["ts"]).items():
        ss = sub[mask]
        for win in ["pre", "post"]:
            t, n = tstat(ss[win])
            add(f"funding_uncond_{win}", scope, half, "all", ss[win].mean(), t, n)

# ================= (c) weekend vs weekday =================
for scope, sub in [("POOLED", daily)] + [(s, daily[daily["sym"] == s]) for s in SYMS]:
    for half, mask in halves(sub.index).items():
        ss = sub[mask]
        we = ss[ss.index.dayofweek >= 5]
        wd = ss[ss.index.dayofweek < 5]
        for name, x in [("weekend", we), ("weekday", wd)]:
            t, n = tstat(x["ret"] * 1e4)
            add("weekend_ret", scope, half, name, np.nanmean(x["ret"]) * 1e4, t, n,
                extra=f"rv_bps={np.nanmean(x['rv'])*1e4:.0f};qvol_musd={np.nanmean(x['qvol'])/1e6:.0f}")
        # vol difference t-test (Welch)
        a, b = we["rv"].dropna() * 1e4, wd["rv"].dropna() * 1e4
        tw = (a.mean() - b.mean()) / np.sqrt(a.var(ddof=1)/len(a) + b.var(ddof=1)/len(b))
        add("weekend_vol_diff", scope, half, "we_minus_wd", a.mean() - b.mean(), tw,
            len(a) + len(b), extra=f"we_rv={a.mean():.0f};wd_rv={b.mean():.0f}")

res = pd.DataFrame(rows)
res.to_csv(os.path.join(OUT, "seasonality.csv"), index=False)
print("wrote", len(res), "rows to reports/seasonality.csv")

# ---- console summary: candidate effects (|t|>2 in full AND both halves same sign) ----
def consistent(section):
    sub = res[res["section"] == section]
    out = []
    for (scope, bucket), g in sub.groupby(["symbol", "bucket"]):
        gf = g[g["half"] == "full"]
        g1 = g[g["half"] == "H1"]
        g2 = g[g["half"] == "H2"]
        if len(gf) and len(g1) and len(g2):
            f, a, b = gf.iloc[0], g1.iloc[0], g2.iloc[0]
            if abs(f["t"]) > 2 and np.sign(a["mean_bps"]) == np.sign(b["mean_bps"]) \
               and abs(a["t"]) > 1 and abs(b["t"]) > 1:
                out.append((scope, bucket, f["mean_bps"], f["t"], a["mean_bps"], a["t"],
                            b["mean_bps"], b["t"], f["n"]))
    return out

print("\n=== |t|>2 full-period AND same-sign |t|>1 both halves ===")
for sec in sorted(res["section"].unique()):
    hits = consistent(sec)
    for h in hits:
        print(f"{sec:26s} {h[0]:8s} bucket={h[1]!s:8s} full={h[2]:+7.2f}bps t={h[3]:+5.2f} "
              f"| H1={h[4]:+7.2f} t={h[5]:+5.2f} | H2={h[6]:+7.2f} t={h[7]:+5.2f} | n={h[8]}")

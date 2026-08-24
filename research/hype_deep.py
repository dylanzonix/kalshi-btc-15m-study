"""HYPE standalone carry deep-dive (hypothesis 15).

~95% of the executable HL basket capacity (findings/hl-basket.md) is HYPE
short-perp + long-spot, on a native-asset (trust-minimized) hedge. This study
sizes it properly:

1. Continuous hold at $50k / $200k / $600k / $1.2M with SIZE-DEPENDENT
   entry/exit costs interpolated from measured book walks (reports/hl_depth.csv:
   fees 5bp perp + 7bp spot per side, slippage floored at 2bp), hourly funding
   collected on the perp mark, basis marked to market with real 1h candles.
2. Drawdown anatomy: funding droughts (runs of <=0 funding), worst rolling
   funding windows, basis excursions, and margin stress: worst 4h rallies vs
   short-perp liquidation distance by leverage (HL: maxLev 10 => maint 5%,
   liq distance for a short = (1/L - mm)/(1 + mm), isolated, no top-up).
3. Funding-regime dependence: daily funding vs trailing price trend, price
   drawdown state, and Binance HYPEUSDT open interest (proxy for aggregate
   positioning; HL has no OI history API).
4. Depth-by-hour: HYPE perp books from data/recorder/ (other study's daemon,
   read-only) + this study's own perp+spot recorder (data/hype-deep/).

Data: wave-1/2 hourly funding + 1h candle cache (research/hl_basket.py code
path). Outputs: reports/hype_deep.csv (section-tagged), findings/hype-deep.md.
"""
import glob
import gzip
import io
import json
import os
import sys
import zipfile

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "reports")
SCR = ("/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/"
       "scratchpad")
CACHE = os.path.join(SCR, "hl_cache")

SIZES = [50_000, 200_000, 600_000, 1_200_000]
FEE = {"perp": 5.0, "spot": 7.0}      # bps per side, worst published taker tier
SLIP_FLOOR = 2.0                       # bps, per depth audit convention
MM = 0.05                              # HYPE maint margin = 1/(2*maxLev=10)


# ------------------------------------------------------------------- data --
def load_hype():
    fund = json.load(open(os.path.join(CACHE, "funding", "HYPE.json")))
    f = pd.DataFrame(fund).drop_duplicates("time")
    f["ts"] = pd.to_datetime(f["time"], unit="ms").dt.floor("h")
    f["rate"] = f["fundingRate"].astype(float)
    f = f.set_index("ts")["rate"].sort_index()

    def cand(name):
        c = pd.DataFrame(json.load(open(
            os.path.join(CACHE, "candles1h", name))))
        c["ts"] = pd.to_datetime(c["t"], unit="ms")
        for k in ("o", "h", "l", "c", "v"):
            c[k] = c[k].astype(float)
        c["ntl"] = c["v"] * c["c"]
        return c.set_index("ts")[["o", "h", "l", "c", "ntl"]].sort_index()

    perp, spot = cand("HYPE_perp.json"), cand("HYPE_spot.json")
    idx = pd.date_range(max(perp.index[0], spot.index[0], f.index[0]),
                        min(perp.index[-1], spot.index[-1], f.index[-1]),
                        freq="h")
    p = pd.DataFrame(index=idx)
    for src, tag in ((perp, "perp"), (spot, "spot")):
        for k in ("o", "h", "l", "c"):
            p[f"{tag}_{k}"] = src[k].reindex(idx).ffill()
        p[f"{tag}_ntl"] = src["ntl"].reindex(idx).fillna(0.0)
    p["rate"] = f.reindex(idx).fillna(0.0)
    p["funded"] = f.reindex(idx).notna()
    return p.dropna(subset=["perp_c", "spot_c"])


# ------------------------------------------------------------- cost model --
def cost_model():
    """Round-trip cost (bps of size) as a function of size, from measured
    book walks in reports/hl_depth.csv (HYPE rows)."""
    d = pd.read_csv(os.path.join(OUT, "hl_depth.csv"))
    curves = {}
    for leg in ("perp", "spot"):
        r = d[(d.coin == "HYPE") & (d.leg == leg)].iloc[0]
        t = r["target_usd"]
        pts = [(0.0, 0.0), (t / 4, r["slip_quarter_bps"]),
               (t / 2, r["slip_half_bps"]), (t, r["slip_full_bps"])]
        xs = np.array([p[0] for p in pts])
        ys = np.array([p[1] for p in pts])
        curves[leg] = (xs, ys)

    def slip(leg, size):
        xs, ys = curves[leg]
        if size <= xs[-1]:
            v = float(np.interp(size, xs, ys))
        else:  # extrapolate last segment
            sl = (ys[-1] - ys[-2]) / (xs[-1] - xs[-2])
            v = float(ys[-1] + sl * (size - xs[-1]))
        return max(SLIP_FLOOR, v)

    def roundtrip_bps(size):
        return 2 * sum(FEE[l] + slip(l, size) for l in ("perp", "spot"))

    return slip, roundtrip_bps


# ------------------------------------------------------ 1. carry-by-size --
def sim_hold(p):
    """Continuous hold at constant target notional: qty reset to $1 per leg at
    each month start (fixed coin qty WITHIN the month). Returns hourly funding
    and basis series per $1 of maintained per-leg notional, plus monthly trim
    turnover ($ traded per $1 notional per leg, both legs summed)."""
    months = [p.index[0]] + list(
        pd.date_range(p.index[0].normalize() + pd.offsets.MonthBegin(1),
                      p.index[-1], freq="MS"))
    fund_parts, basis_parts = [], []
    trim = 0.0                     # $ traded across both legs per $1 notional
    prev_qty_p = prev_qty_s = None
    for i, m0 in enumerate(months):
        m1 = months[i + 1] if i + 1 < len(months) else \
            p.index[-1] + pd.Timedelta(hours=1)
        w = p[(p.index >= m0) & (p.index < m1)]
        if len(w) < 2:
            continue
        qty_s = 1.0 / w["spot_o"].iloc[0]
        qty_p = 1.0 / w["perp_o"].iloc[0]
        if prev_qty_p is not None:   # trim/add back to $1 notional per leg
            trim += abs(prev_qty_p - qty_p) * w["perp_o"].iloc[0]
            trim += abs(prev_qty_s - qty_s) * w["spot_o"].iloc[0]
        fund_parts.append(w["rate"] * qty_p * w["perp_c"])
        prev_s = w["spot_c"].shift(1); prev_s.iloc[0] = w["spot_o"].iloc[0]
        prev_p = w["perp_c"].shift(1); prev_p.iloc[0] = w["perp_o"].iloc[0]
        basis_parts.append(qty_s * (w["spot_c"] - prev_s)
                           - qty_p * (w["perp_c"] - prev_p))
        prev_qty_p, prev_qty_s = qty_p, qty_s
    return pd.concat(fund_parts), pd.concat(basis_parts), trim


def size_curve(p, roundtrip_bps, slipfn):
    fund_1, basis_1, trim = sim_hold(p)
    days = (p.index[-1] - p.index[0]).total_seconds() / 86400
    yrs = days / 365
    f_tot, b_tot = float(fund_1.sum()), float(basis_1.sum())

    rows = []
    for s in SIZES:
        rt = roundtrip_bps(s)                # entry+exit, both legs, bps
        per_dollar = rt / 2 / 1e4            # one-way cost per $ traded/leg-pair
        gross = s * (f_tot + b_tot)
        eecost = s * rt / 1e4                # one entry + one exit
        trimcost = s * trim * per_dollar / 2  # trim already sums both legs
        net = gross - eecost - trimcost
        steady = s * (f_tot + b_tot) - trimcost   # excl. one-off entry/exit
        rows.append({
            "section": "size_curve", "size_usd": s,
            "roundtrip_bps": round(rt, 1),
            "slip_perp_bps": round(slipfn("perp", s), 2),
            "slip_spot_bps": round(slipfn("spot", s), 2),
            "days_held": round(days, 1),
            "funding_usd": round(s * f_tot),
            "basis_usd": round(s * b_tot),
            "entry_exit_cost_usd": round(eecost),
            "trim_cost_usd": round(trimcost),
            "net_usd_window": round(net),
            "net_usd_per_yr": round(net / yrs),
            "net_pct_per_yr": round(net / s / yrs * 100, 2),
            "steady_state_usd_per_yr": round(steady / yrs),
            "gross_funding_ann_pct": round(f_tot / yrs * 100, 2),
        })
    return pd.DataFrame(rows), fund_1, basis_1


# ------------------------------------------------- 2. drawdown anatomy ----
def droughts(p):
    """Runs of consecutive funded hours with rate <= 0."""
    r = p.loc[p["funded"], "rate"]
    neg = (r <= 0).astype(int)
    grp = (neg.diff() != 0).cumsum()
    runs = []
    for _, g in r.groupby(grp):
        if (g <= 0).all() and len(g) > 0 and (g.iloc[0] <= 0):
            runs.append({"start": g.index[0], "end": g.index[-1],
                         "hours": len(g),
                         "paid_bps": round(float(g.sum()) * 1e4, 2)})
    runs = pd.DataFrame(runs).sort_values("hours", ascending=False)
    return runs


def basis_anatomy(p, basis_1):
    cum = basis_1.cumsum()
    dd = cum - cum.cummax()
    worst_dd = float(dd.min())
    trough = dd.idxmin()
    peak = cum.loc[:trough].idxmax()
    daily = basis_1.resample("1D").sum()
    rel = p["spot_c"] / p["perp_c"] - 1.0
    return {
        "cum_basis_min": float(cum.min()), "cum_basis_end": float(cum.iloc[-1]),
        "worst_dd": worst_dd, "dd_peak": peak, "dd_trough": trough,
        "worst_day": float(daily.min()), "worst_day_ts": daily.idxmin(),
        "best_day": float(daily.max()),
        "rel_basis_med_bps": float(rel.median() * 1e4),
        "rel_basis_p1_bps": float(rel.quantile(0.01) * 1e4),
        "rel_basis_p99_bps": float(rel.quantile(0.99) * 1e4),
        "rel_basis_min_bps": float(rel.min() * 1e4),
        "rel_basis_max_bps": float(rel.max() * 1e4),
    }


def rally_stress(p):
    """Worst 4h up-moves on the perp (short leg): max high within the next 4
    hourly bars vs previous close. Then leverage vs liquidation distance."""
    hi4 = p["perp_h"].rolling(4).max().shift(-3)  # max high over [t, t+3]
    ref = p["perp_c"].shift(1)
    move = (hi4 / ref - 1.0).dropna()
    top = move.sort_values(ascending=False).head(10)
    lev_rows = []
    for L in (1.5, 2.0, 2.5, 2.6, 3.0, 4.0, 5.0):
        d = (1.0 / L - MM) / (1.0 + MM)
        lev_rows.append({"leverage": L, "liq_dist_pct": round(d * 100, 1)})
    return move, top, pd.DataFrame(lev_rows)


# ------------------------------------------- 3. funding regime dependence --
def regime(p):
    day = pd.DataFrame({
        "fund": p["rate"].resample("1D").sum(),
        "px": p["spot_c"].resample("1D").last(),
        "perp_ntl": p["perp_ntl"].resample("1D").sum(),
    }).dropna()
    day["ret1"] = day["px"].pct_change()
    day["ret7"] = day["px"].pct_change(7)
    day["ret30"] = day["px"].pct_change(30)
    day["dd_from_peak"] = day["px"] / day["px"].cummax() - 1.0
    day["fund_ann"] = day["fund"] * 365 * 100  # % / yr

    # Binance OI proxy
    oi = load_binance_oi()
    if oi is not None:
        day = day.join(oi, how="left")
        day["oi_chg7"] = day["oi_usd"].pct_change(7)
    return day


def load_binance_oi():
    files = sorted(glob.glob(os.path.join(SCR, "hype_metrics", "*.zip")))
    rows = []
    for fp in files:
        try:
            with zipfile.ZipFile(fp) as z:
                name = z.namelist()[0]
                df = pd.read_csv(io.BytesIO(z.read(name)))
        except Exception:
            continue
        df.columns = [c.strip() for c in df.columns]
        df["ts"] = pd.to_datetime(df["create_time"])
        rows.append(df[["ts", "sum_open_interest_value"]].iloc[-1])
    if not rows:
        return None
    oi = pd.DataFrame(rows)
    oi["d"] = oi["ts"].dt.normalize()
    return (oi.set_index("d")["sum_open_interest_value"]
            .rename("oi_usd").sort_index())


def bucket_table(day, key, nq=4):
    d = day.dropna(subset=[key, "fund_ann"])
    if len(d) < 40:
        return pd.DataFrame()
    d = d.copy()
    d["b"] = pd.qcut(d[key], nq, duplicates="drop")
    g = d.groupby("b", observed=True)["fund_ann"].agg(["mean", "median",
                                                       "count"])
    g["neg_share"] = d.groupby("b", observed=True)["fund"].apply(
        lambda x: float((x <= 0).mean()))
    return g


# --------------------------------------------------- 4. depth by hour -----
def parse_book(levels, mid, side, bands=(10, 25, 50)):
    """USD depth within bands (bps of mid) on one side; levels=[{px,sz},..]."""
    out = {}
    for b in bands:
        lo, hi = mid * (1 - b / 1e4), mid * (1 + b / 1e4)
        tot = 0.0
        for lv in levels:
            px = float(lv["px"])
            if (side == "bid" and px >= lo) or (side == "ask" and px <= hi):
                tot += px * float(lv["sz"])
        out[b] = tot
    return out


def walk(levels, usd):
    """VWAP slip (bps vs best) walking one side for `usd` notional."""
    if not levels:
        return np.nan, 0.0
    best = float(levels[0]["px"])
    remain, cost, got = usd, 0.0, 0.0
    for lv in levels:
        px, sz = float(lv["px"]), float(lv["sz"])
        take = min(remain, px * sz)
        cost += take * abs(px / best - 1.0)
        got += take
        remain -= take
        if remain <= 0:
            break
    if got == 0:
        return np.nan, 0.0
    return cost / got * 1e4, got / usd


def depth_by_hour():
    snaps = []  # (ts, coin_tag, bids, asks)
    for fp in sorted(glob.glob(os.path.join(
            ROOT, "data", "recorder", "*", "l2book_*.jsonl.gz"))):
        try:
            fh = gzip.open(fp, "rt")
            for line in fh:
                try:
                    d = json.loads(line)
                except Exception:
                    continue
                if d.get("d", {}).get("coin") == "HYPE":
                    lv = d["d"]["levels"]
                    snaps.append((d["t"], "perp", lv[0], lv[1]))
        except EOFError:
            pass
    for fp in sorted(glob.glob(os.path.join(
            ROOT, "data", "hype-deep", "*", "hypebooks_*.jsonl"))):
        for line in open(fp):
            try:
                d = json.loads(line)
            except Exception:
                continue
            tag = "perp" if d["coin"] == "HYPE" else "spot"
            lv = d["d"]["levels"]
            snaps.append((d["t"], tag, lv[0], lv[1]))

    rows = []
    for t, tag, bids, asks in snaps:
        if not bids or not asks:
            continue
        mid = (float(bids[0]["px"]) + float(asks[0]["px"])) / 2
        r = {"ts": pd.Timestamp(t, unit="ms"), "leg": tag, "mid": mid,
             "spread_bps": (float(asks[0]["px"]) - float(bids[0]["px"]))
             / mid * 1e4}
        db = parse_book(bids, mid, "bid")
        da = parse_book(asks, mid, "ask")
        for b in (10, 25, 50):
            r[f"bid{b}"] = db[b]
            r[f"ask{b}"] = da[b]
        for s in SIZES:
            # entry direction: short perp = sell into bids; long spot = buy asks
            side = bids if tag == "perp" else asks
            sl, fill = walk(side, s)
            r[f"slip{s//1000}k"] = sl
            r[f"fill{s//1000}k"] = fill
        rows.append(r)
    df = pd.DataFrame(rows)
    if df.empty:
        return df, df
    df["hour"] = df["ts"].dt.floor("h")
    agg = {c: "median" for c in df.columns
           if c not in ("ts", "leg", "hour")}
    byhr = df.groupby(["leg", "hour"]).agg(agg)
    byhr["n_snaps"] = df.groupby(["leg", "hour"]).size()
    return df, byhr.reset_index()


# ------------------------------------------------------------------ main --
def main():
    p = load_hype()
    print(f"HYPE panel: {p.index[0]} .. {p.index[-1]}  ({len(p)} hours, "
          f"{p['funded'].sum()} funded)", file=sys.stderr)
    slipfn, rtfn = cost_model()

    curve, fund_1, basis_1 = size_curve(p, rtfn, slipfn)
    print("\n=== size curve (continuous hold, whole window) ===")
    print(curve.to_string(index=False))

    # monthly funding profile (per $1)
    mo = pd.DataFrame({
        "funding_pct": fund_1.resample("MS").sum() * 100,
        "basis_pct": basis_1.resample("MS").sum() * 100})
    mo["ann_funding_pct"] = (fund_1.resample("MS").mean() * 8760 * 100)
    print("\n=== monthly (per $1 per-leg) ===")
    print(mo.round(3).to_string())

    runs = droughts(p)
    print("\n=== top funding droughts (consecutive hours rate<=0) ===")
    print(runs.head(10).to_string(index=False))
    r = p.loc[p["funded"], "rate"]
    roll7 = r.rolling(24 * 7).sum() * 52 * 100
    roll30 = r.rolling(24 * 30).sum() * 12.17 * 100
    print(f"\nfunding sign: {float((r > 0).mean()):.3f} positive | "
          f"worst 7d ann {float(roll7.min()):.2f}% "
          f"({roll7.idxmin()}) | worst 30d ann {float(roll30.min()):.2f}% "
          f"({roll30.idxmin()})")

    ba = basis_anatomy(p, basis_1)
    print("\n=== basis anatomy (per $1) ===")
    for k, v in ba.items():
        print(f"  {k}: {v}")

    move, top, lev = rally_stress(p)
    print("\n=== worst 4h perp up-moves ===")
    print((top * 100).round(2).to_string())
    print(f"p99.9 4h move: {float(move.quantile(0.999)) * 100:.2f}%  "
          f"p99: {float(move.quantile(0.99)) * 100:.2f}%  n={len(move)}")
    print("\n=== short-perp liq distance by leverage (mm=5%, isolated) ===")
    print(lev.to_string(index=False))

    day = regime(p)
    print("\n=== funding vs trend/OI (daily) ===")
    for key in ("ret7", "ret30", "dd_from_peak", "oi_chg7"):
        if key in day:
            j = day.dropna(subset=[key, "fund_ann"])
            c = float(j[key].corr(j["fund_ann"])) if len(j) > 30 else np.nan
            n = len(j)
            t = c * np.sqrt(max(n - 2, 1)) / np.sqrt(1 - c ** 2) \
                if not np.isnan(c) else np.nan
            print(f"\ncorr(fund_ann, {key}) = {c:+.3f} (n={n}, t={t:.1f})")
            print(bucket_table(day, key).round(2).to_string())
    # drawdown state table
    day["in_dd15"] = day["dd_from_peak"] < -0.15
    g = day.groupby("in_dd15")["fund_ann"].agg(["mean", "median", "count"])
    g["neg_share"] = day.groupby("in_dd15")["fund"].apply(
        lambda x: float((x <= 0).mean()))
    print("\n=== funding by price-drawdown state (>15% off peak) ===")
    print(g.round(2).to_string())

    # volumes / capacity heuristic + break-even + Aug-19 case study
    dv = p[["perp_ntl", "spot_ntl"]].resample("1D").sum()
    print("\n=== daily notional volume (window) ===")
    print(dv.median().round().to_string(), "| last 30d median:")
    print(dv.tail(30).median().round().to_string())
    print("spot vol p10/min:", round(dv["spot_ntl"].quantile(0.10)),
          round(dv["spot_ntl"].min()))
    pos30 = (p["rate"] > 0).rolling(24 * 30).mean()
    print(f"30d funding positive-share: min {float(pos30.min()):.3f} "
          f"({pos30.idxmin()}), median {float(pos30.median()):.3f}")
    net_rate = {r["size_usd"]: r["net_usd_per_yr"] / r["size_usd"]
                for _, r in curve.iterrows()}
    for _, r in curve.iterrows():
        s = r["size_usd"]
        gross_yr = (r["funding_usd"] + r["basis_usd"]) / (r["days_held"] / 365)
        be_wk = r["entry_exit_cost_usd"] / gross_yr * 52
        print(f"size {s:>9,}: round-trip repaid in {be_wk:.1f} weeks of carry")
    aug19 = p["2026-08-18":"2026-08-21"]
    print("\n=== Aug 19 case study (worst 4h rally in window) ===")
    d19 = pd.DataFrame({
        "funding_bps": aug19["rate"].resample("1D").sum() * 1e4,
        "px_close": aug19["spot_c"].resample("1D").last(),
        "basis_bps": ((aug19["spot_c"] / aug19["perp_c"] - 1) * 1e4)
        .resample("1D").last()})
    print(d19.round(2).to_string())

    snaps, byhr = depth_by_hour()
    print("\n=== depth by hour (median per UTC hour; 20-level books => "
          "band depth and fills are LOWER bounds, slip valid only "
          "where fill=1) ===")
    if not byhr.empty:
        cols = ["leg", "hour", "n_snaps", "spread_bps", "bid10", "ask10",
                "bid50", "ask50"]
        for s in SIZES:
            cols += [f"slip{s//1000}k", f"fill{s//1000}k"]
        print(byhr[cols].round(2).to_string(index=False))

    # ------------------------------------------------------------- output --
    sections = [curve]
    mo2 = mo.reset_index().rename(columns={"index": "month", "ts": "month"})
    mo2.insert(0, "section", "monthly")
    sections.append(mo2)
    if not runs.empty:
        r10 = runs.head(10).copy()
        r10.insert(0, "section", "droughts")
        sections.append(r10)
    lev2 = lev.copy(); lev2.insert(0, "section", "leverage")
    sections.append(lev2)
    if not byhr.empty:
        b2 = byhr.copy(); b2.insert(0, "section", "depth_by_hour")
        sections.append(b2)
    out = pd.concat(sections, ignore_index=True)
    out.to_csv(os.path.join(OUT, "hype_deep.csv"), index=False)
    print(f"\nwrote {os.path.join(OUT, 'hype_deep.csv')}")
    day.to_csv(os.path.join(SCR, "hype_regime_daily.csv"))


if __name__ == "__main__":
    main()

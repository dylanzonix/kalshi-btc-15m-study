"""Executable Hyperliquid single-venue carry basket, walk-forward (hypothesis 12).

Short perp + long spot on Hyperliquid (both USDC-margined, one venue), so the
hedge that was impossible for the Binance meme basket is actually executable.

Method
------
1. Universe: live HL perps that have a matching USDC spot pair (exact token
   name, Unit-wrapped U<name> incl. truncations like UFART, or numbered like
   XMR1). Best (highest day-volume) pair per coin.
2. Data: hourly funding (wave-1 cache, research/hl_carry_scan.py pagination)
   plus 1h perp and spot candles via candleSnapshot. HL serves only the most
   recent ~5000 hourly candles => window ~= Jan 26 2026 .. now (~6.9 months).
3. Walk-forward, monthly: at each calendar month start, using ONLY trailing
   data: trailing-60d mean annualized funding > 0, sign consistency > 0.8,
   trailing-30d median daily notional >= $250k on BOTH legs. Rank by trailing
   60d funding, take top N (5 and 10), equal weight, hold one month. Positions
   persisting across rebalances are not churned (no exit/entry cost).
4. P&L per $1 per-leg notional, hourly, honestly:
      qty_s = 1/spot_open(entry hr), qty_p = 1/perp_open(entry hr)
      pnl_t = qty_s*dS_t - qty_p*dP_t + rate_t*qty_p*P_t
   i.e. funding actually collected on the perp mark + spot-vs-perp basis drift
   marked to market with real candles. Costs per side per leg on turnover:
   maker 1/1bp, taker 3.5/7bp (perp/spot), taker+2bp slip 5.5/9bp.
5. Variants: N=5, N=10 walk-forward; no-rebalance top-8 chosen at the first
   selection date and held to the end.

Outputs: reports/hl_basket.csv (monthly series, all variants) and
findings/hl-basket.md.
"""
import json
import os
import sys
import time
import urllib.request

import numpy as np
import pandas as pd

API = "https://api.hyperliquid.xyz/info"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "reports")
CACHE = os.environ.get(
    "HL_CACHE",
    "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad/hl_cache",
)
os.makedirs(os.path.join(CACHE, "candles1h"), exist_ok=True)
SLEEP = 1.1
NOW_MS = int(time.time() * 1000)
CANDLE_START_MS = NOW_MS - 5100 * 3600_000  # API caps at most recent ~5000 1h bars

MIN_LEG_VOL = 250_000          # trailing-30d median daily notional, each leg
CONSIST_MIN = 0.80             # trailing-60d funding sign consistency
TRAIL_SEL_D = 60               # selection window (days)
TRAIL_VOL_D = 30               # volume window (days)
MIN_SEL_HOURS = 55 * 24        # need >=55d of funding in the 60d window

COST_CASES = {                 # per side, per leg, fraction of notional
    "maker1bp": {"perp": 0.0001, "spot": 0.0001},
    "taker": {"perp": 0.00035, "spot": 0.0007},
    "taker_slip": {"perp": 0.00055, "spot": 0.0009},
}


def post(body: dict, retries: int = 5):
    data = json.dumps(body).encode()
    for attempt in range(retries):
        try:
            req = urllib.request.Request(
                API, data=data, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as r:
                out = json.loads(r.read())
            time.sleep(SLEEP)
            return out
        except Exception as e:
            wait = (15.0 if "429" in str(e) else 3.0) * (attempt + 1)
            print(f"  retry {attempt+1}: {e}", file=sys.stderr)
            time.sleep(wait)
    raise RuntimeError(f"POST failed: {body.get('type')}")


# ---------------------------------------------------------------- universe --
def build_universe() -> pd.DataFrame:
    meta, ctxs = post({"type": "metaAndAssetCtxs"})
    perps = [u["name"] for u, c in zip(meta["universe"], ctxs)
             if not u.get("isDelisted")]

    spot, sctxs = post({"type": "spotMetaAndAssetCtxs"})
    tok = {t["index"]: t["name"] for t in spot["tokens"]}
    usdc = {t["index"] for t in spot["tokens"] if t["name"] == "USDC"}
    ctx_by = {c["coin"]: c for c in sctxs}
    # base token name -> (pair_name, day notional volume) best pair
    pairs: dict[str, tuple[str, float]] = {}
    for p in spot["universe"]:
        a, b = p["tokens"]
        if b in usdc or a in usdc:
            base = tok[a if b in usdc else b]
            c = ctx_by.get(p["name"])
            vol = float(c["dayNtlVlm"]) if c else 0.0
            if base not in pairs or vol > pairs[base][1]:
                pairs[base] = (p["name"], vol)

    def match(coin: str) -> str | None:
        cands = [s for s in (coin, f"U{coin}", f"{coin}0", f"{coin}1")
                 if s in pairs]
        cands += [s for s in pairs
                  if s.startswith("U") and len(s) >= 5 and coin.startswith(s[1:])
                  and s not in cands]
        if not cands:
            return None
        return max(cands, key=lambda s: pairs[s][1])

    rows = []
    for coin in perps:
        m = match(coin)
        if m:
            rows.append({"perp": coin, "spot_token": m,
                         "spot_pair": pairs[m][0],
                         "spot_day_ntl_now": round(pairs[m][1])})
    df = pd.DataFrame(rows)
    print(f"perp∩spot universe: {len(df)} coins", file=sys.stderr)
    print(df.to_string(index=False), file=sys.stderr)
    return df


# -------------------------------------------------------------------- data --
def fetch_candles(coin_key: str, api_coin: str) -> pd.DataFrame:
    cf = os.path.join(CACHE, "candles1h", f"{coin_key}.json")
    if os.path.exists(cf):
        candles = json.load(open(cf))
    else:
        candles = post({"type": "candleSnapshot", "req": {
            "coin": api_coin, "interval": "1h",
            "startTime": CANDLE_START_MS, "endTime": NOW_MS}})
        json.dump(candles, open(cf, "w"))
    if not candles:
        return pd.DataFrame()
    df = pd.DataFrame(candles)
    df["ts"] = pd.to_datetime(df["t"], unit="ms")
    for k in ("o", "c", "v"):
        df[k] = df[k].astype(float)
    df["ntl"] = df["v"] * df["c"]
    return df.set_index("ts")[["o", "c", "ntl"]].sort_index()


def load_funding(coin: str) -> pd.Series:
    cf = os.path.join(CACHE, "funding", f"{coin}.json")
    if not os.path.exists(cf):
        return pd.Series(dtype=float)
    ev = json.load(open(cf))
    if not ev:
        return pd.Series(dtype=float)
    df = pd.DataFrame(ev).drop_duplicates("time")
    df["ts"] = pd.to_datetime(df["time"], unit="ms").dt.floor("h")
    df["rate"] = df["fundingRate"].astype(float)
    return df.set_index("ts")["rate"].sort_index()


def build_panels(uni: pd.DataFrame) -> dict[str, pd.DataFrame]:
    panels = {}
    for _, r in uni.iterrows():
        perp = fetch_candles(f"{r.perp}_perp", r.perp)
        spot = fetch_candles(f"{r.perp}_spot", r.spot_pair)
        fund = load_funding(r.perp)
        if perp.empty or spot.empty or fund.empty:
            print(f"  {r.perp}: missing data, skipped", file=sys.stderr)
            continue
        idx = pd.date_range(max(perp.index[0], spot.index[0], fund.index[0]),
                            min(perp.index[-1], spot.index[-1], fund.index[-1]),
                            freq="h")
        if len(idx) < 24 * 30:
            print(f"  {r.perp}: <30d overlap, skipped", file=sys.stderr)
            continue
        p = pd.DataFrame(index=idx)
        p["perp_o"] = perp["o"].reindex(idx).ffill()
        p["perp_c"] = perp["c"].reindex(idx).ffill()
        p["spot_o"] = spot["o"].reindex(idx).ffill()
        p["spot_c"] = spot["c"].reindex(idx).ffill()
        p["perp_ntl"] = perp["ntl"].reindex(idx).fillna(0.0)
        p["spot_ntl"] = spot["ntl"].reindex(idx).fillna(0.0)
        p["rate"] = fund.reindex(idx).fillna(0.0)
        p = p.dropna(subset=["perp_c", "spot_c"])
        panels[r.perp] = p
    return panels


# --------------------------------------------------------------- selection --
def eligible_and_rank(panels: dict, asof: pd.Timestamp) -> pd.DataFrame:
    """Stats from data strictly before `asof`. Returns eligible coins ranked
    by trailing-60d mean annualized funding (desc)."""
    rows = []
    for coin, p in panels.items():
        hist = p[p.index < asof]
        sel = hist[hist.index >= asof - pd.Timedelta(days=TRAIL_SEL_D)]
        if len(sel) < MIN_SEL_HOURS:
            continue
        ann60 = sel["rate"].mean() * 8760.0
        consist = (sel["rate"] > 0).mean()
        vol = hist[hist.index >= asof - pd.Timedelta(days=TRAIL_VOL_D)]
        pv = vol["perp_ntl"].resample("1D").sum().median()
        sv = vol["spot_ntl"].resample("1D").sum().median()
        if ann60 <= 0 or consist < CONSIST_MIN:
            continue
        if pv < MIN_LEG_VOL or sv < MIN_LEG_VOL:
            continue
        rows.append({"coin": coin, "ann60": ann60, "consist": consist,
                     "perp_vol": pv, "spot_vol": sv})
    return (pd.DataFrame(rows).sort_values("ann60", ascending=False)
            if rows else pd.DataFrame())


# -------------------------------------------------------------------- p&l --
def hold_pnl(p: pd.DataFrame, t0: pd.Timestamp, t1: pd.Timestamp):
    """PnL of short perp / long spot, $1 per leg, entered at first hour open
    >= t0, marked hourly to close, exited at last close < t1. Returns
    (funding_series, basis_series) in $ per $1 per-leg notional."""
    w = p[(p.index >= t0) & (p.index < t1)]
    if len(w) < 2:
        return None
    qty_s = 1.0 / w["spot_o"].iloc[0]
    qty_p = 1.0 / w["perp_o"].iloc[0]
    funding = w["rate"] * qty_p * w["perp_c"]
    prev_s = w["spot_c"].shift(1)
    prev_s.iloc[0] = w["spot_o"].iloc[0]
    prev_p = w["perp_c"].shift(1)
    prev_p.iloc[0] = w["perp_o"].iloc[0]
    basis = qty_s * (w["spot_c"] - prev_s) - qty_p * (w["perp_c"] - prev_p)
    return funding, basis


def run_walkforward(panels: dict, months: list[pd.Timestamp], top_n: int,
                    end_ts: pd.Timestamp):
    """Returns (monthly df, hourly pnl series pre-cost)."""
    held: set[str] = set()
    recs = []
    hourly = []
    for i, m0 in enumerate(months):
        m1 = months[i + 1] if i + 1 < len(months) else end_ts
        rank = eligible_and_rank(panels, m0)
        sel = list(rank["coin"].head(top_n)) if not rank.empty else []
        entries = [c for c in sel if c not in held]
        exits = [c for c in held if c not in sel]
        w = 1.0 / top_n  # weight per slot (unfilled slots sit in USDC)
        funding = basis = 0.0
        mo_series = []
        for c in sel:
            r = hold_pnl(panels[c], m0, m1)
            if r is None:
                continue
            funding += w * float(r[0].sum())
            basis += w * float(r[1].sum())
            mo_series.append(w * (r[0] + r[1]))
        if mo_series:
            hourly.append(pd.concat(mo_series, axis=1).sum(axis=1))
        turnover = w * (len(entries) + len(exits))  # $ churned per $1 basket
        rec = {"month": m0.strftime("%Y-%m"), "n_sel": len(sel),
               "coins": "|".join(sel), "funding": funding, "basis": basis,
               "turnover": turnover}
        for name, fees in COST_CASES.items():
            rec[f"net_{name}"] = funding + basis - turnover * (
                fees["perp"] + fees["spot"])
        recs.append(rec)
        held = set(sel)
    # final exit costs
    if recs and held:
        w = 1.0 / top_n
        for name, fees in COST_CASES.items():
            recs[-1][f"net_{name}"] -= w * len(held) * (
                fees["perp"] + fees["spot"])
        recs[-1]["turnover"] += w * len(held)
    hr = pd.concat(hourly).sort_index() if hourly else pd.Series(dtype=float)
    return pd.DataFrame(recs), hr


def run_norebalance(panels: dict, months: list[pd.Timestamp], n: int,
                    end_ts: pd.Timestamp):
    m0 = months[0]
    rank = eligible_and_rank(panels, m0)
    sel = list(rank["coin"].head(n)) if not rank.empty else []
    w = 1.0 / n
    recs = []
    hourly = []
    for i, mm in enumerate(months):
        m1 = months[i + 1] if i + 1 < len(months) else end_ts
        funding = basis = 0.0
        mo_series = []
        for c in sel:
            r = hold_pnl(panels[c], mm, m1)
            if r is None:
                continue
            funding += w * float(r[0].sum())
            basis += w * float(r[1].sum())
            mo_series.append(w * (r[0] + r[1]))
        if mo_series:
            hourly.append(pd.concat(mo_series, axis=1).sum(axis=1))
        rec = {"month": mm.strftime("%Y-%m"), "n_sel": len(sel),
               "coins": "|".join(sel), "funding": funding, "basis": basis,
               "turnover": 0.0}
        for name in COST_CASES:
            rec[f"net_{name}"] = funding + basis
        recs.append(rec)
    # entry costs in month 1, exit costs in final month
    for name, fees in COST_CASES.items():
        c = w * len(sel) * (fees["perp"] + fees["spot"])
        recs[0][f"net_{name}"] -= c
        recs[-1][f"net_{name}"] -= c
    recs[0]["turnover"] = recs[-1]["turnover"] = w * len(sel)
    hr = pd.concat(hourly).sort_index() if hourly else pd.Series(dtype=float)
    return pd.DataFrame(recs), hr, sel


def summarize(df: pd.DataFrame, label: str, btc_m: pd.Series,
              hourly: pd.Series, btc_d: pd.Series) -> dict:
    out = {"variant": label, "n_months": len(df)}
    for name in COST_CASES:
        r = df[f"net_{name}"]
        cum = (1 + r).cumprod()
        dd = float((cum / cum.cummax() - 1).min())
        out[f"{name}_mean_mo"] = float(r.mean())
        out[f"{name}_ann"] = float(r.mean() * 12)
        out[f"{name}_worst_mo"] = float(r.min())
        out[f"{name}_maxdd"] = dd
    # BTC correlation: monthly (few points, noisy) and daily (real answer)
    b = btc_m.reindex(pd.PeriodIndex(df["month"], freq="M")).values
    r = df["net_taker"].values
    out["btc_corr_monthly"] = (float(np.corrcoef(r, b)[0, 1])
                               if len(df) >= 3 and np.std(b) > 0 else np.nan)
    if len(hourly) > 0:
        pd_daily = hourly.resample("1D").sum()
        j = pd.concat([pd_daily, btc_d], axis=1, keys=["p", "b"],
                      sort=False).dropna()
        out["btc_corr_daily"] = (float(j["p"].corr(j["b"]))
                                 if len(j) > 10 else np.nan)
        out["n_days"] = len(j)
        # daily beta of basket pnl to BTC return
        out["btc_beta_daily"] = (float(np.polyfit(j["b"], j["p"], 1)[0])
                                 if len(j) > 10 else np.nan)
        # intramonth risk from the daily pre-cost pnl series
        cum = pd_daily.cumsum()
        out["daily_maxdd_precost"] = float((cum - cum.cummax()).min())
        out["worst_day_precost"] = float(pd_daily.min())
        sd = pd_daily.std()
        out["daily_sharpe_ann"] = (float(pd_daily.mean() / sd * np.sqrt(365))
                                   if sd > 0 else np.nan)
    out["gross_funding_mo"] = float(df["funding"].mean())
    out["gross_basis_mo"] = float(df["basis"].mean())
    return out


def main():
    uni = build_universe()
    uni.to_csv(os.path.join(CACHE, "hl_basket_universe.csv"), index=False)
    panels = build_panels(uni)
    print(f"panels built: {len(panels)} coins", file=sys.stderr)

    data_start = min(p.index[0] for p in panels.values())
    end_ts = max(p.index[-1] for p in panels.values())
    # first month start with >=55d of trailing history for the earliest coins;
    # coins listed later simply become eligible once they have 55d
    first_sel = data_start + pd.Timedelta(days=56)
    first_sel = (first_sel + pd.offsets.MonthBegin(0)
                 if first_sel == first_sel.normalize() + pd.offsets.MonthBegin(0)
                 else first_sel.normalize() + pd.offsets.MonthBegin(1))
    months = list(pd.date_range(first_sel, end_ts, freq="MS"))
    print(f"data {data_start} .. {end_ts}; months: "
          f"{[m.strftime('%Y-%m') for m in months]}", file=sys.stderr)

    btc = panels["BTC"]["perp_c"].resample("ME").last()
    btc_m = btc.pct_change()
    btc_m.index = btc_m.index.to_period("M")
    btc_d = panels["BTC"]["perp_c"].resample("1D").last().pct_change()

    frames = []
    summaries = []
    for n in (5, 10):
        wf, hr = run_walkforward(panels, months, n, end_ts)
        wf.insert(0, "variant", f"wf_top{n}")
        frames.append(wf)
        summaries.append(summarize(wf, f"wf_top{n}", btc_m, hr, btc_d))
        print(f"\n=== walk-forward top-{n} ===", file=sys.stderr)
        print(wf.to_string(index=False), file=sys.stderr)

    nr, hr8, sel8 = run_norebalance(panels, months, 8, end_ts)
    nr.insert(0, "variant", "norebal_top8")
    frames.append(nr)
    summaries.append(summarize(nr, "norebal_top8", btc_m, hr8, btc_d))
    print(f"\n=== no-rebalance top-8: {sel8} ===", file=sys.stderr)
    print(nr.to_string(index=False), file=sys.stderr)

    allm = pd.concat(frames, ignore_index=True)
    allm.to_csv(os.path.join(OUT, "hl_basket.csv"), index=False)
    summ = pd.DataFrame(summaries)
    print("\n=== summary ===", file=sys.stderr)
    with pd.option_context("display.width", 250, "display.max_columns", 30):
        print(summ.to_string(index=False), file=sys.stderr)
    summ.to_csv(os.path.join(CACHE, "hl_basket_summary.csv"), index=False)

    # per-coin diagnostics over the whole OOS window (for the findings table)
    diag = []
    for coin, p in panels.items():
        w = p[(p.index >= months[0]) & (p.index < end_ts)]
        if len(w) < 24 * 20:
            continue
        r = hold_pnl(p, months[0], end_ts)
        if r is None:
            continue
        f, b = float(r[0].sum()), float(r[1].sum())
        n_mo = len(w) / (24 * 30.4)
        spot_vol_med = float(w["spot_ntl"].resample("1D").sum().median())
        diag.append({"coin": coin, "months_oos": round(n_mo, 1),
                     "spot_vol_med_d": round(spot_vol_med),
                     "funding_total": round(f, 4),
                     "basis_total": round(b, 4),
                     "net_total_taker": round(f + b - 0.0021, 4)})
    d = pd.DataFrame(diag).sort_values("funding_total", ascending=False)
    d.to_csv(os.path.join(CACHE, "hl_basket_percoin.csv"), index=False)
    print("\n=== per-coin buy&hold over OOS window ===", file=sys.stderr)
    print(d.to_string(index=False), file=sys.stderr)


if __name__ == "__main__":
    main()

"""Hypothesis 19: Kraken Futures as the missing US-legal perp leg.

Probes futures.kraken.com public API (reachable DIRECT from this box, no proxy),
enumerates PF_* linear perps, pulls the full free funding-rate retention
(v4/historicalfundingrates returns ~1 year of hourly rates in one call), and runs
the standard pocket scan (same conventions as research/hl_carry_scan.py:
ann = hourly rate * 8760, per-event sign consistency, t-stat on hourly rates,
deployable = min(1% daily vol, 2% OI), extraction = deployable * max(|ann90|-2%,0)).

Then answers:
  (a) which of the 19 US-legal-hedgeable basket coins (reports/hedge_matrix.csv,
      class == us_legal) also have Kraken perps -> single-venue carry candidates;
  (b) Kraken-vs-Hyperliquid funding spreads (merge with reports/hl_carry_scan.csv,
      windows aligned: both pulled 2026-08-23) + monthly sign persistence of the
      spread for top overlap coins (HL monthly funding pulled on demand).

Usage:
  .venv/bin/python research/kraken_futures.py fetch    # cache instruments/tickers/funding
  .venv/bin/python research/kraken_futures.py analyze  # write reports/kraken_futures.csv + stdout tables
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request

import numpy as np
import pandas as pd

BASE = "https://futures.kraken.com/derivatives/api"
SCRATCH = "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad/kf_cache"
REPORT = "/home/user/quant/reports/kraken_futures.csv"
HEDGE_MATRIX = "/home/user/quant/reports/hedge_matrix.csv"
HL_SCAN = "/home/user/quant/reports/hl_carry_scan.csv"
HAIRCUT_ANN = 0.02
HOURS_PER_YEAR = 8760.0

os.makedirs(SCRATCH, exist_ok=True)


def get(url: str, retries: int = 3) -> dict:
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "research/0.1"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read())
        except Exception as e:  # noqa: BLE001
            if i == retries - 1:
                raise
            time.sleep(2.0 * (i + 1))
    raise RuntimeError("unreachable")


def hl_post(payload: dict, retries: int = 5) -> object:
    for i in range(retries):
        try:
            req = urllib.request.Request(
                "https://api.hyperliquid.xyz/info",
                data=json.dumps(payload).encode(),
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read())
        except Exception:  # noqa: BLE001
            if i == retries - 1:
                raise
            time.sleep(5.0 * (i + 1))
    raise RuntimeError("unreachable")


# ---------------------------------------------------------------- fetch phase
def fetch() -> None:
    ins = get(f"{BASE}/v3/instruments")
    json.dump(ins, open(f"{SCRATCH}/instruments.json", "w"))
    tick = get(f"{BASE}/v3/tickers")
    json.dump(tick, open(f"{SCRATCH}/tickers.json", "w"))
    perps = sorted(
        i["symbol"] for i in ins["instruments"]
        if i["symbol"].startswith("PF_") and i.get("tradeable")
    )
    print(f"{len(perps)} tradeable PF_ perps", flush=True)
    for n, sym in enumerate(perps):
        out = f"{SCRATCH}/fund_{sym}.parquet"
        if os.path.exists(out):
            continue
        try:
            d = get(f"{BASE}/v4/historicalfundingrates?symbol={sym}")
        except Exception as e:  # noqa: BLE001
            print(f"  {sym}: FETCH FAIL {e}", flush=True)
            continue
        rates = d.get("rates", [])
        df = pd.DataFrame(rates)
        if len(df):
            df["ts"] = pd.to_datetime(df["timestamp"])
            df = df[["ts", "relativeFundingRate"]].astype({"relativeFundingRate": float})
        df.to_parquet(out)
        if n % 25 == 0:
            print(f"  [{n}/{len(perps)}] {sym}: {len(df)} rows", flush=True)
        time.sleep(0.15)
    print("fetch done", flush=True)


# -------------------------------------------------------------- analyze phase
def base_norm(b: str) -> str:
    """Normalize base coin names for cross-venue joins (XBT->BTC etc)."""
    return {"XBT": "BTC"}.get(b, b)


def hl_coin_norm(c: str) -> str:
    """HL kPEPE -> PEPE style; also @-index spot names left alone."""
    if c.startswith("k") and len(c) > 1 and c[1:].isupper():
        return c[1:]
    return c


def scan_symbol(sym: str, meta: dict, tk: dict) -> dict | None:
    f = f"{SCRATCH}/fund_{sym}.parquet"
    if not os.path.exists(f):
        return None
    df = pd.read_parquet(f)
    if len(df) < 30 * 24:  # <~30 days of hourly funding
        return None
    df = df.drop_duplicates("ts").sort_values("ts").reset_index(drop=True)
    r = df["relativeFundingRate"]
    days_span = (df["ts"].iloc[-1] - df["ts"].iloc[0]).days
    years = max((df["ts"].iloc[-1] - df["ts"].iloc[0]).total_seconds() / (365.25 * 86400), 1e-9)
    ann_all = float(r.sum() / years)
    last90 = df[df["ts"] >= df["ts"].iloc[-1] - pd.Timedelta(days=90)]
    ann_90 = float(last90["relativeFundingRate"].mean() * HOURS_PER_YEAR)
    sign_consistency = float((np.sign(r) == np.sign(r.mean())).mean())
    tstat = float(r.mean() / (r.std() / np.sqrt(len(r)))) if r.std() > 0 else 0.0
    mark = float(tk.get("markPrice") or 0)
    vol_usd = float(tk.get("volumeQuote") or 0)
    oi_usd = float(tk.get("openInterest") or 0) * mark
    edge = max(abs(ann_90) - HAIRCUT_ANN, 0.0)
    deployable = min(0.01 * vol_usd, 0.02 * oi_usd) if vol_usd and oi_usd else 0.0
    return {
        "symbol": sym,
        "base": base_norm(meta.get("base", sym.replace("PF_", "").replace("USD", ""))),
        "months": round(days_span / 30.4, 1),
        "n_events": len(df),
        "ann_funding_all": round(ann_all, 4),
        "ann_funding_90d": round(ann_90, 4),
        "sign_consistency": round(sign_consistency, 2),
        "tstat": round(tstat, 1),
        "vol24h_usd": round(vol_usd),
        "oi_usd": round(oi_usd),
        "deployable_usd": round(deployable),
        "est_extract_usd_yr": round(deployable * edge),
        "opening_date": meta.get("openingDate", "")[:10],
        "max_position_size": meta.get("maxPositionSize"),
    }


def analyze() -> None:
    ins = json.load(open(f"{SCRATCH}/instruments.json"))
    tick = json.load(open(f"{SCRATCH}/tickers.json"))
    meta = {i["symbol"]: i for i in ins["instruments"]}
    tkmap = {t["symbol"]: t for t in tick["tickers"]}
    rows = []
    for sym, m in meta.items():
        if not sym.startswith("PF_"):
            continue
        row = scan_symbol(sym, m, tkmap.get(sym, {}))
        if row:
            rows.append(row)
    df = pd.DataFrame(rows).sort_values("est_extract_usd_yr", ascending=False)

    # ---- join: Kraken spot (from hedge_matrix snapshot) and basket class
    hm = pd.read_csv(HEDGE_MATRIX)
    hm_map = hm.set_index("base")[["class", "kraken_pair", "kraken_vol24h_usd"]]
    df = df.merge(hm_map, left_on="base", right_index=True, how="left")
    df = df.rename(columns={"class": "basket_class", "kraken_vol24h_usd": "kraken_spot_vol_usd"})

    # ---- join: HL funding for spread
    hl = pd.read_csv(HL_SCAN)
    hl["base"] = hl["coin"].map(hl_coin_norm)
    hl_map = hl.set_index("base")[["ann_funding_90d", "ann_funding_all", "deployable_usd"]]
    hl_map.columns = ["hl_ann_90d", "hl_ann_all", "hl_deployable_usd"]
    df = df.merge(hl_map, left_on="base", right_index=True, how="left")
    df["hl_minus_kf_90d"] = (df["hl_ann_90d"] - df["ann_funding_90d"]).round(4)

    df.to_csv(REPORT, index=False)
    print(f"wrote {REPORT}: {len(df)} perps scanned")

    # ---- summary tables
    pock = df[df.est_extract_usd_yr > 10_000]
    print(f"\npockets >$10k/yr: {len(pock)}  >$50k/yr: {len(df[df.est_extract_usd_yr > 50_000])}  "
          f"sum ${df.est_extract_usd_yr.sum():,.0f}/yr")
    cols = ["symbol", "months", "ann_funding_90d", "ann_funding_all", "sign_consistency",
            "tstat", "vol24h_usd", "oi_usd", "deployable_usd", "est_extract_usd_yr"]
    print(pock[cols].head(25).to_string(index=False))

    # (a) basket-coin overlap
    basket = df[df.basket_class.notna()]
    print(f"\n--- basket coins with Kraken perps: {len(basket)} "
          f"(us_legal: {len(basket[basket.basket_class == 'us_legal'])}) ---")
    if len(basket):
        print(basket[["symbol", "base", "basket_class", "kraken_pair", "kraken_spot_vol_usd",
                      "ann_funding_90d", "ann_funding_all", "sign_consistency",
                      "vol24h_usd", "oi_usd", "est_extract_usd_yr"]].to_string(index=False))

    # single-venue US-legal carry: Kraken perp + Kraken spot, any perp (not just basket)
    sv = df[(df.kraken_pair.notna()) & (df.ann_funding_90d.abs() > 0.05)]
    print(f"\n--- Kraken perp + Kraken spot listed, |ann90|>5%: {len(sv)} ---")
    print(sv[["symbol", "base", "ann_funding_90d", "ann_funding_all", "sign_consistency", "tstat",
              "vol24h_usd", "kraken_spot_vol_usd", "deployable_usd", "est_extract_usd_yr"]]
          .head(30).to_string(index=False))

    # (b) HL spread lane
    both = df[df.hl_ann_90d.notna()].copy()
    both["abs_spread"] = both["hl_minus_kf_90d"].abs()
    print(f"\n--- coins on both Kraken Futures and HL: {len(both)} ---")
    print(f"median HL-KF 90d spread: {both.hl_minus_kf_90d.median():+.3f}  "
          f"mean: {both.hl_minus_kf_90d.mean():+.3f}  "
          f"HL richer on {(both.hl_minus_kf_90d > 0).mean():.0%} of coins")
    top = both.sort_values("abs_spread", ascending=False).head(20)
    print(top[["symbol", "base", "ann_funding_90d", "hl_ann_90d", "hl_minus_kf_90d",
               "vol24h_usd", "oi_usd", "deployable_usd", "hl_deployable_usd"]].to_string(index=False))


def spread_persistence(coins: list[str]) -> None:
    """Monthly sign persistence of HL-minus-Kraken funding spread for given bases."""
    ins = json.load(open(f"{SCRATCH}/instruments.json"))
    kf_by_base = {base_norm(i.get("base", "")): i["symbol"]
                  for i in ins["instruments"] if i["symbol"].startswith("PF_")}
    hl_meta = hl_post({"type": "meta"})
    hl_names = {hl_coin_norm(u["name"]): u["name"] for u in hl_meta["universe"]}
    out = []
    for base in coins:
        sym = kf_by_base.get(base)
        hlc = hl_names.get(base)
        if not sym or not hlc:
            print(f"{base}: missing leg (kf={sym}, hl={hlc})")
            continue
        kf = pd.read_parquet(f"{SCRATCH}/fund_{sym}.parquet")
        # HL funding history: page forward in 500-event chunks from KF start
        cache = f"{SCRATCH}/hlfund_{hlc.replace('/', '_')}.parquet"
        if os.path.exists(cache):
            hf = pd.read_parquet(cache)
        else:
            start = int(kf["ts"].iloc[0].timestamp() * 1000)
            ev = []
            while True:
                chunk = hl_post({"type": "fundingHistory", "coin": hlc, "startTime": start})
                if not chunk:
                    break
                ev.extend(chunk)
                if len(chunk) < 500:
                    break
                start = chunk[-1]["time"] + 1
                time.sleep(0.6)
            hf = pd.DataFrame(ev)
            hf["ts"] = pd.to_datetime(hf["time"], unit="ms")
            hf["rate"] = hf["fundingRate"].astype(float)
            hf = hf[["ts", "rate"]]
            hf.to_parquet(cache)
        kf["ts"] = pd.to_datetime(kf["ts"], utc=True).dt.tz_localize(None)
        hf["ts"] = pd.to_datetime(hf["ts"], utc=True).dt.tz_localize(None)
        km = kf.set_index("ts")["relativeFundingRate"].resample("MS").mean() * HOURS_PER_YEAR
        hm = hf.set_index("ts")["rate"].resample("MS").mean() * HOURS_PER_YEAR
        j = pd.concat({"kf": km, "hl": hm}, axis=1).dropna()
        # drop partial first/last months with <20 days of both
        spread = (j["hl"] - j["kf"])
        n = len(spread)
        pos = (spread > 0).mean() if n else float("nan")
        out.append({"base": base, "months": n, "mean_spread_ann": round(spread.mean(), 4),
                    "pct_months_hl_richer": round(pos, 2),
                    "monthly": {str(k.date())[:7]: round(v, 3) for k, v in spread.items()}})
        print(f"{base}: {n} common months, mean HL-KF spread {spread.mean():+.1%}/yr, "
              f"HL richer in {pos:.0%} of months")
    json.dump(out, open(f"{SCRATCH}/spread_persistence.json", "w"), indent=1)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "analyze"
    if cmd == "fetch":
        fetch()
    elif cmd == "analyze":
        analyze()
    elif cmd == "persist":
        spread_persistence(sys.argv[2].split(","))
    else:
        raise SystemExit(f"unknown cmd {cmd}")

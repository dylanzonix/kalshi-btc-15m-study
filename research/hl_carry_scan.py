"""Hyperliquid funding-carry scan (hypothesis 3).

Mirror of research/carry_scan.py but for the Hyperliquid perp universe, using
the public info API. HL funding is HOURLY (rate paid every hour), so
annualization is rate * 8760.

Per coin:
  - full funding history (target >= ~7 months where available, hourly)
  - mean annualized funding (all history pulled + last 90d)
  - sign consistency, t-stat of hourly funding mean
  - capacity = min(1% median daily notional volume [120d of 1d candles],
                   2% open interest value [live snapshot])
  - est extraction $/yr = capacity * max(|ann_90d| - 2%/yr haircut, 0)
Same conservative method as the Binance scan (reports/carry_scan.csv).

Also cross-references spotMeta to flag coins hedgeable with an HL spot pair.

Polite API use: sequential requests, ~150ms sleep, pagination via startTime.
Funding responses are cached to the scratchpad so reruns don't re-pull.
"""
import json
import os
import sys
import time
import urllib.request

import numpy as np
import pandas as pd

API = "https://api.hyperliquid.xyz/info"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "reports")
CACHE = os.environ.get(
    "HL_CACHE",
    "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad/hl_cache",
)
os.makedirs(OUT, exist_ok=True)
os.makedirs(os.path.join(CACHE, "funding"), exist_ok=True)
os.makedirs(os.path.join(CACHE, "candles"), exist_ok=True)

HAIRCUT_ANN = 0.02
NOW_MS = int(time.time() * 1000)
FUND_START_MS = NOW_MS - 210 * 86400_000   # ~7 months
CANDLE_START_MS = NOW_MS - 120 * 86400_000  # 120d of daily candles for median vol
SLEEP = 1.1  # HL weight limit: fundingHistory is heavy; ~1 req/s keeps us under it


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
            is_429 = "429" in str(e)
            wait = 15.0 * (attempt + 1) if is_429 else 3.0 * (attempt + 1)
            print(f"  retry {attempt+1} after {type(e).__name__}: {e}", file=sys.stderr)
            time.sleep(wait)
    raise RuntimeError(f"POST failed after {retries} tries: {body.get('type')}")


def fetch_funding(coin: str) -> list[dict]:
    cf = os.path.join(CACHE, "funding", f"{coin}.json")
    if os.path.exists(cf):
        return json.load(open(cf))
    events, start = [], FUND_START_MS
    while True:
        batch = post({"type": "fundingHistory", "coin": coin, "startTime": start})
        if not batch:
            break
        events.extend(batch)
        if len(batch) < 500:
            break
        start = batch[-1]["time"] + 1
        if start > NOW_MS:
            break
    json.dump(events, open(cf, "w"))
    return events


def fetch_median_daily_notional(coin: str) -> float | None:
    cf = os.path.join(CACHE, "candles", f"{coin}.json")
    if os.path.exists(cf):
        candles = json.load(open(cf))
    else:
        candles = post({"type": "candleSnapshot", "req": {
            "coin": coin, "interval": "1d",
            "startTime": CANDLE_START_MS, "endTime": NOW_MS}})
        json.dump(candles, open(cf, "w"))
    if not candles:
        return None
    ntl = [float(c["v"]) * float(c["c"]) for c in candles]
    return float(np.median(ntl)) if ntl else None


def scan_coin(coin: str, oi_usd: float, day_ntl_snapshot: float) -> dict | None:
    events = fetch_funding(coin)
    if len(events) < 30 * 24:  # < ~30 days of hourly funding: too little
        return None
    df = pd.DataFrame(events)
    df["rate"] = df["fundingRate"].astype(float)
    df["ts"] = pd.to_datetime(df["time"], unit="ms")
    df = df.drop_duplicates("time").sort_values("ts").reset_index(drop=True)

    r = df["rate"]
    ann = r * 8760.0  # hourly funding
    days_span = (df["ts"].iloc[-1] - df["ts"].iloc[0]).days
    mean_ann = float(ann.mean())
    last90 = df[df["ts"] >= df["ts"].iloc[-1] - pd.Timedelta(days=90)]
    mean_ann_90d = float(last90["rate"].mean() * 8760.0)
    sign_consistency = float((np.sign(r) == np.sign(r.mean())).mean())
    tstat = float(r.mean() / (r.std() / np.sqrt(len(r)))) if r.std() > 0 else 0.0

    vol = fetch_median_daily_notional(coin)
    row = {
        "coin": coin,
        "months": round(days_span / 30.4, 1),
        "n_events": len(df),
        "ann_funding_all": round(mean_ann, 4),
        "ann_funding_90d": round(mean_ann_90d, 4),
        "sign_consistency": round(sign_consistency, 2),
        "tstat": round(tstat, 1),
        "med_daily_vol_usd": round(vol) if vol else None,
        "day_ntl_snapshot": round(day_ntl_snapshot),
        "oi_usd": round(oi_usd) if oi_usd else None,
    }
    edge = max(abs(mean_ann_90d) - HAIRCUT_ANN, 0.0)
    if vol and oi_usd and edge > 0:
        deployable = min(0.01 * vol, 0.02 * oi_usd)
        row["deployable_usd"] = round(deployable)
        row["est_extract_usd_yr"] = round(deployable * edge)
    else:
        row["deployable_usd"] = None
        row["est_extract_usd_yr"] = 0
    return row


def main():
    meta, ctxs = post({"type": "metaAndAssetCtxs"})
    coins = []
    for u, c in zip(meta["universe"], ctxs):
        if u.get("isDelisted"):
            continue
        mark = float(c["markPx"]) if c.get("markPx") else 0.0
        oi_usd = float(c["openInterest"]) * mark
        coins.append((u["name"], oi_usd, float(c["dayNtlVlm"])))
    coins.sort(key=lambda x: -x[2])  # by day notional volume desc
    print(f"Universe: {len(coins)} live perps; scanning all, high-volume first",
          file=sys.stderr)

    rows = []
    for i, (name, oi, dayntl) in enumerate(coins):
        try:
            row = scan_coin(name, oi, dayntl)
        except Exception as e:
            print(f"  {name}: {type(e).__name__}: {e}", file=sys.stderr)
            row = None
        if row:
            rows.append(row)
        if (i + 1) % 20 == 0:
            print(f"  scanned {i+1}/{len(coins)}", file=sys.stderr)
            # checkpoint
            pd.DataFrame(rows).to_csv(f"{OUT}/hl_carry_scan.csv", index=False)

    # spot availability + spot-pair liquidity (match ctxs by pair NAME — the
    # ctx list is longer than spot universe, zip order does NOT align)
    spot, spot_ctxs = post({"type": "spotMetaAndAssetCtxs"})
    usdc_idx = {t["index"] for t in spot["tokens"] if t["name"] == "USDC"}
    tok_by_idx = {t["index"]: t["name"] for t in spot["tokens"]}
    ctx_by_name = {c["coin"]: c for c in spot_ctxs}
    spot_vol = {}  # base token name -> day notional volume of its USDC pair(s)
    for pair in spot["universe"]:
        a, b = pair["tokens"]
        if b in usdc_idx or a in usdc_idx:
            base = tok_by_idx[a if b in usdc_idx else b]
            c = ctx_by_name.get(pair["name"])
            if c:
                spot_vol[base] = spot_vol.get(base, 0.0) + float(c["dayNtlVlm"])

    # HL spot token naming: exact (HYPE, PURR), Unit-wrapped "U"+name (UBTC, USOL,
    # UFART for FARTCOIN — may be truncated), or numbered variants (XRP1, XMR1).
    def spot_tokens_for(c: str) -> list[str]:
        out = [s for s in (c, f"U{c}", f"{c}0", f"{c}1") if s in spot_vol]
        out += [s for s in spot_vol
                if s.startswith("U") and len(s) >= 5 and c.startswith(s[1:])
                and s not in out]
        return out

    df = pd.DataFrame(rows)
    df["hl_spot"] = df["coin"].map(lambda c: len(spot_tokens_for(c)) > 0)
    df["spot_day_ntl_usd"] = df["coin"].map(
        lambda c: round(sum(spot_vol[s] for s in spot_tokens_for(c))))
    # one-venue hedged sizing: spot side also capped at 1% of its day volume
    edge = (df["ann_funding_90d"].abs() - HAIRCUT_ANN).clip(lower=0)
    hedged_cap = np.minimum(df["deployable_usd"].fillna(0),
                            0.01 * df["spot_day_ntl_usd"])
    df["est_extract_hedged_usd_yr"] = np.where(
        df["hl_spot"], (hedged_cap * edge).round(), 0).astype(int)
    df = df.sort_values("est_extract_usd_yr", ascending=False)
    df.to_csv(f"{OUT}/hl_carry_scan.csv", index=False)

    print(f"\nScanned {len(df)} coins with >=30d funding history")
    print(f">$10k/yr: {(df.est_extract_usd_yr > 10_000).sum()}")
    print(f">$50k/yr: {(df.est_extract_usd_yr > 50_000).sum()}")
    with pd.option_context("display.width", 260, "display.max_columns", 20):
        print("\nTop 30 by estimated extraction:")
        print(df.head(30).to_string(index=False))


if __name__ == "__main__":
    main()

#!/usr/bin/env python
"""Fetch MEXC + Hyperliquid funding history for Binance-delisted coins
(migration_events study). Sequential, gentle. Saves JSON per coin to
scratchpad mig/mexc_full/ and mig/hl/."""
import json
import os
import sys
import time
import urllib.request

import pandas as pd

M = "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad/mig"
os.makedirs(f"{M}/mexc_full", exist_ok=True)
os.makedirs(f"{M}/hl", exist_ok=True)


def get(url, data=None):
    req = urllib.request.Request(url, headers={"User-Agent": "research/0.1"})
    if data is not None:
        req.add_header("Content-Type", "application/json")
        return json.load(urllib.request.urlopen(req, json.dumps(data).encode(), timeout=20))
    return json.load(urllib.request.urlopen(req, timeout=20))


def mexc_all(sym, earliest_ms):
    rows, page = [], 1
    while page <= 40:
        try:
            d = get(f"https://contract.mexc.com/api/v1/contract/funding_rate/history?symbol={sym}&page_size=100&page_num={page}")
        except Exception as e:
            return rows, f"err:{e}"
        rl = (d.get("data") or {}).get("resultList") or []
        if not rl:
            break
        rows += rl
        if rl[-1]["settleTime"] < earliest_ms:
            break
        page += 1
        time.sleep(0.25)
    return rows, "ok"


def fetch_mexc(coins_ends):
    for i, (coin, end) in enumerate(coins_ends):
        out = f"{M}/mexc_full/{coin}.json"
        if os.path.exists(out):
            continue
        earliest = int((pd.Timestamp(end) - pd.Timedelta(days=75)).timestamp() * 1000)
        best = None
        for sym in (f"{coin}_USDT", f"1000{coin}_USDT"):
            rows, st = mexc_all(sym, earliest)
            if rows:
                best = dict(symbol=sym, hist=rows)
                break
            time.sleep(0.2)
        json.dump(best or {}, open(out, "w"))
        print(f"{i} {coin}: {'%d rows %s' % (len(best['hist']), best['symbol']) if best else 'MISSING'}", flush=True)
        time.sleep(0.3)


def fetch_hl(coins_ends):
    meta = get("https://api.hyperliquid.xyz/info", {"type": "meta"})
    listed = {u["name"].upper(): u for u in meta["universe"]}
    json.dump(sorted(listed), open(f"{M}/hl_universe.json", "w"))
    for i, (coin, end) in enumerate(coins_ends):
        name = coin.upper()
        cand = [c for c in (name, "k" + name.upper()) if c in listed or ("K" + name) in listed]
        hlname = None
        if name in listed:
            hlname = name
        else:
            for k in listed:
                if k.lstrip("K") == name and k.startswith("K"):
                    hlname = k
        if hlname is None:
            continue
        out = f"{M}/hl/{coin}.json"
        if os.path.exists(out):
            continue
        start = int((pd.Timestamp(end) - pd.Timedelta(days=75)).timestamp() * 1000)
        endms = int((pd.Timestamp(end) + pd.Timedelta(days=14)).timestamp() * 1000)
        rows, cur = [], start
        for _ in range(30):
            try:
                d = get_post_fh(hlname, cur)
            except Exception:
                break
            if not d:
                break
            rows += d
            nxt = d[-1]["time"] + 1
            if nxt <= cur or nxt > endms:
                break
            cur = nxt
            time.sleep(0.2)
        json.dump(dict(coin=hlname, hist=rows), open(out, "w"))
        print(f"{i} {coin} -> HL {hlname}: {len(rows)} rows", flush=True)
        time.sleep(0.2)


def get_post_fh(coin, start):
    return get("https://api.hyperliquid.xyz/info",
               {"type": "fundingHistory", "coin": coin, "startTime": start})


if __name__ == "__main__":
    dl = pd.read_csv(f"{M}/binance_delists.csv", parse_dates=["last"])
    def norm(sym):
        s = sym.replace("USDT", "")
        for p in ("1000000", "100000", "10000", "1000", "1M"):
            if s.startswith(p) and len(s) > len(p):
                return s[len(p):]
        return s
    pairs = [(norm(r["symbol"]), r["last"]) for _, r in dl.iterrows()]
    which = sys.argv[1] if len(sys.argv) > 1 else "both"
    if which in ("mexc", "both"):
        fetch_mexc(pairs)
    if which in ("hl", "both"):
        fetch_hl(pairs)

#!/usr/bin/env python
"""Unit/XMR1 peg monitor daemon — custodian-stress early warning.

Every PEGMON_INTERVAL seconds (default 300) records the HL spot mid of
UBTC UETH USOL UZEC XMR1 vs the same asset's Kraken USD mid, appends to
data/pegmon/peg_data.csv, and writes a heartbeat to data/pegmon/pegmon.log.
When a coin trades at a DISCOUNT to Kraken deeper than ALERT_BPS (50bps)
for CONSEC (3) consecutive readings, it logs an `ALERT` line — the
custodian-stress signal recommended by findings/hl-depth-audit.md (a wrapped
token discount with no arb closing it means the redemption path is doubted).

Run:    nohup .venv/bin/python research/peg_monitor.py >/dev/null 2>&1 &
Stop:   kill $(cat data/pegmon/pegmon.pid)
Selftest of alert logic: research/peg_monitor.py --selftest
"""
import csv
import json
import os
import signal
import sys
import time
import urllib.request
from datetime import datetime, timezone

BASE = "/home/user/quant/data/pegmon"
INTERVAL = int(os.environ.get("PEGMON_INTERVAL", "300"))
ALERT_BPS = 50.0
CONSEC = 3

# HL spot pair name -> (our coin label, kraken ticker key candidates)
COINS = {
    "@142": ("UBTC", ["XXBTZUSD", "XBTUSD"]),
    "@151": ("UETH", ["XETHZUSD", "ETHUSD"]),
    "@156": ("USOL", ["SOLUSD"]),
    "@272": ("UZEC", ["XZECZUSD", "ZECUSD"]),
    "@260": ("XMR1", ["XXMRZUSD", "XMRUSD"]),
}
KRAKEN_URL = ("https://api.kraken.com/0/public/Ticker"
              "?pair=XBTUSD,ETHUSD,SOLUSD,ZECUSD,XMRUSD")
HL_URL = "https://api.hyperliquid.xyz/info"


def log(level, msg):
    ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
    line = f"{ts} {level} {msg}"
    with open(f"{BASE}/pegmon.log", "a") as f:
        f.write(line + "\n")


def http_json(url, payload=None, timeout=20):
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode() if payload is not None else None,
        headers={"Content-Type": "application/json",
                 "User-Agent": "pegmon-research/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def fetch_hl_mids():
    _meta, ctxs = http_json(HL_URL, {"type": "spotMetaAndAssetCtxs"})
    out = {}
    for ctx in ctxs:  # ctxs keyed by their own 'coin' field ("@<pair index>")
        if ctx.get("coin") in COINS:
            mid = ctx.get("midPx")
            out[ctx["coin"]] = float(mid) if mid else None
    return out


def fetch_kraken_mids():
    r = http_json(KRAKEN_URL)
    if r.get("error"):
        raise RuntimeError(f"kraken error {r['error']}")
    res = r["result"]
    out = {}
    for pair, (label, keys) in COINS.items():
        for k in keys:
            if k in res:
                a, b = float(res[k]["a"][0]), float(res[k]["b"][0])
                out[label] = (a + b) / 2
                break
    return out


def one_cycle(streaks, cycle_n):
    hl = fetch_hl_mids()
    kr = fetch_kraken_mids()
    ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
    rows, hb = [], []
    for pair, (label, _) in COINS.items():
        h, k = hl.get(pair), kr.get(label)
        if h is None or k is None or k == 0:
            hb.append(f"{label}=NA")
            continue
        dev_bps = (h / k - 1) * 1e4
        rows.append([ts, label, f"{h:.6g}", f"{k:.6g}", f"{dev_bps:.2f}"])
        if dev_bps < -ALERT_BPS:
            streaks[label] = streaks.get(label, 0) + 1
        else:
            streaks[label] = 0
        hb.append(f"{label}={dev_bps:+.1f}")
        if streaks[label] >= CONSEC:
            log("ALERT", f"{label} discount {dev_bps:.1f}bps vs Kraken for "
                f"{streaks[label]} consecutive readings (hl={h} kraken={k}) "
                f"— possible custodian stress")
    newfile = not os.path.exists(f"{BASE}/peg_data.csv")
    with open(f"{BASE}/peg_data.csv", "a", newline="") as f:
        w = csv.writer(f)
        if newfile:
            w.writerow(["ts", "coin", "hl_mid", "kraken_mid", "dev_bps"])
        w.writerows(rows)
    log("INFO", f"HB cycle={cycle_n} " + " ".join(hb))


def selftest():
    streaks, fired = {}, []
    seq = [-60, -55, -70, -10, -60, -60]  # 3 deep, reset, 2 deep
    for d in seq:
        if d < -ALERT_BPS:
            streaks["X"] = streaks.get("X", 0) + 1
        else:
            streaks["X"] = 0
        if streaks["X"] >= CONSEC:
            fired.append(d)
    assert fired == [-70], fired
    print("selftest OK: alert fires only on 3rd consecutive deep discount")


def main():
    if "--selftest" in sys.argv:
        selftest()
        return
    os.makedirs(BASE, exist_ok=True)
    with open(f"{BASE}/pegmon.pid", "w") as f:
        f.write(str(os.getpid()))
    signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))
    log("INFO", f"pegmon start pid={os.getpid()} interval={INTERVAL}s "
        f"alert>{ALERT_BPS}bps x{CONSEC}")
    streaks, n = {}, 0
    while True:
        n += 1
        try:
            one_cycle(streaks, n)
        except Exception as e:
            log("WARN", f"cycle={n} failed: {type(e).__name__}: {e}")
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()

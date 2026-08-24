#!/usr/bin/env python
"""kc-lip — pull settled commodity 15M markets (candles+trades) for the
adverse-selection sample. READ-ONLY signed GETs, polite, neighbor-aware.
Saves to data/lip-books/hist/<ticker>.json (candles+trades+result)."""
import datetime as dt
import json
import os
import sys
import time

sys.path.insert(0, "research")
from kalshi_client import KalshiClient

Q = "/home/user/quant"
OUT = Q + "/data/lip-books/hist"
NEIGHBORS = [Q + "/data/kalshi-fine/kalshi_fine.log",
             Q + "/data/recorder2/recorder2.log"]
SPACING = 0.45
_last = [0.0]


def pace():
    d = time.time() - _last[0]
    if d < SPACING:
        time.sleep(SPACING - d)
    _last[0] = time.time()


def hb_ok():
    now = time.time()
    for p in NEIGHBORS:
        try:
            if now - os.path.getmtime(p) > 300:
                return False
        except FileNotFoundError:
            pass
    return True


def get(c, path, params=None, tries=4):
    for i in range(tries):
        while not hb_ok():
            time.sleep(10)
        pace()
        try:
            return c.get(path, params)
        except Exception as e:
            code = getattr(e, "code", None)
            if code in (429, 500, 502, 503):
                time.sleep(1.0 * (i + 1))
                continue
            if code in (400, 404):
                return {"_http": code}
            return {"_err": str(e)}
    return {}


def main():
    os.makedirs(OUT, exist_ok=True)
    per = int(sys.argv[1]) if len(sys.argv) > 1 else 100
    c = KalshiClient()
    for s in ["KXGOLD15M", "KXWTI15M", "KXSILVER15M"]:
        r = get(c, "/markets", {"series_ticker": s, "status": "settled",
                                "limit": 1000})
        mkts = r.get("markets", [])
        # chronological, take every k-th to stratify across the window
        mkts = [m for m in mkts if m.get("result") in ("yes", "no")]
        mkts.sort(key=lambda m: m.get("close_time", ""))
        if len(mkts) > per:
            stride = len(mkts) / per
            mkts = [mkts[int(i * stride)] for i in range(per)]
        n = 0
        for m in mkts:
            tk = m["ticker"]
            fp = os.path.join(OUT, tk + ".json")
            if os.path.exists(fp):
                n += 1
                continue
            ct = m["close_time"]
            close = dt.datetime.fromisoformat(ct.replace("Z", "+00:00"))
            st = int((close - dt.timedelta(minutes=16)).timestamp())
            en = int(close.timestamp())
            cc = get(c, "/series/%s/markets/%s/candlesticks" % (s, tk),
                     {"period_interval": 1, "start_ts": st, "end_ts": en})
            candles = cc.get("candlesticks", []) if isinstance(cc, dict) else []
            # trades, paginate
            trades = []
            cur = None
            for _ in range(6):
                pr = {"ticker": tk, "limit": 1000}
                if cur:
                    pr["cursor"] = cur
                tr = get(c, "/markets/trades", pr)
                b = tr.get("trades", []) if isinstance(tr, dict) else []
                trades.extend(b)
                cur = tr.get("cursor") if isinstance(tr, dict) else None
                if not cur or not b:
                    break
            rec = {"ticker": tk, "series": s, "close_time": ct,
                   "result": m["result"],
                   "floor_strike": m.get("floor_strike"),
                   "expiration_value": m.get("expiration_value"),
                   "candles": candles, "trades": trades}
            tmp = fp + ".tmp"
            with open(tmp, "w") as f:
                json.dump(rec, f)
            os.replace(tmp, fp)
            n += 1
            if n % 25 == 0:
                print("%s %d/%d  (%s, %d trades)" % (s, n, len(mkts), tk[-8:],
                                                     len(trades)), flush=True)
        print("DONE %s: %d markets" % (s, n), flush=True)


if __name__ == "__main__":
    main()

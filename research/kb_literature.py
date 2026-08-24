#!/usr/bin/env python
"""kb-literature: verification probes for facts found in the external-literature sweep.

READ-ONLY. Uses research/kalshi_client.py (GET-only by construction), >=0.35s
spacing, aborts if either live recorder's heartbeat goes stale.

Probes (each a single documented endpoint named in docs.kalshi.com):
  1. GET /incentive_programs             -> do KXBTC15M / KXBTCD markets carry
                                            liquidity or volume incentives?
  2. GET /historical/cutoff              -> live/historical partition boundary
  3. GET /historical/markets             -> is pre-retention KXBTC15M recoverable?
  4. GET /cfbenchmarks/values?id=BRTI    -> live CF Benchmarks passthrough
  5. GET /cfbenchmarks/history/values    -> historical BRTI (exact settlement tape)
  6. GET /series/KXBTC15M                -> fee_type canary (re-verify)

Usage: .venv/bin/python research/kb_literature.py
Writes: reports/kb_literature_probe.json
"""

import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from kalshi_client import KalshiClient  # noqa: E402  (GET-only module)

Q = "/home/user/quant"
HB = [
    Q + "/data/kalshi-fine/kalshi_fine.log",
    Q + "/data/recorder2/recorder2.log",
]
SPACING = 0.35
MAX_STALE_S = 300.0


def heartbeats_ok():
    now = time.time()
    for p in HB:
        try:
            if now - os.path.getmtime(p) > MAX_STALE_S:
                return False, p
        except OSError:
            return False, p
    return True, None


def probe(cli, path, params=None, note=""):
    ok, bad = heartbeats_ok()
    if not ok:
        raise SystemExit("ABORT: neighbour heartbeat stale: %s" % bad)
    time.sleep(SPACING)
    rec = {"path": path, "params": params, "note": note}
    try:
        r = cli.get(path, params=params) if params else cli.get(path)
        rec["status"] = "ok"
        rec["body"] = r
    except Exception as e:  # noqa: BLE001 - we want the raw failure text
        rec["status"] = "error"
        rec["error"] = "%s: %s" % (type(e).__name__, e)
    return rec


def main2():
    """Follow-up probes: how deep does /historical go, does any BTC series carry
    a liquidity incentive, and what params does the CFB history passthrough want."""
    cli = KalshiClient()
    out = []

    # (a) how far back does the historical tier reach for KXBTC15M?
    for cutoff in ("2026-06-01T00:00:00Z", "2026-04-01T00:00:00Z",
                   "2026-01-01T00:00:00Z", "2025-09-01T00:00:00Z"):
        out.append(probe(cli, "/historical/markets",
                         {"series_ticker": "KXBTC15M", "limit": 3,
                          "max_close_ts": cutoff},
                         note="historical depth probe " + cutoff))

    # (b) incentive programs: page through looking for crypto series
    cursor = None
    for i in range(8):
        p = {"status": "active", "limit": 1000}
        if cursor:
            p["cursor"] = cursor
        r = probe(cli, "/incentive_programs", p, note="incentive page %d" % i)
        out.append(r)
        b = r.get("body") or {}
        cursor = b.get("next_cursor")
        if not cursor:
            break

    # (c) CF Benchmarks historical passthrough parameter hunt
    for params in ({"id": "BRTI", "timespan": "1h",
                    "timestamp": "2026-08-24T02:00:00Z"},
                   {"id": "BRTI", "timespan": "1h", "timestamp": "1787529600"},
                   {"id": "BRTI", "timespan": "1d",
                    "timestamp": "2026-08-23T00:00:00Z"},
                   {"id": "BRTI"}):
        out.append(probe(cli, "/cfbenchmarks/history/values", params,
                         note="cfb history param hunt"))

    dest = Q + "/reports/kb_literature_probe2.json"
    with open(dest, "w") as f:
        json.dump(out, f, indent=1, default=str)
    print("wrote", dest)
    return out


def main3():
    """probe3: true depth of the historical tier for KXBTC15M, and the profile of
    the 15-minute sibling series that DO carry liquidity incentives."""
    cli = KalshiClient()
    out = []

    cursor = None
    for i in range(9):
        p = {"series_ticker": "KXBTC15M", "limit": 1000}
        if cursor:
            p["cursor"] = cursor
        r = probe(cli, "/historical/markets", p, note="hist walk %d" % i)
        out.append(r)
        b = r.get("body") or {}
        ms = b.get("markets") or []
        cursor = b.get("cursor") or b.get("next_cursor")
        print("page %d: n=%d oldest=%s cursor=%s"
              % (i, len(ms), (ms[-1].get("close_time") if ms else None),
                 bool(cursor)))
        if not cursor or not ms:
            break

    for s in ("KXGOLD15M", "KXWTI15M", "KXSILVER15M", "KXETH15M", "KXNASDAQ15M",
              "KXSPX15M"):
        out.append(probe(cli, "/series/" + s, note="sibling series profile"))
    for s in ("KXGOLD15M", "KXWTI15M", "KXSILVER15M"):
        out.append(probe(cli, "/markets",
                         {"series_ticker": s, "status": "settled", "limit": 8},
                         note="sibling liquidity"))

    dest = Q + "/reports/kb_literature_probe3.json"
    with open(dest, "w") as f:
        json.dump(out, f, indent=1, default=str)
    print("wrote", dest)
    return out


def main4():
    """probe4: does the historical tier carry CANDLES and TAPE (not just metadata)
    for a market long past the live-retention wall, and how liquid are the
    LIP-subsidised 15-minute commodity siblings?"""
    cli = KalshiClient()
    out = []

    old = "KXBTC15M-26APR151200-00"        # ~4 months back, well past retention
    r = probe(cli, "/historical/markets",
              {"series_ticker": "KXBTC15M", "limit": 3,
               "min_close_ts": 1776211200, "max_close_ts": 1776254400},
              note="pick an old ticker")
    out.append(r)
    ms = ((r.get("body") or {}).get("markets") or [])
    if ms:
        old = ms[0].get("ticker", old)
    print("old ticker under test:", old)

    out.append(probe(cli, "/historical/markets/" + old, note="hist single market"))
    out.append(probe(cli, "/historical/markets/" + old + "/candlesticks",
                     {"period_interval": 1}, note="hist candles"))
    out.append(probe(cli, "/historical/trades", {"ticker": old, "limit": 5},
                     note="hist tape"))
    # live endpoints on the same ticker, for contrast
    out.append(probe(cli, "/markets/" + old, note="live single market (expect 404)"))
    out.append(probe(cli, "/markets/trades", {"ticker": old, "limit": 5},
                     note="live tape (expect empty/404)"))

    # commodity siblings: settled volume profile
    for s in ("KXGOLD15M", "KXWTI15M", "KXSILVER15M", "KXBTC15M"):
        out.append(probe(cli, "/markets",
                         {"series_ticker": s, "status": "settled", "limit": 20},
                         note="settled volume profile " + s))

    dest = Q + "/reports/kb_literature_probe4.json"
    with open(dest, "w") as f:
        json.dump(out, f, indent=1, default=str)
    print("wrote", dest)
    return out


def main():
    cli = KalshiClient()
    out = []
    out.append(probe(cli, "/series/KXBTC15M", note="fee_type canary"))
    out.append(probe(cli, "/incentive_programs",
                     {"status": "active", "limit": 1000},
                     note="active incentive programs, all markets"))
    out.append(probe(cli, "/historical/cutoff", note="live/historical boundary"))
    out.append(probe(cli, "/historical/markets",
                     {"series_ticker": "KXBTC15M", "limit": 5},
                     note="pre-retention KXBTC15M markets"))
    out.append(probe(cli, "/cfbenchmarks/values", {"id": "BRTI"},
                     note="live BRTI passthrough"))
    out.append(probe(cli, "/cfbenchmarks/history/values",
                     {"id": "BRTI", "limit": 5},
                     note="historical BRTI passthrough"))

    os.makedirs(Q + "/reports", exist_ok=True)
    dest = Q + "/reports/kb_literature_probe.json"
    with open(dest, "w") as f:
        json.dump(out, f, indent=1, default=str)
    for r in out:
        body = r.get("body")
        if isinstance(body, dict):
            summary = {k: (v if not isinstance(v, (list, dict)) else
                           "<%s len=%d>" % (type(v).__name__, len(v)))
                       for k, v in list(body.items())[:12]}
        else:
            summary = r.get("error")
        print(r["path"], r["params"], "->", r["status"], summary)
    print("wrote", dest)


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "main"
    {"probe2": main2, "probe3": main3, "probe4": main4}.get(mode, main)()

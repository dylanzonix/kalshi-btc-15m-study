#!/usr/bin/env python
"""kc-lip — VERIFY Kalshi Liquidity Incentive Program terms from primary sources.

READ-ONLY. Uses the signed GET-only KalshiClient. Polite pacing >=0.35s.
Probes:
  1. /series/{KXGOLD15M,KXWTI15M,KXSILVER15M,KXBTC15M} fee/structure/settlement
  2. /incentive_programs?status=active  (paginate all) -> census, LIP terms
  3. one active commodity market's orderbook (verify depth is thin)
  4. sanity: does the crypto series carry any incentive program

Writes reports/kc_lip_verify.json (raw) and prints a summary.
"""
import gzip
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from kalshi_client import KalshiClient

Q = "/home/user/quant"
OUT = Q + "/reports/kc_lip_verify.json"
SPACING = 0.40
_last = [0.0]


def pace():
    dt = time.time() - _last[0]
    if dt < SPACING:
        time.sleep(SPACING - dt)
    _last[0] = time.time()


def get(c, path, params=None, tries=4):
    for i in range(tries):
        pace()
        try:
            return c.get(path, params)
        except Exception as e:
            code = getattr(e, "code", None)
            if code == 429 or (code and 500 <= code < 600):
                time.sleep(1.0 * (i + 1))
                continue
            if code == 404:
                return {"_http": 404, "_path": path}
            if code == 400:
                return {"_http": 400, "_path": path, "_err": str(e)}
            raise
    return {"_error": "exhausted", "_path": path}


def hb_fresh():
    """Abort if either live recorder's log heartbeat is stale (>300s)."""
    now = time.time()
    for p in (Q + "/data/kalshi-fine/kalshi_fine.log",
              Q + "/data/recorder2/recorder2.log"):
        try:
            age = now - os.path.getmtime(p)
            if age > 300:
                raise SystemExit("ABORT: %s heartbeat stale %.0fs" % (p, age))
        except FileNotFoundError:
            pass


def main():
    c = KalshiClient()
    out = {}

    # --- 1. series metadata ---
    series_list = ["KXGOLD15M", "KXWTI15M", "KXSILVER15M", "KXBTC15M",
                   "KXETH15M", "KXNGAS15M", "KXUSDJPY", "KXEURUSD"]
    out["series"] = {}
    for s in series_list:
        hb_fresh()
        r = get(c, "/series/" + s)
        out["series"][s] = r.get("series", r)

    # --- 2. incentive programs, all pages ---
    hb_fresh()
    progs = []
    cursor = None
    pages = 0
    while pages < 40:
        params = {"status": "active", "limit": 1000}
        if cursor:
            params["cursor"] = cursor
        r = get(c, "/incentive_programs", params)
        batch = r.get("incentive_programs") or r.get("programs") or []
        progs.extend(batch)
        cursor = r.get("cursor")
        pages += 1
        if not cursor or not batch:
            break
    out["incentive_programs_count"] = len(progs)
    out["incentive_programs_pages"] = pages
    out["incentive_programs_sample"] = progs[:5]
    # keep the full raw list too (compressed separately)
    with gzip.open(Q + "/reports/kc_lip_programs_raw.json.gz", "wt") as f:
        json.dump(progs, f)

    # --- 3. find active commodity markets + their programs + orderbook ---
    out["commodity_markets"] = {}
    for s in ["KXGOLD15M", "KXWTI15M", "KXSILVER15M"]:
        hb_fresh()
        r = get(c, "/markets", {"series_ticker": s, "status": "open",
                                "limit": 20})
        mkts = r.get("markets", [])
        out["commodity_markets"][s] = {
            "n_open": len(mkts),
            "sample": mkts[:3],
        }
        # orderbook of the first open market
        if mkts:
            t = mkts[0]["ticker"]
            hb_fresh()
            ob = get(c, "/markets/" + t + "/orderbook", {"depth": 100})
            out["commodity_markets"][s]["orderbook_ticker"] = t
            out["commodity_markets"][s]["orderbook"] = ob.get("orderbook", ob)

    # --- 4. programs keyed by series prefix (which series get LIP?) ---
    from collections import Counter, defaultdict
    by_series = Counter()
    by_type = Counter()
    lip_terms = defaultdict(list)
    for p in progs:
        mt = p.get("market_ticker", "") or ""
        ser = mt.split("-")[0] if "-" in mt else p.get("series_ticker", "?")
        by_series[ser] += 1
        by_type[p.get("incentive_type", "?")] += 1
        if p.get("incentive_type") == "liquidity":
            lip_terms[ser].append({
                "period_reward": p.get("period_reward"),
                "target_size_fp": p.get("target_size_fp"),
                "discount_factor_bps": p.get("discount_factor_bps"),
                "start_date": p.get("start_date"),
                "end_date": p.get("end_date"),
            })
    out["programs_by_series"] = dict(by_series.most_common(60))
    out["programs_by_type"] = dict(by_type)
    out["lip_terms_by_series"] = {k: v[:2] for k, v in lip_terms.items()}
    out["n_series_with_lip"] = len(lip_terms)

    with open(OUT, "w") as f:
        json.dump(out, f, indent=2, default=str)

    # ---- print summary ----
    print("=== SERIES METADATA ===")
    for s, m in out["series"].items():
        if isinstance(m, dict) and "_http" not in m:
            print("%-12s fee_type=%s mult=%s freq=%s tick=%s settle=%s" % (
                s, m.get("fee_type"), m.get("fee_multiplier"),
                m.get("frequency"), m.get("price_level_structure") or m.get("tick_size"),
                [x.get("name") for x in (m.get("settlement_sources") or [])]))
        else:
            print("%-12s %s" % (s, m))
    print("\n=== INCENTIVE PROGRAMS: %d active across %d pages ===" % (
        out["incentive_programs_count"], out["incentive_programs_pages"]))
    print("by type:", out["programs_by_type"])
    print("n series with LIP:", out["n_series_with_lip"])
    print("\ntop series by program count:")
    for s, n in list(out["programs_by_series"].items())[:30]:
        terms = out["lip_terms_by_series"].get(s)
        print("  %-16s %4d  %s" % (s, n, terms[0] if terms else ""))
    print("\n=== COMMODITY ORDERBOOKS ===")
    for s, d in out["commodity_markets"].items():
        print("%-12s n_open=%d ticker=%s" % (s, d["n_open"],
                                             d.get("orderbook_ticker")))
        ob = d.get("orderbook", {})
        if isinstance(ob, dict):
            print("     yes levels:", (ob.get("yes") or [])[:6])
            print("     no  levels:", (ob.get("no") or [])[:6])
    print("\nwrote", OUT)


if __name__ == "__main__":
    main()

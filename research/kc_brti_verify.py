#!/usr/bin/env python
"""kc_brti_verify — prove the BRTI recorder captures the settlement quantity.

Three parts:
  1. Show last_60s_windowed_average_15min congealing second-by-second across a
     15-minute boundary (the exact KXBTC15M settlement value forming live).
  2. Reconstruct each settled market's official BRTI print from the captured
     feed and compare to Kalshi's published expiration_value (ground truth).
  3. Contrast that with the corpus proxy error (Bybit/Bitstamp) on the same
     closes -> how much of k-basis's 0.74 bps / 2% ATM noise the feed removes.
"""
import calendar
import glob
import gzip
import json
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
Q = "/home/user/quant"
BRTI = Q + "/data/brti"


def iter_ws(day):
    for fn in sorted(glob.glob("%s/%s/ws_*.jsonl.gz" % (BRTI, day))):
        # the current-hour file is mid-write; its trailing gzip member may be
        # unterminated -> read what decompresses, stop cleanly at the tail.
        try:
            with gzip.open(fn, "rt") as f:
                while True:
                    try:
                        ln = f.readline()
                    except (EOFError, OSError):
                        break
                    if not ln:
                        break
                    try:
                        yield json.loads(ln)
                    except ValueError:
                        pass
        except (EOFError, OSError):
            pass


def parse_frame(rec):
    m = rec.get("m", {})
    if m.get("type") != "cfbenchmarks_value":
        return None
    msg = m.get("msg", {})
    iid = msg.get("index_id")
    d = msg.get("data")
    if isinstance(d, str):
        try:
            d = json.loads(d)
        except ValueError:
            d = {}
    val = float(d.get("value")) if d.get("value") is not None else None
    tsec = d.get("time")
    a60 = msg.get("avg_60s_data") or {}
    s15 = msg.get("last_60s_windowed_average_15min") or {}
    return dict(rx=rec.get("rx"), iid=iid, t=tsec, val=val,
                avg60=float(a60["value"]) if a60.get("value") else None,
                s15=float(s15["value"]) if s15.get("value") else None,
                w_start=s15.get("window_start_ts_ms"),
                w_end=s15.get("window_end_ts_exclusive"),
                seq=m.get("seq"))


def part1_accumulation(day):
    """Dump BRTI frames spanning one 15-min boundary."""
    print("=" * 78)
    print("PART 1 — settlement average congealing across a 15-minute boundary")
    print("=" * 78)
    rows = [parse_frame(r) for r in iter_ws(day)]
    rows = [r for r in rows if r and r["iid"] == "BRTI" and r["t"]]
    # find a boundary (t divisible by 900000 ms) that has data both sides
    boundaries = sorted({(r["t"] // 900000) * 900000 for r in rows})
    target = None
    for b in boundaries:
        pre = [r for r in rows if b - 60000 <= r["t"] < b]
        post = [r for r in rows if b <= r["t"] < b + 5000]
        if len(pre) >= 55 and post:
            target = b
    if target is None:
        print("no complete boundary captured yet")
        return
    bt = time.strftime("%H:%M:%S", time.gmtime(target / 1000))
    print("boundary = %s UTC  (settlement window [T-60s, T) forms the KXBTC15M print)\n" % bt)
    win = [r for r in rows if target - 61000 <= r["t"] < target + 3000]
    win.sort(key=lambda r: r["t"])
    print("%-10s %-11s %-16s %-16s  window_covered" % (
        "sec->T", "brti_1s", "avg_60s_data", "settle15_accum"))
    print("-" * 78)
    for r in win:
        dsec = (r["t"] - target) / 1000.0
        wcov = ""
        if r["w_start"] and r["w_end"]:
            wcov = "[%s,%s)" % (
                time.strftime("%M:%S", time.gmtime(r["w_start"] / 1000)),
                time.strftime("%M:%S", time.gmtime(r["w_end"] / 1000)))
        mark = "  <-- T (boundary)" if abs(dsec) < 0.6 else ""
        print("%+7.0fs   %-11.2f %-16.6f %-16.6f  %s%s" % (
            dsec, r["val"], r["avg60"] if r["avg60"] else float("nan"),
            r["s15"] if r["s15"] else float("nan"), wcov, mark))
    return target


def load_feed_seconds(day):
    """Map index_id -> {epoch_sec: brti_value} from captured 1s prints."""
    out = {}
    for rec in iter_ws(day):
        r = parse_frame(rec)
        if not r or r["val"] is None or not r["t"]:
            continue
        out.setdefault(r["iid"], {})[r["t"] // 1000] = r["val"]
    return out


def load_feed_settle15(day):
    """index_id -> {boundary_epoch_sec: settle15_value} — the feed's own
    last_60s_windowed_average_15min evaluated AT the boundary instant."""
    out = {}
    for rec in iter_ws(day):
        r = parse_frame(rec)
        if not r or r["s15"] is None or not r["w_end"]:
            continue
        # the settle15 whose window ends exactly at a 900s boundary
        we = r["w_end"] // 1000
        if we % 900 == 0:
            out.setdefault(r["iid"], {})[we] = r["s15"]
    return out


def part23(day):
    print("\n" + "=" * 78)
    print("PART 2/3 — feed vs official expiration_value, and vs proxy")
    print("=" * 78)
    try:
        from kalshi_client import KalshiClient
        c = KalshiClient()
    except Exception as e:
        print("kalshi client unavailable: %r" % e)
        return

    secs = load_feed_seconds(day).get("BRTI", {})
    s15 = load_feed_settle15(day).get("BRTI", {})
    if not secs:
        print("no BRTI seconds captured")
        return
    tmin, tmax = min(secs), max(secs)
    print("captured BRTI 1s prints: %d over [%s, %s] UTC (%.0f min)" % (
        len(secs), time.strftime("%H:%M", time.gmtime(tmin)),
        time.strftime("%H:%M", time.gmtime(tmax)), (tmax - tmin) / 60.0))

    # pull settled KXBTC15M markets that closed inside the capture window
    settled = []
    cursor = None
    for _ in range(40):
        params = {"series_ticker": "KXBTC15M", "status": "settled", "limit": 200}
        if cursor:
            params["cursor"] = cursor
        try:
            r = c.get("/markets", params, timeout=25)
        except Exception as e:
            print("markets pull error %r" % e)
            break
        ms = r.get("markets", []) or []
        for m in ms:
            ct = m.get("close_time")
            if not ct:
                continue
            ep = calendar.timegm(time.strptime(ct[:19], "%Y-%m-%dT%H:%M:%S"))
            if tmin <= ep <= tmax:
                settled.append((ep, m))
        cursor = r.get("cursor")
        time.sleep(0.35)
        # stop once we've paged past our window
        if ms:
            oldest = min(calendar.timegm(time.strptime(m["close_time"][:19],
                        "%Y-%m-%dT%H:%M:%S"))
                        for m in ms if m.get("close_time"))
            if oldest < tmin - 900:
                break
        if not cursor:
            break

    # de-dup on ticker, keep those with expiration_value
    seen = {}
    for ep, m in settled:
        if m.get("expiration_value") is not None:
            seen[m["ticker"]] = (ep, m)
    rows = sorted(seen.values())
    print("settled KXBTC15M closing in window with expiration_value: %d\n" % len(rows))
    if not rows:
        print("no overlapping settled markets yet (feed too young); rerun later.")
        return

    # load corpus proxies keyed by close epoch
    import pandas as pd
    basis = pd.read_parquet(Q + "/data/kalshi_corpus/basis.parquet")
    basis["ep"] = (basis["close_time"].astype("int64") // 10**9)
    bmap = basis.set_index("ep")

    def feed_avg60(bnd):
        vals = [secs[s] for s in range(bnd - 60, bnd) if s in secs]
        return (np.mean(vals), len(vals)) if vals else (None, 0)

    recs = []
    for ep, m in rows:
        off = float(m["expiration_value"])
        strike = m.get("floor_strike")
        # (a) feed reconstruction: mean of my 1s prints in [T-60, T)
        recon, nobs = feed_avg60(ep)
        # (b) feed's own published settle15 at the boundary
        pub = s15.get(ep)
        r = dict(ticker=m["ticker"], ep=ep, official=off, strike=strike,
                 recon=recon, nobs=nobs, pub=pub)
        if ep in bmap.index:
            row = bmap.loc[ep]
            r["bybit"] = row.get("bybit_perp__avg60_ff__settle")
            r["bitstamp"] = row.get("bitstamp_usd__hl2_1m__settle")
            r["off_move"] = row.get("official_move_bps")
        recs.append(r)

    def bps(a, b):
        if a is None or b is None or a != a or b != b or b == 0:
            return None
        return 1e4 * np.log(a / b)

    print("%-26s %11s %11s %6s %8s %8s %9s" % (
        "ticker", "official", "feed_recon", "nobs", "err_bps", "pub_bps", "bybit_bps"))
    print("-" * 90)
    e_recon, e_pub, e_bybit, e_bitstamp = [], [], [], []
    for r in recs:
        er = bps(r["recon"], r["official"])
        ep_ = bps(r.get("pub"), r["official"])
        eb = bps(r.get("bybit"), r["official"])
        ebs = bps(r.get("bitstamp"), r["official"])
        if er is not None:
            e_recon.append(er)
        if ep_ is not None:
            e_pub.append(ep_)
        if eb is not None:
            e_bybit.append(eb)
        if ebs is not None:
            e_bitstamp.append(ebs)
        print("%-26s %11.2f %11s %6d %8s %8s %9s" % (
            r["ticker"], r["official"],
            "%.2f" % r["recon"] if r["recon"] else "-", r["nobs"],
            "%+.3f" % er if er is not None else "-",
            "%+.3f" % ep_ if ep_ is not None else "-",
            "%+.3f" % eb if eb is not None else "-"))

    def summ(name, e):
        if not e:
            print("  %-22s n=0" % name)
            return
        e = np.array(e)
        print("  %-22s n=%3d  mean=%+.4f  std=%.4f  MAD=%.4f  max|e|=%.4f  (bps)" % (
            name, len(e), e.mean(), e.std(ddof=1) if len(e) > 1 else 0,
            np.median(np.abs(e - np.median(e))), np.max(np.abs(e))))

    print("\nSETTLE-LEVEL ERROR vs official expiration_value:")
    summ("feed recon (1s mean)", e_recon)
    summ("feed pub settle15", e_pub)
    summ("corpus bybit avg60", e_bybit)
    summ("corpus bitstamp hl2", e_bitstamp)


if __name__ == "__main__":
    day = sys.argv[1] if len(sys.argv) > 1 else time.strftime(
        "%Y-%m-%d", time.gmtime())
    part1_accumulation(day)
    part23(day)

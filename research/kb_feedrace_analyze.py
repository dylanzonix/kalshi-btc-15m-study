#!/usr/bin/env python
"""kb-feedrace analysis.

Reconstructs the websocket order book, then dates every REST response in
EXCHANGE time (the ts_ms stamped on orderbook_delta / ticker / trade messages),
so the WS-vs-REST comparison requires no clock synchronisation whatsoever.

  info_time(REST resp) = exchange ts of the newest event reflected in it
  info_time(WS  at t)  = exchange ts of the newest event received on the socket by t
  ws_lead(resp)        = info_time(WS at t1_resp) - info_time(resp)

t1 = the instant the last byte of the REST response landed locally, i.e. the
earliest moment a REST-only trader could act on it.  Positive ws_lead = the
socket already knew something the REST reader did not.
"""
import bisect
import collections
import csv
import glob
import json
import statistics
import sys

Q = "/home/user/quant"
OUT = Q + "/data/kb_feedrace"
REP = Q + "/reports"


def px(s):
    return int(round(float(s) * 10000))


def sz(s):
    return int(round(float(s) * 100))


def q(v, p):
    v = sorted(v)
    if not v:
        return float("nan")
    return v[min(len(v) - 1, int(p * len(v)))]


def desc(v):
    v = sorted(v)
    if not v:
        return "n=0"
    return ("n=%d p10=%.0f med=%.0f mean=%.0f p90=%.0f p99=%.0f max=%.0f"
            % (len(v), q(v, .1), q(v, .5), statistics.mean(v), q(v, .9),
               q(v, .99), v[-1]))


_MASK = (1 << 61) - 1


def _lh(side, p, v):
    """64-bit hash of one book level; the book hash is the XOR of its levels, so
    a delta updates it in O(1) instead of re-hashing the whole book."""
    x = (p * 1000003 + v) * (0x9E3779B97F4A7C15 if side == "yes" else 0xC2B2AE3D27D4EB4F)
    x &= 0xFFFFFFFFFFFFFFFF
    x ^= x >> 29
    x = (x * 0xBF58476D1CE4E5B9) & 0xFFFFFFFFFFFFFFFF
    x ^= x >> 32
    return x


def _key(b):
    h = 0
    for side in ("yes", "no"):
        for p, v in b[side].items():
            h ^= _lh(side, p, v)
    return h


def _best(b):
    return (max(b["yes"]) if b["yes"] else None,
            max(b["no"]) if b["no"] else None)


def load_ws(path):
    books, tl = {}, collections.defaultdict(list)
    bhash = {}
    trades = collections.defaultdict(list)
    tick = collections.defaultdict(list)
    gaps, lastseq = collections.Counter(), {}
    for line in open(path):
        try:
            r = json.loads(line)
        except Exception:
            continue
        if "m" not in r:
            continue
        t, m = r["t"], r["m"]
        ty, msg = m.get("type"), m.get("msg", {})
        if ty == "orderbook_snapshot":
            tk = msg["market_ticker"]
            b = {"yes": {}, "no": {}}
            for side in ("yes", "no"):
                for p, s in (msg.get(side + "_dollars_fp") or msg.get(side + "_dollars") or []):
                    if sz(s):
                        b[side][px(p)] = sz(s)
            books[tk] = b
            bhash[tk] = _key(b)
            lastseq[tk] = m.get("seq")
            tl[tk].append([t, None, m.get("seq"), bhash[tk], _best(b)])
        elif ty == "orderbook_delta":
            tk = msg["market_ticker"]
            if tk not in books:
                continue
            sq = m.get("seq")
            if lastseq.get(tk) is not None and sq is not None and sq != lastseq[tk] + 1:
                gaps[tk] += 1
            lastseq[tk] = sq
            b = books[tk]
            side, p, d = msg["side"], px(msg["price_dollars"]), sz(msg["delta_fp"])
            ov = b[side].get(p, 0)
            nv = ov + d
            h = bhash[tk]
            if ov:
                h ^= _lh(side, p, ov)
            if nv <= 0:
                b[side].pop(p, None)
            else:
                b[side][p] = nv
                h ^= _lh(side, p, nv)
            bhash[tk] = h
            tl[tk].append([t, msg.get("ts_ms"), sq, h, _best(b)])
        elif ty == "trade":
            trades[msg["market_ticker"]].append(
                (t, msg.get("ts_ms"), msg["trade_id"], msg.get("yes_price_dollars"),
                 msg.get("count_fp")))
        elif ty == "ticker":
            tick[msg.get("market_ticker")].append((t, msg.get("ts_ms"), msg))
    return tl, trades, tick, gaps


def rest_book(body):
    ob = (body or {}).get("orderbook_fp") or (body or {}).get("orderbook") or {}
    b = {"yes": {}, "no": {}}
    for side in ("yes", "no"):
        for p, s in (ob.get(side + "_dollars") or ob.get(side) or []):
            if sz(s):
                b[side][px(p)] = sz(s)
    return _key(b), _best(b)


def tte(t1, tk):
    """seconds to market close, from the ticker name (…YYMONDDHHMM-MM)."""
    import datetime
    try:
        part = tk.split("-")[1]
        mons = dict(JAN=1, FEB=2, MAR=3, APR=4, MAY=5, JUN=6, JUL=7, AUG=8,
                    SEP=9, OCT=10, NOV=11, DEC=12)
        yy, mon, dd = int(part[:2]), mons[part[2:5]], int(part[5:7])
        hh, mi = int(part[7:9]), int(part[9:11])
        # ticker date/time is US/Eastern wall clock; EDT = UTC-4 in August
        dt = datetime.datetime(2000 + yy, mon, dd, hh, mi,
                               tzinfo=datetime.timezone.utc) + datetime.timedelta(hours=4)
        return dt.timestamp() - t1
    except Exception:
        return float("nan")


def main(argv):
    wsf = sorted(glob.glob(OUT + "/ws_*.jsonl"))[-1]
    rsf = sorted(glob.glob(OUT + "/rest_*.jsonl"))[-1]
    print("ws  :", wsf)
    print("rest:", rsf)
    tl, trades, tick, gaps = load_ws(wsf)
    print("ws book states/ticker:", {k: len(v) for k, v in tl.items()})
    print("ws seq gaps:", dict(gaps) or "none")
    print("ws ticker msgs:", {k: len(v) for k, v in tick.items()})
    print("ws trades:", {k: len(v) for k, v in trades.items()})

    idx = {}
    for tk, states in tl.items():
        km = collections.defaultdict(list)
        for i, s in enumerate(states):
            km[s[3]].append(i)
        ex, cur = [], None
        for s in states:
            if s[1] is not None:
                cur = s[1]
            ex.append(cur)
        idx[tk] = {"km": km, "ex": ex, "t": [s[0] for s in states],
                   "best": [s[4] for s in states]}

    # Dating the market-summary object.  The ticker channel is coalesced to ~1 Hz
    # and is itself a summary, so it is a poor clock.  The TRADE tape is dense and
    # its cumulative volume is strictly monotone, so it is the right ruler: for a
    # market whose whole life we captured, cumulative tape volume(t) is exactly the
    # market's volume_fp(t), and inverting it dates any REST volume_fp reading.
    tkey = {}
    tvol = collections.defaultdict(list)
    for tk, msgs in tick.items():
        for (t, ts, m) in msgs:
            kk = (m.get("yes_bid_dollars"), m.get("yes_ask_dollars"),
                  m.get("volume_fp"), m.get("open_interest_fp"))
            tkey.setdefault(tk, {}).setdefault(kk, []).append((t, ts))
    cum = collections.defaultdict(list)          # ticker -> (cum_vol, ts_ms, recv_t)
    for tk, tr in trades.items():
        tot = 0.0
        for (t, ts, tid, p, c) in sorted(tr, key=lambda x: x[0]):
            try:
                tot += float(c)
            except Exception:
                continue
            cum[tk].append((tot, ts, t))
    # Our WS subscription starts a few seconds after each market opens, so the tape
    # misses an unknown head volume.  Recover it as a per-ticker offset:
    #   REST_vol_i = offset_true + cum(t_i - s_i)  <=  offset_true + cum(t_i)
    # so max_i (REST_vol_i - cum(t_i)) is a LOWER bound on offset_true, and using it
    # makes every staleness estimate below a CONSERVATIVE UNDER-estimate.
    full = set(cum)

    ws_trade = {}
    for tk, tr in trades.items():
        for (t, ts, tid, p, c) in tr:
            ws_trade[tid] = (t, ts, tk)

    def _offset(cumv, obs):
        best = None
        for (t1o, vo) in obs:
            p = bisect.bisect_right([x[2] for x in cumv], t1o) - 1
            c = cumv[p][0] if p >= 0 else 0.0
            d = vo - c
            best = d if best is None else max(best, d)
        return best if best is not None else 0.0

    listobs = collections.defaultdict(list)
    for line in open(rsf):
        rr0 = json.loads(line)
        if rr0["status"] != 200 or rr0["kind"] not in ("markets_list", "market_single"):
            continue
        b0 = rr0["body"] or {}
        tk0 = rr0["ticker"]
        m0 = b0.get("market") if rr0["kind"] == "market_single" else next(
            (x for x in b0.get("markets", []) if x["ticker"] == tk0), None)
        if m0:
            try:
                listobs[tk0].append((rr0["t1"], float(m0["volume_fp"])))
            except Exception:
                pass
    voff = {}
    ob_rows, list_rows, tr_rows = [], [], []
    trade_first = {}
    unmatched = collections.Counter()
    total = collections.Counter()
    status = collections.Counter()

    for line in open(rsf):
        r = json.loads(line)
        status[(r["kind"], r["status"])] += 1
        if r["status"] != 200:
            continue
        tk = r["ticker"]
        if tk not in idx:
            continue
        kind, t1 = r["kind"], r["t1"]
        total[kind] += 1
        I = idx[tk]
        j = bisect.bisect_right(I["t"], t1) - 1
        if j < 0:
            continue
        ws_info = I["ex"][j]
        if kind == "orderbook":
            k, best = rest_book(r["body"])
            cand = [i for i in I["km"].get(k, []) if I["t"][i] <= t1 + 0.5]
            if not cand:
                unmatched[kind] += 1
                continue
            i = max(cand)
            ri = I["ex"][i]
            if ri is None or ws_info is None:
                continue
            ob_rows.append({"t1": t1, "ticker": tk, "tte": tte(t1, tk),
                            "rtt_ms": (r["t1"] - r["t0"]) * 1000,
                            "ws_lead_ms": ws_info - ri,
                            "rest_age_ms": t1 * 1000 - ri,
                            "ws_age_ms": t1 * 1000 - ws_info,
                            "behind": j - i,
                            "bid_ws": I["best"][j][0], "bid_rest": best[0],
                            "ask_ws": I["best"][j][1], "ask_rest": best[1]})
        elif kind == "trades":
            trs = (r["body"] or {}).get("trades", [])
            newest = None
            for t_ in trs:
                tid = t_.get("trade_id")
                if tid in ws_trade:
                    w = ws_trade[tid][0]
                    newest = w if newest is None else max(newest, w)
                    if tid not in trade_first:
                        trade_first[tid] = t1
            if newest is not None:
                tr_rows.append({"t1": t1, "tte": tte(t1, tk),
                                "tape_lag_ms": (t1 - newest) * 1000,
                                "n": len(trs)})
        elif kind in ("markets_list", "market_single"):
            b = r["body"] or {}
            m = b.get("market") if kind == "market_single" else next(
                (x for x in b.get("markets", []) if x["ticker"] == tk), None)
            if not m:
                continue
            k = (m.get("yes_bid_dollars"), m.get("yes_ask_dollars"),
                 m.get("volume_fp"), m.get("open_interest_fp"))
            src_ts = None
            v = cum.get(tk, [])
            try:
                vv = float(m.get("volume_fp", 0) or 0)
            except Exception:
                vv = None
            if v and vv is not None:
                off = voff.get(tk)
                if off is None:
                    off = _offset(v, listobs.get(tk, []))
                    voff[tk] = off
                w = vv - off
                if v[0][0] <= w <= v[-1][0]:
                    p = bisect.bisect_left(v, (w, -1e18, -1e18))
                    if p < len(v) and v[p][2] <= t1 + 0.5:
                        src_ts = v[p][1]
            list_rows.append({"t1": t1, "kind": kind, "ticker": tk,
                              "tte": tte(t1, tk),
                              "rtt_ms": (r["t1"] - r["t0"]) * 1000,
                              "age_hdr": r["h"].get("Age"),
                              "xcache": r["h"].get("X-Cache"),
                              "src_ts": src_ts,
                              "stale_ms": (t1 * 1000 - src_ts) if src_ts else None,
                              "ws_lead_ms": (ws_info - src_ts) if (src_ts and ws_info) else None,
                              "bid_rest": px(m["yes_bid_dollars"]) if m.get("yes_bid_dollars") else None,
                              "ask_rest": px(m["yes_ask_dollars"]) if m.get("yes_ask_dollars") else None,
                              "bid_ws": I["best"][j][0],
                              "ask_ws": (10000 - I["best"][j][1]) if I["best"][j][1] else None})

    print("\n=== 0. REST status counts (this poller only) ===")
    tot = collections.Counter()
    for (k, s), n in sorted(status.items()):
        tot[k] += n
    for (k, s), n in sorted(status.items()):
        print("  %-14s %s  n=%-5d (%.1f%% of %d)" % (k, s, n, 100.0 * n / tot[k], tot[k]))

    print("\n=== A. /markets/{t}/orderbook  vs  websocket  (n=%d, unmatched %d) ==="
          % (len(ob_rows), unmatched["orderbook"]))
    print("  WS lead over REST, exchange-ms :", desc([x["ws_lead_ms"] for x in ob_rows]))
    print("  REST payload age at arrival    :", desc([x["rest_age_ms"] for x in ob_rows]))
    print("  WS payload age, same instant   :", desc([x["ws_age_ms"] for x in ob_rows]))
    print("  REST RTT (keep-alive)          :", desc([x["rtt_ms"] for x in ob_rows]))
    print("  book updates REST was behind   :", desc([x["behind"] for x in ob_rows]))
    d = [x for x in ob_rows if (x["bid_ws"], x["ask_ws"]) != (x["bid_rest"], x["ask_rest"])]
    print("  top-of-book differed from WS   : %d/%d = %.1f%%"
          % (len(d), len(ob_rows), 100.0 * len(d) / max(1, len(ob_rows))))
    diffc = [abs((x["bid_ws"] or 0) - (x["bid_rest"] or 0)) / 100.0 for x in ob_rows]
    print("  |yes-bid REST - WS| in cents   :", desc(diffc),
          " frac>=1c=%.1f%%" % (100.0 * sum(1 for c in diffc if c >= 1) / max(1, len(diffc))))
    print("  ws_lead by time-to-expiry bucket:")
    for lo, hi in ((0, 60), (60, 180), (180, 420), (420, 900)):
        s = [x["ws_lead_ms"] for x in ob_rows if lo <= x["tte"] < hi]
        if s:
            print("    tte %4d-%4ds : n=%-4d med=%5.0f p90=%6.0f mean=%6.0f"
                  % (lo, hi, len(s), q(s, .5), q(s, .9), statistics.mean(s)))

    print("\n=== B. trade tape: REST /markets/trades vs WS trade channel ===")
    print("  newest trade in each REST response, lag vs its WS receipt (ms):")
    print("   ", desc([x["tape_lag_ms"] for x in tr_rows]))
    neg = sum(1 for x in tr_rows if x["tape_lag_ms"] < 0)
    print("    responses where REST was AHEAD of the socket: %d/%d" % (neg, len(tr_rows)))
    print("  WS trades seen: %d ; ever matched into a REST response: %d"
          % (len(ws_trade), len(trade_first)))

    print("\n=== C. list endpoints: /markets vs /markets/{ticker} ===")
    for kind in ("markets_list", "market_single"):
        rr = [x for x in list_rows if x["kind"] == kind]
        if not rr:
            continue
        xc = collections.Counter(x["xcache"] for x in rr)
        print("  --- %s  n=%d  X-Cache=%s" % (kind, len(rr), dict(xc)))
        ages = [int(x["age_hdr"]) for x in rr if x["age_hdr"] is not None]
        if ages:
            print("      Age header (s)            :", desc(ages))
        st = [x["stale_ms"] for x in rr if x["stale_ms"] is not None]
        print("      measured staleness (ms)   :", desc(st),
              "  [dated %d/%d]" % (len(st), len(rr)))
        wl = [x["ws_lead_ms"] for x in rr if x["ws_lead_ms"] is not None]
        print("      WS lead over it (ms)      :", desc(wl))
        bd = [abs((x["bid_ws"] or 0) - (x["bid_rest"] or 0)) / 100.0
              for x in rr if x["bid_ws"] is not None and x["bid_rest"] is not None]
        if bd:
            print("      |yes-bid vs WS| cents     :", desc(bd),
                  " frac>=1c=%.1f%%" % (100.0 * sum(1 for c in bd if c >= 1) / len(bd)))
        # is the Age header honest?
        pair = [(int(x["age_hdr"]), x["stale_ms"] / 1000.0) for x in rr
                if x["age_hdr"] is not None and x["stale_ms"] is not None]
        if pair:
            resid = [m - a for a, m in pair]
            print("      measured_staleness - Age  :", desc(resid), "(seconds*1)")

    # CSV report
    import os
    os.makedirs(REP, exist_ok=True)
    with open(REP + "/kb_feedrace.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["section", "metric", "n", "p10", "med", "mean", "p90", "p99", "max"])

        def row(sec, met, v):
            v = sorted(v)
            if not v:
                return
            w.writerow([sec, met, len(v), q(v, .1), q(v, .5),
                        round(statistics.mean(v), 2), q(v, .9), q(v, .99), v[-1]])
        row("orderbook_vs_ws", "ws_lead_ms", [x["ws_lead_ms"] for x in ob_rows])
        row("orderbook_vs_ws", "rest_age_ms", [x["rest_age_ms"] for x in ob_rows])
        row("orderbook_vs_ws", "ws_age_ms", [x["ws_age_ms"] for x in ob_rows])
        row("orderbook_vs_ws", "rtt_ms", [x["rtt_ms"] for x in ob_rows])
        row("orderbook_vs_ws", "updates_behind", [x["behind"] for x in ob_rows])
        row("trades_vs_ws", "tape_lag_ms", [x["tape_lag_ms"] for x in tr_rows])
        row("orderbook_vs_ws", "abs_bid_err_cents",
            [abs((x["bid_ws"] or 0) - (x["bid_rest"] or 0)) / 100.0 for x in ob_rows])
        for lo, hi in ((0, 60), (60, 180), (180, 420), (420, 900)):
            row("orderbook_vs_ws", "ws_lead_ms_tte_%d_%d" % (lo, hi),
                [x["ws_lead_ms"] for x in ob_rows if lo <= x["tte"] < hi])
        for kind in ("markets_list", "market_single"):
            rr = [x for x in list_rows if x["kind"] == kind]
            row(kind, "stale_ms", [x["stale_ms"] for x in rr if x["stale_ms"] is not None])
            row(kind, "ws_lead_ms", [x["ws_lead_ms"] for x in rr if x["ws_lead_ms"] is not None])
            row(kind, "age_hdr_s", [int(x["age_hdr"]) for x in rr if x["age_hdr"] is not None])
            row(kind, "rtt_ms", [x["rtt_ms"] for x in rr])
            bd = [abs(x["bid_ws"] - x["bid_rest"]) / 100.0 for x in rr
                  if x["bid_ws"] is not None and x["bid_rest"] is not None]
            row(kind, "abs_bid_err_cents", bd)
            for lo, hi in ((0, 60), (60, 180), (180, 420), (420, 900)):
                row(kind, "abs_bid_err_cents_tte_%d_%d" % (lo, hi),
                    [abs(x["bid_ws"] - x["bid_rest"]) / 100.0 for x in rr
                     if x["bid_ws"] is not None and x["bid_rest"] is not None
                     and lo <= x["tte"] < hi])
    print("\nwrote", REP + "/kb_feedrace.csv")
    json.dump({"ob": ob_rows, "list": list_rows, "tr": tr_rows},
              open(OUT + "/rows.json", "w"))


if __name__ == "__main__":
    main(sys.argv[1:])

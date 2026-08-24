#!/usr/bin/env python
"""kb-feedrace — Kalshi feed asymmetry: WS vs REST, CDN edge staleness,
endpoint lag, cache-header map.  READ-ONLY: GET requests + a read-only
market-data websocket subscription.  No orders, ever.

Subcommands
  cachemap    map cache headers / TTL / cache-key behaviour per REST endpoint
  clock       estimate local-clock offset vs Kalshi origin (Date header, RTT-corrected)
  ws_probe    connect to the public market-data WS, dump the first messages
  race        THE main run: WS book+trades + parallel REST pollers, all timestamped
  edge        CDN PoP staleness via Bright Data DC proxies (several regions)
  analyze     tables from a race log

Owner: kb-feedrace study.  Files owned: research/kb_feedrace.py,
findings/kb-feedrace.md, reports/kb_feedrace*.csv, data/kb_feedrace/.
"""
import base64
import gzip
import hashlib
import json
import os
import queue
import random
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

Q = "/home/user/quant"
OUT = Q + "/data/kb_feedrace"
BASE = "https://api.elections.kalshi.com/trade-api/v2"
HOST = "api.elections.kalshi.com"
WS_URL = "wss://api.elections.kalshi.com/trade-api/ws/v2"
WS_PATH = "/trade-api/ws/v2"
UA = "Mozilla/5.0 (compatible; quant-kb-feedrace/1.0)"

os.makedirs(OUT, exist_ok=True)


# ---------------------------------------------------------------- signing
def _load_signer():
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    kid = None
    for ln in open(Q + "/.secrets/kalshi.env"):
        if ln.strip().startswith("KALSHI_API_KEY_ID="):
            kid = ln.strip().split("=", 1)[1]
    key = serialization.load_pem_private_key(
        open(Q + "/.secrets/kalshi_private_key.pem", "rb").read(), password=None)

    def sign(ts_ms, method, path):
        msg = ("%d%s%s" % (ts_ms, method, path)).encode()
        sig = key.sign(msg,
                       padding.PSS(mgf=padding.MGF1(hashes.SHA256()),
                                   salt_length=padding.PSS.DIGEST_LENGTH),
                       hashes.SHA256())
        return base64.b64encode(sig).decode()
    return kid, sign


# ---------------------------------------------------------------- REST
_HDR_KEYS = ("Date", "Age", "X-Cache", "Cache-Control", "X-Amz-Cf-Pop",
             "x-kalshi-cache-hits", "Via", "Vary", "ETag", "Last-Modified",
             "X-Amz-Cf-Id", "x-ratelimit-limit", "x-ratelimit-remaining",
             "retry-after")


class KeepAlive:
    """Persistent HTTPS connection — the fair REST comparator for a WS feed.
    GET only; there is no code path here that sends any other verb."""

    def __init__(self, host=HOST, port=443):
        self.host, self.port = host, port
        self.c = None
        self.n_reconnect = 0

    def _conn(self):
        import http.client
        if self.c is None:
            self.c = http.client.HTTPSConnection(self.host, self.port, timeout=10)
            self.n_reconnect += 1
        return self.c

    def get(self, path, params=None, extra_headers=None):
        url = "/trade-api/v2" + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        h = {"User-Agent": UA, "Accept": "application/json",
             "Accept-Encoding": "gzip", "Connection": "keep-alive"}
        if extra_headers:
            h.update(extra_headers)
        for attempt in (0, 1):
            c = self._conn()
            t0 = time.time()
            try:
                c.request("GET", url, headers=h)
                r = c.getresponse()
                raw = r.read()
                t1 = time.time()
                hh = dict(r.getheaders())
                st = r.status
                break
            except Exception as e:                            # noqa
                try:
                    self.c.close()
                except Exception:
                    pass
                self.c = None
                if attempt:
                    return {"t0": t0, "t1": time.time(), "status": -1,
                            "err": repr(e), "headers": {}, "body": None}
        if hh.get("Content-Encoding") == "gzip":
            try:
                raw = gzip.decompress(raw)
            except Exception:
                pass
        try:
            body = json.loads(raw)
        except Exception:
            body = None
        low = [x.lower() for x in _HDR_KEYS]
        return {"t0": t0, "t1": t1, "status": st,
                "headers": {k: v for k, v in hh.items() if k.lower() in low},
                "all_headers": hh, "body": body, "nbytes": len(raw)}


def rest_get(path, params=None, signed=False, signer=None, extra_headers=None,
             timeout=15, opener=None):
    """Returns dict with t0/t1 (perf-corrected wall clock), status, headers, body."""
    url = BASE + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    hdrs = {"User-Agent": UA, "Accept": "application/json",
            "Accept-Encoding": "gzip"}
    if extra_headers:
        hdrs.update(extra_headers)
    if signed:
        kid, sign = signer
        ts = int(time.time() * 1000)
        hdrs["KALSHI-ACCESS-KEY"] = kid
        hdrs["KALSHI-ACCESS-TIMESTAMP"] = str(ts)
        hdrs["KALSHI-ACCESS-SIGNATURE"] = sign(ts, "GET", "/trade-api/v2" + path)
    req = urllib.request.Request(url, headers=hdrs)
    t0 = time.time()
    try:
        op = opener.open if opener else urllib.request.urlopen
        with op(req, timeout=timeout) as r:
            raw = r.read()
            t1 = time.time()
            st, hh = r.status, dict(r.headers)
    except urllib.error.HTTPError as e:
        raw = e.read()
        t1 = time.time()
        st, hh = e.code, dict(e.headers)
    except Exception as e:                                   # noqa
        return {"t0": t0, "t1": time.time(), "status": -1, "err": repr(e),
                "headers": {}, "body": None}
    if hh.get("Content-Encoding") == "gzip":
        try:
            raw = gzip.decompress(raw)
        except Exception:
            pass
    try:
        body = json.loads(raw)
    except Exception:
        body = None
    return {"t0": t0, "t1": t1, "status": st,
            "headers": {k: v for k, v in hh.items()
                        if k.lower() in [x.lower() for x in _HDR_KEYS]},
            "all_headers": hh, "body": body, "nbytes": len(raw)}


def _open_markets(series="KXBTC15M"):
    r = rest_get("/markets", {"series_ticker": series, "status": "open",
                              "limit": 20})
    return [m["ticker"] for m in (r["body"] or {}).get("markets", [])]


# ---------------------------------------------------------------- cachemap
def cmd_cachemap(argv):
    n = int(argv[0]) if argv else 40
    tk = _open_markets()
    if not tk:
        print("no open market"); return
    t = tk[0]
    print("market:", t)
    ev = t.rsplit("-", 1)[0]
    probes = [
        ("markets_list", "/markets", {"series_ticker": "KXBTC15M", "status": "open", "limit": 20}),
        ("markets_list_tickers", "/markets", {"tickers": t}),
        ("market_single", "/markets/%s" % t, None),
        ("orderbook", "/markets/%s/orderbook" % t, None),
        ("orderbook_depth", "/markets/%s/orderbook" % t, {"depth": 10}),
        ("trades", "/markets/trades", {"ticker": t, "limit": 100}),
        ("candlesticks", "/series/KXBTC15M/markets/%s/candlesticks" % t,
         {"start_ts": int(time.time()) - 3600, "end_ts": int(time.time()), "period_interval": 1}),
        ("event", "/events/%s" % ev, None),
        ("exchange_status", "/exchange/status", None),
        ("series", "/series/KXBTC15M", None),
    ]
    f = open(OUT + "/cachemap.jsonl", "a")
    for i in range(n):
        for name, path, params in probes:
            r = rest_get(path, params)
            rec = {"probe": name, "i": i, "t0": r["t0"], "t1": r["t1"],
                   "status": r["status"], "h": r["headers"],
                   "hash": hashlib.sha1(json.dumps(r["body"], sort_keys=True).encode()).hexdigest()[:12]
                   if r["body"] is not None else None,
                   "nbytes": r.get("nbytes")}
            f.write(json.dumps(rec) + "\n")
            f.flush()
            print("%-22s i=%02d st=%s age=%-4s xc=%-18s cc=%-24s rtt=%4.0fms h=%s"
                  % (name, i, r["status"], r["headers"].get("Age", "-"),
                     r["headers"].get("X-Cache", "-"),
                     r["headers"].get("Cache-Control", "-"),
                     (r["t1"] - r["t0"]) * 1000, rec["hash"]))
            time.sleep(0.35)
    f.close()


def cmd_cachekey(argv):
    """Does the CloudFront cache key include the full query string?  Does a
    cache-buster / auth header / Accept-Encoding change bypass the cache?"""
    tk = _open_markets()
    t = tk[0]
    signer = _load_signer()
    tests = [
        ("plain", dict(path="/markets/%s/orderbook" % t, params=None)),
        ("buster", dict(path="/markets/%s/orderbook" % t,
                        params={"_": str(random.random())})),
        ("buster2", dict(path="/markets/%s/orderbook" % t,
                         params={"_": str(random.random())})),
        ("depth_param", dict(path="/markets/%s/orderbook" % t, params={"depth": 100})),
        ("signed", dict(path="/markets/%s/orderbook" % t, params=None, signed=True)),
        ("signed_buster", dict(path="/markets/%s/orderbook" % t,
                               params={"_": str(random.random())}, signed=True)),
        ("nocache_hdr", dict(path="/markets/%s/orderbook" % t, params=None,
                             extra_headers={"Cache-Control": "no-cache",
                                            "Pragma": "no-cache"})),
        ("list_plain", dict(path="/markets", params={"series_ticker": "KXBTC15M", "status": "open"})),
        ("list_buster", dict(path="/markets", params={"series_ticker": "KXBTC15M",
                                                      "status": "open", "_": str(random.random())})),
        ("list_signed", dict(path="/markets", params={"series_ticker": "KXBTC15M",
                                                      "status": "open"}, signed=True)),
    ]
    for rep in range(3):
        for name, kw in tests:
            kw = dict(kw)
            kw["signer"] = signer
            r = rest_get(**kw)
            print("rep%d %-15s st=%s age=%-4s xc=%-20s cc=%-26s pop=%-8s rtt=%4.0fms"
                  % (rep, name, r["status"], r["headers"].get("Age", "-"),
                     r["headers"].get("X-Cache", "-"),
                     r["headers"].get("Cache-Control", "-"),
                     r["headers"].get("X-Amz-Cf-Pop", "-"),
                     (r["t1"] - r["t0"]) * 1000))
            time.sleep(0.35)
        print()


def cmd_clock(argv):
    """RTT-corrected estimate of local clock vs the origin's Date header.
    Only origin-fresh (X-Cache: Miss / Age:0) responses are usable."""
    n = int(argv[0]) if argv else 40
    offs = []
    for i in range(n):
        r = rest_get("/exchange/status", {"_": str(random.random())})
        d = r["headers"].get("Date")
        if not d:
            continue
        import email.utils
        srv = email.utils.parsedate_to_datetime(d).timestamp()
        age = float(r["headers"].get("Age", 0) or 0)
        mid = (r["t0"] + r["t1"]) / 2
        # Date has 1 s resolution; server generated it somewhere in [srv, srv+1)
        off = mid - (srv + 0.5) - age
        offs.append(off)
        time.sleep(0.35)
    offs.sort()
    print("n=%d  median local-minus-server = %+.3f s   p10=%+.3f p90=%+.3f"
          % (len(offs), offs[len(offs) // 2], offs[len(offs) // 10],
             offs[9 * len(offs) // 10]))
    print("(1 s Date resolution => this bounds the offset to ~±0.5 s, no better)")


# ---------------------------------------------------------------- websocket
def ws_connect(channels, tickers, on_msg, stop_evt, log=None, cmdq=None):
    """Read-only market-data subscription.  Only 'subscribe' commands are ever
    sent on this socket."""
    import websockets.sync.client as wsc
    kid, sign = _load_signer()
    ts = int(time.time() * 1000)
    hdrs = {"KALSHI-ACCESS-KEY": kid,
            "KALSHI-ACCESS-TIMESTAMP": str(ts),
            "KALSHI-ACCESS-SIGNATURE": sign(ts, "GET", WS_PATH),
            "User-Agent": UA}
    conn = wsc.connect(WS_URL, additional_headers=hdrs, open_timeout=20,
                       max_size=None, compression=None)
    cid = [1]

    def sub(tks):
        for ch in channels:
            conn.send(json.dumps({"id": cid[0], "cmd": "subscribe",
                                  "params": {"channels": [ch],
                                             "market_tickers": tks}}))
            cid[0] += 1
    if tickers is not None:
        sub(tickers)
    else:
        for ch in channels:
            conn.send(json.dumps({"id": cid[0], "cmd": "subscribe",
                                  "params": {"channels": [ch]}}))
            cid[0] += 1
    while not stop_evt.is_set():
        if cmdq is not None:
            try:
                while True:
                    newt = cmdq.get_nowait()
                    sub(newt)
                    if log:
                        log("ws_subscribe %s" % (newt,))
            except queue.Empty:
                pass
        try:
            raw = conn.recv(timeout=0.5)
        except TimeoutError:
            continue
        except Exception as e:
            if log:
                log("WS recv error %r" % (e,))
            break
        t = time.time()
        on_msg(t, raw)
    try:
        conn.close()
    except Exception:
        pass


def cmd_ws_probe(argv):
    tk = _open_markets()
    print("tickers:", tk)
    stop = threading.Event()
    seen = {}
    n = [0]

    def on(t, raw):
        m = json.loads(raw)
        ty = m.get("type")
        seen.setdefault(ty, 0)
        seen[ty] += 1
        n[0] += 1
        if seen[ty] <= 2:
            print("%.3f %s %s" % (t, ty, json.dumps(m)[:900]))
        if n[0] > 200:
            stop.set()
    th = threading.Thread(target=ws_connect,
                          args=(["orderbook_delta", "ticker_v2", "trade"],
                                tk[:1], on, stop, print), daemon=True)
    th.start()
    time.sleep(25)
    stop.set()
    th.join(timeout=5)
    print("msg counts:", seen)


# ---------------------------------------------------------------- race
def cmd_race(argv):
    """WS live book/trades + parallel REST pollers, everything timestamped.
    usage: race <minutes> [rest_spacing_s]"""
    mins = float(argv[0]) if argv else 35.0
    spacing = float(argv[1]) if len(argv) > 1 else 0.40
    t_end = time.time() + mins * 60
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    wsf = open("%s/ws_%s.jsonl" % (OUT, stamp), "w")
    rf = open("%s/rest_%s.jsonl" % (OUT, stamp), "w")
    lock = threading.Lock()
    stop = threading.Event()
    state = {"tickers": [], "ws_thread": None}

    def wlog(rec, f):
        with lock:
            f.write(json.dumps(rec) + "\n")

    def on_ws(t, raw):
        try:
            m = json.loads(raw)
        except Exception:
            return
        wlog({"t": t, "m": m}, wsf)

    cmdq = queue.Queue()

    def ws_runner():
        while not stop.is_set():
            tk = state["tickers"]
            if not tk:
                time.sleep(1); continue
            cur = list(tk)
            wlog({"t": time.time(), "ev": "ws_open", "tickers": cur}, wsf)
            try:
                ws_connect(["orderbook_delta", "ticker", "trade"], cur,
                           on_ws, stop,
                           lambda s: wlog({"t": time.time(), "ev": "ws_log", "s": s}, wsf),
                           cmdq=cmdq)
            except Exception as e:
                wlog({"t": time.time(), "ev": "ws_err", "s": repr(e)}, wsf)
            time.sleep(1.0)

    def rotator():
        """Refresh the open-market list; subscribe new tickers in place."""
        while not stop.is_set():
            tk = _open_markets()
            new = [x for x in tk if x not in state["tickers"]]
            if new:
                state["tickers"] = state["tickers"] + new
                state["front"] = tk[0] if tk else state.get("front")
                cmdq.put(new)
                wlog({"t": time.time(), "ev": "rotate", "new": new,
                      "front": state.get("front")}, wsf)
            if tk:
                state["front"] = tk[0]
            time.sleep(15)

    def poller():
        """Round-robin REST endpoints on the front market, over ONE keep-alive
        connection (a fresh TLS handshake per poll would add ~150 ms of
        self-inflicted lag and make the REST side look artificially slow)."""
        ka = KeepAlive()
        i = 0
        while not stop.is_set() and time.time() < t_end:
            t = state.get("front")
            if not t:
                time.sleep(1); continue
            kind, path, params = [
                ("orderbook", "/markets/%s/orderbook" % t, None),
                ("market_single", "/markets/%s" % t, None),
                ("orderbook", "/markets/%s/orderbook" % t, None),
                ("trades", "/markets/trades", {"ticker": t, "limit": 60}),
                ("orderbook", "/markets/%s/orderbook" % t, None),
                ("markets_list", "/markets", {"tickers": t}),
            ][i % 6]
            i += 1
            r = ka.get(path, params)
            wlog({"kind": kind, "ticker": t, "t0": r["t0"], "t1": r["t1"],
                  "status": r["status"], "h": r["headers"], "body": r["body"],
                  "rc": ka.n_reconnect}, rf)
            time.sleep(spacing)
        stop.set()

    state["front"] = None
    threading.Thread(target=rotator, daemon=True).start()
    time.sleep(2.0)
    threading.Thread(target=ws_runner, daemon=True).start()
    pt = threading.Thread(target=poller, daemon=True)
    pt.start()
    while time.time() < t_end and not stop.is_set():
        time.sleep(10)
    stop.set()
    time.sleep(2)
    wsf.close(); rf.close()
    print("wrote %s/ws_%s.jsonl and rest_%s.jsonl" % (OUT, stamp, stamp))


# ---------------------------------------------------------------- CDN edge
def _brd():
    env = {}
    for ln in open(Q + "/.secrets/brightdata.env"):
        ln = ln.strip()
        if "=" in ln and not ln.startswith("#"):
            k, v = ln.split("=", 1)
            env[k] = v
    return env


def _proxy_opener(user, pw, host):
    px = "http://%s:%s@%s" % (urllib.parse.quote(user), urllib.parse.quote(pw), host)
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": px, "https": px}))


def cmd_edge(argv):
    """Geographic staleness: same public GETs through DC proxies in several
    countries.  Records the CloudFront PoP, Age, content hash and top-of-book
    each region sees, so we can ask whether any edge is systematically behind."""
    rounds = int(argv[0]) if argv else 12
    countries = (argv[1].split(",") if len(argv) > 1
                 else ["us", "gb", "de", "nl", "fr", "jp", "sg", "au", "br", "in", "ca", "il"])
    env = _brd()
    tk = _open_markets()
    if not tk:
        print("no open market"); return
    t = tk[0]
    print("market", t, "countries", countries)
    f = open(OUT + "/edge.jsonl", "a")
    openers = {}
    for c in countries:
        u = env["BRD_DC_USER"] + ("-country-" + c if c else "")
        openers[c] = _proxy_opener(u, env["BRD_DC_PASS"], env["BRD_HOST"])
    openers["direct"] = None

    def one(cc, op, kind, path, params, rd, out):
        try:
            r = rest_get(path, params, opener=op, timeout=25)
        except Exception as e:                                # noqa
            out.append({"round": rd, "cc": cc, "kind": kind, "err": repr(e)})
            return
        b = r["body"] or {}
        if kind == "markets_list":
            top = None
            for m in b.get("markets", []):
                if m["ticker"] == params.get("tickers", ""):
                    top = [m.get("yes_bid_dollars"), m.get("yes_ask_dollars"),
                           m.get("volume_fp"), m.get("open_interest_fp"),
                           m.get("last_price_dollars")]
        else:
            ob = b.get("orderbook_fp") or b.get("orderbook") or {}
            ys = ob.get("yes_dollars") or ob.get("yes") or []
            ns = ob.get("no_dollars") or ob.get("no") or []
            top = [ys[-1] if ys else None, ns[-1] if ns else None, len(ys), len(ns)]
        out.append({"round": rd, "cc": cc, "kind": kind, "ticker": params.get("tickers"),
                    "t0": r["t0"], "t1": r["t1"], "status": r["status"],
                    "h": r["headers"], "top": top,
                    "hash": hashlib.sha1(json.dumps(b, sort_keys=True).encode()).hexdigest()[:12]})

    for rd in range(rounds):
        t = (_open_markets() or [t])[0]
        out = []
        ths = []
        # ALL regions fired concurrently so they sample the same instant.
        for c, op in openers.items():
            for kind, path, params in (
                    ("markets_list", "/markets", {"tickers": t}),
                    ("orderbook", "/markets/%s/orderbook" % t, {"tickers": t})):
                p2 = None if kind == "orderbook" else params
                th = threading.Thread(target=one,
                                      args=(c, op, kind, path, params if kind == "markets_list" else params,
                                            rd, out))
                if kind == "orderbook":
                    th = threading.Thread(target=one, args=(c, op, kind, path, params, rd, out))
                ths.append(th)
        t_fire = time.time()
        for th in ths:
            th.start()
        for th in ths:
            th.join(timeout=30)
        for rec in sorted(out, key=lambda x: (x["kind"], x["cc"])):
            rec["t_fire"] = t_fire
            f.write(json.dumps(rec) + "\n")
            if "err" in rec:
                print("rd%02d %-7s %-13s ERR %s" % (rd, rec["cc"], rec["kind"], rec["err"][:60]))
                continue
            print("rd%02d %-7s %-13s st=%s pop=%-9s age=%-4s rtt=%5.0fms h=%s top=%s"
                  % (rd, rec["cc"], rec["kind"], rec["status"],
                     rec["h"].get("X-Amz-Cf-Pop", "-"), rec["h"].get("Age", "-"),
                     (rec["t1"] - rec["t0"]) * 1000, rec["hash"], rec["top"]))
        f.flush()
        print()
        time.sleep(5)
    f.close()


# ---------------------------------------------------------------- lifecycle
def _next_tickers(n=3):
    """KXBTC15M tickers are fully predictable: KXBTC15M-<YYMONDDHHMM>-<MM> in
    US/Eastern wall clock.  So we can watch a market that does not exist yet."""
    import datetime
    et = datetime.timezone(datetime.timedelta(hours=-4))     # EDT in August
    now = datetime.datetime.now(datetime.timezone.utc)
    q = now + datetime.timedelta(minutes=15 - (now.minute % 15))
    q = q.replace(second=0, microsecond=0)
    out = []
    for i in range(n):
        # a market that OPENS at boundary b is named for its CLOSE, b + 15 min
        b = q + datetime.timedelta(minutes=15 * i)
        c = (b + datetime.timedelta(minutes=15)).astimezone(et)
        out.append(("KXBTC15M-%02d%s%02d%02d%02d-%02d"
                    % (c.year % 100, c.strftime("%b").upper(), c.day, c.hour,
                       c.minute, c.minute), b.timestamp()))
    return out


def cmd_lifecycle(argv):
    """Which channel reveals a BRAND NEW market first?  Around each :00/:15/:30/:45
    we poll the (predictable) next ticker on the uncached single-market and
    orderbook endpoints, poll the cached /markets list, and hold a WS
    subscription placed in advance."""
    rounds = int(argv[0]) if argv else 3
    f = open(OUT + "/lifecycle.jsonl", "a")
    for rd in range(rounds):
        nxt = _next_tickers(2)
        tk, t_open = nxt[0]
        print("\n=== round %d: watching %s, opens at %s (in %.0f s)"
              % (rd, tk, time.strftime("%H:%M:%SZ", time.gmtime(t_open)), t_open - time.time()))
        # subscribe on the socket BEFORE the market exists
        stop = threading.Event()
        cmdq = queue.Queue()
        ws_first = {}

        def on(t, raw):
            try:
                m = json.loads(raw)
            except Exception:
                return
            ty = m.get("type")
            msg = m.get("msg", {})
            if msg.get("market_ticker") == tk and ty not in ws_first:
                ws_first[ty] = t
                f.write(json.dumps({"rd": rd, "ticker": tk, "t_open": t_open,
                                    "src": "ws_" + ty, "t": t,
                                    "d_ms": (t - t_open) * 1000}) + "\n")
                print("  WS   %-20s +%8.0f ms" % (ty, (t - t_open) * 1000))
            if ty in ("error", "subscribed"):
                print("  ws:", json.dumps(m)[:200])
        wait = t_open - time.time() - 45
        if wait > 0:
            time.sleep(wait)
        th = threading.Thread(target=ws_connect,
                              args=(["orderbook_delta", "ticker", "trade"], [tk], on, stop,
                                    None, cmdq), daemon=True)
        th.start()
        ka = KeepAlive()
        first = {}
        # poll from 25 s before open until 40 s after
        while time.time() < t_open + 40:
            for kind, path, params in (
                    ("single", "/markets/%s" % tk, None),
                    ("orderbook", "/markets/%s/orderbook" % tk, None),
                    ("list_open", "/markets", {"series_ticker": "KXBTC15M", "status": "open"})):
                if kind in first:
                    continue
                r = ka.get(path, params)
                b = r["body"] or {}
                ok = False
                info = ""
                if kind == "single":
                    m = b.get("market") or {}
                    ok = m.get("status") in ("active", "open")
                    info = "status=%s" % m.get("status")
                elif kind == "orderbook":
                    obk = b.get("orderbook_fp") or b.get("orderbook") or {}
                    ys = obk.get("yes_dollars") or obk.get("yes") or []
                    ns = obk.get("no_dollars") or obk.get("no") or []
                    ok = bool(ys or ns)
                    info = "levels=%d/%d" % (len(ys), len(ns))
                else:
                    ok = any(m["ticker"] == tk for m in b.get("markets", []))
                    info = "age=%s xc=%s" % (r["headers"].get("Age"), r["headers"].get("X-Cache"))
                if ok and r["status"] == 200:
                    first[kind] = r["t1"]
                    f.write(json.dumps({"rd": rd, "ticker": tk, "t_open": t_open,
                                        "src": "rest_" + kind, "t": r["t1"],
                                        "d_ms": (r["t1"] - t_open) * 1000,
                                        "h": r["headers"]}) + "\n")
                    print("  REST %-20s +%8.0f ms   %s" % (kind, (r["t1"] - t_open) * 1000, info))
                time.sleep(0.30)
        f.flush()
        stop.set()
        time.sleep(1)
    f.close()


# ---------------------------------------------------------------- strike race

def _ticker_for_close(close_ts):
    import datetime
    et = datetime.timezone(datetime.timedelta(hours=-4))         # EDT in August
    c = datetime.datetime.fromtimestamp(close_ts, datetime.timezone.utc).astimezone(et)
    return ("KXBTC15M-%02d%s%02d%02d%02d-%02d"
            % (c.year % 100, c.strftime("%b").upper(), c.day, c.hour, c.minute, c.minute))


def cmd_strikerace(argv):
    """The single most information-dense instant in this series: the quarter-hour
    rotation.  The expiring market's settlement print (`expiration_value`) IS the
    next market's `floor_strike`.  Which channel publishes that number first?

    Polls, from 20 s before to 60 s after the boundary, over one keep-alive
    connection: the expiring market (single + cached list) for expiration_value,
    the next market (single) for floor_strike, and holds a WS book+trade
    subscription on the next ticker opened in advance.
    """
    rounds = int(argv[0]) if argv else 2
    f = open(OUT + "/strikerace.jsonl", "a")
    for rd in range(rounds):
        nxt = _next_tickers(2)
        tk, t_open = nxt[0]
        # the EXPIRING market is the one whose close IS the boundary — derive it
        # arithmetically, never from /markets?status=open (which is 15 s stale and
        # at a rotation reports the market that just died).
        prev_tk = _ticker_for_close(t_open)
        print("\n=== rd%d boundary %s  expiring=%s  next=%s"
              % (rd, time.strftime("%H:%M:%SZ", time.gmtime(t_open)), prev_tk, tk), flush=True)
        stop = threading.Event()
        firsts = {}

        def on(t, raw):
            try:
                m = json.loads(raw)
            except Exception:
                return
            ty = m.get("type")
            if m.get("msg", {}).get("market_ticker") == tk and ("ws_" + ty) not in firsts:
                firsts["ws_" + ty] = t
                rec = {"rd": rd, "next": tk, "prev": prev_tk, "t_open": t_open,
                       "src": "ws_" + ty, "t": t, "d_ms": (t - t_open) * 1000}
                f.write(json.dumps(rec) + "\n"); f.flush()
                print("  WS   %-22s %+9.0f ms" % (ty, (t - t_open) * 1000), flush=True)
        wait = t_open - time.time() - 40
        if wait > 0:
            time.sleep(wait)
        threading.Thread(target=ws_connect,
                         args=(["orderbook_delta", "trade"], [tk], on, stop, None, queue.Queue()),
                         daemon=True).start()
        ka = KeepAlive()
        while time.time() < t_open + 60:
            probes = []
            if "rest_next_strike" not in firsts:
                probes.append(("rest_next_strike", "/markets/%s" % tk, None))
            if "rest_prev_settle" not in firsts and prev_tk:
                probes.append(("rest_prev_settle", "/markets/%s" % prev_tk, None))
            if "rest_list_settle" not in firsts and prev_tk:
                probes.append(("rest_list_settle", "/markets", {"tickers": prev_tk}))
            if "rest_next_book" not in firsts:
                probes.append(("rest_next_book", "/markets/%s/orderbook" % tk, None))
            if not probes:
                break
            for key, path, params in probes:
                r = ka.get(path, params)
                if r["status"] != 200:
                    time.sleep(0.30); continue
                b = r["body"] or {}
                ok, info = False, ""
                if key == "rest_next_strike":
                    m = b.get("market") or {}
                    fs = m.get("floor_strike")
                    ok = bool(fs) and m.get("status") in ("active", "open")
                    info = "floor_strike=%s status=%s" % (fs, m.get("status"))
                elif key == "rest_prev_settle":
                    m = b.get("market") or {}
                    ev = m.get("expiration_value")
                    ok = bool(ev)
                    info = "expiration_value=%s status=%s result=%s" % (ev, m.get("status"), m.get("result"))
                elif key == "rest_list_settle":
                    m = next((x for x in b.get("markets", []) if x["ticker"] == prev_tk), {})
                    ev = m.get("expiration_value")
                    ok = bool(ev)
                    info = "expiration_value=%s age=%s xc=%s" % (ev, r["headers"].get("Age"), r["headers"].get("X-Cache"))
                else:
                    obk = b.get("orderbook_fp") or b.get("orderbook") or {}
                    ys = obk.get("yes_dollars") or obk.get("yes") or []
                    ns = obk.get("no_dollars") or obk.get("no") or []
                    ok = bool(ys or ns)
                    info = "levels=%d/%d" % (len(ys), len(ns))
                if ok:
                    firsts[key] = r["t1"]
                    f.write(json.dumps({"rd": rd, "next": tk, "prev": prev_tk,
                                        "t_open": t_open, "src": key, "t": r["t1"],
                                        "d_ms": (r["t1"] - t_open) * 1000,
                                        "info": info, "h": r["headers"]}) + "\n")
                    f.flush()
                    print("  REST %-22s %+9.0f ms   %s" % (key, (r["t1"] - t_open) * 1000, info), flush=True)
                time.sleep(0.30)
        stop.set()
        time.sleep(1)
    f.close()


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "cachemap"
    fn = globals().get("cmd_" + cmd)
    if fn is None:
        print("unknown:", cmd); sys.exit(1)
    fn(sys.argv[2:])

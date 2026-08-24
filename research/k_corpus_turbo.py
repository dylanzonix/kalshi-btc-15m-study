"""Proxy-accelerated tail puller for the KXBTC15M trade tapes.

Complements research/k_corpus.py (owned by the corpus agent), which works the
market list FORWARD from this box's IP at a deliberately polite rate so the
live recorders sharing that IP keep their rate-limit headroom.

This puller works the list BACKWARD over Bright Data datacenter proxies, one
pinned session per worker, so the traffic lands on rented IPs instead. Same
output path, same format, same atomic write, same skip-if-exists done-set --
the two processes converge in the middle and cannot collide.

Kalshi market data is public (no auth); only bulk rate matters here.
"""
import concurrent.futures as cf
import gzip
import json
import os
import ssl
import sys
import threading
import time
import urllib.request

CORPUS = os.path.join(os.path.dirname(__file__), "..", "data", "kalshi_corpus")
RAW = os.path.join(CORPUS, "raw")
TRADE_DIR = os.path.join(RAW, "trades")
BASE = "https://api.elections.kalshi.com/trade-api/v2"
MAX_PAGES = 400
WORKERS = int(os.environ.get("TURBO_WORKERS", "16"))
# Per-worker spacing. Each worker has its own pinned proxy IP, so per-IP rate
# is WORKERS times lower than aggregate; latency alone paces us at ~2 req/s/IP.
SPACING = float(os.environ.get("TURBO_SPACING", "0.30"))
LOG = os.path.join(CORPUS, "turbo.log")

_env = {}
for line in open(os.path.join(os.path.dirname(__file__), "..", ".secrets", "brightdata.env")):
    if "=" in line:
        k, v = line.strip().split("=", 1)
        _env[k] = v
PROXY_HOST = _env["BRD_HOST"]
DC_USER = _env["BRD_DC_USER"]
DC_PASS = _env["BRD_DC_PASS"]

_lock = threading.Lock()
_stats = {"ok": 0, "skip": 0, "err": 0, "req": 0, "429": 0, "bytes": 0}
# Verified TLS end-to-end: DC proxies tunnel HTTPS via CONNECT, so the origin
# cert is checkable. TURBO_INSECURE=1 is a last-resort escape hatch only —
# with it set, trust rests entirely on the volume_fp reconciliation check.
_ctx = ssl.create_default_context()
if os.environ.get("TURBO_INSECURE") == "1":
    _ctx.check_hostname = False
    _ctx.verify_mode = ssl.CERT_NONE


def log(msg):
    line = time.strftime("%H:%M:%S ") + msg
    print(line, flush=True)
    with open(LOG, "a") as f:
        f.write(line + "\n")


def opener_for(worker):
    """One pinned proxy session per worker -> a distinct exit IP each."""
    user = "%s-session-turbo%d" % (DC_USER, worker)
    h = urllib.request.HTTPSHandler(context=_ctx)
    p = urllib.request.ProxyHandler({
        "http": "http://%s:%s@%s" % (user, DC_PASS, PROXY_HOST),
        "https": "http://%s:%s@%s" % (user, DC_PASS, PROXY_HOST)})
    auth = urllib.request.HTTPBasicAuthHandler()
    return urllib.request.build_opener(p, auth, h)


def trade_path(t):
    return os.path.join(TRADE_DIR, t + ".jsonl.gz")


def _write_gz(path, lines):
    tmp = path + ".turbo%d" % os.getpid()
    with gzip.open(tmp, "wt") as f:
        for ln in lines:
            f.write(ln + "\n")
    os.replace(tmp, path)


def fetch_one(worker, op, ticker):
    p = trade_path(ticker)
    if os.path.exists(p):
        with _lock:
            _stats["skip"] += 1
        return "skip"
    cursor, rows, seen, pages = "", [], set(), 0
    while pages < MAX_PAGES:
        url = "%s/markets/trades?ticker=%s&limit=1000" % (BASE, ticker)
        if cursor:
            url += "&cursor=" + cursor
        req = urllib.request.Request(url, headers={
            "Accept": "application/json", "Accept-Encoding": "gzip",
            "User-Agent": "Mozilla/5.0 (research corpus build)"})
        body = None
        for attempt in range(4):
            try:
                with op.open(req, timeout=45) as r:
                    raw = r.read()
                    wire_bytes = len(raw)  # billed (compressed) size
                    if r.headers.get("Content-Encoding") == "gzip":
                        raw = gzip.decompress(raw)
                    body = json.loads(raw.decode())
                with _lock:
                    _stats["req"] += 1
                    _stats["bytes"] += wire_bytes
                break
            except urllib.error.HTTPError as e:
                if e.code == 429:
                    with _lock:
                        _stats["429"] += 1
                    time.sleep(1.0 + attempt)
                    continue
                if e.code >= 500:
                    time.sleep(0.8 * (attempt + 1))
                    continue
                return "err"
            except Exception:
                time.sleep(0.8 * (attempt + 1))
        if body is None:
            return "err"
        tr = body.get("trades", [])
        for t in tr:
            tid = t.get("trade_id")
            if tid not in seen:
                seen.add(tid)
                rows.append(json.dumps(t))
        cursor = body.get("cursor") or ""
        pages += 1
        if not cursor or not tr:
            break
        time.sleep(SPACING)
    _write_gz(p, rows)
    with _lock:
        _stats["ok"] += 1
    return "ok"


def worker_loop(worker, tickers):
    op = opener_for(worker)
    for t in tickers:
        try:
            if fetch_one(worker, op, t) == "err":
                with _lock:
                    _stats["err"] += 1
                log("err: %s" % t)
        except Exception as e:
            with _lock:
                _stats["err"] += 1
            log("err: %s (%r)" % (t, e))
        time.sleep(SPACING)


def main():
    tickers = []
    with open(os.path.join(RAW, "markets.jsonl")) as f:
        for ln in f:
            try:
                tickers.append(json.loads(ln)["ticker"])
            except Exception:
                pass
    tickers = sorted(set(tickers))
    # BACKWARD: the corpus agent walks forward; we take the tail.
    tickers.reverse()
    todo = [t for t in tickers if not os.path.exists(trade_path(t))]
    log("turbo start: %d total, %d missing, %d workers via DC proxy"
        % (len(tickers), len(todo), WORKERS))
    shards = [todo[i::WORKERS] for i in range(WORKERS)]
    t0 = time.time()
    stop = threading.Event()

    def monitor():
        while not stop.wait(60):
            el = time.time() - t0
            done = _stats["ok"]
            rate = done / el if el else 0
            left = len(todo) - done - _stats["skip"]
            log("ok=%d skip=%d err=%d req=%d 429=%d %.1fMB %.2f mkt/s eta=%.0fmin"
                % (done, _stats["skip"], _stats["err"], _stats["req"], _stats["429"],
                   _stats["bytes"] / 1e6, rate, (left / rate / 60) if rate else -1))

    threading.Thread(target=monitor, daemon=True).start()
    with cf.ThreadPoolExecutor(WORKERS) as ex:
        list(ex.map(lambda a: worker_loop(*a), enumerate(shards)))
    stop.set()
    log("turbo DONE ok=%d skip=%d err=%d %.1fMB in %.1fmin"
        % (_stats["ok"], _stats["skip"], _stats["err"],
           _stats["bytes"] / 1e6, (time.time() - t0) / 60))


if __name__ == "__main__":
    main()

#!/usr/bin/env python
"""kc-lip recorder — orderbook + trade-tape recorder for the LIP-subsidised
15-minute commodity series (KXGOLD15M / KXWTI15M / KXSILVER15M).

Purpose: findings/kc-lip — simulate the Liquidity Incentive Program payout
against RECORDED books. We do not otherwise record these series. This daemon
stands up a lightweight forward recorder so the LIP sim has real depth/queue
data to run on. KXBTC15M books are already recorded by data/kalshi-fine/ and
serve as the structural analogue; this fills the commodity gap.

Every cycle (per series, for the active = earliest-close open market):
  - full orderbook (/markets/{t}/orderbook?depth=100), both sides, ~12s;
  - incremental trade tape (/markets/trades, cursor+trade_id dedupe);
  - market discovery (/markets?series_ticker&status=open) every 60s;
  - the active market's live LIP program terms every 120s.

Output: gzip JSONL per stream per hour under data/lip-books/YYYY-MM-DD/
  book_<YYYYMMDD_HH>.jsonl.gz   {t, series, ticker, close_ts, d: orderbook}
  trades_<...>.jsonl.gz          {t, series, ticker, d: [trade,...]}
  mkts_<...>.jsonl.gz            {t, series, d: [market,...]}
  lip_<...>.jsonl.gz             {t, series, ticker, d: program}
Sync-flushed (readable mid-write via zlib.decompressobj(47)).
Heartbeat every 60s to data/lip-books/lip_books.log; PID lip_books.pid.

READ-ONLY: signed GET-only KalshiClient, no orders. Pacing floor 0.40s,
adaptive backoff on 429; pauses if either existing recorder heartbeat goes
stale (never touches their processes/files).

Launch:
  cd /home/user/quant && setsid nohup .venv/bin/python \
    research/kc_lip_recorder.py >> data/lip-books/lip_books.out 2>&1 < /dev/null &
Stop:
  kill $(cat /home/user/quant/data/lip-books/lip_books.pid)
"""
import gzip
import json
import os
import signal
import sys
import threading
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from kalshi_client import KalshiClient

Q = "/home/user/quant"
BASE = Q + "/data/lip-books"
SERIES = ["KXGOLD15M", "KXWTI15M", "KXSILVER15M"]
BOOK_EVERY = 12.0
TAPE_EVERY = 12.0
DISCOVER_EVERY = 60.0
LIP_EVERY = 120.0
HEARTBEAT_EVERY = 60.0
NEIGHBORS = [Q + "/data/kalshi-fine/kalshi_fine.log",
             Q + "/data/recorder2/recorder2.log"]

stop = threading.Event()


def utcnow():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Pacer:
    def __init__(self, floor=0.40, cap=3.0):
        self.floor = self.interval = floor
        self.cap = cap
        self.lock = threading.Lock()
        self.next_ok = 0.0
        self.n429 = 0

    def acquire(self):
        while not stop.is_set():
            with self.lock:
                now = time.time()
                if now >= self.next_ok:
                    self.next_ok = now + self.interval
                    return True
                wait = self.next_ok - now
            stop.wait(min(wait, 0.5))
        return False

    def on_429(self):
        with self.lock:
            self.n429 += 1
            self.interval = min(self.cap, self.interval * 1.3)
            self.next_ok = max(self.next_ok, time.time() + self.interval)

    def on_ok(self):
        with self.lock:
            self.interval = max(self.floor, self.interval * 0.98)


pacer = Pacer()
client = KalshiClient()


class Log:
    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()

    def write(self, msg):
        line = "%s %s\n" % (utcnow(), msg)
        with self.lock:
            try:
                with open(self.path, "a") as f:
                    f.write(line)
            except OSError:
                pass


log = Log(BASE + "/lip_books.log")


def neighbors_ok():
    now = time.time()
    for p in NEIGHBORS:
        try:
            if now - os.path.getmtime(p) > 300:
                return False
        except FileNotFoundError:
            pass
    return True


def get(path, params=None, tries=3):
    for i in range(tries):
        if not pacer.acquire():
            raise RuntimeError("stopping")
        try:
            r = client.get(path, params)
            pacer.on_ok()
            return r
        except Exception as e:
            code = getattr(e, "code", None)
            if code == 429:
                pacer.on_429()
                if i < tries - 1:
                    continue
            if code in (400, 404):
                return {"_http": code}
            if code and 500 <= code < 600 and i < tries - 1:
                time.sleep(0.5 * (i + 1))
                continue
            log.write("GET-ERR %s %r" % (path, e))
            return {"_err": str(e)}
    return {"_err": "exhausted"}


class Stream:
    def __init__(self, name):
        self.name = name
        self.lock = threading.Lock()
        self.raw = self.gz = self.hour = None
        self.records = 0

    def _rotate(self, dt):
        hk = dt.strftime("%Y%m%d%H")
        if hk == self.hour:
            return
        self._close()
        d = os.path.join(BASE, dt.strftime("%Y-%m-%d"))
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, "%s_%s.jsonl.gz" % (self.name, dt.strftime("%Y%m%d_%H")))
        self.raw = open(path, "ab")
        self.gz = gzip.GzipFile(fileobj=self.raw, mode="ab")
        self.hour = hk

    def _close(self):
        if self.gz is not None:
            try:
                self.gz.close()
                self.raw.close()
            except OSError:
                pass
        self.gz = self.raw = None

    def write(self, payload, **tags):
        rec = {"t": int(time.time() * 1000)}
        rec.update(tags)
        rec["d"] = payload
        line = json.dumps(rec, separators=(",", ":")) + "\n"
        with self.lock:
            try:
                self._rotate(datetime.now(timezone.utc))
                self.gz.write(line.encode())
                self.gz.flush()
                self.records += 1
            except OSError as e:
                log.write("WRITE-ERR %s %r" % (self.name, e))
                self._close()
                self.hour = None

    def close(self):
        with self.lock:
            self._close()


streams = {n: Stream(n) for n in ("book", "trades", "mkts", "lip")}


def close_ts_of(m):
    ct = m.get("close_time")
    if not ct:
        return None
    try:
        return int(datetime.strptime(ct, "%Y-%m-%dT%H:%M:%SZ")
                   .replace(tzinfo=timezone.utc).timestamp())
    except ValueError:
        try:
            return int(datetime.fromisoformat(ct.replace("Z", "+00:00")).timestamp())
        except Exception:
            return None


def active_market(series):
    """Earliest-close open market of a series."""
    r = get("/markets", {"series_ticker": series, "status": "open", "limit": 50})
    mkts = r.get("markets", []) if isinstance(r, dict) else []
    streams["mkts"].write(mkts, series=series)
    opens = [(close_ts_of(m), m) for m in mkts if close_ts_of(m)]
    opens.sort(key=lambda x: x[0])
    return opens[0][1] if opens else None


class SeriesWorker(threading.Thread):
    def __init__(self, series):
        super().__init__(daemon=True)
        self.series = series
        self.active = None
        self.active_close = None
        self.last_discover = 0.0
        self.last_book = 0.0
        self.last_tape = 0.0
        self.last_lip = 0.0
        self.seen_trades = set()
        self.tape_cursor_ticker = None

    def discover(self):
        m = active_market(self.series)
        if m:
            tk = m["ticker"]
            if tk != self.active:
                self.active = tk
                self.active_close = close_ts_of(m)
                self.seen_trades = set()
                log.write("%s active -> %s (close %s)"
                          % (self.series, tk, m.get("close_time")))

    def do_book(self):
        if not self.active:
            return
        r = get("/markets/%s/orderbook" % self.active, {"depth": 100})
        ob = r.get("orderbook", r) if isinstance(r, dict) else r
        streams["book"].write(ob, series=self.series, ticker=self.active,
                              close_ts=self.active_close)

    def do_tape(self):
        if not self.active:
            return
        r = get("/markets/trades", {"ticker": self.active, "limit": 1000})
        trades = r.get("trades", []) if isinstance(r, dict) else []
        new = [t for t in trades if t.get("trade_id") not in self.seen_trades]
        for t in new:
            self.seen_trades.add(t.get("trade_id"))
        if new:
            streams["trades"].write(new, series=self.series, ticker=self.active)
        if len(self.seen_trades) > 200000:
            self.seen_trades = set(list(self.seen_trades)[-100000:])

    def do_lip(self):
        # find the active market's program in the active list (client-side filter)
        r = get("/incentive_programs", {"status": "active", "limit": 1000})
        progs = r.get("incentive_programs", []) if isinstance(r, dict) else []
        for p in progs:
            if p.get("market_ticker") == self.active:
                streams["lip"].write(p, series=self.series, ticker=self.active)
                return

    def run(self):
        while not stop.is_set():
            if not neighbors_ok():
                log.write("PAUSE: neighbor heartbeat stale")
                stop.wait(30)
                continue
            now = time.time()
            try:
                if now - self.last_discover >= DISCOVER_EVERY or not self.active:
                    self.discover()
                    self.last_discover = now
                if now - self.last_book >= BOOK_EVERY:
                    self.do_book()
                    self.last_book = now
                if now - self.last_tape >= TAPE_EVERY:
                    self.do_tape()
                    self.last_tape = now
                if now - self.last_lip >= LIP_EVERY:
                    self.do_lip()
                    self.last_lip = now
            except RuntimeError:
                break
            except Exception as e:
                log.write("WORKER-ERR %s %r" % (self.series, e))
            stop.wait(2.0)


def heartbeat():
    while not stop.is_set():
        recs = {n: s.records for n, s in streams.items()}
        log.write("HB books=%d trades=%d mkts=%d lip=%d n429=%d spacing=%.2f"
                  % (recs["book"], recs["trades"], recs["mkts"], recs["lip"],
                     pacer.n429, pacer.interval))
        stop.wait(HEARTBEAT_EVERY)


def main():
    os.makedirs(BASE, exist_ok=True)
    with open(BASE + "/lip_books.pid", "w") as f:
        f.write(str(os.getpid()))

    def _sig(*_):
        stop.set()
    signal.signal(signal.SIGTERM, _sig)
    signal.signal(signal.SIGINT, _sig)

    log.write("START pid=%d series=%s" % (os.getpid(), ",".join(SERIES)))
    workers = [SeriesWorker(s) for s in SERIES]
    for w in workers:
        w.start()
    hb = threading.Thread(target=heartbeat, daemon=True)
    hb.start()
    try:
        while not stop.is_set():
            stop.wait(1.0)
    finally:
        stop.set()
        for s in streams.values():
            s.close()
        log.write("STOP records=%s" % {n: s.records for n, s in streams.items()})


if __name__ == "__main__":
    main()

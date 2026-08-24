#!/usr/bin/env python
"""Multi-venue options/prediction-market snapshot recorder (study: snapshot-recorder).

SECOND recorder process, fully independent of the Hyperliquid recorder
(research/recorder.py / data/recorder/). Writes gzip JSONL, one file per
stream per hour, under data/recorder2/YYYY-MM-DD/.

Streams (all reachable DIRECT from this box — verified 2026-08-23, no proxy):
  deribit_options  every 60s  public/get_book_summary_by_currency kind=option
                              for BTC and ETH (full chain: mark_iv, OI, bid/ask,
                              mark/underlying px per instrument)
  deribit_dvol     every 60s  public/get_index_price for btcdvol_usdc +
                              ethdvol_usdc (the DVOL 30d implied-vol indices)
  okx_options      every 300s /api/v5/public/opt-summary for instFamily
                              BTC-USD and ETH-USD (full chain: markVol, greeks)
  kalshi_15m       every 60s  KXBTC15M series: open-market listing + orderbooks
                              of the current and next 15-minute market
  kalshi_hourly    every 60s  KXBTCD series: listing of the ACTIVE hourly
                              event's ladder (earliest close_time) + orderbook
                              of every strike in that ladder (~100-200 tickers)
  polymarket       every 60s  current 5-min BTC up/down market: gamma-api
                              slug btc-updown-5m-<floor(now/300)*300> resolved
                              once per window (market metadata recorded), then
                              clob.polymarket.com /book for both clob tokens

Record format per line: {"t": <local recv unix ms>, ...tags, "d": <raw payload>}
Tags identify sub-streams (e.g. "ccy", "ticker", "kind", "slug", "token").

Pacing: fixed per-venue request spacers (Deribit 0.25s — far below its ~20 r/s
limit; Kalshi 0.2s shared across both Kalshi threads; Polymarket 0.2s; OKX
0.25s). Each venue runs in its own thread; any exception is caught, counted,
logged, and the next cycle proceeds — one venue failing never stops the others.

Heartbeat every minute to data/recorder2/recorder2.log with per-stream record
counts, per-stream cumulative error counts, compressed disk totals and MB/h.
PID file: data/recorder2/recorder2.pid. SIGTERM/SIGINT exit cleanly.

Launch detached:
  cd /home/user/quant && nohup .venv/bin/python research/snapshot_recorder.py \
      >> data/recorder2/recorder2.out 2>&1 &
Stop:
  kill $(cat /home/user/quant/data/recorder2/recorder2.pid)
"""

import gzip
import json
import os
import signal
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

BASE = "/home/user/quant/data/recorder2"
UA = "Mozilla/5.0 (compatible; snapshot-recorder/1.0)"

DERIBIT = "https://www.deribit.com/api/v2"
OKX = "https://www.okx.com"
KALSHI = "https://api.elections.kalshi.com/trade-api/v2"
GAMMA = "https://gamma-api.polymarket.com"
CLOB = "https://clob.polymarket.com"

FAST_PERIOD = 60.0     # deribit, kalshi, polymarket
OKX_PERIOD = 300.0
HEARTBEAT_PERIOD = 60.0

stop_event = threading.Event()


def now_ms():
    return int(time.time() * 1000)


class Pacer:
    """Minimum-spacing gate shared by all requests to one venue.
    Adaptive: a 429 grows the interval 1.3x (capped), successes decay it
    back toward the configured floor."""

    def __init__(self, interval, cap=1.0):
        self.floor = interval
        self.cap = cap
        self.interval = interval
        self.lock = threading.Lock()
        self.next_ok = 0.0
        self.n429 = 0

    def acquire(self):
        while not stop_event.is_set():
            with self.lock:
                now = time.time()
                if now >= self.next_ok:
                    self.next_ok = now + self.interval
                    return True
                wait = self.next_ok - now
            stop_event.wait(min(wait, 0.5))
        return False

    def on_429(self):
        with self.lock:
            self.n429 += 1
            self.interval = min(self.cap, self.interval * 1.3)
            self.next_ok = max(self.next_ok, time.time() + self.interval)

    def on_success(self):
        with self.lock:
            self.interval = max(self.floor, self.interval * 0.98)


def get_json(url, pacer, timeout=20, retries=1):
    """Paced GET->JSON. On 429: backs off the venue pacer and retries
    up to `retries` times before raising."""
    for attempt in range(retries + 1):
        if not pacer.acquire():
            raise RuntimeError("shutting down")
        req = urllib.request.Request(url, headers={"User-Agent": UA,
                                                   "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                out = json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < retries:
                pacer.on_429()
                continue
            if e.code == 429:
                pacer.on_429()
            raise
        pacer.on_success()
        return out


class Log:
    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()

    def write(self, msg):
        line = "%s %s\n" % (
            datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), msg)
        with self.lock:
            try:
                with open(self.path, "a") as f:
                    f.write(line)
            except OSError:
                pass


class StreamWriter:
    """Gzip JSONL, one file per hour: <stream>_YYYYMMDD_HH.jsonl.gz.
    zlib sync-flush after every record so files survive a crash readable."""

    def __init__(self, stream, log):
        self.stream = stream
        self.log = log
        self.lock = threading.Lock()
        self.raw = None
        self.gz = None
        self.cur_hour = None
        self.records = 0
        self.errors = 0
        self.bytes_closed = 0

    def _rotate(self, dt):
        hour_key = dt.strftime("%Y%m%d%H")
        if hour_key == self.cur_hour:
            return
        self._close_handles()
        day_dir = os.path.join(BASE, dt.strftime("%Y-%m-%d"))
        os.makedirs(day_dir, exist_ok=True)
        path = os.path.join(day_dir, "%s_%s.jsonl.gz"
                            % (self.stream, dt.strftime("%Y%m%d_%H")))
        self.raw = open(path, "ab")
        self.gz = gzip.GzipFile(fileobj=self.raw, mode="ab")
        self.cur_hour = hour_key

    def _close_handles(self):
        if self.gz is not None:
            try:
                self.gz.close()
                self.bytes_closed += self.raw.tell()
                self.raw.close()
            except OSError:
                pass
        self.gz = None
        self.raw = None

    def write(self, payload, **tags):
        rec = {"t": now_ms()}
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
                self.errors += 1
                self.log.write("WRITE-ERROR %s: %r" % (self.stream, e))
                self._close_handles()
                self.cur_hour = None

    def compressed_bytes(self):
        with self.lock:
            open_bytes = 0
            if self.raw is not None:
                try:
                    open_bytes = self.raw.tell()
                except OSError:
                    pass
            return self.bytes_closed + open_bytes

    def close(self):
        with self.lock:
            self._close_handles()


def guarded(fn, w, log, tag):
    """Run one sub-fetch; count+log any error; never raise."""
    try:
        fn()
        return True
    except Exception as e:
        w.errors += 1
        log.write("API-ERROR %s %r" % (tag, e))
        return False


# ---------------------------------------------------------------- Deribit ---

def deribit_loop(w_opt, w_dvol, log):
    pacer = Pacer(0.25)
    while not stop_event.is_set():
        t0 = time.time()
        for ccy in ("BTC", "ETH"):
            if stop_event.is_set():
                break
            url = (DERIBIT + "/public/get_book_summary_by_currency"
                   "?currency=%s&kind=option" % ccy)
            guarded(lambda: w_opt.write(get_json(url, pacer, timeout=30),
                                        ccy=ccy),
                    w_opt, log, "deribit_options %s" % ccy)
        for idx in ("btcdvol_usdc", "ethdvol_usdc"):
            if stop_event.is_set():
                break
            url = DERIBIT + "/public/get_index_price?index_name=" + idx
            guarded(lambda: w_dvol.write(get_json(url, pacer), index=idx),
                    w_dvol, log, "deribit_dvol %s" % idx)
        stop_event.wait(max(1.0, FAST_PERIOD - (time.time() - t0)))


# -------------------------------------------------------------------- OKX ---

def okx_loop(w, log):
    pacer = Pacer(0.25)
    while not stop_event.is_set():
        t0 = time.time()
        for fam in ("BTC-USD", "ETH-USD"):
            if stop_event.is_set():
                break
            url = OKX + "/api/v5/public/opt-summary?instFamily=" + fam
            guarded(lambda: w.write(get_json(url, pacer, timeout=30), fam=fam),
                    w, log, "okx_options %s" % fam)
        stop_event.wait(max(1.0, OKX_PERIOD - (time.time() - t0)))


# ----------------------------------------------------------------- Kalshi ---

kalshi_pacer = Pacer(0.2, cap=1.0)  # shared across both Kalshi threads


def kalshi_markets(series, limit=1000):
    """All open markets of a series (follows cursor pages)."""
    out, cursor = [], ""
    while True:
        url = (KALSHI + "/markets?series_ticker=%s&status=open&limit=%d"
               % (series, limit))
        if cursor:
            url += "&cursor=" + urllib.parse.quote(cursor)
        d = get_json(url, kalshi_pacer)
        out.extend(d.get("markets", []))
        cursor = d.get("cursor") or ""
        if not cursor:
            return out


def kalshi_orderbook(w, log, ticker):
    url = KALSHI + "/markets/%s/orderbook" % ticker
    guarded(lambda: w.write(get_json(url, kalshi_pacer), kind="ob",
                            ticker=ticker),
            w, log, "kalshi ob %s" % ticker)


def kalshi_15m_loop(w, log):
    while not stop_event.is_set():
        t0 = time.time()
        tickers = []

        def discover():
            ms = kalshi_markets("KXBTC15M", limit=100)
            ms.sort(key=lambda m: m.get("close_time", ""))
            w.write(ms, kind="markets")
            tickers.extend(m["ticker"] for m in ms[:2])  # current + next

        guarded(discover, w, log, "kalshi_15m discover")
        for tk in tickers:
            if stop_event.is_set():
                break
            kalshi_orderbook(w, log, tk)
        stop_event.wait(max(1.0, FAST_PERIOD - (time.time() - t0)))


def kalshi_hourly_loop(w, log):
    while not stop_event.is_set():
        t0 = time.time()
        tickers = []

        def discover():
            ms = kalshi_markets("KXBTCD")
            if not ms:
                raise RuntimeError("no open KXBTCD markets")
            # active event = the one expiring soonest
            ev = min(ms, key=lambda m: m.get("close_time", ""))["event_ticker"]
            ladder = [m for m in ms if m["event_ticker"] == ev]
            ladder.sort(key=lambda m: m.get("floor_strike") or 0)
            w.write(ladder, kind="markets", event=ev)
            tickers.extend(m["ticker"] for m in ladder)

        guarded(discover, w, log, "kalshi_hourly discover")
        for tk in tickers:
            if stop_event.is_set():
                break
            kalshi_orderbook(w, log, tk)
        stop_event.wait(max(1.0, FAST_PERIOD - (time.time() - t0)))


# ------------------------------------------------------------- Polymarket ---

def polymarket_loop(w, log):
    pacer = Pacer(0.2)
    cache = {"slug": None, "tokens": []}
    while not stop_event.is_set():
        t0 = time.time()
        ts = int(time.time()) // 300 * 300
        slug = "btc-updown-5m-%d" % ts

        def discover():
            ms = get_json(GAMMA + "/markets?slug=" + slug, pacer)
            if not ms:
                raise RuntimeError("gamma: no market for %s" % slug)
            m = ms[0]
            w.write(m, kind="market", slug=slug)
            cache["slug"] = slug
            cache["tokens"] = json.loads(m["clobTokenIds"])

        if cache["slug"] != slug:
            guarded(discover, w, log, "polymarket gamma %s" % slug)
        if cache["slug"] == slug:
            for tok in cache["tokens"]:
                if stop_event.is_set():
                    break
                url = CLOB + "/book?token_id=" + tok
                guarded(lambda: w.write(get_json(url, pacer), kind="book",
                                        slug=slug, token=tok[:16]),
                        w, log, "polymarket book")
        stop_event.wait(max(1.0, FAST_PERIOD - (time.time() - t0)))


# -------------------------------------------------------------- Heartbeat ---

def heartbeat_loop(writers, log):
    prev_counts = {w.stream: 0 for w in writers}
    prev_bytes = 0
    prev_t = time.time()
    while not stop_event.is_set():
        stop_event.wait(HEARTBEAT_PERIOD)
        if stop_event.is_set():
            break
        t = time.time()
        dt = max(1e-9, t - prev_t)
        total_bytes = sum(w.compressed_bytes() for w in writers)
        rate_mb_h = (total_bytes - prev_bytes) / dt * 3600 / 1e6
        parts, eparts = [], []
        for w in writers:
            parts.append("%s=%d" % (w.stream, w.records - prev_counts[w.stream]))
            prev_counts[w.stream] = w.records
            eparts.append("%s=%d" % (w.stream, w.errors))
        log.write(
            "HEARTBEAT recs/min %s | errors_cum %s | kalshi_429=%d "
            "kalshi_spacing=%.2fs | disk_total=%.2fMB rate=%.2fMB/h "
            "(proj %.2fGB/mo)"
            % (" ".join(parts), " ".join(eparts), kalshi_pacer.n429,
               kalshi_pacer.interval, total_bytes / 1e6, rate_mb_h,
               rate_mb_h * 24 * 30 / 1000))
        prev_bytes = total_bytes
        prev_t = t


def main():
    os.makedirs(BASE, exist_ok=True)
    log = Log(os.path.join(BASE, "recorder2.log"))
    pid_path = os.path.join(BASE, "recorder2.pid")
    with open(pid_path, "w") as f:
        f.write(str(os.getpid()))

    def on_signal(signum, frame):
        stop_event.set()

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)

    w_dopt = StreamWriter("deribit_options", log)
    w_dvol = StreamWriter("deribit_dvol", log)
    w_okx = StreamWriter("okx_options", log)
    w_k15 = StreamWriter("kalshi_15m", log)
    w_kh = StreamWriter("kalshi_hourly", log)
    w_pm = StreamWriter("polymarket", log)
    writers = [w_dopt, w_dvol, w_okx, w_k15, w_kh, w_pm]

    log.write("START pid=%d streams=%s"
              % (os.getpid(), ",".join(w.stream for w in writers)))

    threads = [
        threading.Thread(target=deribit_loop, args=(w_dopt, w_dvol, log)),
        threading.Thread(target=okx_loop, args=(w_okx, log)),
        threading.Thread(target=kalshi_15m_loop, args=(w_k15, log)),
        threading.Thread(target=kalshi_hourly_loop, args=(w_kh, log)),
        threading.Thread(target=polymarket_loop, args=(w_pm, log)),
        threading.Thread(target=heartbeat_loop, args=(writers, log)),
    ]
    for t in threads:
        t.daemon = True
        t.start()
    try:
        while not stop_event.is_set():
            time.sleep(1)
    finally:
        stop_event.set()
        time.sleep(2)
        for w in writers:
            w.close()
        try:
            os.remove(pid_path)
        except OSError:
            pass
        log.write("STOP pid=%d" % os.getpid())


if __name__ == "__main__":
    main()

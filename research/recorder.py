#!/usr/bin/env python
"""Hyperliquid market-data recorder (study: recorder, hypothesis 11).

Polls the public Hyperliquid info API and appends gzip JSONL, one file per
stream per hour, under data/recorder/YYYY-MM-DD/.

Streams:
  allmids    - {"type":"allMids"} every ~2s (subject to rate limiter)
  l2book     - {"type":"l2Book","coin":C} cycling through top-15 perps by day
               notional volume plus BTC/ETH/SOL (universe refreshed every 6h);
               target ~5s/coin, stretches under rate pressure
  fundings   - {"type":"predictedFundings"} every 60s
  assetctxs  - {"type":"metaAndAssetCtxs"} every 60s

All requests flow through one adaptive rate limiter: minimum spacing between
requests grows 1.5x on each HTTP 429 and decays slowly back toward a floor on
success, so the recorder self-tunes to whatever Hyperliquid's per-IP limit
actually is (empirically ~2-3 req/s from this box).

Each line: {"t": <local recv unix ms>, "d": <raw API payload>}

Heartbeat + error lines go to data/recorder/recorder.log every minute with
per-stream record counts, error counts, compressed bytes and MB/hour rate.
PID is written to data/recorder/recorder.pid; SIGTERM/SIGINT shut down
cleanly. Any API error is caught, counted, and retried on the next cycle --
nothing kills the process.

Launch detached:
  cd /home/user/quant && nohup .venv/bin/python research/recorder.py \
      >> data/recorder/recorder.out 2>&1 &
Stop:
  kill $(cat /home/user/quant/data/recorder/recorder.pid)
"""

import gzip
import json
import os
import signal
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

BASE = "/home/user/quant/data/recorder"
API = "https://api.hyperliquid.xyz/info"
CORE_COINS = ["BTC", "ETH", "SOL"]
TOP_N = 15
MIDS_PERIOD = 2.0
BOOK_PERIOD = 5.0
SLOW_PERIOD = 60.0
UNIVERSE_REFRESH = 6 * 3600
HEARTBEAT_PERIOD = 60.0

stop_event = threading.Event()


def now_ms():
    return int(time.time() * 1000)


class RateLimiter:
    """Global adaptive request spacer shared by all polling threads.

    Enforces a minimum interval between requests. A 429 multiplies the
    interval by 1.5 (capped at 8s); each success decays it 3%, and on top
    of that the interval relaxes toward the floor by 1%/second of wall
    time, so a burst of penalties cannot leave the recorder stuck slow.
    Converges to the API's real sustainable rate (~7% 429s at equilibrium).
    """

    FLOOR = 0.35
    CAP = 8.0

    def __init__(self):
        self.lock = threading.Lock()
        self.interval = 0.45
        self.next_ok = 0.0
        self.last_relax = time.time()
        self.n429 = 0  # cumulative 429 count, read by heartbeat

    def _relax(self, now):
        # time-based recovery, called with lock held
        dt = now - self.last_relax
        if dt > 0:
            self.interval = max(self.FLOOR, self.interval * (0.99 ** dt))
            self.last_relax = now

    def acquire(self):
        while not stop_event.is_set():
            with self.lock:
                now = time.time()
                self._relax(now)
                if now >= self.next_ok:
                    self.next_ok = now + self.interval
                    return True
                wait = self.next_ok - now
            stop_event.wait(min(wait, 0.5))
        return False

    def on_429(self):
        with self.lock:
            self.n429 += 1
            self.interval = min(self.CAP, max(self.interval * 1.5, 0.8))
            self.next_ok = max(self.next_ok, time.time() + self.interval)

    def on_success(self):
        with self.lock:
            self._relax(time.time())
            self.interval = max(self.FLOOR, self.interval * 0.97)


limiter = RateLimiter()


class Throttled(Exception):
    pass


def api_post(body, timeout=10):
    """Rate-limited POST. Raises Throttled on 429 (already counted)."""
    if not limiter.acquire():
        raise Throttled("shutting down")
    req = urllib.request.Request(
        API, data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            out = json.loads(r.read())
    except urllib.error.HTTPError as e:
        if e.code == 429:
            limiter.on_429()
            raise Throttled("429")
        raise
    limiter.on_success()
    return out


class Log:
    """Append-only plain-text operational log."""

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
    """Gzip JSONL writer, one file per hour: <stream>_YYYYMMDD_HH.jsonl.gz.

    Uses zlib sync flush after every record so files are readable even if
    the process dies. Tracks compressed bytes via the raw file handle.
    """

    def __init__(self, stream, log):
        self.stream = stream
        self.log = log
        self.lock = threading.Lock()
        self.raw = None
        self.gz = None
        self.cur_hour = None
        self.records = 0
        self.errors = 0
        self.bytes_closed = 0  # compressed bytes in already-closed files

    def _path_for(self, dt):
        day_dir = os.path.join(BASE, dt.strftime("%Y-%m-%d"))
        os.makedirs(day_dir, exist_ok=True)
        return os.path.join(
            day_dir, "%s_%s.jsonl.gz" % (self.stream, dt.strftime("%Y%m%d_%H")))

    def _rotate(self, dt):
        hour_key = dt.strftime("%Y%m%d%H")
        if hour_key == self.cur_hour:
            return
        self._close_handles()
        path = self._path_for(dt)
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

    def write(self, payload, t=None):
        line = json.dumps(
            {"t": t if t is not None else now_ms(), "d": payload},
            separators=(",", ":")) + "\n"
        with self.lock:
            try:
                self._rotate(datetime.now(timezone.utc))
                self.gz.write(line.encode())
                self.gz.flush()  # zlib Z_SYNC_FLUSH -> file stays readable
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


def select_book_coins(log):
    """Top TOP_N live perps by dayNtlVlm, plus the core coins. Never raises."""
    try:
        meta, ctxs = api_post({"type": "metaAndAssetCtxs"})
        rows = []
        for u, c in zip(meta["universe"], ctxs):
            if u.get("isDelisted"):
                continue
            rows.append((float(c.get("dayNtlVlm", 0) or 0), u["name"]))
        rows.sort(reverse=True)
        coins = [n for _, n in rows[:TOP_N]]
        for c in CORE_COINS:
            if c not in coins:
                coins.append(c)
        return coins
    except Exception as e:
        log.write("UNIVERSE-ERROR %r (keeping previous list)" % (e,))
        return None


def poll_once(w, log, tag, body):
    """One rate-limited poll; Throttled is counted silently, all other
    errors are counted and logged. Never raises."""
    try:
        w.write(api_post(body))
    except Throttled:
        w.errors += 1
    except Exception as e:
        w.errors += 1
        log.write("API-ERROR %s %r" % (tag, e))


def mids_loop(w, log):
    while not stop_event.is_set():
        t0 = time.time()
        poll_once(w, log, "allmids", {"type": "allMids"})
        stop_event.wait(max(0.1, MIDS_PERIOD - (time.time() - t0)))


def books_loop(w, log, state):
    """Sequentially cycle through the book coins (the rate limiter provides
    the spacing), aiming for one full pass per BOOK_PERIOD."""
    while not stop_event.is_set():
        t0 = time.time()
        for c in list(state["coins"]):
            if stop_event.is_set():
                break
            poll_once(w, log, "l2book %s" % c, {"type": "l2Book", "coin": c})
        stop_event.wait(max(0.1, BOOK_PERIOD - (time.time() - t0)))


def slow_loop(w_fund, w_ctx, log, state):
    last_universe = time.time()
    while not stop_event.is_set():
        t0 = time.time()
        poll_once(w_fund, log, "fundings", {"type": "predictedFundings"})
        poll_once(w_ctx, log, "assetctxs", {"type": "metaAndAssetCtxs"})
        if time.time() - last_universe > UNIVERSE_REFRESH:
            coins = select_book_coins(log)
            if coins:
                if coins != state["coins"]:
                    log.write("UNIVERSE-UPDATE %s" % ",".join(coins))
                state["coins"] = coins
            last_universe = time.time()
        stop_event.wait(max(1.0, SLOW_PERIOD - (time.time() - t0)))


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
        parts = []
        for w in writers:
            d = w.records - prev_counts[w.stream]
            parts.append("%s=%d" % (w.stream, d))
            prev_counts[w.stream] = w.records
        errs = sum(w.errors for w in writers)
        log.write(
            "HEARTBEAT recs/min %s errors_total=%d http429_total=%d "
            "req_spacing=%.2fs disk_total=%.2fMB rate=%.2fMB/h "
            "(proj %.2fGB/mo)"
            % (" ".join(parts), errs, limiter.n429, limiter.interval,
               total_bytes / 1e6, rate_mb_h, rate_mb_h * 24 * 30 / 1000))
        prev_bytes = total_bytes
        prev_t = t


def main():
    os.makedirs(BASE, exist_ok=True)
    log = Log(os.path.join(BASE, "recorder.log"))
    pid_path = os.path.join(BASE, "recorder.pid")
    with open(pid_path, "w") as f:
        f.write(str(os.getpid()))

    def on_signal(signum, frame):
        stop_event.set()

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)

    coins = None
    while coins is None and not stop_event.is_set():
        coins = select_book_coins(log)
        if coins is None:
            log.write("STARTUP retrying universe selection in 10s")
            stop_event.wait(10)
    if coins is None:
        return
    state = {"coins": coins}
    log.write("START pid=%d coins=%s" % (os.getpid(), ",".join(coins)))

    w_mids = StreamWriter("allmids", log)
    w_book = StreamWriter("l2book", log)
    w_fund = StreamWriter("fundings", log)
    w_ctx = StreamWriter("assetctxs", log)
    writers = [w_mids, w_book, w_fund, w_ctx]

    threads = [
        threading.Thread(target=mids_loop, args=(w_mids, log), daemon=True),
        threading.Thread(target=books_loop, args=(w_book, log, state),
                         daemon=True),
        threading.Thread(target=slow_loop, args=(w_fund, w_ctx, log, state),
                         daemon=True),
        threading.Thread(target=heartbeat_loop, args=(writers, log),
                         daemon=True),
    ]
    for t in threads:
        t.start()
    try:
        while not stop_event.is_set():
            time.sleep(1)
    finally:
        stop_event.set()
        time.sleep(2)  # let loops finish their current write
        for w in writers:
            w.close()
        try:
            os.remove(pid_path)
        except OSError:
            pass
        log.write("STOP pid=%d" % os.getpid())


if __name__ == "__main__":
    main()

#!/usr/bin/env python
"""kc_brti_recorder — forward capture of the CF Benchmarks BRTI settlement feed.

WHY THIS EXISTS
---------------
KXBTC15M settles on the **60-second mean of the CME CF Bitcoin Real Time Index
(BRTI)** over the final minute of each quarter hour.  Every study in this repo so
far has approximated that quantity with an exchange-tape proxy (Bybit/Kraken/
Coinbase/Bitstamp mid), costing findings/k-basis.md a sigma_d = 0.74 bps proxy
error and a ~2% ATM label-noise floor.

Kalshi proxies CF Benchmarks on our own read key:
  * REST  GET /trade-api/v2/cfbenchmarks/values?id=BRTI
          -> a rolling ONE-HOUR window of 1-second BRTI prints (3,600 points).
  * WS    channel `cfbenchmarks_value`, params {"index_ids": ["BRTI", ...]}
          -> ~1 msg/s/index carrying
             msg.data                             raw CF tick (JSON string)
             msg.avg_60s_data                     trailing 60s average
             msg.last_60s_windowed_average_15min  the ACCUMULATING settlement
                                                  average, present only inside
                                                  the final minute before
                                                  :00/:15/:30/:45 -- i.e. the
                                                  exact KXBTC15M settlement
                                                  value as it congeals.

`GET /cfbenchmarks/history/values` 400s (needs a STREAM_HISTORICAL_VALUES
entitlement we do not hold), so this data CANNOT be backfilled beyond the REST
endpoint's one-hour rolling window.  Every unrecorded hour is lost forever.
That is the whole reason this daemon exists.

READ-ONLY BY CONSTRUCTION
-------------------------
The only frames ever written to the socket are {"cmd": "subscribe"} (guarded by
_send_subscribe, which refuses any other cmd) and websocket-level pongs.  REST
goes through research/kalshi_client.KalshiClient, which is GET-only and cannot
attach a body.  No order/cancel/amend code path exists in this file.

OUTPUT
------
data/brti/YYYY-MM-DD/ws_HH.jsonl.gz     every WS frame, one JSON object/line
data/brti/YYYY-MM-DD/rest_HH.jsonl.gz   every REST poll response
data/brti/brti.log                      60s heartbeat (counts, gaps, disk rate)
data/brti/brti.pid                      pid file
data/brti/state.json                    machine-readable last heartbeat

Every line carries "rx" = local receive time (epoch float, time.time()) so that
feed latency is measurable after the fact, plus "rxm" = time.monotonic() for
clock-jump-immune interval math.

Run:  cd /home/user/quant && setsid nohup .venv/bin/python \
        research/kc_brti_recorder.py >> data/brti/brti.out 2>&1 < /dev/null &
Stop: kill $(cat /home/user/quant/data/brti/brti.pid)      # clean SIGTERM

Env knobs (tests only): BRTI_DIR, BRTI_REST_SEC, BRTI_HB_SEC, BRTI_RUN_SEC,
BRTI_IDS.
"""

import base64
import gzip
import json
import os
import signal
import sys
import threading
import time
import urllib.error

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

Q = "/home/user/quant"
BASE = os.environ.get("BRTI_DIR", Q + "/data/brti")
IDS = [s for s in os.environ.get("BRTI_IDS", "BRTI,ETHUSD_RTI").split(",") if s]
REST_SEC = float(os.environ.get("BRTI_REST_SEC", "300"))   # 1h window => 12x redundancy
HB_SEC = float(os.environ.get("BRTI_HB_SEC", "60"))
RUN_SEC = float(os.environ.get("BRTI_RUN_SEC", "0"))       # 0 = forever
FLUSH_SEC = 5.0
REST_SPACING = 1.0                                          # >= 300ms house rule

WS_URL = "wss://api.elections.kalshi.com/trade-api/ws/v2"
WS_PATH = "/trade-api/ws/v2"
UA = "Mozilla/5.0 (compatible; quant-kc-brti-recorder/1.0)"

STOP = threading.Event()


# ------------------------------------------------------------------ logging
_loglock = threading.Lock()


def log(msg):
    line = "%s %s" % (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), msg)
    with _loglock:
        try:
            with open(BASE + "/brti.log", "a") as f:
                f.write(line + "\n")
        except OSError:
            pass
    print(line, flush=True)


# ------------------------------------------------------- hourly gzip writer
class HourlyGz:
    """Append-only gzip JSONL, rotated on the UTC hour.

    Reopening mid-hour appends a fresh gzip *member*; gzip/pandas/zcat all read
    concatenated members transparently, so a restart never orphans an hour.
    """

    def __init__(self, base, prefix):
        self.base, self.prefix = base, prefix
        self.key = None
        self.fh = None
        self.path = None
        self.lines = 0
        self.raw_bytes = 0
        self.lock = threading.Lock()

    def _target(self, t):
        g = time.gmtime(t)
        d = time.strftime("%Y-%m-%d", g)
        h = time.strftime("%H", g)
        return os.path.join(self.base, d), "%s_%s.jsonl.gz" % (self.prefix, h), d + h

    def write(self, obj, t=None):
        t = time.time() if t is None else t
        dd, fn, key = self._target(t)
        line = json.dumps(obj, separators=(",", ":")) + "\n"
        with self.lock:
            if key != self.key:
                self._close_locked()
                os.makedirs(dd, exist_ok=True)
                self.path = os.path.join(dd, fn)
                self.fh = gzip.open(self.path, "at", compresslevel=6)
                self.key = key
            self.fh.write(line)
            self.lines += 1
            self.raw_bytes += len(line)

    def flush(self):
        with self.lock:
            if self.fh is not None:
                try:
                    self.fh.flush()
                except (OSError, ValueError):
                    pass

    def _close_locked(self):
        if self.fh is not None:
            try:
                self.fh.close()
            except (OSError, ValueError):
                pass
        self.fh = None

    def close(self):
        with self.lock:
            self._close_locked()


WS_W = HourlyGz(BASE, "ws")
REST_W = HourlyGz(BASE, "rest")


# ------------------------------------------------------------------- stats
class Stats:
    def __init__(self):
        self.lock = threading.Lock()
        self.ws_msgs = 0
        self.ws_by_id = {}
        self.ws_other = {}
        self.seq_gaps = 0
        self.sec_gaps = 0          # missing 1-second BRTI prints (per index)
        self.sec_gap_secs = 0      # total seconds missing
        self.settle_msgs = 0       # msgs carrying last_60s_windowed_average_15min
        self.reconnects = 0
        self.ws_errors = 0
        self.rest_polls = 0
        self.rest_errors = 0
        self.rest_points = 0
        self.last_value = {}
        self.last_rx = 0.0
        self.t0 = time.time()

    def snap_and_reset(self):
        with self.lock:
            s = dict(ws_msgs=self.ws_msgs, ws_by_id=dict(self.ws_by_id),
                     ws_other=dict(self.ws_other), seq_gaps=self.seq_gaps,
                     sec_gaps=self.sec_gaps, sec_gap_secs=self.sec_gap_secs,
                     settle_msgs=self.settle_msgs, reconnects=self.reconnects,
                     ws_errors=self.ws_errors, rest_polls=self.rest_polls,
                     rest_errors=self.rest_errors, rest_points=self.rest_points,
                     last_value=dict(self.last_value), last_rx=self.last_rx)
            self.ws_msgs = 0
            self.ws_by_id = {}
            self.ws_other = {}
            self.seq_gaps = 0
            self.sec_gaps = 0
            self.sec_gap_secs = 0
            self.settle_msgs = 0
            self.reconnects = 0
            self.ws_errors = 0
            self.rest_polls = 0
            self.rest_errors = 0
            self.rest_points = 0
            return s


ST = Stats()


# ---------------------------------------------------------------- ws stream
def _signer():
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    kid = None
    for ln in open(Q + "/.secrets/kalshi.env"):
        ln = ln.strip()
        if ln.startswith("KALSHI_API_KEY_ID="):
            kid = ln.split("=", 1)[1].strip()
    if not kid:
        raise RuntimeError("KALSHI_API_KEY_ID not found")
    with open(Q + "/.secrets/kalshi_private_key.pem", "rb") as f:
        key = serialization.load_pem_private_key(f.read(), password=None)

    def sign(ts_ms, method, path):
        sig = key.sign(("%d%s%s" % (ts_ms, method, path)).encode(),
                       padding.PSS(mgf=padding.MGF1(hashes.SHA256()),
                                   salt_length=padding.PSS.DIGEST_LENGTH),
                       hashes.SHA256())
        return base64.b64encode(sig).decode()
    return kid, sign


def _send_subscribe(conn, frame):
    """The ONLY writer to the socket. Refuses anything that is not a subscribe."""
    if frame.get("cmd") != "subscribe":
        raise RuntimeError("read-only recorder: refusing cmd=%r" % frame.get("cmd"))
    conn.send(json.dumps(frame))


def ws_loop():
    """One connection attempt per iteration; reconnects with capped backoff.

    Isolated from the REST poller and the heartbeat: any exception here is
    logged and retried, never propagated.
    """
    import websockets.sync.client as wsc
    kid, sign = _signer()
    backoff = 1.0
    while not STOP.is_set():
        conn = None
        # per-connection gap state (seq restarts at 1 on every new subscription)
        last_seq = None
        last_sec = {}
        try:
            ts = int(time.time() * 1000)
            hdrs = {"KALSHI-ACCESS-KEY": kid,
                    "KALSHI-ACCESS-TIMESTAMP": str(ts),
                    "KALSHI-ACCESS-SIGNATURE": sign(ts, "GET", WS_PATH),
                    "User-Agent": UA}
            conn = wsc.connect(WS_URL, additional_headers=hdrs, open_timeout=20,
                               max_size=None, compression=None)
            _send_subscribe(conn, {"id": 1, "cmd": "subscribe",
                                   "params": {"channels": ["cfbenchmarks_value"],
                                              "index_ids": IDS}})
            log("WS connected ids=%s" % ",".join(IDS))
            backoff = 1.0
            while not STOP.is_set():
                try:
                    raw = conn.recv(timeout=1.0)
                except TimeoutError:
                    continue
                rx, rxm = time.time(), time.monotonic()
                try:
                    m = json.loads(raw)
                except ValueError:
                    with ST.lock:
                        ST.ws_errors += 1
                    log("WS unparseable frame: %r" % (raw[:200],))
                    continue
                rec = {"rx": rx, "rxm": rxm, "src": "ws", "m": m}
                ty = m.get("type")

                if ty == "cfbenchmarks_value":
                    msg = m.get("msg", {})
                    iid = msg.get("index_id")
                    seq = m.get("seq")
                    # --- seq gap (monotonic across the whole sid) ---
                    if isinstance(seq, int):
                        if last_seq is not None and seq != last_seq + 1:
                            rec["seq_gap"] = [last_seq, seq]
                            with ST.lock:
                                ST.seq_gaps += 1
                            log("GAP seq %d -> %d (%d missing)"
                                % (last_seq, seq, seq - last_seq - 1))
                        last_seq = seq
                    # --- data-second gap (the metric that matters) ---
                    val, tsec = None, None
                    d = msg.get("data")
                    if isinstance(d, str):
                        try:
                            d = json.loads(d)
                        except ValueError:
                            d = None
                    if isinstance(d, dict):
                        val = d.get("value")
                        tsec = d.get("time")
                    if isinstance(tsec, (int, float)) and iid:
                        cur = int(tsec) // 1000
                        prev = last_sec.get(iid)
                        if prev is not None and cur > prev + 1:
                            miss = cur - prev - 1
                            rec["sec_gap"] = [prev, cur]
                            with ST.lock:
                                ST.sec_gaps += 1
                                ST.sec_gap_secs += miss
                            log("GAP %s prints %ds missing (%d -> %d)"
                                % (iid, miss, prev, cur))
                        if prev is None or cur > prev:
                            last_sec[iid] = cur
                    has_settle = msg.get("last_60s_windowed_average_15min") is not None
                    with ST.lock:
                        ST.ws_msgs += 1
                        ST.ws_by_id[iid] = ST.ws_by_id.get(iid, 0) + 1
                        if has_settle:
                            ST.settle_msgs += 1
                        if val is not None and iid:
                            ST.last_value[iid] = val
                        ST.last_rx = rx
                else:
                    with ST.lock:
                        ST.ws_other[ty] = ST.ws_other.get(ty, 0) + 1
                        ST.ws_msgs += 1
                        ST.last_rx = rx
                    if ty == "error":
                        log("WS error frame: %s" % json.dumps(m)[:400])

                WS_W.write(rec, rx)
        except Exception as e:                      # noqa: BLE001 - isolation
            if not STOP.is_set():
                with ST.lock:
                    ST.ws_errors += 1
                log("WS loop error %r" % (e,))
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:                   # noqa: BLE001
                    pass
        if STOP.is_set():
            break
        with ST.lock:
            ST.reconnects += 1
        log("WS reconnect in %.1fs" % backoff)
        STOP.wait(backoff)
        backoff = min(backoff * 2.0, 60.0)
    log("WS loop exit")


# -------------------------------------------------------------- rest poller
def rest_loop():
    """Fallback + cross-check.

    /cfbenchmarks/values returns a rolling ONE-HOUR window of 1s prints, so a
    poll every REST_SEC=300s gives 12x overlap and fully backfills any WS
    outage shorter than ~55 minutes.  Cost: 24 requests/hour.
    """
    from kalshi_client import KalshiClient
    try:
        c = KalshiClient()
    except Exception as e:                          # noqa: BLE001
        log("REST client init failed %r -- poller disabled" % (e,))
        return
    while not STOP.is_set():
        for iid in IDS:
            if STOP.is_set():
                break
            try:
                t_req = time.time()
                r = c.get("/cfbenchmarks/values", {"id": iid}, timeout=25)
                rx = time.time()
                p = r.get("data", {}).get("payload", []) or []
                REST_W.write({"rx": rx, "rxm": time.monotonic(), "src": "rest",
                              "id": iid, "req_ts": t_req, "rtt": rx - t_req,
                              "n": len(p), "r": r}, rx)
                with ST.lock:
                    ST.rest_polls += 1
                    ST.rest_points += len(p)
            except urllib.error.HTTPError as e:
                with ST.lock:
                    ST.rest_errors += 1
                if e.code == 429:
                    log("REST 429 on %s -- backing off 30s" % iid)
                    STOP.wait(30.0)
                else:
                    log("REST HTTP %s on %s" % (e.code, iid))
            except Exception as e:                  # noqa: BLE001
                with ST.lock:
                    ST.rest_errors += 1
                log("REST error on %s: %r" % (iid, e))
            STOP.wait(REST_SPACING)
        STOP.wait(REST_SEC)
    log("REST loop exit")


# ---------------------------------------------------------------- heartbeat
def hb_loop():
    prev_bytes = _disk_bytes()
    prev_t = time.time()
    while not STOP.is_set():
        STOP.wait(HB_SEC)
        if STOP.is_set():
            break
        try:
            WS_W.flush()
            REST_W.flush()
            s = ST.snap_and_reset()
            now = time.time()
            nb = _disk_bytes()
            dt = max(now - prev_t, 1e-9)
            rate = (nb - prev_bytes) / dt
            prev_bytes, prev_t = nb, now
            ids = " ".join("%s=%d" % (k, v) for k, v in sorted(s["ws_by_id"].items())
                           if k)
            vals = " ".join("%s@%s" % (k, v) for k, v in sorted(s["last_value"].items()))
            age = now - s["last_rx"] if s["last_rx"] else -1
            log("HB ws=%d [%s] settle=%d seq_gaps=%d sec_gaps=%d(%ds) "
                "reconn=%d ws_err=%d rest=%d/%dpts err=%d disk=%.1fMB "
                "rate=%.0fB/s last_rx=%.1fs %s%s"
                % (s["ws_msgs"], ids, s["settle_msgs"], s["seq_gaps"],
                   s["sec_gaps"], s["sec_gap_secs"], s["reconnects"],
                   s["ws_errors"], s["rest_polls"], s["rest_points"],
                   s["rest_errors"], nb / 1e6, rate, age, vals,
                   (" other=%s" % s["ws_other"]) if s["ws_other"] else ""))
            try:
                with open(BASE + "/state.json", "w") as f:
                    json.dump({"ts": now, "utc": time.strftime(
                        "%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
                        "window": HB_SEC, "disk_bytes": nb,
                        "disk_rate_bps": rate, "last_rx_age_s": age,
                        "ws_path": WS_W.path, "rest_path": REST_W.path, **s}, f)
            except OSError:
                pass
        except Exception as e:                      # noqa: BLE001
            log("HB error %r" % (e,))
    log("HB loop exit")


def _disk_bytes():
    n = 0
    for root, _d, files in os.walk(BASE):
        for fn in files:
            try:
                n += os.stat(os.path.join(root, fn)).st_size
            except OSError:
                pass
    return n


# --------------------------------------------------------------------- main
def main():
    os.makedirs(BASE, exist_ok=True)
    pidf = BASE + "/brti.pid"
    try:
        old = int(open(pidf).read().strip())
        os.kill(old, 0)
        print("kc_brti_recorder already running (pid %d)" % old)
        sys.exit(1)
    except (OSError, ValueError):
        pass
    with open(pidf, "w") as f:
        f.write(str(os.getpid()))

    def _stop(signum, _frame):
        log("SIGNAL %d -- draining" % signum)
        STOP.set()
    for sg in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sg, _stop)

    log("START pid=%d ids=%s rest_every=%.0fs hb=%.0fs out=%s"
        % (os.getpid(), ",".join(IDS), REST_SEC, HB_SEC, BASE))

    threads = [threading.Thread(target=ws_loop, name="ws", daemon=True),
               threading.Thread(target=rest_loop, name="rest", daemon=True),
               threading.Thread(target=hb_loop, name="hb", daemon=True)]
    for t in threads:
        t.start()

    t_end = time.time() + RUN_SEC if RUN_SEC else None
    try:
        while not STOP.is_set():
            if t_end and time.time() >= t_end:
                log("RUN_SEC reached")
                STOP.set()
                break
            # supervise: a dead thread means a bug, not a network blip
            for t in threads:
                if not t.is_alive():
                    log("THREAD %s died -- continuing without it" % t.name)
                    threads.remove(t)
                    break
            STOP.wait(1.0)
    except KeyboardInterrupt:
        STOP.set()

    for t in threads:
        t.join(timeout=8.0)
    WS_W.flush()
    REST_W.flush()
    WS_W.close()
    REST_W.close()
    try:
        os.remove(pidf)
    except OSError:
        pass
    log("STOP clean (ws lines=%d rest lines=%d)" % (WS_W.lines, REST_W.lines))


if __name__ == "__main__":
    main()

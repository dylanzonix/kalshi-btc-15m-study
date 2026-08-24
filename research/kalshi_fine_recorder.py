#!/usr/bin/env python
"""Fine-grained KXBTC15M orderbook recorder + live shadow-queue simulator
(study: kalshi-fine-rec — THE deployment gate of findings/kalshi-flb-maker.md).

What it does, every cycle:
  - full orderbook of the ACTIVE KXBTC15M market (earliest close_time), every
    5s while >4 min to close (the 11-17c ladder's active window), 10s
    otherwise; the NEXT market's book every 30s; market listing every 60s;
  - the active market's trade tape (/markets/trades, min_ts + trade_id dedupe)
    every cycle;
  - feeds book + tape into research/shadow_ladder.py: virtual resting asks at
    11-17c both sides (S=250 and S=1000 in parallel), measured queue position
    (ahead-of-us = displayed depth at placement, tightened by later snapshots,
    decremented by prints at our level, full fill on any cross-through),
    cancel at T-4min, mark to settlement;
  - at each 15-min rotation the finished market goes to a settlement queue
    (polled ~30s until the API reports result yes/no); settled markets append
    to data/kalshi-fine/shadow_pnl.jsonl and rebuild
    data/kalshi-fine/SHADOW_STATUS.md.

Only markets observed from >=14 min to close are shadowed (clean full-window
sample); the recorder itself records every market regardless.

Output: gzip JSONL per stream per hour under data/kalshi-fine/YYYY-MM-DD/
(streams: book, trades, mkts), sync-flushed (readable mid-write via
zlib.decompressobj(47)). Heartbeat every 60s to data/kalshi-fine/
kalshi_fine.log; PID file kalshi_fine.pid; pending settlements persisted to
state.json (crash-safe: settlement survives a restart; an in-flight market's
shadow is abandoned on crash — logged, never counted).

Pacing: adaptive Pacer per findings/snapshot-recorder.md, floor 0.30s
(recorder2 already consumes most of the ~0.2s-flat Kalshi budget on this IP;
this daemon adds ~0.5 req/s average and backs off on any 429).

Launch:
  cd /home/user/quant && nohup .venv/bin/python research/kalshi_fine_recorder.py \
      >> data/kalshi-fine/kalshi_fine.out 2>&1 &
Stop:
  kill $(cat /home/user/quant/data/kalshi-fine/kalshi_fine.pid)

Research/simulation only: no account, no orders — every order is virtual.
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

import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from shadow_ladder import (ShadowMarket, settle_record, parse_iso,  # noqa: E402
                           S_LIST, TAU_STOP_S, SIDES)

Q = "/home/user/quant"
BASE = Q + "/data/kalshi-fine"
KALSHI = "https://api.elections.kalshi.com/trade-api/v2"
SERIES = "KXBTC15M"
UA = "Mozilla/5.0 (compatible; kalshi-fine-recorder/1.0)"

FAST_S, SLOW_S = 5.0, 10.0        # book cadence inside / outside ladder window
NEXT_EVERY = 30.0                 # next market's book
DISCOVER_EVERY = 60.0             # market listing refresh
SETTLE_EVERY = 30.0
HEARTBEAT_EVERY = 60.0
MIN_FULL_TTE = 840.0              # shadow only markets seen >=14min to close
MAX_TRADE_PAGES = 3               # per cycle

STUDY_WIN_FILLED = 0.104          # kalshi-flb-maker fill-weighted win, 5-9m band

stop_event = threading.Event()


def utcnow():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Pacer:
    """Adaptive min-spacing gate (pattern from findings/snapshot-recorder.md):
    429 grows spacing 1.3x (cap), success decays toward the floor."""

    def __init__(self, interval=0.30, cap=1.5):
        self.floor, self.cap, self.interval = interval, cap, interval
        self.lock = threading.Lock()
        self.next_ok, self.n429 = 0.0, 0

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


pacer = Pacer()


def get_json(url, timeout=20, retries=1):
    for attempt in range(retries + 1):
        if not pacer.acquire():
            raise RuntimeError("shutting down")
        req = urllib.request.Request(url, headers={"User-Agent": UA,
                                                   "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                out = json.loads(r.read())
        except urllib.error.HTTPError as e:
            pacer.on_429() if e.code == 429 else None
            if e.code == 429 and attempt < retries:
                continue
            raise
        pacer.on_success()
        return out


class Log:
    def __init__(self, path):
        self.path, self.lock = path, threading.Lock()

    def write(self, msg):
        line = "%s %s\n" % (utcnow(), msg)
        with self.lock:
            try:
                with open(self.path, "a") as f:
                    f.write(line)
            except OSError:
                pass


class StreamWriter:
    """Gzip JSONL, one file per stream per hour, sync-flushed per record
    (same pattern as research/snapshot_recorder.py)."""

    def __init__(self, stream, log):
        self.stream, self.log = stream, log
        self.lock = threading.Lock()
        self.raw = self.gz = self.cur_hour = None
        self.records = self.errors = self.bytes_closed = 0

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
                self.errors += 1
                self.log.write("WRITE-ERROR %s: %r" % (self.stream, e))
                self._close_handles()
                self.cur_hour = None

    def compressed_bytes(self):
        with self.lock:
            ob = 0
            if self.raw is not None:
                try:
                    ob = self.raw.tell()
                except OSError:
                    pass
            return self.bytes_closed + ob

    def close(self):
        with self.lock:
            self._close_handles()


# ------------------------------------------------------------- persistence --

def load_state():
    try:
        return json.load(open(BASE + "/state.json"))
    except (OSError, ValueError):
        return {"pending": []}


def save_state(state):
    tmp = BASE + "/state.json.tmp"
    with open(tmp, "w") as f:
        json.dump(state, f)
    os.replace(tmp, BASE + "/state.json")


def append_pnl(rec):
    with open(BASE + "/shadow_pnl.jsonl", "a") as f:
        f.write(json.dumps(rec, separators=(",", ":")) + "\n")


def build_status():
    """Rebuild SHADOW_STATUS.md from the full shadow_pnl.jsonl."""
    recs = []
    try:
        for ln in open(BASE + "/shadow_pnl.jsonl"):
            try:
                recs.append(json.loads(ln))
            except ValueError:
                pass
    except OSError:
        pass
    by_tk = {}                        # dedupe (crash between append+save)
    for r in recs:
        by_tk[r.get("ticker")] = r
    recs = list(by_tk.values())
    settled = [r for r in recs if r.get("status") == "settled"]
    lines = ["# SHADOW_STATUS — KXBTC15M virtual maker ladder "
             "(study kalshi-fine-rec)", "",
             "Updated: %s | policy: asks 11-17c both sides, activate on print "
             "< p-1c, cancel T-4min, cross-through fills in full, maker fee 0."
             % utcnow(),
             "Benchmark: kalshi-flb-maker fill-weighted win 10.4% (5-9m band; "
             "10.4-11.2% across the 4-15m window), sim EV ~+2.4-2.6c/ct.", ""]
    lines.append("Markets shadowed (settled): **%d** | records total: %d "
                 "(void/abandoned: %d)"
                 % (len(settled), len(recs), len(recs) - len(settled)))
    lines.append("")
    lines.append("| S/level | contracts filled | of which cross | fill win rate "
                 "| P&L (c) | P&L ($) | $/market |")
    lines.append("|---|---|---|---|---|---|---|")
    for S in S_LIST:
        k = str(S)
        f = sum(r["fills"][k] for r in settled)
        w = sum(r["fill_wins"][k] for r in settled)
        x = sum(r["fill_cross"][k] for r in settled)
        pnl = sum(r["pnl_c"][k] for r in settled)
        wr = (w / f) if f > 0 else float("nan")
        lines.append("| %d | %.0f | %.0f | %s | %+.0f | %+.2f | %+.2f |"
                     % (S, f, x,
                        ("%.1f%%" % (100 * wr)) if f > 0 else "n/a",
                        pnl, pnl / 100,
                        (pnl / 100 / len(settled)) if settled else 0.0))
    lines += ["", "Last 12 markets:", "",
              "| ticker | result | fills S=1000 | pnl_c S=250 | pnl_c S=1000 |",
              "|---|---|---|---|---|"]
    for r in settled[-12:]:
        lines.append("| %s | %s | %.0f | %+.0f | %+.0f |"
                     % (r["ticker"], r.get("result"), r["fills"]["1000"],
                        r["pnl_c"]["250"], r["pnl_c"]["1000"]))
    lines += ["", "Notes: fill win rate = filled-contract-weighted share where "
              "the sold side settled YES (lower is better; study benchmark "
              "10.4%). P&L = sum of fills x (p - 100*win) cents, no fees. "
              "Queue = measured (depth-ahead at placement, tightened by book, "
              "decremented by tape prints; full fill on cross-through). "
              "Only markets observed from >=14 min to close are shadowed.", ""]
    tmp = BASE + "/SHADOW_STATUS.md.tmp"
    with open(tmp, "w") as f:
        f.write("\n".join(lines))
    os.replace(tmp, BASE + "/SHADOW_STATUS.md")


# ------------------------------------------------------------------ daemon --

class Daemon:
    def __init__(self):
        self.log = Log(BASE + "/kalshi_fine.log")
        self.w_book = StreamWriter("book", self.log)
        self.w_trades = StreamWriter("trades", self.log)
        self.w_mkts = StreamWriter("mkts", self.log)
        self.writers = [self.w_book, self.w_trades, self.w_mkts]
        self.api_errors = 0
        self.active = None            # market dict from listing
        self.active_close = 0.0
        self.next_tk = None
        self.shadow = None
        self.seen_ids = set()
        self.last_trade_ts = 0.0
        self.n_new_trades_min = 0
        self.state = load_state()
        self.last = {"next": 0.0, "disc": 0.0, "settle": 0.0, "hb": 0.0}
        self.mkts_done = 0

    # ---- API helpers -----------------------------------------------------
    def discover(self):
        d = get_json("%s/markets?series_ticker=%s&status=open&limit=100"
                     % (KALSHI, SERIES))
        ms = [m for m in d.get("markets", []) if m.get("status") == "active"]
        ms.sort(key=lambda m: m.get("close_time", ""))
        now = time.time()
        ms = [m for m in ms if parse_iso(m["close_time"]) > now]
        self.w_mkts.write(ms, kind="markets")
        return ms

    def fetch_book(self, tk, role):
        d = get_json("%s/markets/%s/orderbook" % (KALSHI, tk))
        self.w_book.write(d, kind="ob", ticker=tk, role=role)
        return d

    def fetch_trades(self, tk):
        """New prints since last poll, returned chronological."""
        min_ts = max(0, int(self.last_trade_ts) - 1)
        new, cursor = [], ""
        for _ in range(MAX_TRADE_PAGES):
            url = "%s/markets/trades?ticker=%s&limit=1000&min_ts=%d" \
                  % (KALSHI, tk, min_ts)
            if cursor:
                url += "&cursor=" + urllib.parse.quote(cursor)
            d = get_json(url)
            ts = d.get("trades", [])
            page_new = [t for t in ts if t["trade_id"] not in self.seen_ids]
            new.extend(page_new)
            cursor = d.get("cursor") or ""
            # stop once we hit already-seen trades or run out
            if not cursor or not ts or len(page_new) < len(ts):
                break
        new.reverse()                 # API is newest-first
        for t in new:
            self.seen_ids.add(t["trade_id"])
        if new:
            self.w_trades.write(new, kind="trades", ticker=tk)
            self.last_trade_ts = max(self.last_trade_ts,
                                     parse_iso(new[-1]["created_time"]))
            self.n_new_trades_min += len(new)
        return new

    # ---- rotation / settlement ------------------------------------------
    def rotate(self):
        now = time.time()
        if self.shadow is not None:
            self.shadow.cancel_all(now)   # no-op if already cancelled at T-4
            pend = self.shadow.to_pending_dict()
            self.state["pending"].append(pend)
            save_state(self.state)
            self.log.write("ROTATE %s -> pending settlement (trades=%d "
                           "fills1000=%.1f)" % (self.shadow.ticker,
                                                self.shadow.n_trades,
                                                self.shadow.tot_filled(1000)))
            self.shadow = None
        self.active = None
        ms = self.discover()
        if not ms:
            raise RuntimeError("no active %s market in listing" % SERIES)
        self.active = ms[0]
        self.active_close = parse_iso(ms[0]["close_time"])
        self.next_tk = ms[1]["ticker"] if len(ms) > 1 else None
        self.seen_ids = set()
        self.last_trade_ts = now - 30      # small back-look at market start
        tte = self.active_close - now
        if tte >= MIN_FULL_TTE:
            self.shadow = ShadowMarket(self.active["ticker"],
                                       self.active_close, now)
            self.log.write("SHADOW-START %s close=%s tte=%.0fs"
                           % (self.active["ticker"],
                              self.active["close_time"], tte))
        else:
            self.log.write("SKIP-PARTIAL %s tte=%.0fs (<%.0fs) — recording "
                           "only" % (self.active["ticker"], tte, MIN_FULL_TTE))

    def settle_pass(self):
        done = []
        for pend in self.state["pending"]:
            if time.time() - pend["close_ts"] < 10:
                continue
            try:
                d = get_json("%s/markets/%s" % (KALSHI, pend["ticker"]))
                res = (d.get("market") or {}).get("result", "")
            except Exception as e:
                self.api_errors += 1
                self.log.write("API-ERROR settle %s %r" % (pend["ticker"], e))
                continue
            if res in SIDES or (res and time.time() - pend["close_ts"] > 1800):
                rec = settle_record(pend, res, time.time())
                append_pnl(rec)
                done.append(pend)
                self.mkts_done += 1
                self.log.write("SETTLED %s result=%s fills1000=%.1f "
                               "pnl_c=%s" % (pend["ticker"], res,
                                             rec["fills"]["1000"],
                                             rec["pnl_c"]))
            elif time.time() - pend["close_ts"] > 3600:
                rec = dict(pend, status="abandoned", result="",
                           settle_ts=time.time(),
                           pnl_c={str(S): 0.0 for S in S_LIST},
                           fills={str(S): 0.0 for S in S_LIST},
                           fill_wins={str(S): 0.0 for S in S_LIST},
                           fill_cross={str(S): 0.0 for S in S_LIST})
                append_pnl(rec)
                done.append(pend)
                self.log.write("ABANDON-SETTLE %s (no result after 1h)"
                               % pend["ticker"])
        if done:
            self.state["pending"] = [p for p in self.state["pending"]
                                     if p not in done]
            save_state(self.state)
            build_status()

    # ---- heartbeat -------------------------------------------------------
    def heartbeat(self):
        disk = sum(w.compressed_bytes() for w in self.writers)
        sh = "none"
        if self.shadow is not None:
            sh = ("%s tte=%.0fs resting=%d filled1000=%.1f trades=%d"
                  % (self.shadow.ticker, self.active_close - time.time(),
                     self.shadow.n_resting(), self.shadow.tot_filled(1000),
                     self.shadow.n_trades))
        self.log.write(
            "HEARTBEAT recs/min book=%d trades_recs=%d new_trades=%d mkts=%d "
            "| shadow %s | pending=%d settled_cum=%d | api_errs=%d 429=%d "
            "spacing=%.2fs | disk=%.2fMB"
            % (self.hb_delta(self.w_book), self.hb_delta(self.w_trades),
               self.n_new_trades_min, self.hb_delta(self.w_mkts), sh,
               len(self.state["pending"]), self.mkts_done, self.api_errors,
               pacer.n429, pacer.interval, disk / 1e6))
        self.n_new_trades_min = 0

    def hb_delta(self, w):
        prev = getattr(w, "_hb_prev", 0)
        w._hb_prev = w.records
        return w.records - prev

    # ---- main loop -------------------------------------------------------
    def run(self):
        self.log.write("START pid=%d series=%s levels=11-17c S=%s tau_stop=%ds"
                       % (os.getpid(), SERIES, list(S_LIST), TAU_STOP_S))
        build_status()
        while not stop_event.is_set():
            t0 = time.time()
            try:
                self.cycle()
            except Exception as e:
                # transient: keep the active market + shadow, retry next cycle
                # (rotation happens only when active_close passes)
                self.api_errors += 1
                self.log.write("CYCLE-ERROR %r" % e)
            tte = self.active_close - time.time() if self.active else 0
            cadence = FAST_S if tte > TAU_STOP_S else SLOW_S
            stop_event.wait(max(0.5, cadence - (time.time() - t0)))

    def cycle(self):
        now = time.time()
        if self.active is None or now >= self.active_close:
            self.rotate()
            now = time.time()
        tk = self.active["ticker"]
        tte = self.active_close - now

        # shadow cancel at T-4min
        if self.shadow is not None and tte <= TAU_STOP_S and \
                not self.shadow.cancelled:
            self.shadow.cancel_all(now)
            self.log.write("CANCEL-T4 %s tte=%.0fs filled1000=%.1f"
                           % (tk, tte, self.shadow.tot_filled(1000)))

        # active book
        ob = self.fetch_book(tk, "active")
        if self.shadow is not None:
            self.shadow.on_book(ob)

        # tape
        for t in self.fetch_trades(tk):
            if self.shadow is not None:
                self.shadow.on_trade(parse_iso(t["created_time"]),
                                     int(round(float(t["yes_price_dollars"])
                                               * 1000)),
                                     float(t["count_fp"]),
                                     t["taker_side"] == "yes")

        # next market's book
        if self.next_tk and now - self.last["next"] >= NEXT_EVERY:
            self.last["next"] = now
            try:
                self.fetch_book(self.next_tk, "next")
            except Exception as e:
                self.api_errors += 1
                self.log.write("API-ERROR next-book %r" % e)

        # listing refresh (also picks up early close-time changes)
        if now - self.last["disc"] >= DISCOVER_EVERY:
            self.last["disc"] = now
            try:
                ms = self.discover()
                cur = [m for m in ms if m["ticker"] == tk]
                if cur:
                    self.active = cur[0]
                    self.active_close = parse_iso(cur[0]["close_time"])
                others = [m for m in ms if m["ticker"] != tk]
                self.next_tk = others[0]["ticker"] if others else None
            except Exception as e:
                self.api_errors += 1
                self.log.write("API-ERROR discover %r" % e)

        # settlements
        if self.state["pending"] and now - self.last["settle"] >= SETTLE_EVERY:
            self.last["settle"] = now
            self.settle_pass()

        # heartbeat
        if now - self.last["hb"] >= HEARTBEAT_EVERY:
            self.last["hb"] = now
            self.heartbeat()


def main():
    os.makedirs(BASE, exist_ok=True)
    pid_path = BASE + "/kalshi_fine.pid"
    try:
        old = int(open(pid_path).read().strip())
        os.kill(old, 0)
        print("already running (pid %d)" % old)
        sys.exit(1)
    except (OSError, ValueError):
        pass
    with open(pid_path, "w") as f:
        f.write(str(os.getpid()))
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop_event.set())
    d = Daemon()
    try:
        d.run()
    finally:
        stop_event.set()
        if d.shadow is not None:
            d.log.write("STOP-ABANDON in-flight %s (not counted)"
                        % d.shadow.ticker)
        for w in d.writers:
            w.close()
        try:
            os.remove(pid_path)
        except OSError:
            pass
        d.log.write("STOP pid=%d" % os.getpid())


if __name__ == "__main__":
    main()

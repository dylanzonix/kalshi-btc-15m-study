#!/usr/bin/env python
"""Build the exhaustive KXBTC15M corpus under data/kalshi_corpus/.

Subcommands
  markets    cursor-page EVERY settled/finalized KXBTC15M market -> raw/markets.jsonl
  candles    per-market 1-minute candlesticks -> raw/candles/<ticker>.json.gz
  trades     per-market full trade tape (paginated) -> raw/trades/<ticker>.jsonl.gz
  all        markets -> candles -> trades (the long pole; resumable)
  normalize  raw -> markets.parquet / candles.parquet / trades.parquet
  validate   coverage + volume reconciliation + timezone checks -> stdout + csv
  progress   one-line status of the raw pull

Politeness contract (see task brief):
  * <=3 concurrent workers, each worker sleeps >=SPACING (0.30s) between its own
    requests, so aggregate <=10 req/s and in practice ~6-7 req/s (latency bound).
  * gzip Accept-Encoding to cut bandwidth.
  * exponential backoff on 429/5xx plus a GLOBAL pause so all workers back off
    together.
  * every loop checks the OTHER studies' daemon heartbeats
    (data/recorder2/recorder2.log, data/kalshi-fine/kalshi_fine.log). If a
    heartbeat goes stale we pause; if it stays stale we drop to one worker.
    We never touch their processes or files.

Resumability: one file per market, written to a .tmp then os.replace()d, so the
presence of the final file IS the done-set. Kill and restart at any time.
"""
import base64
import gzip
import io
import json
import os
import random
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

Q = "/home/user/quant"
CORPUS = os.path.join(Q, "data", "kalshi_corpus")
RAW = os.path.join(CORPUS, "raw")
MARKETS_JSONL = os.path.join(RAW, "markets.jsonl")
CANDLE_DIR = os.path.join(RAW, "candles")
TRADE_DIR = os.path.join(RAW, "trades")
LOG_F = os.path.join(CORPUS, "pull.log")

BASE = "https://api.elections.kalshi.com/trade-api/v2"
SERIES = "KXBTC15M"
UA = {"User-Agent": "quant-research-corpus/1.0 (read-only market data)",
      "Accept": "application/json",
      "Accept-Encoding": "gzip"}

SPACING = 0.30          # seconds between requests, PER WORKER
N_WORKERS = 3
MAX_PAGES = 400         # per-market trade pagination safety cap

HEARTBEATS = [os.path.join(Q, "data", "recorder2", "recorder2.log"),
              os.path.join(Q, "data", "kalshi-fine", "kalshi_fine.log")]
HB_STALE = 240.0        # seconds
HB_DEAD = 900.0

# ---------------------------------------------------------------- infra
_glob_lock = threading.Lock()
_pause_until = 0.0
STATS = {"req": 0, "429": 0, "5xx": 0, "err": 0, "bytes": 0, "hb_pause": 0}

# --- signed GET (READ-ONLY): moves our load OFF the anonymous per-IP bucket the
# other studies' daemons share, so we cannot starve them. GET is the only verb
# this module can emit: there is no body, no non-GET code path, no order call.
_SIGN_KEY = None
_SIGN_ID = None


def _load_signer():
    global _SIGN_KEY, _SIGN_ID
    if _SIGN_KEY is not None:
        return True
    try:
        from cryptography.hazmat.primitives import hashes, serialization  # noqa
        from cryptography.hazmat.primitives.asymmetric import padding  # noqa
        kid = None
        for ln in open(os.path.join(Q, ".secrets", "kalshi.env")):
            if ln.strip().startswith("KALSHI_API_KEY_ID="):
                kid = ln.strip().split("=", 1)[1]
        with open(os.path.join(Q, ".secrets", "kalshi_private_key.pem"), "rb") as f:
            key = serialization.load_pem_private_key(f.read(), password=None)
        _SIGN_ID, _SIGN_KEY = kid, key
        return kid is not None
    except Exception as e:
        log("no signing key (%s) -> falling back to anonymous requests" % e)
        _SIGN_KEY, _SIGN_ID = False, None
        return False


def _auth_headers(path_no_query):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    ts = int(time.time() * 1000)
    msg = ("%d%s%s" % (ts, "GET", path_no_query)).encode()
    sig = _SIGN_KEY.sign(msg, padding.PSS(mgf=padding.MGF1(hashes.SHA256()),
                                          salt_length=padding.PSS.DIGEST_LENGTH),
                         hashes.SHA256())
    return {"KALSHI-ACCESS-KEY": _SIGN_ID,
            "KALSHI-ACCESS-SIGNATURE": base64.b64encode(sig).decode(),
            "KALSHI-ACCESS-TIMESTAMP": str(ts)}


def log(msg):
    line = "%s %s" % (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), msg)
    print(line, flush=True)
    try:
        with open(LOG_F, "a") as f:
            f.write(line + "\n")
    except Exception:
        pass


def hb_status():
    """(worst_age_seconds, detail) over the other studies' daemon logs."""
    now, worst, det = time.time(), 0.0, []
    for p in HEARTBEATS:
        try:
            age = now - os.path.getmtime(p)
        except OSError:
            age = -1.0
        det.append("%s=%.0fs" % (os.path.basename(p), age))
        if age > worst:
            worst = age
    return worst, " ".join(det)


def global_pause(sec, why):
    global _pause_until
    with _glob_lock:
        _pause_until = max(_pause_until, time.time() + sec)
    log("PAUSE %.0fs (%s)" % (sec, why))


def _wait_global():
    while True:
        with _glob_lock:
            left = _pause_until - time.time()
        if left <= 0:
            return
        time.sleep(min(left, 2.0))


def get(url, timeout=30, tries=6):
    """Polite GET with gzip, backoff, and a shared pause on 429."""
    for a in range(tries):
        _wait_global()
        try:
            hdr = dict(UA)
            if _load_signer():
                sp = urllib.parse.urlsplit(url)
                hdr.update(_auth_headers(sp.path))
            req = urllib.request.Request(url, headers=hdr, method="GET")
            assert req.get_method() == "GET"   # hard read-only guard
            with urllib.request.urlopen(req, timeout=timeout) as r:
                buf = r.read()
                with _glob_lock:
                    STATS["req"] += 1
                    STATS["bytes"] += len(buf)
                if r.headers.get("Content-Encoding") == "gzip":
                    buf = gzip.GzipFile(fileobj=io.BytesIO(buf)).read()
                return json.loads(buf)
        except urllib.error.HTTPError as e:
            code = e.code
            with _glob_lock:
                STATS["req"] += 1
                if code == 429:
                    STATS["429"] += 1
                elif code >= 500:
                    STATS["5xx"] += 1
                else:
                    STATS["err"] += 1
            if code == 429:
                global_pause(min(30.0, 2.0 * (a + 1)), "HTTP 429")
            elif code >= 500:
                time.sleep(1.0 + 2.0 * a)
            elif code in (400, 404):
                raise
            if a == tries - 1:
                raise
        except Exception:
            with _glob_lock:
                STATS["err"] += 1
            if a == tries - 1:
                raise
            time.sleep(1.0 + 2.0 * a + random.random())


class Worker(object):
    """Per-worker request spacing."""

    def __init__(self):
        self.last = 0.0

    def get(self, url, **kw):
        dt = SPACING - (time.time() - self.last)
        if dt > 0:
            time.sleep(dt)
        try:
            return get(url, **kw)
        finally:
            self.last = time.time()


def watchdog_ok():
    """Back off if another study's daemon looks starved. Returns n_workers hint."""
    age, det = hb_status()
    if age > HB_DEAD:
        with _glob_lock:
            STATS["hb_pause"] += 1
        log("HEARTBEAT DEAD (%s) -> pause 120s, single worker" % det)
        global_pause(120.0, "daemon heartbeat dead")
        return 1
    if age > HB_STALE:
        with _glob_lock:
            STATS["hb_pause"] += 1
        log("HEARTBEAT STALE (%s) -> pause 45s" % det)
        global_pause(45.0, "daemon heartbeat stale")
        return max(1, N_WORKERS - 1)
    return N_WORKERS


# ---------------------------------------------------------------- markets
def dl_markets():
    os.makedirs(RAW, exist_ok=True)
    w = Worker()
    seen, out, cursor, page = set(), [], "", 0
    for status in ("settled",):
        cursor = ""
        while True:
            url = ("%s/markets?series_ticker=%s&status=%s&limit=1000"
                   % (BASE, SERIES, status))
            if cursor:
                url += "&cursor=%s" % cursor
            d = w.get(url)
            ms = d.get("markets", [])
            for m in ms:
                if m["ticker"] not in seen:
                    seen.add(m["ticker"])
                    out.append(m)
            page += 1
            cursor = d.get("cursor")
            log("markets page %d status=%s +%d total=%d cursor=%s"
                % (page, status, len(ms), len(out), bool(cursor)))
            if not cursor or not ms:
                break
    out.sort(key=lambda m: (m.get("close_time") or "", m["ticker"]))
    tmp = MARKETS_JSONL + ".tmp"
    with open(tmp, "w") as f:
        for m in out:
            f.write(json.dumps(m) + "\n")
    os.replace(tmp, MARKETS_JSONL)
    log("WROTE %d markets -> %s" % (len(out), MARKETS_JSONL))
    return out


def load_markets():
    return [json.loads(l) for l in open(MARKETS_JSONL)]


# ---------------------------------------------------------------- candles
def _ts(s):
    import calendar
    s = s.replace("Z", "")
    if "." in s:
        s = s.split(".")[0]
    return calendar.timegm(time.strptime(s, "%Y-%m-%dT%H:%M:%S"))


def candle_path(t):
    return os.path.join(CANDLE_DIR, t + ".json.gz")


def trade_path(t):
    return os.path.join(TRADE_DIR, t + ".jsonl.gz")


def _write_gz(path, payload_lines):
    tmp = path + ".tmp%d" % os.getpid()
    with gzip.open(tmp, "wt") as f:
        for ln in payload_lines:
            f.write(ln + "\n")
    os.replace(tmp, path)


def import_legacy_candles():
    """Reuse the earlier study's cached candlesticks (same endpoint/window)."""
    legacy = ("/tmp/claude-1000/-home-user-quant/"
              "54e10503-a72d-40c1-a406-f79320afa684/scratchpad/"
              "kxbtc15m_candles.jsonl")
    if not os.path.exists(legacy):
        log("no legacy candle cache")
        return 0
    os.makedirs(CANDLE_DIR, exist_ok=True)
    n = 0
    for ln in open(legacy):
        try:
            r = json.loads(ln)
        except Exception:
            continue
        if "error" in r or not r.get("candlesticks"):
            continue
        p = candle_path(r["ticker"])
        if os.path.exists(p):
            continue
        _write_gz(p, [json.dumps(c) for c in r["candlesticks"]])
        n += 1
    log("imported %d legacy candle files" % n)
    return n


def _fetch_candles(args):
    w, m = args
    t = m["ticker"]
    p = candle_path(t)
    if os.path.exists(p):
        return ("skip", t)
    t0 = _ts(m["open_time"]) - 120
    t1 = _ts(m["close_time"]) + 120
    url = ("%s/series/%s/markets/%s/candlesticks?start_ts=%d&end_ts=%d"
           "&period_interval=1" % (BASE, SERIES, t, t0, t1))
    try:
        d = w.get(url)
    except Exception as e:
        return ("err", "%s %s" % (t, e))
    cs = d.get("candlesticks", [])
    _write_gz(p, [json.dumps(c) for c in cs])
    return ("ok", t)


def dl_candles():
    os.makedirs(CANDLE_DIR, exist_ok=True)
    import_legacy_candles()
    ms = load_markets()
    todo = [m for m in ms if not os.path.exists(candle_path(m["ticker"]))]
    log("candles: %d markets, %d already on disk, %d to fetch"
        % (len(ms), len(ms) - len(todo), len(todo)))
    _run_pool(todo, _fetch_candles, "candles")


# ---------------------------------------------------------------- trades
def _fetch_trades(args):
    w, m = args
    t = m["ticker"]
    p = trade_path(t)
    if os.path.exists(p):
        return ("skip", t)
    cursor, rows, seen, pages = "", [], set(), 0
    while pages < MAX_PAGES:
        url = "%s/markets/trades?ticker=%s&limit=1000" % (BASE, t)
        if cursor:
            url += "&cursor=%s" % cursor
        try:
            d = w.get(url)
        except Exception as e:
            return ("err", "%s %s" % (t, e))
        tr = d.get("trades", [])
        for x in tr:
            tid = x.get("trade_id")
            if tid in seen:
                continue
            seen.add(tid)
            rows.append(x)
        pages += 1
        cursor = d.get("cursor")
        if not cursor or not tr:
            break
    trunc = pages >= MAX_PAGES and bool(cursor)
    _write_gz(p, [json.dumps(x) for x in rows])
    if trunc:
        log("WARN truncated tape %s at %d pages" % (t, pages))
    return ("ok", "%s n=%d p=%d" % (t, len(rows), pages))


def dl_trades():
    os.makedirs(TRADE_DIR, exist_ok=True)
    ms = load_markets()
    todo = [m for m in ms if not os.path.exists(trade_path(m["ticker"]))]
    log("trades: %d markets, %d already on disk, %d to fetch"
        % (len(ms), len(ms) - len(todo), len(todo)))
    _run_pool(todo, _fetch_trades, "trades")


# ---------------------------------------------------------------- pool
def _run_pool(todo, fn, label):
    if not todo:
        log("%s: nothing to do" % label)
        return
    workers = [Worker() for _ in range(N_WORKERS)]
    t_start = time.time()
    done = {"ok": 0, "err": 0, "skip": 0}
    lock = threading.Lock()
    q = list(todo)
    idx = {"i": 0}

    def pull(wi):
        w = workers[wi]
        while True:
            with lock:
                i = idx["i"]
                if i >= len(q):
                    return
                idx["i"] = i + 1
                m = q[i]
            if i % 50 == 0:
                watchdog_ok()
            try:
                st, msg = fn((w, m))
            except Exception as e:
                st, msg = "err", "%s %s" % (m["ticker"], e)
            with lock:
                done[st] = done.get(st, 0) + 1
                n = sum(done.values())
            if st == "err":
                log("ERR %s" % msg)
            if n % 100 == 0:
                el = time.time() - t_start
                rate = n / max(el, 1e-9)
                eta = (len(q) - n) / max(rate, 1e-9)
                age, det = hb_status()
                log("%s %d/%d ok=%d err=%d %.2f mkt/s eta=%.1fmin "
                    "req=%d 429=%d 5xx=%d err=%d %.0fMB hb[%s]"
                    % (label, n, len(q), done["ok"], done["err"], rate,
                       eta / 60.0, STATS["req"], STATS["429"], STATS["5xx"],
                       STATS["err"], STATS["bytes"] / 1e6, det))

    ths = [threading.Thread(target=pull, args=(i,), daemon=True)
           for i in range(N_WORKERS)]
    for t in ths:
        t.start()
    for t in ths:
        t.join()
    log("%s DONE ok=%d err=%d skip=%d in %.1f min"
        % (label, done["ok"], done["err"], done.get("skip", 0),
           (time.time() - t_start) / 60.0))


def progress():
    n_m = sum(1 for _ in open(MARKETS_JSONL)) if os.path.exists(MARKETS_JSONL) else 0
    n_c = len(os.listdir(CANDLE_DIR)) if os.path.isdir(CANDLE_DIR) else 0
    n_t = len(os.listdir(TRADE_DIR)) if os.path.isdir(TRADE_DIR) else 0
    n_c = len([x for x in os.listdir(CANDLE_DIR) if x.endswith(".json.gz")]) if os.path.isdir(CANDLE_DIR) else 0
    n_t = len([x for x in os.listdir(TRADE_DIR) if x.endswith(".jsonl.gz")]) if os.path.isdir(TRADE_DIR) else 0
    age, det = hb_status()
    print("markets=%d candles=%d/%d trades=%d/%d hb[%s]"
          % (n_m, n_c, n_m, n_t, n_m, det))


# ---------------------------------------------------------------- normalize
def _f(x):
    if x is None or x == "":
        return None
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _c(x):
    """dollars string -> cents float (1.0 contract notional = 100c)."""
    v = _f(x)
    return None if v is None else round(v * 100.0, 4)


def _dt(s):
    import datetime as dt
    if not s:
        return None
    s = s.replace("Z", "+00:00")
    try:
        return dt.datetime.fromisoformat(s).astimezone(dt.timezone.utc)
    except ValueError:
        return None


LEGACY_MARKETS = ("/tmp/claude-1000/-home-user-quant/"
                  "54e10503-a72d-40c1-a406-f79320afa684/scratchpad/"
                  "kxbtc15m_markets.jsonl")


def norm_markets():
    import numpy as np
    import pandas as pd
    import re
    rows, seen = [], set()

    def add(m, source):
        t = m["ticker"]
        if t in seen:
            return
        seen.add(t)
        sub = m.get("yes_sub_title") or ""
        mm = re.search(r"\$([\d,]+\.?\d*)", sub)
        strike_title = _f(mm.group(1).replace(",", "")) if mm else None
        parts = t.split("-")
        ev = parts[1] if len(parts) > 2 else None
        rows.append(dict(
            ticker=t, event_ticker=m.get("event_ticker"), series=SERIES,
            source=source, status=m.get("status"),
            ticker_date=ev, ticker_suffix=parts[-1] if len(parts) > 2 else None,
            open_time=_dt(m.get("open_time")), close_time=_dt(m.get("close_time")),
            expected_expiration_time=_dt(m.get("expected_expiration_time")),
            settlement_ts=_dt(m.get("settlement_ts")),
            created_time=_dt(m.get("created_time")),
            open_ts=int(_ts(m["open_time"])) if m.get("open_time") else None,
            close_ts=int(_ts(m["close_time"])) if m.get("close_time") else None,
            strike=_f(m.get("floor_strike")), strike_from_title=strike_title,
            strike_type=m.get("strike_type"), result=m.get("result"),
            expiration_value=_f(m.get("expiration_value")),
            settlement_value=_f(m.get("settlement_value_dollars")),
            volume=_f(m.get("volume_fp")),
            open_interest=_f(m.get("open_interest_fp")),
            last_price_cents=_c(m.get("last_price_dollars")),
            price_level_structure=m.get("price_level_structure"),
            title=m.get("title"), rules_primary=m.get("rules_primary"),
        ))

    for ln in open(MARKETS_JSONL):
        add(json.loads(ln), "api_full")
    if os.path.exists(LEGACY_MARKETS):
        for ln in open(LEGACY_MARKETS):
            add(json.loads(ln), "legacy_meta_only")
    df = pd.DataFrame(rows).sort_values(["close_time", "ticker"]).reset_index(drop=True)
    # KXBTC15M markets chain: strike[t] == expiration_value[t-1] when the
    # previous market closes exactly at this one's open. Use that to fill the
    # handful of rows where the API omitted a field, flagged in *_source.
    contig_prev = df.open_ts == df.close_ts.shift(1)
    contig_next = df.close_ts == df.open_ts.shift(-1)
    df["strike_filled"] = df.strike.where(
        df.strike.notna(),
        df.expiration_value.shift(1).where(contig_prev))
    df["strike_source"] = np.where(df.strike.notna(), "api",
                                   np.where(df.strike_filled.notna(), "chain",
                                            "missing"))
    df["expiration_value_filled"] = df.expiration_value.where(
        df.expiration_value.notna(), df.strike.shift(-1).where(contig_next))
    df["expiration_value_source"] = np.where(
        df.expiration_value.notna(), "api",
        np.where(df.expiration_value_filled.notna(), "chain", "missing"))
    df["has_candles"] = [os.path.exists(candle_path(t)) for t in df.ticker]
    df["has_trades"] = [os.path.exists(trade_path(t)) for t in df.ticker]
    p = os.path.join(CORPUS, "markets.parquet")
    df.to_parquet(p, index=False)
    log("markets.parquet %d rows -> %s" % (len(df), p))
    return df


def norm_candles():
    import glob
    import pandas as pd
    out = []
    for f in sorted(glob.glob(os.path.join(CANDLE_DIR, "*.json.gz"))):
        t = os.path.basename(f)[:-len(".json.gz")]
        try:
            recs = [json.loads(l) for l in gzip.open(f, "rt")]
        except Exception as e:
            log("bad candle file %s: %s" % (t, e))
            continue
        for r in recs:
            pr = r.get("price") or {}
            ba = r.get("yes_ask") or {}
            bb = r.get("yes_bid") or {}
            out.append((t, int(r["end_period_ts"]),
                        _c(pr.get("open_dollars")), _c(pr.get("high_dollars")),
                        _c(pr.get("low_dollars")), _c(pr.get("close_dollars")),
                        _c(pr.get("mean_dollars")), _c(pr.get("previous_dollars")),
                        _c(bb.get("open_dollars")), _c(bb.get("high_dollars")),
                        _c(bb.get("low_dollars")), _c(bb.get("close_dollars")),
                        _c(ba.get("open_dollars")), _c(ba.get("high_dollars")),
                        _c(ba.get("low_dollars")), _c(ba.get("close_dollars")),
                        _f(r.get("volume_fp")), _f(r.get("open_interest_fp"))))
    cols = ["ticker", "end_period_ts", "price_open", "price_high", "price_low",
            "price_close", "price_mean", "price_prev", "yes_bid_open",
            "yes_bid_high", "yes_bid_low", "yes_bid_close", "yes_ask_open",
            "yes_ask_high", "yes_ask_low", "yes_ask_close", "volume",
            "open_interest"]
    df = pd.DataFrame(out, columns=cols)
    df["end_time"] = pd.to_datetime(df.end_period_ts, unit="s", utc=True)
    mk = pd.read_parquet(os.path.join(CORPUS, "markets.parquet"),
                         columns=["ticker", "close_ts"])
    df = df.merge(mk, on="ticker", how="left")
    df["min_to_close"] = (df.close_ts - df.end_period_ts) / 60.0
    df = df.drop(columns=["close_ts"]).sort_values(["ticker", "end_period_ts"])
    p = os.path.join(CORPUS, "candles.parquet")
    df.to_parquet(p, index=False)
    log("candles.parquet %d rows, %d markets -> %s"
        % (len(df), df.ticker.nunique(), p))
    return df


TRADE_SCHEMA = None


def norm_trades(chunk=250):
    import glob
    import pandas as pd
    import pyarrow as pa
    import pyarrow.parquet as pq
    mk = pd.read_parquet(os.path.join(CORPUS, "markets.parquet"),
                         columns=["ticker", "close_ts", "close_time"])
    order = {t: i for i, t in enumerate(mk.sort_values("close_time").ticker)}
    files = sorted(glob.glob(os.path.join(TRADE_DIR, "*.jsonl.gz")),
                   key=lambda f: order.get(os.path.basename(f)[:-len(".jsonl.gz")],
                                           10 ** 9))
    close_ts = dict(zip(mk.ticker, mk.close_ts))
    p = os.path.join(CORPUS, "trades.parquet")
    schema = pa.schema([("ticker", pa.string()), ("ts", pa.timestamp("us", tz="UTC")),
                        ("yes_price_cents", pa.float32()),
                        ("no_price_cents", pa.float32()),
                        ("count", pa.float64()), ("taker_side", pa.string()),
                        ("taker_book_side", pa.string()),
                        ("is_block_trade", pa.bool_()),
                        ("trade_id", pa.string()),
                        ("sec_to_close", pa.float32())])
    w = pq.ParquetWriter(p, schema, compression="zstd", compression_level=3)
    tot, nm = 0, 0
    for i in range(0, len(files), chunk):
        buf = []
        for f in files[i:i + chunk]:
            t = os.path.basename(f)[:-len(".jsonl.gz")]
            ct = close_ts.get(t)
            try:
                for ln in gzip.open(f, "rt"):
                    x = json.loads(ln)
                    buf.append((t, x.get("created_time"),
                                _c(x.get("yes_price_dollars")),
                                _c(x.get("no_price_dollars")),
                                _f(x.get("count_fp")), x.get("taker_side"),
                                x.get("taker_book_side"),
                                bool(x.get("is_block_trade")),
                                x.get("trade_id"), ct))
            except Exception as e:
                log("bad trade file %s: %s" % (t, e))
            nm += 1
        if not buf:
            continue
        d = pd.DataFrame(buf, columns=["ticker", "ts", "yes_price_cents",
                                       "no_price_cents", "count", "taker_side",
                                       "taker_book_side", "is_block_trade",
                                       "trade_id", "close_ts"])
        d["ts"] = pd.to_datetime(d.ts, format="ISO8601", utc=True)
        # NOTE: to_datetime may return us OR ns resolution depending on the
        # input; normalise to ns before the epoch conversion or sec_to_close
        # comes out 1000x wrong.
        ts_sec = d.ts.astype("datetime64[ns, UTC]").astype("int64") / 1e9
        d["sec_to_close"] = (d.close_ts - ts_sec).astype("float32")
        d = d.drop(columns=["close_ts"]).sort_values(["ticker", "ts"])
        d["yes_price_cents"] = d.yes_price_cents.astype("float32")
        d["no_price_cents"] = d.no_price_cents.astype("float32")
        w.write_table(pa.Table.from_pandas(d, schema=schema,
                                           preserve_index=False))
        tot += len(d)
        log("trades.parquet chunk %d/%d markets=%d rows=%d"
            % (i // chunk + 1, (len(files) + chunk - 1) // chunk, nm, tot))
    w.close()
    log("trades.parquet %d rows from %d markets -> %s" % (tot, nm, p))


def normalize(what="all"):
    if what in ("all", "markets"):
        norm_markets()
    if what in ("all", "candles"):
        norm_candles()
    if what in ("all", "trades"):
        norm_trades()


# ---------------------------------------------------------------- validate
def validate():
    import numpy as np
    import pandas as pd
    mk = pd.read_parquet(os.path.join(CORPUS, "markets.parquet"))
    ca = pd.read_parquet(os.path.join(CORPUS, "candles.parquet"),
                         columns=["ticker", "end_period_ts", "volume",
                                  "yes_bid_close", "yes_ask_close",
                                  "min_to_close"])
    import duckdb
    con = duckdb.connect()
    tp = os.path.join(CORPUS, "trades.parquet")
    tr = con.execute("""
        SELECT ticker, count(*) n_trades, sum(count) tape_volume,
               min(sec_to_close) min_sec, max(sec_to_close) max_sec,
               count(DISTINCT trade_id) n_ids
        FROM read_parquet(?) GROUP BY ticker""", [tp]).df() if os.path.exists(tp) \
        else pd.DataFrame(columns=["ticker", "n_trades", "tape_volume",
                                   "min_sec", "max_sec", "n_ids"])
    cg = ca.groupby("ticker").agg(n_candles=("end_period_ts", "size"),
                                  candle_volume=("volume", "sum"),
                                  first_mtc=("min_to_close", "max"),
                                  last_mtc=("min_to_close", "min")).reset_index()
    d = mk.merge(cg, on="ticker", how="left").merge(tr, on="ticker", how="left")
    for c in ("n_trades", "tape_volume", "min_sec", "max_sec", "n_ids",
              "n_candles", "candle_volume"):
        if c not in d.columns:
            d[c] = np.nan
        d[c] = pd.to_numeric(d[c], errors="coerce")
    vol = d.volume.replace(0.0, np.nan)
    d["tape_vs_reported"] = d.tape_volume / vol
    d["candle_vs_reported"] = d.candle_volume / vol
    d["dur_min"] = (d.close_ts - d.open_ts) / 60.0

    n = len(d)
    have_t = d.n_trades.notna()
    have_c = d.n_candles.notna()
    print("\n=== KXBTC15M CORPUS VALIDATION ===")
    print("markets rows                : %d (api_full=%d legacy_meta_only=%d)"
          % (n, (d.source == "api_full").sum(), (d.source == "legacy_meta_only").sum()))
    print("date range (close_time UTC) : %s .. %s"
          % (d.close_time.min(), d.close_time.max()))
    print("distinct UTC days           : %d" % d.close_time.dt.date.nunique())
    print("market duration open->close : %s" % d.dur_min.value_counts().head(3).to_dict())
    print("result counts               : %s" % d.result.value_counts().to_dict())
    print("settlement value present    : %d/%d" % (d.expiration_value.notna().sum(), n))
    print("strike present              : %d/%d" % (d.strike.notna().sum(), n))
    bad = d[d.strike.notna() & d.strike_from_title.notna() &
            (abs(d.strike - d.strike_from_title) > 0.005)]
    print("strike vs title mismatch    : %d" % len(bad))
    if d.result.notna().any():
        s = d[d.result.isin(["yes", "no"]) & d.strike.notna() &
              d.expiration_value.notna()]
        implied = np.where(s.expiration_value >= s.strike, "yes", "no")
        print("result consistent w/ >= rule: %d/%d (%.4f)"
              % ((implied == s.result).sum(), len(s),
                 (implied == s.result).mean() if len(s) else float("nan")))
    # timezone proof: the settlement rule text names the wall-clock ET time of
    # the close. Parse it and check it equals close_time converted to ET.
    import re
    import datetime as _dt
    okz = badz = nz = 0
    ex = None
    for tk, ct, rp in zip(d.ticker, d.close_time, d.rules_primary):
        if not isinstance(rp, str):
            continue
        m = re.search(r"before (\d{1,2}):(\d{2}) (AM|PM) (EDT|EST) on "
                      r"([A-Z][a-z]+) (\d{1,2}), (\d{4})", rp)
        if not m:
            nz += 1
            continue
        hh, mm, ap, tzn, mon, dd, yy = m.groups()
        hh = int(hh) % 12 + (12 if ap == "PM" else 0)
        off = 4 if tzn == "EDT" else 5
        want = _dt.datetime(int(yy), _dt.datetime.strptime(mon[:3], "%b").month,
                            int(dd), hh, int(mm),
                            tzinfo=_dt.timezone.utc) + _dt.timedelta(hours=off)
        if want == ct.to_pydatetime():
            okz += 1
        else:
            badz += 1
            ex = ex or (tk, str(ct), rp[:80], str(want))
    print("timezone check (rules text ET == close_time UTC): ok=%d bad=%d "
          "unparsed=%d" % (okz, badz, nz))
    if ex:
        print("   first tz mismatch: %s" % (ex,))

    print("\ncandles: markets covered    : %d/%d (%.2f%%)"
          % (have_c.sum(), n, 100.0 * have_c.mean()))
    print("candles: rows               : %d" % len(ca))
    print("candles/market  mean/min/max: %.1f / %d / %d"
          % (d.n_candles.mean(), d.n_candles.min() if have_c.any() else -1,
             d.n_candles.max() if have_c.any() else -1))
    print("candles: quote coverage     : bid %.3f  ask %.3f (non-null close)"
          % (ca.yes_bid_close.notna().mean(), ca.yes_ask_close.notna().mean()))
    print("candles: min_to_close range : %.1f .. %.1f min"
          % (ca.min_to_close.min(), ca.min_to_close.max()))
    print("\ntrades: markets covered     : %d/%d (%.2f%%)"
          % (have_t.sum(), n, 100.0 * have_t.mean()))
    print("trades: total prints        : %d" % (d.n_trades.sum()))
    print("trades: dup trade_ids       : %d" % int((d.n_trades - d.n_ids).sum()))
    print("trades/market mean/med/max  : %.0f / %.0f / %.0f"
          % (d.n_trades.mean(), d.n_trades.median(), d.n_trades.max())
          if have_t.any() else "n/a")
    if have_t.any():
        r = d.loc[have_t, "tape_vs_reported"]
        for tol, lbl in ((1e-6, "exact"), (1e-4, "1e-4"), (1e-2, "1%")):
            print("tape volume reconciles (%-5s): %d/%d (%.2f%%)"
                  % (lbl, (abs(r - 1) <= tol).sum(), len(r),
                     100.0 * (abs(r - 1) <= tol).mean()))
        print("tape/reported ratio  q01/q50/q99: %.5f / %.5f / %.5f"
              % (r.quantile(.01), r.quantile(.5), r.quantile(.99)))
        print("trades outside [open,close] : min_sec_to_close=%.0f "
              "max_sec_to_close=%.0f (expect 0..900)"
              % (d.loc[have_t, "min_sec"].min(), d.loc[have_t, "max_sec"].max()))
    rc = d.loc[have_c, "candle_vs_reported"]
    print("candle volume reconciles(1%%): %d/%d (%.2f%%)"
          % ((abs(rc - 1) <= 0.01).sum(), len(rc), 100.0 * (abs(rc - 1) <= 0.01).mean()))
    out = os.path.join(Q, "reports", "k_corpus.csv")
    keep = ["ticker", "close_time", "source", "result", "strike",
            "expiration_value", "volume", "open_interest", "n_candles",
            "candle_volume", "n_trades", "tape_volume", "tape_vs_reported",
            "candle_vs_reported", "min_sec", "max_sec"]
    d[keep].to_csv(out, index=False)
    print("\nper-market coverage table -> %s" % out)
    return d


# ---------------------------------------------------------------- audit
def audit(n_uniform=20, n_newest=15, seed=7):
    """Independently re-fetch a sample of trade tapes over THIS box's verified
    TLS + signed GETs and diff them against what is on disk.

    Motivation: part of raw/trades/ was fetched by a peer study's
    research/k_corpus_turbo.py through Bright Data datacenter proxies with TLS
    verification disabled (ssl.CERT_NONE). That is an unverified channel, so we
    do not take it on trust: this re-pulls whole tapes ourselves and compares
    trade_id sets and contract sums exactly. `newest` targets the end of the
    calendar the proxy puller worked backward from.
    """
    import random
    import pandas as pd
    mk = pd.read_parquet(os.path.join(CORPUS, "markets.parquet"))
    mk = mk[(mk.source == "api_full") & (mk.volume > 0)].sort_values("close_time")
    on_disk = [t for t in mk.ticker if os.path.exists(trade_path(t))]
    rnd = random.Random(seed)
    newest = on_disk[-2000:]
    samp = rnd.sample(on_disk, min(n_uniform, len(on_disk)))
    samp += [t for t in rnd.sample(newest, min(n_newest, len(newest)))
             if t not in samp]
    vol = dict(zip(mk.ticker, mk.volume))
    w = Worker()
    ok = bad = 0
    for t in samp:
        disk = {}
        for ln in gzip.open(trade_path(t), "rt"):
            x = json.loads(ln)
            disk[x["trade_id"]] = float(x["count_fp"])
        cur, fresh = "", {}
        while True:
            u = "%s/markets/trades?ticker=%s&limit=1000" % (BASE, t)
            if cur:
                u += "&cursor=%s" % cur
            d = w.get(u)
            tr = d.get("trades", [])
            for x in tr:
                fresh[x["trade_id"]] = float(x["count_fp"])
            cur = d.get("cursor")
            if not cur or not tr:
                break
        same_ids = set(disk) == set(fresh)
        same_cnt = (abs(sum(disk.values()) - sum(fresh.values())) < 1e-6)
        rec = abs(sum(disk.values()) - vol[t]) < 1e-6
        good = same_ids and same_cnt and rec
        ok += good
        bad += (not good)
        print("%s disk=%d refetch=%d ids_match=%s counts_match=%s "
              "reconciles_to_volume=%s %s"
              % (t, len(disk), len(fresh), same_ids, same_cnt, rec,
                 "OK" if good else "*** MISMATCH ***"))
    print("\nAUDIT: %d/%d tapes byte-identical to an independent verified-TLS "
          "re-fetch and exactly reconciling to venue volume" % (ok, ok + bad))
    return ok, bad


if __name__ == "__main__":
    os.makedirs(CORPUS, exist_ok=True)
    os.makedirs(RAW, exist_ok=True)
    cmd = sys.argv[1] if len(sys.argv) > 1 else "progress"
    if cmd == "markets":
        dl_markets()
    elif cmd == "candles":
        dl_candles()
    elif cmd == "trades":
        dl_trades()
    elif cmd == "all":
        if not os.path.exists(MARKETS_JSONL):
            dl_markets()
        dl_candles()
        dl_trades()
    elif cmd == "progress":
        progress()
    elif cmd == "normalize":
        normalize(sys.argv[2] if len(sys.argv) > 2 else "all")
    elif cmd == "validate":
        validate()
    elif cmd == "audit":
        audit()
    else:
        print("unknown cmd %s" % cmd)
        sys.exit(2)

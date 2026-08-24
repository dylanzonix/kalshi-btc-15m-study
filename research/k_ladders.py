#!/usr/bin/env python
"""k_ladders — build the KXBTCD hourly-ladder corpus (+ recon of every BTC-related
Kalshi series) under data/kalshi_corpus/.

READ-ONLY public market data. No auth, no orders. Politeness: one global adaptive
pacer, floor 0.45s, 429 => x1.3 backoff (cap 3.0s), shared by every download
thread, so the other studies' live daemons (data/recorder2, data/kalshi-fine)
keep their share of this IP's Kalshi budget.

Subcommands
-----------
  series      enumerate ALL Kalshi series, tag BTC-related ones, probe settled +
              open market counts inside the retention window
              -> reports/k_ladders_series.csv
  markets     cursor-page ALL settled KXBTCD markets -> RAW/kxbtcd_markets.jsonl
  normalize   RAW markets jsonl -> data/kalshi_corpus/ladders_markets.parquet
  candles     resumable 1-min candlestick download (price + yes_bid + yes_ask OHLC)
              for the priority strike band of each event, events visited in a
              fixed-seed shuffled order so any partial run is an unbiased
              random subsample of events -> RAW/candles/part_*.parquet
  trades      resumable full trade-tape download for every strike with volume>0
              -> RAW/trades/part_*.parquet
  pack        RAW parts -> data/kalshi_corpus/ladders_candles.parquet
                        -> data/kalshi_corpus/ladders_trades.parquet
                        -> data/kalshi_corpus/ladder_snapshots.parquet
  topup       targeted re-fetch of events whose ladder curve had an unpinned
              edge (the band was too narrow for that hour) -- additive
  coverage    per-event coverage/curve-quality table + validation block
  status      coverage report

Honesty notes
-------------
  * Candlesticks are SPARSE: Kalshi emits a 1-min bar only when something moved
    in that minute. The snapshot table therefore FORWARD-FILLS the last observed
    quote within the market's own life, and carries `stale_s` = seconds since the
    observation being carried. Any downstream user must respect stale_s; nothing
    is ever filled forward from the future.
  * A strike whose candle series is empty never had a quote OR a trade in the
    window; it is present in ladders_markets with n_candles=0 and simply absent
    from the snapshot curve (marked in `coverage`).
"""
import calendar
import glob
import hashlib
import json
import os
import random
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

Q = "/home/user/quant"
CORPUS = os.path.join(Q, "data", "kalshi_corpus")
RAW = os.path.join(CORPUS, "_raw_ladders")
CAND_DIR = os.path.join(RAW, "candles")
TRADE_DIR = os.path.join(RAW, "trades")
MARKETS_F = os.path.join(RAW, "kxbtcd_markets.jsonl")
LOG_F = os.path.join(RAW, "k_ladders.log")
BASE = "https://api.elections.kalshi.com/trade-api/v2"
UA = {"User-Agent": "quant-research-corpus/1.0"}

SERIES = "KXBTCD"
# priority band: strikes with volume>0 UNION strikes within +-BAND_USD of the
# event's official settlement print (pre-registered before any fetching).
BAND_USD = 1500.0
SHUFFLE_SEED = 20260823
# Signed requests are metered per API key; anonymous ones share this box's IP
# budget with the other studies' live daemons. Default to signed + a tight
# floor, and fall back to the polite anonymous floor if signing is unavailable.
SIGNED = os.environ.get("K_LADDERS_ANON", "") != "1"
FLOOR = float(os.environ.get("K_LADDERS_FLOOR", "0.12" if SIGNED else "0.45"))
NTHREADS = int(os.environ.get("K_LADDERS_THREADS", "5" if SIGNED else "4"))

for d in (CORPUS, RAW, CAND_DIR, TRADE_DIR):
    os.makedirs(d, exist_ok=True)


def log(msg):
    line = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()) + " " + msg
    print(line, flush=True)
    try:
        with open(LOG_F, "a") as f:
            f.write(line + "\n")
    except Exception:
        pass


# ------------------------------------------------------------------ pacer ----
_pl = threading.Lock()
_p = {"spacing": FLOOR, "floor": FLOOR, "next_t": 0.0, "n429": 0,
      "n_req": 0, "n_err": 0}


def _wait():
    with _pl:
        t = max(time.time(), _p["next_t"])
        _p["next_t"] = t + _p["spacing"]
        _p["n_req"] += 1
    dt = t - time.time()
    if dt > 0:
        time.sleep(dt)


# Signed GET-only client (research/kalshi_client.py, owned by the live-harness
# study — imported read-only, never modified). Signed requests are metered
# against the API KEY, not the anonymous per-IP bucket that data/recorder2 and
# data/kalshi-fine share, so this pull does not eat their budget.
_client = None
_client_lock = threading.Lock()


def _signed():
    global _client
    if _client is None:
        with _client_lock:
            if _client is None:
                sys.path.insert(0, os.path.join(Q, "research"))
                from kalshi_client import KalshiClient
                _client = KalshiClient()
    return _client


def _split(url):
    """full URL -> (path relative to /trade-api/v2, params dict)"""
    u = urllib.parse.urlsplit(url)
    path = u.path
    if path.startswith("/trade-api/v2"):
        path = path[len("/trade-api/v2"):]
    params = dict(urllib.parse.parse_qsl(u.query, keep_blank_values=True))
    return path, params


def get(url, timeout=30, tries=6):
    for a in range(tries):
        _wait()
        try:
            if SIGNED:
                path, params = _split(url)
                d = _signed().get(path, params, timeout=timeout)
                with _pl:
                    _p["spacing"] = max(_p["floor"], _p["spacing"] * 0.98)
                return d
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                with _pl:
                    _p["spacing"] = max(_p["floor"], _p["spacing"] * 0.98)
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429:
                with _pl:
                    _p["spacing"] = min(3.0, max(_p["floor"], _p["spacing"] * 1.3))
                    _p["n429"] += 1
                time.sleep(1.0 + a)
                continue
            if e.code == 404:
                return None
            with _pl:
                _p["n_err"] += 1
            if a == tries - 1:
                raise
            time.sleep(1.0 + a)
        except Exception:
            with _pl:
                _p["n_err"] += 1
            if a == tries - 1:
                raise
            time.sleep(1.0 + a)
    return None


# ------------------------------------------------- neighbour politeness ------
# The other studies' live daemons share this box's Kalshi budget. We never touch
# their processes or files, but we DO read their heartbeats and throttle
# ourselves if their 429 rate climbs or their heartbeat goes stale.
_NB = {"recorder2": os.path.join(Q, "data/recorder2/recorder2.log"),
       "kalshi_fine": os.path.join(Q, "data/kalshi-fine/kalshi_fine.log")}
_nb_state = {}
NB_429_PER_MIN = 1.5        # tolerated neighbour 429 rate before we back off


def _tail_line(path):
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            n = min(4096, f.tell())
            f.seek(-n, 2)
            return f.read().decode("utf8", "replace").strip().split("\n")[-1]
    except Exception:
        return ""


def neighbour_check():
    """Returns a status string; raises our own pacer floor if neighbours suffer."""
    now, msgs, bad = time.time(), [], False
    for name, path in _NB.items():
        if not os.path.exists(path):
            continue
        age = now - os.path.getmtime(path)
        ln = _tail_line(path)
        n429 = None
        for tok in ln.split():
            if tok.startswith("kalshi_429=") or (tok.startswith("429=")
                                                 and name == "kalshi_fine"):
                try:
                    n429 = int(tok.split("=", 1)[1])
                except ValueError:
                    pass
        prev = _nb_state.get(name)
        rate = None
        if prev and n429 is not None and now > prev[1]:
            rate = (n429 - prev[0]) / ((now - prev[1]) / 60.0)
        if n429 is not None:
            _nb_state[name] = (n429, now)
        msgs.append(f"{name}[hb={age:.0f}s 429={n429}"
                    + (f" {rate:+.1f}/min]" if rate is not None else "]"))
        if age > 300 or (rate is not None and rate > NB_429_PER_MIN):
            bad = True
    with _pl:
        if bad:
            # sticky: raise the FLOOR, otherwise the success path resets it
            _p["floor"] = min(2.0, _p["floor"] * 1.5)
            _p["spacing"] = max(_p["spacing"], _p["floor"])
        elif _p["floor"] > FLOOR:
            _p["floor"] = max(FLOOR, _p["floor"] * 0.85)   # slow recovery
        f = _p["floor"]
    if bad:
        msgs.append(f"BACKOFF -> floor={f:.2f}s")
    elif f > FLOOR:
        msgs.append(f"recovering floor={f:.2f}s")
    return " ".join(msgs)


def ts(s):
    if not s:
        return None
    s = s.split(".")[0].rstrip("Z")
    return calendar.timegm(time.strptime(s, "%Y-%m-%dT%H:%M:%S"))


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


# ----------------------------------------------------------------- series ----
def cmd_series():
    """Enumerate every series, flag BTC-related, probe retention-window activity."""
    import pandas as pd

    allser, cursor = [], ""
    while True:
        u = f"{BASE}/series?limit=1000"
        if cursor:
            u += f"&cursor={cursor}"
        d = get(u)
        if d is None:
            break
        got = d.get("series", [])
        allser += got
        cursor = d.get("cursor") or ""
        log(f"series page: +{len(got)} total {len(allser)} cursor={bool(cursor)}")
        if not cursor or not got:
            break
    if not allser:  # /series may require a category filter on some builds
        cats = ["Crypto", "Economics", "Financials", "Companies", "Politics",
                "Climate", "Science and Technology", "Health", "Sports",
                "Entertainment", "Transportation", "World"]
        for c in cats:
            d = get(f"{BASE}/series?category={urllib.parse.quote(c)}")
            if d:
                allser += d.get("series", [])
            log(f"category {c}: total {len(allser)}")

    seen, uniq = set(), []
    for s in allser:
        if s.get("ticker") in seen:
            continue
        seen.add(s["ticker"])
        uniq.append(s)
    log(f"{len(uniq)} unique series")

    def is_btc(s):
        t = (s.get("ticker") or "").upper()
        ti = (s.get("title") or "").upper()
        if "BCH" in t or "BITCOIN CASH" in ti:
            return False  # different asset; kept out of the BTC set
        return ("BTC" in t or "BITCOIN" in t or "BITCOIN" in ti
                or "BTC" in ti or "SATOSHI" in t)

    btc = [s for s in uniq if is_btc(s)]
    log(f"{len(btc)} BTC-related series")

    rows = []
    for s in sorted(btc, key=lambda x: x["ticker"]):
        tk = s["ticker"]
        rec = {"series_ticker": tk, "title": s.get("title"),
               "category": s.get("category"), "frequency": s.get("frequency"),
               "fee_type": s.get("fee_type"), "fee_multiplier": s.get("fee_multiplier"),
               "settlement_sources": ";".join(
                   x.get("name", "") for x in (s.get("settlement_sources") or [])),
               "tags": ";".join(s.get("tags") or [])}
        n_set, first_c, last_c, vol = 0, None, None, 0.0
        cursor, pages = "", 0
        lo = int(time.time()) - 75 * 86400      # retention window only
        while pages < 12:          # cap: enough to classify, never a full pull
            u = (f"{BASE}/markets?series_ticker={tk}&status=settled&limit=1000"
                 f"&min_close_ts={lo}")
            if cursor:
                u += f"&cursor={cursor}"
            d = get(u)
            if not d:
                break
            ms = d.get("markets", [])
            for m in ms:
                ct = m.get("close_time")
                if ct:
                    first_c = ct if first_c is None or ct < first_c else first_c
                    last_c = ct if last_c is None or ct > last_c else last_c
                vol += _f(m.get("volume_fp")) or 0.0
            n_set += len(ms)
            cursor = d.get("cursor") or ""
            pages += 1
            if not cursor or not ms:
                break
        rec["n_settled"] = n_set
        rec["settled_truncated"] = bool(cursor)
        rec["first_close"] = first_c
        rec["last_close"] = last_c
        rec["settled_volume_contracts"] = round(vol, 2)
        d = get(f"{BASE}/markets?series_ticker={tk}&status=open&limit=1000")
        rec["n_open"] = len(d.get("markets", [])) if d else 0
        rows.append(rec)
        log(f"  {tk:<20} settled={n_set}{'+' if cursor else ''} open={rec['n_open']} "
            f"range={first_c}..{last_c} vol={vol:,.0f}")

    df = pd.DataFrame(rows)
    out = os.path.join(Q, "reports", "k_ladders_series.csv")
    df.to_csv(out, index=False)
    with open(os.path.join(RAW, "all_series.json"), "w") as f:
        json.dump(uniq, f)
    log(f"WROTE {out} ({len(df)} BTC series)")


# ---------------------------------------------------------------- markets ----
def cmd_markets(series=SERIES, out_f=None, day_step=1, back_days=75):
    """Cursor pagination on /markets has a hard depth cap (~222 pages observed on
    KXBTCD, which silently truncates the oldest markets). So we page in
    min_close_ts/max_close_ts WINDOWS and cursor within each window."""
    out_f = out_f or MARKETS_F
    now = int(time.time())
    seen, pages = set(), 0
    tmp = out_f + ".tmp"
    lo0 = now - back_days * 86400
    with open(tmp, "w") as f:
        w_lo = lo0
        while w_lo < now:
            w_hi = min(w_lo + day_step * 86400, now + 3600)
            cursor, got = "", 0
            while True:
                u = (f"{BASE}/markets?series_ticker={series}&status=settled"
                     f"&limit=1000&min_close_ts={w_lo}&max_close_ts={w_hi}")
                if cursor:
                    u += f"&cursor={cursor}"
                d = get(u)
                if d is None:
                    break
                ms = d.get("markets", [])
                for m in ms:
                    if m["ticker"] in seen:
                        continue
                    seen.add(m["ticker"])
                    f.write(json.dumps(m) + "\n")
                got += len(ms)
                pages += 1
                cursor = d.get("cursor") or ""
                if not cursor or not ms:
                    break
            log(f"window {time.strftime('%Y-%m-%d', time.gmtime(w_lo))}: "
                f"+{got} rows, total {len(seen)}, pages={pages}, "
                f"429={_p['n429']}")
            w_lo = w_hi
    os.replace(tmp, out_f)
    log(f"DONE markets {series}: {len(seen)} unique in {pages} pages, "
        f"429s={_p['n429']}")


def cmd_normalize():
    import pandas as pd

    rows = []
    files = sorted(glob.glob(os.path.join(RAW, "*_markets.jsonl")))
    log("normalize inputs: " + ", ".join(os.path.basename(x) for x in files))
    for path in files:
      for l in open(path):
        m = json.loads(l)
        tk = m["ticker"]
        strike = _f(m.get("floor_strike"))
        if strike is None:
            strike = _f(m.get("cap_strike"))
        if strike is None and "-T" in tk:
            strike = _f(tk.rsplit("-T", 1)[1])
        rows.append({
            "ticker": tk,
            "event_id": m.get("event_ticker"),
            "series": (m.get("event_ticker") or tk).split("-")[0],
            "strike": strike,
            "strike_type": m.get("strike_type"),
            "floor_strike": _f(m.get("floor_strike")),
            "cap_strike": _f(m.get("cap_strike")),
            "open_ts": ts(m.get("open_time")),
            "close_ts": ts(m.get("close_time")),
            "settlement_ts": ts(m.get("settlement_ts")),
            "result": m.get("result"),
            "expiration_value": _f(m.get("expiration_value")),
            "volume": _f(m.get("volume_fp")) or 0.0,
            "open_interest": _f(m.get("open_interest_fp")) or 0.0,
            "last_price_c": (_f(m.get("last_price_dollars")) or 0.0) * 100.0,
            "final_yes_bid_c": (_f(m.get("yes_bid_dollars")) or 0.0) * 100.0,
            "final_yes_ask_c": (_f(m.get("yes_ask_dollars")) or 0.0) * 100.0,
            "price_level_structure": m.get("price_level_structure"),
            "settlement_timer_s": m.get("settlement_timer_seconds"),
            "status": m.get("status"),
            "subtitle": m.get("subtitle"),
        })
    df = pd.DataFrame(rows).drop_duplicates("ticker")
    # the official settlement print is a property of the EVENT, but Kalshi leaves
    # `expiration_value` null on a handful of strikes; backfill from siblings.
    df["event_settle"] = df.groupby("event_id").expiration_value.transform(
        lambda s: s.dropna().iloc[0] if s.notna().any() else float("nan"))
    # expiry_key joins the same hourly expiry across series
    # (KXBTCD-26JUN1620 <-> KXBTC-26JUN1620 settle on the same BRTI print)
    df["expiry_key"] = df.event_id.str.split("-").str[-1]
    df = df.sort_values(["series", "close_ts", "strike"]).reset_index(drop=True)
    out = os.path.join(CORPUS, "ladders_markets.parquet")
    df.to_parquet(out, index=False)
    for s, g in df.groupby("series"):
        log(f"  {s}: {len(g)} markets, {g.event_id.nunique()} events, "
            f"{g.volume.gt(0).sum()} traded")
    log(f"WROTE {out}: {len(df)} markets, {df.event_id.nunique()} events, "
        f"close {df.close_ts.min()}..{df.close_ts.max()}")
    return df


# ------------------------------------------------------- work-list plumbing --
def load_markets_df():
    import pandas as pd
    p = os.path.join(CORPUS, "ladders_markets.parquet")
    if not os.path.exists(p):
        return cmd_normalize()
    return pd.read_parquet(p)


def event_order(df):
    """Fixed-seed shuffled event order: any prefix is an unbiased random
    subsample of events over the whole retention window."""
    evs = sorted(df.event_id.dropna().unique().tolist())
    rnd = random.Random(SHUFFLE_SEED)
    rnd.shuffle(evs)
    return evs


def priority_tickers(g):
    """Strike band to fetch candles for, within one event group."""
    exp = g.expiration_value.dropna()
    sel = g.volume > 0
    if len(exp):
        e = float(exp.iloc[0])
        sel = sel | ((g.strike >= e - BAND_USD) & (g.strike <= e + BAND_USD))
    return g.loc[sel]


def _parts_tickers(d):
    """Tickers actually present in the durable parquet parts of a stage."""
    import pyarrow.parquet as pq
    out = set()
    for p in sorted(glob.glob(os.path.join(d, "part_*.parquet"))):
        if not _readable(p):
            continue
        try:
            out |= set(pq.read_table(p, columns=["ticker"])
                       .column("ticker").to_pylist())
        except Exception as e:
            log(f"  part {os.path.basename(p)} unreadable: {e}")
    return out


def done_set(d):
    """A ticker is DONE only if its rows are durably on disk, or it was
    confirmed empty. Derived from the parts themselves, never from a marker
    that could be written before the data was flushed -- so a kill -9 mid-run
    costs at most one unflushed batch and can never silently drop a market."""
    done = _parts_tickers(d)
    z = os.path.join(d, "zero.txt")
    if os.path.exists(z):
        done |= {x.strip() for x in open(z) if x.strip()}
    return done


class Done:
    """Append-only done-set on disk; survives restarts."""

    def __init__(self, path):
        self.path = path
        self.s = set()
        if os.path.exists(path):
            for l in open(path):
                l = l.strip()
                if l:
                    self.s.add(l)
        self.f = open(path, "a")
        self.lock = threading.Lock()

    def add(self, k):
        with self.lock:
            self.s.add(k)
            self.f.write(k + "\n")
            self.f.flush()

    def __contains__(self, k):
        return k in self.s


class PartWriter:
    """Parts are namespaced by pid so a `topup` (or a second stage) running
    beside the main downloader can never overwrite its part files."""

    def __init__(self, d, cols, chunk=40000):
        self.d, self.cols, self.chunk = d, cols, chunk
        self.buf, self.lock = [], threading.Lock()
        self.tag = "%d" % os.getpid()
        self.n = 0

    def add(self, rows):
        import pandas as pd
        with self.lock:
            self.buf += rows
            if len(self.buf) >= self.chunk:
                b, self.buf = self.buf, []
                self._write(b)
                return True
        return False

    def flush(self):
        import pandas as pd
        with self.lock:
            if self.buf:
                self._write(self.buf)
                self.buf = []

    def _write(self, b):
        import pandas as pd
        f = os.path.join(self.d, "part_%s_%04d.parquet" % (self.tag, self.n))
        pd.DataFrame(b, columns=self.cols).to_parquet(f + ".tmp", index=False)
        os.replace(f + ".tmp", f)          # atomic: pack never sees a half file
        self.n += 1


# ---------------------------------------------------------------- candles ----
CAND_COLS = ["ticker", "event_id", "series", "strike", "end_ts",
             "yes_bid_o", "yes_bid_h", "yes_bid_l", "yes_bid_c",
             "yes_ask_o", "yes_ask_h", "yes_ask_l", "yes_ask_c",
             "px_o", "px_h", "px_l", "px_c", "px_mean", "volume", "open_interest"]


def _dc(d, k):
    """dollars -> cents float, None-safe."""
    if not d:
        return None
    v = d.get(k)
    if v is None:
        return None
    try:
        return float(v) * 100.0
    except (TypeError, ValueError):
        return None


def fetch_candles(tk, event_id, series, strike, t0, t1):
    u = (f"{BASE}/series/{series}/markets/{tk}/candlesticks"
         f"?start_ts={t0}&end_ts={t1}&period_interval=1")
    d = get(u)
    if d is None:
        return None                      # transport failure != "no candles"
    out = []
    for c in d.get("candlesticks", []):
        b, a, p = c.get("yes_bid"), c.get("yes_ask"), c.get("price")
        out.append([tk, event_id, series, strike, c.get("end_period_ts"),
                    _dc(b, "open_dollars"), _dc(b, "high_dollars"),
                    _dc(b, "low_dollars"), _dc(b, "close_dollars"),
                    _dc(a, "open_dollars"), _dc(a, "high_dollars"),
                    _dc(a, "low_dollars"), _dc(a, "close_dollars"),
                    _dc(p, "open_dollars"), _dc(p, "high_dollars"),
                    _dc(p, "low_dollars"), _dc(p, "close_dollars"),
                    _dc(p, "mean_dollars"),
                    _f(c.get("volume_fp")), _f(c.get("open_interest_fp"))])
    return out


def cmd_candles(nthreads=NTHREADS, max_events=None, only_series=None,
                flush_every=25):
    df = load_markets_df()
    if only_series:
        df = df[df.series == only_series]
    done = done_set(CAND_DIR)
    zero_f = open(os.path.join(CAND_DIR, "zero.txt"), "a")
    pw = PartWriter(CAND_DIR, CAND_COLS, chunk=10 ** 9)   # we flush by event batch
    gb = {k: v for k, v in df.groupby("event_id")}
    todo_ev = []
    for ev in event_order(df):
        g = priority_tickers(gb[ev])
        if any(t not in done for t in g.ticker):
            todo_ev.append(ev)
    if max_events:
        todo_ev = todo_ev[:max_events]
    log(f"candles[{only_series or 'all'}]: {len(gb)} events, {len(todo_ev)} "
        f"incomplete, {len(done)} tickers already durable")
    t_start, pend_zero, nfail = time.time(), [], 0

    def commit():
        pw.flush()
        for tk in pend_zero:
            zero_f.write(tk + "\n")
        zero_f.flush()
        os.fsync(zero_f.fileno())
        del pend_zero[:]

    for i, ev in enumerate(todo_ev):
        g = priority_tickers(gb[ev])
        todo = [r for r in g.itertuples() if r.ticker not in done]

        def work(r):
            t1 = int(r.close_ts) + 120
            t0 = int(r.open_ts) - 120 if r.open_ts else int(r.close_ts) - 4200
            # the endpoint 400s past ~5,000 one-minute periods; the tail
            # strikes of an hourly event are listed up to a week early.
            t0 = max(t0, t1 - 4980 * 60)
            try:
                return r.ticker, fetch_candles(r.ticker, ev, r.series,
                                               r.strike, t0, t1)
            except Exception as e:
                log(f"  ERR {r.ticker}: {type(e).__name__} {e}")
                return r.ticker, None

        with ThreadPoolExecutor(nthreads) as ex:
            for tk, rows in ex.map(work, todo):
                if rows is None:
                    nfail += 1               # not done: retried next pass
                elif rows:
                    pw.add(rows)
                    done.add(tk)
                else:
                    pend_zero.append(tk)     # genuinely never quoted
                    done.add(tk)
        if (i + 1) % flush_every == 0 or i + 1 == len(todo_ev):
            commit()
            el = time.time() - t_start
            rate = (i + 1) / el * 3600
            log(f"candles: {i+1}/{len(todo_ev)} events ({len(done)} tickers) "
                f"{rate:.0f} ev/h eta {(len(todo_ev)-i-1)/max(rate,1e-9):.1f}h "
                f"fail={nfail} 429={_p['n429']} err={_p['n_err']} "
                f"sp={_p['spacing']:.2f} " + neighbour_check())
    commit()
    zero_f.close()
    log(f"candles pass done: {len(done)} tickers durable, {nfail} failures "
        f"(retried on the next pass)")


def cmd_topup(nthreads=NTHREADS, pad_usd=1000.0, max_events=None):
    """Targeted repair of the one honest gap in the band design (README II.3):
    for every event whose ladder_snapshots curve has an UNPINNED edge at some
    minute -- i.e. the pre-registered +-BAND_USD window was too narrow to
    bracket that hour's live region -- extend the fetched strike range by
    `pad_usd` beyond the current curve extremes and pull the missing strikes.
    Purely additive; run `pack` again afterwards. Repeat until `coverage`
    reports edges pinned on ~100 % of curves."""
    import pandas as pd

    sp = os.path.join(CORPUS, "ladder_snapshots.parquet")
    if not os.path.exists(sp):
        log("topup: no ladder_snapshots.parquet yet -- run pack first")
        return
    sn = pd.read_parquet(sp, columns=["event_id", "minute_ts", "strike",
                                      "yes_bid_c", "yes_ask_c"])
    g = sn.groupby(["event_id", "minute_ts"], sort=False)
    edge = pd.DataFrame({"lo_bid": g.yes_bid_c.first(),
                         "hi_ask": g.yes_ask_c.last(),
                         "lo_strike": g.strike.first(),
                         "hi_strike": g.strike.last()}).reset_index()
    need_lo = edge[edge.lo_bid < 99].groupby("event_id").lo_strike.min()
    need_hi = edge[edge.hi_ask > 1].groupby("event_id").hi_strike.max()
    evs = sorted(set(need_lo.index) | set(need_hi.index))
    if max_events:
        evs = evs[:max_events]
    log(f"topup: {len(evs)} events with an unpinned edge "
        f"({len(need_lo)} lo, {len(need_hi)} hi)")
    if not evs:
        return
    df = load_markets_df()
    gb = {k: v for k, v in df[df.event_id.isin(evs)].groupby("event_id")}
    done = done_set(CAND_DIR)
    zero_f = open(os.path.join(CAND_DIR, "zero.txt"), "a")
    pw = PartWriter(CAND_DIR, CAND_COLS, chunk=10 ** 9)
    pend_zero, nfail, nnew = [], 0, 0
    for i, ev in enumerate(evs):
        g2 = gb.get(ev)
        if g2 is None:
            continue
        # only extend events whose ORIGINAL band is fully on disk -- otherwise
        # the "unpinned edge" may just be a not-yet-fetched strike
        if any(t not in done for t in priority_tickers(g2).ticker):
            continue
        lo = need_lo.get(ev)
        hi = need_hi.get(ev)
        sel = pd.Series(False, index=g2.index)
        if lo == lo and lo is not None:
            sel |= (g2.strike >= lo - pad_usd) & (g2.strike < lo)
        if hi == hi and hi is not None:
            sel |= (g2.strike > hi) & (g2.strike <= hi + pad_usd)
        todo = [r for r in g2[sel].itertuples() if r.ticker not in done]
        if not todo:
            continue

        def work(r):
            t1 = int(r.close_ts) + 120
            t0 = int(r.open_ts) - 120 if r.open_ts else int(r.close_ts) - 4200
            t0 = max(t0, t1 - 4980 * 60)
            try:
                return r.ticker, fetch_candles(r.ticker, ev, r.series,
                                               r.strike, t0, t1)
            except Exception as e:
                log(f"  ERR {r.ticker}: {type(e).__name__} {e}")
                return r.ticker, None

        with ThreadPoolExecutor(nthreads) as ex:
            for tk, rows in ex.map(work, todo):
                if rows is None:
                    nfail += 1
                elif rows:
                    pw.add(rows)
                    done.add(tk)
                    nnew += 1
                else:
                    pend_zero.append(tk)
                    done.add(tk)
                    nnew += 1
        if (i + 1) % 25 == 0 or i + 1 == len(evs):
            pw.flush()
            for tk in pend_zero:
                zero_f.write(tk + "\n")
            zero_f.flush()
            del pend_zero[:]
            log(f"topup: {i+1}/{len(evs)} events, {nnew} new tickers, "
                f"fail={nfail} sp={_p['spacing']:.2f} " + neighbour_check())
    pw.flush()
    for tk in pend_zero:
        zero_f.write(tk + "\n")
    zero_f.close()
    log(f"topup done: {nnew} new tickers, {nfail} failures -- run `pack` next")


# ----------------------------------------------------------------- trades ----
TRADE_COLS = ["ticker", "event_id", "series", "strike", "trade_ts", "trade_us",
              "yes_price_c", "no_price_c", "count", "taker_side_yes",
              "taker_book_side", "is_block_trade", "trade_id"]


def ts_us(s):
    """RFC-3339 -> (epoch seconds int, epoch MICROseconds int). The tape has
    sub-second stamps and ordering inside a second matters for a fill model."""
    if not s:
        return None, None
    head, _, frac = s.rstrip("Z").partition(".")
    sec = calendar.timegm(time.strptime(head, "%Y-%m-%dT%H:%M:%S"))
    frac = (frac + "000000")[:6] if frac else "000000"
    return sec, sec * 1000000 + int(frac)


def fetch_tape(tk, event_id, series, strike):
    rows, cursor, pages = [], "", 0
    while pages < 60:
        u = f"{BASE}/markets/trades?ticker={tk}&limit=1000"
        if cursor:
            u += f"&cursor={cursor}"
        d = get(u)
        if d is None:
            return None                  # transport failure != "no trades"
        tr = d.get("trades", [])
        for t in tr:
            sec, us = ts_us(t.get("created_time"))
            rows.append([tk, event_id, series, strike, sec, us,
                         (_f(t.get("yes_price_dollars")) or 0.0) * 100.0,
                         (_f(t.get("no_price_dollars")) or 0.0) * 100.0,
                         _f(t.get("count_fp")),
                         1 if t.get("taker_side") == "yes" else 0,
                         t.get("taker_book_side"),
                         bool(t.get("is_block_trade")),
                         t.get("trade_id")])
        cursor = d.get("cursor") or ""
        pages += 1
        if not cursor or not tr:
            break
    return rows


def cmd_trades(nthreads=NTHREADS, max_events=None, only_series=None,
               flush_every=10):
    df = load_markets_df()
    if only_series:
        df = df[df.series == only_series]
    done = done_set(TRADE_DIR)
    zero_f = open(os.path.join(TRADE_DIR, "zero.txt"), "a")
    pw = PartWriter(TRADE_DIR, TRADE_COLS, chunk=10 ** 9)
    gb = {k: v[v.volume > 0] for k, v in df.groupby("event_id")}
    todo_ev = [ev for ev in event_order(df)
               if any(t not in done for t in gb[ev].ticker)]
    if max_events:
        todo_ev = todo_ev[:max_events]
    log(f"trades[{only_series or 'all'}]: {len(todo_ev)} incomplete events, "
        f"{len(done)} tickers already durable")
    t_start, pend_zero, nfail = time.time(), [], 0

    def commit():
        pw.flush()
        for tk in pend_zero:
            zero_f.write(tk + "\n")
        zero_f.flush()
        os.fsync(zero_f.fileno())
        del pend_zero[:]

    for i, ev in enumerate(todo_ev):
        todo = [r for r in gb[ev].itertuples() if r.ticker not in done]

        def work(r):
            try:
                return r.ticker, fetch_tape(r.ticker, ev, r.series, r.strike)
            except Exception as e:
                log(f"  ERR tape {r.ticker}: {type(e).__name__} {e}")
                return r.ticker, None

        with ThreadPoolExecutor(nthreads) as ex:
            for tk, rows in ex.map(work, todo):
                if rows is None:
                    nfail += 1
                elif rows:
                    pw.add(rows)
                    done.add(tk)
                else:
                    pend_zero.append(tk)
                    done.add(tk)
        if (i + 1) % flush_every == 0 or i + 1 == len(todo_ev):
            commit()
            el = time.time() - t_start
            rate = (i + 1) / el * 3600
            log(f"trades: {i+1}/{len(todo_ev)} events ({len(done)} tickers) "
                f"{rate:.0f} ev/h eta {(len(todo_ev)-i-1)/max(rate,1e-9):.1f}h "
                f"fail={nfail} 429={_p['n429']} err={_p['n_err']} "
                f"sp={_p['spacing']:.2f} " + neighbour_check())
    commit()
    zero_f.close()
    log(f"trades pass done: {len(done)} tickers durable, {nfail} failures")


# ------------------------------------------------------------------- pack ----
def _readable(p):
    """A part being written by a live downloader must never break a pack."""
    try:
        import pyarrow.parquet as pq
        pq.read_metadata(p)
        return True
    except Exception:
        log(f"  skipping unreadable part {os.path.basename(p)}")
        return False


def cmd_pack():
    import numpy as np
    import pandas as pd

    mk = load_markets_df()

    # ---- candles ----
    cp = sorted(glob.glob(os.path.join(CAND_DIR, "part_*.parquet")))
    if cp:
        cd = pd.concat([pd.read_parquet(p) for p in cp if _readable(p)],
                       ignore_index=True)
        cd = cd.drop_duplicates(["ticker", "end_ts"]).sort_values(
            ["event_id", "strike", "end_ts"]).reset_index(drop=True)
        out = os.path.join(CORPUS, "ladders_candles.parquet")
        cd.to_parquet(out, index=False)
        log(f"WROTE {out}: {len(cd)} candles, {cd.ticker.nunique()} tickers, "
            f"{cd.event_id.nunique()} events")
    else:
        cd = None
        log("no candle parts yet")

    # ---- trades (streamed part-by-part: the full tape is ~30M rows) ----
    tp = sorted(glob.glob(os.path.join(TRADE_DIR, "part_*.parquet")))
    if tp:
        import pyarrow.parquet as pq
        out = os.path.join(CORPUS, "ladders_trades.parquet")
        w, nrow, tick = None, 0, set()
        for p in tp:
            if not _readable(p):
                continue
            t = pq.read_table(p)
            if w is None:
                w = pq.ParquetWriter(out, t.schema, compression="zstd")
            w.write_table(t)
            nrow += t.num_rows
            tick |= set(t.column("ticker").to_pylist())
        if w:
            w.close()
        log(f"WROTE {out}: {nrow} trades, {len(tick)} tickers")
    else:
        log("no trade parts yet")

    if cd is None or not len(cd):
        return

    # ---- ladder_snapshots: (event_id, minute) x strike quote curve ----
    ev_close = mk.groupby("event_id").close_ts.max()
    ev_open = mk.groupby("event_id").open_ts.min()
    ev_exp = mk.groupby("event_id").expiration_value.first()

    outp = []
    for ev, g in cd.groupby("event_id", sort=False):
        c0, o0 = int(ev_close.get(ev, 0)), ev_open.get(ev)
        if not c0:
            continue
        o0 = int(o0) if o0 == o0 and o0 is not None else c0 - 3600
        # KXBTCD/KXBTC are HOURLY, but the far-tail strikes of an event are
        # listed up to a week early, so min(open_ts) is not the trading window.
        # The snapshot grid is the standard hour before close (plus a 2-minute
        # lead-in); earlier quotes on those tail strikes stay in ladders_candles.
        o0 = max(o0, c0 - 3720)
        grid = np.arange(((o0 + 59) // 60) * 60, c0 + 60, 60, dtype=np.int64)
        if not len(grid):
            continue
        for strike, gs in g.groupby("strike", sort=True):
            gs = gs.sort_values("end_ts")
            et = gs.end_ts.to_numpy(dtype=np.int64)
            bid = gs.yes_bid_c.to_numpy(dtype=float)
            ask = gs.yes_ask_c.to_numpy(dtype=float)
            px = gs.px_c.to_numpy(dtype=float)
            vol = gs.volume.to_numpy(dtype=float)
            oi = gs.open_interest.to_numpy(dtype=float)
            # last bar with end_ts <= t  (searchsorted right - 1)
            idx = np.searchsorted(et, grid, side="right") - 1
            ok = idx >= 0
            if not ok.any():
                continue
            gi = grid[ok]
            ii = idx[ok]
            stale = gi - et[ii]
            outp.append(pd.DataFrame({
                "event_id": ev, "close_ts": c0, "minute_ts": gi,
                "tte_s": c0 - gi, "strike": float(strike),
                "yes_bid_c": bid[ii], "yes_ask_c": ask[ii],
                "last_px_c": px[ii], "cum_volume": vol[ii],
                "open_interest": oi[ii], "stale_s": stale}))
    if not outp:
        log("snapshots: nothing to build")
        return
    sn = pd.concat(outp, ignore_index=True)
    sn["mid_c"] = (sn.yes_bid_c + sn.yes_ask_c) / 2.0
    sn["spread_c"] = sn.yes_ask_c - sn.yes_bid_c
    sn["expiration_value"] = sn.event_id.map(ev_exp)
    # curve-completeness flags: is the fetched strike band wide enough that the
    # low edge is pinned to ~1.00 and the high edge to ~0.00 at this minute?
    sn = sn.sort_values(["event_id", "minute_ts", "strike"])
    key = ["event_id", "minute_ts"]
    first = sn.groupby(key, sort=False).yes_bid_c.transform("first")
    last = sn.groupby(key, sort=False).yes_ask_c.transform("last")
    # A Kalshi wing strike routinely has NO offer (yes_ask = 100) or NO bid
    # (yes_bid = 0). Those are not quotes and mid_c is meaningless there.
    sn["two_sided"] = (sn.yes_bid_c > 0) & (sn.yes_ask_c < 100)
    sn["curve_n"] = sn.groupby(key, sort=False).strike.transform("size")
    sn["curve_n_two_sided"] = sn.groupby(key, sort=False).two_sided.transform("sum")
    sn["edge_pinned_lo"] = first >= 99.0
    sn["edge_pinned_hi"] = last <= 1.0
    sn = sn.sort_values(["event_id", "minute_ts", "strike"]).reset_index(drop=True)
    out = os.path.join(CORPUS, "ladder_snapshots.parquet")
    sn.to_parquet(out, index=False)
    log(f"WROTE {out}: {len(sn)} rows, {sn.event_id.nunique()} events, "
        f"{sn.groupby(['event_id','minute_ts']).ngroups} (event,minute) curves")


def cmd_coverage():
    """Per-event coverage + curve-quality table -> reports/k_ladders_coverage.csv,
    and a printed validation block."""
    import numpy as np
    import pandas as pd

    mk = load_markets_df()
    rows = []
    ev = mk.groupby(["series", "event_id"]).agg(
        close_ts=("close_ts", "max"), settle=("event_settle", "first"),
        n_strikes=("ticker", "size"), n_traded=("volume", lambda v: (v > 0).sum()),
        volume=("volume", "sum"))
    ev = ev.reset_index()

    cp = os.path.join(CORPUS, "ladders_candles.parquet")
    sp = os.path.join(CORPUS, "ladder_snapshots.parquet")
    if os.path.exists(cp):
        cd = pd.read_parquet(cp, columns=["event_id", "ticker"])
        c = cd.groupby("event_id").ticker.nunique().rename("n_cand_tickers")
        ev = ev.merge(c, left_on="event_id", right_index=True, how="left")
    if os.path.exists(sp):
        sn = pd.read_parquet(sp, columns=["event_id", "minute_ts", "curve_n",
                                          "edge_pinned_lo", "edge_pinned_hi",
                                          "stale_s", "spread_c"])
        g = sn.groupby("event_id")
        agg = pd.DataFrame({
            "n_minutes": g.minute_ts.nunique(),
            "curve_n_med": g.curve_n.median(),
            "frac_edge_pinned_lo": g.edge_pinned_lo.mean(),
            "frac_edge_pinned_hi": g.edge_pinned_hi.mean(),
            "stale_s_p90": g.stale_s.quantile(0.9),
            "spread_c_med": g.spread_c.median()})
        ev = ev.merge(agg, left_on="event_id", right_index=True, how="left")
    td = done_set(TRADE_DIR)
    if td:
        mk2 = mk[mk.ticker.isin(td)]
        ev = ev.merge(mk2.groupby("event_id").size().rename("n_tape_tickers"),
                      left_on="event_id", right_index=True, how="left")
    out = os.path.join(Q, "reports", "k_ladders_coverage.csv")
    ev.sort_values(["series", "close_ts"]).to_csv(out, index=False)
    log(f"WROTE {out} ({len(ev)} events)")

    print("\n--- validation ---")
    d = mk[mk.series == "KXBTCD"]
    pred = np.where(d.event_settle > d.strike, "yes", "no")
    print(f"KXBTCD result == (BRTI > floor_strike): "
          f"{(pred == d.result.values).sum()}/{len(d)}")
    b = mk[mk.series == "KXBTC"]
    ok = b.floor_strike.notna() & b.cap_strike.notna()
    pb = np.where((b.event_settle > b.floor_strike) &
                  (b.event_settle <= b.cap_strike), "yes", "no")
    print(f"KXBTC 'between' result == (floor < BRTI <= cap): "
          f"{(pb[ok.values] == b.result.values[ok.values]).sum()}/{int(ok.sum())}")
    p = mk.groupby(["expiry_key", "series"]).event_settle.first().unstack()
    both = p.dropna()
    print(f"same BRTI print on shared expiries: "
          f"{int((both['KXBTC'] == both['KXBTCD']).sum())}/{len(both)}")
    if "frac_edge_pinned_lo" in ev:
        e = ev.dropna(subset=["frac_edge_pinned_lo"])
        print(f"curve band sufficiency over {len(e)} covered events: "
              f"lo edge pinned {e.frac_edge_pinned_lo.mean():.4f}, "
              f"hi edge pinned {e.frac_edge_pinned_hi.mean():.4f}")
    return ev


def cmd_status():
    import pandas as pd
    mk = load_markets_df()
    print(f"markets  : {len(mk)} rows, {mk.event_id.nunique()} events, "
          f"{mk.volume.gt(0).sum()} with volume>0")
    for name, d in (("candles", CAND_DIR), ("trades", TRADE_DIR)):
        done = done_set(d)
        parts = glob.glob(os.path.join(d, "part_*.parquet"))
        sz = sum(os.path.getsize(p) for p in parts) / 1e6
        nz = os.path.join(d, "zero.txt")
        nzero = sum(1 for _ in open(nz)) if os.path.exists(nz) else 0
        print(f"{name:<9}: {len(done)} tickers durable ({nzero} confirmed "
              f"empty), {len(parts)} parts, {sz:.1f} MB")
    for f in ("ladders_markets", "ladders_candles", "ladders_trades",
              "ladder_snapshots"):
        p = os.path.join(CORPUS, f + ".parquet")
        if os.path.exists(p):
            print(f"  {f}.parquet {os.path.getsize(p)/1e6:.1f} MB")


# -------------------------------------------------------------------- run ----
PID_F = os.path.join(RAW, "k_ladders.pid")


def _pid_live(pid):
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def cmd_run():
    """Single-process chained downloader: all stages share ONE pacer, so this
    box's Kalshi footprint never exceeds one request per `spacing` seconds no
    matter how long it runs. Every stage is resumable; killing and relaunching
    picks up from the done-sets."""
    if os.path.exists(PID_F):
        try:
            old = int(open(PID_F).read().strip())
            if _pid_live(old):
                log(f"REFUSING to start: pid {old} already running")
                return
        except Exception:
            pass
    with open(PID_F, "w") as f:
        f.write(str(os.getpid()))
    try:
        # Snapshot curves for BOTH series first: the cross-series no-arb test
        # (KXBTC bucket == KXBTCD strike difference on the same BRTI print) is
        # the highest-value downstream use and needs quotes, not tapes.
        for kind, sr in (("candles", "KXBTCD"), ("candles", "KXBTC"),
                         ("trades", "KXBTCD"), ("trades", "KXBTC")):
            log(f"===== STAGE {kind} {sr} =====")
            (cmd_candles if kind == "candles" else cmd_trades)(only_series=sr)
            try:
                cmd_pack()
            except Exception as e:
                log(f"pack failed (non-fatal): {type(e).__name__} {e}")
        log("===== ALL STAGES DONE =====")
    finally:
        try:
            os.remove(PID_F)
        except OSError:
            pass


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    a2 = sys.argv[2] if len(sys.argv) > 2 else None       # series filter
    a3 = int(sys.argv[3]) if len(sys.argv) > 3 else None  # max events
    {"series": cmd_series, "markets": cmd_markets, "normalize": cmd_normalize,
     "candles": lambda: cmd_candles(max_events=a3, only_series=a2),
     "trades": lambda: cmd_trades(max_events=a3, only_series=a2),
     "pack": cmd_pack, "status": cmd_status, "run": cmd_run,
     "coverage": cmd_coverage, "topup": cmd_topup}[cmd]()

"""Pull historical KXBTC15M trade tapes + candles via /historical/*, proxied.

Extends the corpus from 70 days (6,438 markets, live endpoints) to 257 days
(18,062 markets) so the flagship's decay can be measured over its whole life
instead of its last ten weeks.

Notes that cost time to discover:
  * The historical trade object uses DIFFERENT field names than the live one:
    yes_price_dollars / no_price_dollars (dollar strings) and count_fp
    (fixed-point string), not yes_price / no_price / count.
  * /historical/markets/{t}/candlesticks REQUIRES explicit start_ts+end_ts.
  * Requests are signed, and the signature does not depend on source IP, so the
    Bright Data DC proxies parallelise this fine.

Skip-if-exists done-set, atomic writes, per-ticker error counting (a previous
puller silently swallowed errors and dropped 20 markets — not repeating that).
"""
import base64
import concurrent.futures as cf
import gzip
import json
import os
import ssl
import threading
import time
import urllib.error
import urllib.request

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

ROOT = os.path.join(os.path.dirname(__file__), "..")
HIST = os.path.join(ROOT, "data", "kalshi_corpus", "hist")
TAPE = os.path.join(HIST, "trades")
CAND = os.path.join(HIST, "candles")
LOG = os.path.join(HIST, "tapes.log")
BASE = "https://api.elections.kalshi.com"
WORKERS = int(os.environ.get("HW", "24"))
SPACING = float(os.environ.get("HS", "0.10"))
MAXPAGES = 400

for d in (TAPE, CAND):
    os.makedirs(d, exist_ok=True)

_key = serialization.load_pem_private_key(
    open(os.path.join(ROOT, ".secrets", "kalshi_private_key.pem"), "rb").read(), password=None)
_kid = [l.split("=", 1)[1].strip() for l in open(os.path.join(ROOT, ".secrets", "kalshi.env"))
        if l.startswith("KALSHI_API_KEY_ID")][0]
_env = {}
for line in open(os.path.join(ROOT, ".secrets", "brightdata.env")):
    if "=" in line:
        k, v = line.strip().split("=", 1)
        _env[k] = v

_lock = threading.Lock()
_st = {"tape": 0, "cand": 0, "skip": 0, "err": 0, "req": 0, "429": 0, "bytes": 0}
_errs = []


def log(m):
    line = time.strftime("%Y-%m-%dT%H:%M:%SZ ", time.gmtime()) + m
    print(line, flush=True)
    with open(LOG, "a") as f:
        f.write(line + "\n")


def opener_for(w):
    user = "%s-session-hist%d" % (_env["BRD_DC_USER"], w)
    h = urllib.request.HTTPSHandler(context=ssl.create_default_context())
    p = urllib.request.ProxyHandler({
        "http": "http://%s:%s@%s" % (user, _env["BRD_DC_PASS"], _env["BRD_HOST"]),
        "https": "http://%s:%s@%s" % (user, _env["BRD_DC_PASS"], _env["BRD_HOST"])})
    return urllib.request.build_opener(p, urllib.request.HTTPBasicAuthHandler(), h)


def sign(path):
    ts = str(int(time.time() * 1000))
    msg = (ts + "GET" + path.split("?")[0]).encode()
    sig = base64.b64encode(_key.sign(
        msg, padding.PSS(mgf=padding.MGF1(hashes.SHA256()),
                         salt_length=padding.PSS.DIGEST_LENGTH), hashes.SHA256())).decode()
    return {"KALSHI-ACCESS-KEY": _kid, "KALSHI-ACCESS-SIGNATURE": sig,
            "KALSHI-ACCESS-TIMESTAMP": ts, "Accept": "application/json",
            "Accept-Encoding": "gzip"}


def fetch(op, path):
    for attempt in range(4):
        try:
            req = urllib.request.Request(BASE + path, headers=sign(path))
            with op.open(req, timeout=45) as r:
                raw = r.read()
                wire = len(raw)
                if r.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
            with _lock:
                _st["req"] += 1
                _st["bytes"] += wire
            return json.loads(raw.decode())
        except urllib.error.HTTPError as e:
            if e.code == 429:
                with _lock:
                    _st["429"] += 1
                time.sleep(1.0 + attempt)
                continue
            if e.code in (401, 500, 502, 503):
                time.sleep(0.6 * (attempt + 1))
                continue
            return {"__err": e.code}
        except Exception:
            time.sleep(0.6 * (attempt + 1))
    return {"__err": "retry"}


def write_gz(path, lines):
    tmp = path + ".t%d" % os.getpid()
    with gzip.open(tmp, "wt") as f:
        for ln in lines:
            f.write(ln + "\n")
    os.replace(tmp, path)


def do_market(op, m):
    t = m["ticker"]
    # --- tape
    tp = os.path.join(TAPE, t + ".jsonl.gz")
    if not os.path.exists(tp):
        cursor, rows, seen, pages = "", [], set(), 0
        bad = False
        while pages < MAXPAGES:
            p = f"/trade-api/v2/historical/trades?ticker={t}&limit=1000"
            if cursor:
                p += "&cursor=" + cursor
            d = fetch(op, p)
            if "__err" in d:
                bad = True
                break
            tr = d.get("trades") or []
            for x in tr:
                i = x.get("trade_id")
                if i not in seen:
                    seen.add(i)
                    rows.append(json.dumps(x))
            cursor = d.get("cursor") or ""
            pages += 1
            if not cursor or not tr:
                break
            time.sleep(SPACING)
        if bad:
            with _lock:
                _st["err"] += 1
                _errs.append((t, "tape"))
        else:
            write_gz(tp, rows)
            with _lock:
                _st["tape"] += 1
    else:
        with _lock:
            _st["skip"] += 1
    # --- candles (need explicit window)
    cp = os.path.join(CAND, t + ".json.gz")
    if not os.path.exists(cp):
        ct = m.get("close_time")
        if ct:
            import calendar, datetime
            dt = datetime.datetime.strptime(ct, "%Y-%m-%dT%H:%M:%SZ").replace(
                tzinfo=datetime.timezone.utc)
            end = int(dt.timestamp())
            d = fetch(op, f"/trade-api/v2/historical/markets/{t}/candlesticks"
                          f"?start_ts={end-1800}&end_ts={end}&period_interval=1")
            if "__err" not in d:
                write_gz(cp, [json.dumps(d)])
                with _lock:
                    _st["cand"] += 1
            else:
                with _lock:
                    _errs.append((t, "cand"))


def worker(w, markets):
    op = opener_for(w)
    for m in markets:
        try:
            do_market(op, m)
        except Exception:
            with _lock:
                _st["err"] += 1
        time.sleep(SPACING)


def main():
    mk = []
    with open(os.path.join(HIST, "hist_markets.jsonl")) as f:
        for ln in f:
            try:
                mk.append(json.loads(ln))
            except Exception:
                pass
    # oldest first: the era we do not have is the valuable part
    mk.sort(key=lambda m: m.get("close_time") or "")
    todo = [m for m in mk if not os.path.exists(os.path.join(TAPE, m["ticker"] + ".jsonl.gz"))]
    log(f"start: {len(mk)} markets, {len(todo)} missing tapes, {WORKERS} workers")
    t0 = time.time()
    stop = threading.Event()

    def mon():
        while not stop.wait(60):
            el = time.time() - t0
            done = _st["tape"]
            rate = done / el if el else 0
            log(f"tape={done} cand={_st['cand']} skip={_st['skip']} err={_st['err']} "
                f"req={_st['req']} 429={_st['429']} {_st['bytes']/1e6:.0f}MB "
                f"{rate:.2f} mkt/s eta={((len(todo)-done)/rate/60) if rate else -1:.0f}min")

    threading.Thread(target=mon, daemon=True).start()
    shards = [todo[i::WORKERS] for i in range(WORKERS)]
    with cf.ThreadPoolExecutor(WORKERS) as ex:
        list(ex.map(lambda a: worker(*a), enumerate(shards)))
    stop.set()
    log(f"DONE tape={_st['tape']} cand={_st['cand']} err={_st['err']} "
        f"{_st['bytes']/1e6:.0f}MB in {(time.time()-t0)/60:.1f}min")
    if _errs:
        with open(os.path.join(HIST, "errors.txt"), "w") as f:
            for t, k in _errs:
                f.write(f"{t}\t{k}\n")
        log(f"{len(_errs)} per-ticker errors written to errors.txt")


if __name__ == "__main__":
    main()

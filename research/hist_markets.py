"""Enumerate the full KXBTC15M market history via /historical/markets.

Wave B's recon claimed ~23,900 markets reaching back to ~2025-12-10, against
the 6,534 (70 days) the live endpoints expose. This confirms the real count and
banks the settlement records, which are the labels every study needs.

Cursor-paginate only: min_close_ts/max_close_ts are silently ignored.
"""
import base64
import gzip
import json
import os
import sys
import time
import urllib.error
import urllib.request

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

ROOT = os.path.join(os.path.dirname(__file__), "..")
OUT = os.path.join(ROOT, "data", "kalshi_corpus", "hist")
os.makedirs(OUT, exist_ok=True)
MARKETS = os.path.join(OUT, "hist_markets.jsonl")
LOG = os.path.join(OUT, "hist.log")
BASE = "https://api.elections.kalshi.com"
SERIES = sys.argv[1] if len(sys.argv) > 1 else "KXBTC15M"
SPACING = 0.35

_key = serialization.load_pem_private_key(
    open(os.path.join(ROOT, ".secrets", "kalshi_private_key.pem"), "rb").read(), password=None)
_kid = [l.split("=", 1)[1].strip() for l in open(os.path.join(ROOT, ".secrets", "kalshi.env"))
        if l.startswith("KALSHI_API_KEY_ID")][0]


def log(m):
    line = time.strftime("%Y-%m-%dT%H:%M:%SZ ", time.gmtime()) + m
    print(line, flush=True)
    with open(LOG, "a") as f:
        f.write(line + "\n")


def sget(path):
    for attempt in range(5):
        ts = str(int(time.time() * 1000))
        msg = (ts + "GET" + path.split("?")[0]).encode()
        sig = base64.b64encode(_key.sign(
            msg, padding.PSS(mgf=padding.MGF1(hashes.SHA256()),
                             salt_length=padding.PSS.DIGEST_LENGTH), hashes.SHA256())).decode()
        req = urllib.request.Request(BASE + path, headers={
            "KALSHI-ACCESS-KEY": _kid, "KALSHI-ACCESS-SIGNATURE": sig,
            "KALSHI-ACCESS-TIMESTAMP": ts, "Accept": "application/json"})
        try:
            return json.loads(urllib.request.urlopen(req, timeout=30).read())
        except urllib.error.HTTPError as e:
            if e.code in (401, 429, 502, 503):
                time.sleep(0.8 * (attempt + 1))
                continue
            raise
        except Exception:
            time.sleep(0.8 * (attempt + 1))
    return None


def main():
    have = set()
    if os.path.exists(MARKETS):
        with open(MARKETS) as f:
            for ln in f:
                try:
                    have.add(json.loads(ln)["ticker"])
                except Exception:
                    pass
    log(f"start series={SERIES}; {len(have)} already banked")
    out = open(MARKETS, "a")
    cursor, pages, added = "", 0, 0
    oldest = None
    while True:
        p = f"/trade-api/v2/historical/markets?series_ticker={SERIES}&limit=1000"
        if cursor:
            p += "&cursor=" + cursor
        d = sget(p)
        if d is None:
            log("give up: repeated errors")
            break
        ms = d.get("markets") or []
        if not ms:
            log("no markets returned — end of history")
            break
        for m in ms:
            t = m.get("ticker")
            if t and t not in have:
                have.add(t)
                out.write(json.dumps(m) + "\n")
                added += 1
            ct = m.get("close_time")
            if ct and (oldest is None or ct < oldest):
                oldest = ct
        out.flush()
        pages += 1
        cursor = d.get("cursor") or ""
        if pages % 5 == 0:
            log(f"page {pages}: total={len(have)} added={added} oldest={oldest}")
        if not cursor:
            log("cursor exhausted")
            break
        time.sleep(SPACING)
    out.close()
    log(f"DONE total={len(have)} added={added} oldest_close={oldest} pages={pages}")


if __name__ == "__main__":
    main()

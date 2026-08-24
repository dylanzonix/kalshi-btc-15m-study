"""k_basis study — step 3: pull every settled Kalshi BTC market (the ground truth).

`expiration_value` on a settled KXBTC15M / KXBTCD market IS the official CF Benchmarks
BRTI print Kalshi settled on (per rules_primary: the simple average of the 60 one-second
BRTI values in the final minute).  That gives ~96 official BRTI observations per day for
the whole retention window — the calibration target for every price proxy we build.

Public, unauthenticated GETs only.  Usage:
    python research/k_corpus_kalshi.py KXBTC15M <out.parquet>
"""
import os, sys, time, json, gzip, urllib.request, urllib.error

import pandas as pd

HOST = "https://api.elections.kalshi.com/trade-api/v2"
UA = "Mozilla/5.0 (compatible; quant-research-corpus/1.0)"
SPACING = 0.35   # >= 300ms per the study brief; shares this IP with 2 live daemons


def log(m):
    print(time.strftime("%H:%M:%S ") + m, flush=True)


def get(path, params, spacing=SPACING):
    url = HOST + path + "?" + urllib.parse.urlencode(params)
    delay = spacing
    for attempt in range(6):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA,
                                                       "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as r:
                out = json.loads(r.read())
            time.sleep(delay)
            return out
        except urllib.error.HTTPError as e:
            if e.code == 429:
                delay = min(delay * 1.6, 4.0)
                log("  429 -> backing off to %.2fs" % delay)
                time.sleep(delay * 2)
                continue
            log("  HTTP %d on %s" % (e.code, path))
            time.sleep(2.0 * (attempt + 1))
        except Exception as e:
            log("  err %s" % e)
            time.sleep(2.0 * (attempt + 1))
    raise RuntimeError("failed: " + url)


import urllib.parse  # noqa: E402  (used inside get)

# The API renamed money fields to *_dollars and sizes to *_fp; keep everything
# except the two bulky free-text rule blobs (sampled separately into rules_sample.json).
DROP = ["rules_primary", "rules_secondary"]


def main():
    series = sys.argv[1]
    outp = sys.argv[2]
    rows, cursor, page = [], None, 0
    while True:
        p = {"series_ticker": series, "status": "settled", "limit": 1000}
        if cursor:
            p["cursor"] = cursor
        j = get("/markets", p)
        ms = j.get("markets", [])
        rows.extend(ms)
        cursor = j.get("cursor") or None
        page += 1
        log("page %d: +%d markets (total %d) cursor=%s"
            % (page, len(ms), len(rows), (cursor or "")[:14]))
        if not cursor or not ms:
            break
    df = pd.DataFrame(rows)
    log("raw columns: %s" % sorted(df.columns.tolist()))
    # stash the settlement rule text once (it is identical across markets) for the record
    with open(os.path.splitext(outp)[0] + "_rules_sample.json", "w") as f:
        json.dump({k: rows[0].get(k) for k in
                   ("ticker", "rules_primary", "rules_secondary", "title",
                    "settlement_timer_seconds", "price_level_structure")}, f, indent=2)
    df = df[[c for c in df.columns if c not in DROP]]
    for c in ("open_time", "close_time", "expiration_time", "latest_expiration_time",
              "expected_expiration_time", "created_time", "updated_time",
              "occurrence_datetime", "settlement_ts"):
        if c in df.columns:
            try:
                df[c] = pd.to_datetime(df[c], utc=True, format="ISO8601")
            except (ValueError, TypeError):
                df[c] = pd.to_datetime(df[c], utc=True, unit="s", errors="coerce")
    df = df.sort_values("close_time").reset_index(drop=True)
    os.makedirs(os.path.dirname(os.path.abspath(outp)), exist_ok=True)
    df.to_parquet(outp, index=False, compression="zstd")
    log("wrote %s rows=%d span %s .. %s"
        % (outp, len(df), df["close_time"].min(), df["close_time"].max()))


if __name__ == "__main__":
    main()

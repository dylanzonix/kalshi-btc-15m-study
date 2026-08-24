"""Cross-series favorite-longshot bias survey on Kalshi (wave 8).

Question: is the longshot overpricing found on KXBTC15M (findings/kalshi-flb-maker.md)
a Kalshi-wide structural bias or a crypto-binary quirk?

Design:
  - Universe: all settled markets in the exchange's retention window
    (close >= 2026-06-17, same cutoff as the crypto study) for the highest-volume
    series in distinct categories: sports moneylines (MLB/WNBA/NFL/tennis),
    economics (CPI, CPIYOY, PAYROLLS, U3, FED, FEDDECISION), weather (daily
    high-temp ladders, 7 US cities), politics (daily/weekly approval),
    entertainment (daily Spotify #1).
  - Calibration: candle bid/ask mid at FIXED times before close (10m, 1h, 3h,
    6h, 24h) + category-specific clean pre-event anchors (sports: pre-game from
    the event-ticker start time; weather: morning-of). NOT last trade (selection
    bias). Both YES and NO sides of every market enter the curve (price p wins
    with prob q; the complement 100-p wins with 1-q) -- avoids the "yes side
    only" artifact.
  - Longshot zone: 3-20c EV for the buyer, gross and net of taker fee
    fee_mult * 0.07 * p * (1-p) (0.035 for KXMLBGAME after 2026-08-07).
  - Fees: fee_type / fee_multiplier per series from the series metadata +
    /series/fee_changes (maker-fee series identified; maker fee formula
    0.25 * taker per Kalshi fee schedule -- verified as far as this box can).
  - Tapes: stratified subsample of high-volume markets (MLB + WNBA + weather +
    econ) -> fill-weighted longshot buyer win rate vs quote-conditioned
    (adverse-selection check a la the crypto study).

Subcommands:
  markets  - settled market lists per series -> scratch/xs_markets.jsonl (cached)
  candles  - candle windows for the stratified market sample -> scratch/xs_candles/
  tapes    - trade tapes for the tape subsample -> scratch/xs_tapes/
  analyze  - calibration tables + longshot EV + maker-EV sketch
             -> reports/flb_crossseries.csv

All request pacing >= 0.33s (shared exchange with two live recorders), backoff
on 429.
"""
import datetime as dt
import glob
import gzip
import json
import os
import sys
import time
import urllib.error
import urllib.request

SCRATCH = "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad"
BASE = "https://api.elections.kalshi.com/trade-api/v2"
UA = {"User-Agent": "research-recon/0.1"}
MK_F = os.path.join(SCRATCH, "xs_markets.jsonl")
CAND_DIR = os.path.join(SCRATCH, "xs_candles")
TAPE_DIR = os.path.join(SCRATCH, "xs_tapes")
CUTOFF = "2026-06-17T00:00:00Z"          # settled-listing retention cutoff
_last = [0.0]

# category -> series list. Chosen as the highest-volume recurring series per
# category (see findings for how); fee data comes from the cached series dump.
CATS = {
    "sports_mlb": ["KXMLBGAME"],
    "sports_wnba": ["KXWNBAGAME"],
    "sports_nfl": ["KXNFLGAME"],
    "sports_tennis": ["KXATPMATCH"],
    "sports_ufc": ["KXUFCFIGHT"],
    "sports_outright": ["KXPGATOUR", "KXNASCARRACE"],
    "econ": ["KXCPI", "KXCPIYOY", "KXPAYROLLS", "KXU3", "KXFED",
             "KXFEDDECISION", "KXGDP"],
    "weather": ["KXHIGHNY", "KXHIGHCHI", "KXHIGHMIA", "KXHIGHDEN",
                "KXHIGHAUS", "KXHIGHPHIL", "KXHIGHLAX"],
    "politics": ["KXAPRPOTUS", "KXAPRPOTUSD"],
    "mentions": ["KXTRUMPSAY", "KXTRUMPSAYMONTH"],
    "entertainment": ["KXSPOTIFYGLOBALD", "KXTOPMOVIE"],
}


def get(url, timeout=25, tries=6):
    for a in range(tries):
        # global pacing >= 0.33s between requests
        w = _last[0] + 0.33 - time.time()
        if w > 0:
            time.sleep(w)
        _last[0] = time.time()
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(5.0 + 5 * a)
                continue
            if e.code == 404:
                return None
            if a == tries - 1:
                raise
            time.sleep(1.0 + a)
        except Exception:
            if a == tries - 1:
                raise
            time.sleep(1.0 + a)


def ts(s):
    return int(dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())


def cmd_markets():
    t0 = ts(CUTOFF)
    out = open(MK_F, "w")
    for cat, sers in CATS.items():
        for s in sers:
            ms, cur, pages = [], "", 0
            while True:
                url = (f"{BASE}/markets?series_ticker={s}&status=settled"
                       f"&limit=1000&min_close_ts={t0}")
                if cur:
                    url += "&cursor=" + cur
                d = get(url)
                if d is None:
                    break
                ms.extend(d.get("markets", []))
                cur = d.get("cursor")
                pages += 1
                if not cur or pages > 30:
                    break
            keep = [m for m in ms if m.get("result") in ("yes", "no")]
            vol = sum(float(m["volume_fp"]) for m in keep)
            for m in keep:
                out.write(json.dumps({
                    "cat": cat, "series": s, "ticker": m["ticker"],
                    "event_ticker": m["event_ticker"],
                    "open_time": m["open_time"], "close_time": m["close_time"],
                    "result": m["result"], "volume": float(m["volume_fp"]),
                    "last_price": float(m["last_price_dollars"]),
                    "strike_type": m.get("strike_type"),
                    "can_close_early": m.get("can_close_early"),
                    "expected_expiration_time": m.get("expected_expiration_time"),
                    "title": m.get("title", "")[:80],
                    "yes_sub_title": m.get("yes_sub_title", "")[:40],
                }) + "\n")
            print(f"{cat:15s} {s:22s} settled={len(keep):5d} vol={vol:12,.0f}")
    out.close()


def load_markets():
    ms = [json.loads(l) for l in open(MK_F)]
    ms.sort(key=lambda m: m["close_time"])
    return ms


# ---------------------------------------------------------------- candles
# per-market candle window: [min(close-26h, pregame-45m), close], 1-min for the
# last 2h + pregame band, hourly for the rest. To keep it to ONE request per
# market we pull 1-min candles for the whole window when the window is <= 30h
# (endpoint cap tested ~5000 candles), else fall back to two requests.

def game_start_utc(m):
    """Sports event tickers embed the scheduled ET start: ...-26AUG222040TEAMS.
    Returns unix ts or None."""
    import re
    mm = re.match(r"^KX[A-Z]+-(\d\d)([A-Z]{3})(\d\d)(\d{2})(\d{2})", m["event_ticker"])
    if not mm:
        return None
    months = {"JAN": 1, "FEB": 2, "MAR": 3, "APR": 4, "MAY": 5, "JUN": 6,
              "JUL": 7, "AUG": 8, "SEP": 9, "OCT": 10, "NOV": 11, "DEC": 12}
    try:
        import zoneinfo
        et = zoneinfo.ZoneInfo("America/New_York")
        d = dt.datetime(2000 + int(mm.group(1)), months[mm.group(2)],
                        int(mm.group(3)), int(mm.group(4)), int(mm.group(5)),
                        tzinfo=et)
        return int(d.timestamp())
    except Exception:
        return None


CAPS = {"KXMLBGAME": 520, "KXWNBAGAME": 350, "KXATPMATCH": 400,
        "KXUFCFIGHT": 260, "KXPGATOUR": 320, "KXNASCARRACE": 280,
        "KXHIGHNY": 300, "KXHIGHCHI": 280, "KXHIGHMIA": 280, "KXHIGHDEN": 280,
        "KXHIGHAUS": 280, "KXHIGHPHIL": 280, "KXHIGHLAX": 300}


def pick_sample(ms, min_vol=25.0):
    """Stratified chronological stride per series among markets with
    volume >= min_vol. NO outcome-based selection."""
    from collections import defaultdict
    by = defaultdict(list)
    for m in ms:
        if m["volume"] >= min_vol:
            by[m["series"]].append(m)
    out = []
    for s, lst in by.items():
        cap = CAPS.get(s, 400)
        lst.sort(key=lambda m: m["close_time"])
        if len(lst) <= cap:
            out += lst
        else:
            stride = len(lst) / cap
            out += [lst[int(i * stride)] for i in range(cap)]
    return out


def cmd_candles():
    os.makedirs(CAND_DIR, exist_ok=True)
    done_f = os.path.join(CAND_DIR, "done.txt")
    done = set()
    if os.path.exists(done_f):
        done = set(open(done_f).read().split())
    ms = load_markets()
    sample = pick_sample(ms)
    print(f"sample: {len(sample)} markets ({len(done)} already done)")
    dfh = open(done_f, "a")
    out = gzip.open(os.path.join(CAND_DIR,
                    f"part_{int(time.time())}.jsonl.gz"), "wt")
    n = 0
    for m in sample:
        if m["ticker"] in done:
            continue
        c1 = ts(m["close_time"])
        gs = game_start_utc(m) if m["cat"].startswith("sports") else None
        w0 = c1 - 26 * 3600
        if gs:
            w0 = min(w0, gs - 45 * 60)
        # single 1-min request if window smallish, else 1-min tail + hourly head
        recs = []
        if c1 - w0 <= 30 * 3600:
            d = get(f"{BASE}/series/{m['series']}/markets/{m['ticker']}/candlesticks"
                    f"?start_ts={w0}&end_ts={c1}&period_interval=1")
            if d:
                recs = [("1m", d.get("candlesticks", []))]
        else:
            d1 = get(f"{BASE}/series/{m['series']}/markets/{m['ticker']}/candlesticks"
                     f"?start_ts={c1 - 2 * 3600}&end_ts={c1}&period_interval=1")
            d2 = get(f"{BASE}/series/{m['series']}/markets/{m['ticker']}/candlesticks"
                     f"?start_ts={w0}&end_ts={c1}&period_interval=60")
            recs = [("1m", (d1 or {}).get("candlesticks", [])),
                    ("60m", (d2 or {}).get("candlesticks", []))]
        slim = []
        for res, cs in recs:
            for c in cs:
                yb, ya = c.get("yes_bid") or {}, c.get("yes_ask") or {}
                if not yb or not ya:
                    continue
                slim.append([res, c["end_period_ts"],
                             float(yb.get("close_dollars") or 0),
                             float(ya.get("close_dollars") or 1),
                             float(c.get("volume_fp") or 0)])
        out.write(json.dumps({"ticker": m["ticker"], "series": m["series"],
                              "cat": m["cat"], "close_ts": c1, "gs": gs,
                              "result": m["result"], "candles": slim}) + "\n")
        dfh.write(m["ticker"] + "\n")
        dfh.flush()
        n += 1
        if n % 100 == 0:
            print(f"  {n} pulled")
            out.flush()
    out.close()
    print(f"done: {n} new")


def cmd_candles2():
    """Mentions series can close early on occurrence -> anchors relative to
    actual close embed outcome timing. Pull FULL-LIFE hourly candles for
    mentions markets; anchors from OPEN (open+1d/+3d) are unbiased
    (alive-at-anchor uses only past info)."""
    os.makedirs(CAND_DIR, exist_ok=True)
    done_f = os.path.join(CAND_DIR, "done2.txt")
    done = set(open(done_f).read().split()) if os.path.exists(done_f) else set()
    ms = [m for m in load_markets() if m["cat"] == "mentions"
          and m["volume"] >= 25]
    print(f"mentions full-life: {len(ms)} ({len(done)} done)")
    dfh = open(done_f, "a")
    out = gzip.open(os.path.join(CAND_DIR,
                    f"life_{int(time.time())}.jsonl.gz"), "wt")
    for m in ms:
        if m["ticker"] in done:
            continue
        o0, c1 = ts(m["open_time"]), ts(m["close_time"])
        d = get(f"{BASE}/series/{m['series']}/markets/{m['ticker']}/candlesticks"
                f"?start_ts={o0}&end_ts={c1}&period_interval=60")
        slim = []
        for c in (d or {}).get("candlesticks", []):
            yb, ya = c.get("yes_bid") or {}, c.get("yes_ask") or {}
            if not yb or not ya:
                continue
            slim.append(["60m", c["end_period_ts"],
                         float(yb.get("close_dollars") or 0),
                         float(ya.get("close_dollars") or 1),
                         float(c.get("volume_fp") or 0)])
        out.write(json.dumps({"ticker": m["ticker"], "series": m["series"],
                              "cat": m["cat"], "close_ts": c1, "open_ts": o0,
                              "result": m["result"], "candles": slim}) + "\n")
        dfh.write(m["ticker"] + "\n")
        dfh.flush()
    out.close()
    print("done")


# ------------------------------------------------------------------ tapes
def tape_sample(ms):
    """Stratified tape subsample where volume justifies:
    MLB: every 12th market with vol>=5k; WNBA: every 6th vol>=2k;
    weather: every 8th vol>=500; econ: all vol>=500; politics: every 4th
    vol>=500."""
    from collections import defaultdict
    rules = {"sports_mlb": (16, 5000), "sports_wnba": (8, 2000),
             "sports_tennis": (16, 5000), "sports_ufc": (8, 5000),
             "weather": (10, 2000), "econ": (1, 2000), "politics": (3, 500),
             "sports_nfl": (8, 5000)}
    by = defaultdict(list)
    for m in ms:
        r = rules.get(m["cat"])
        if r and m["volume"] >= r[1]:
            by[m["cat"]].append(m)
    out = []
    for cat, lst in by.items():
        lst.sort(key=lambda m: m["close_time"])
        out += lst[::rules[cat][0]]
    return out


def cmd_tapes():
    os.makedirs(TAPE_DIR, exist_ok=True)
    done_f = os.path.join(TAPE_DIR, "done.txt")
    done = set()
    if os.path.exists(done_f):
        done = set(open(done_f).read().split())
    ms = load_markets()
    sample = tape_sample(ms)
    from collections import Counter
    print("tape sample:", Counter(m["cat"] for m in sample),
          f"({len(done)} done)")
    dfh = open(done_f, "a")
    out = gzip.open(os.path.join(TAPE_DIR,
                    f"part_{int(time.time())}.jsonl.gz"), "wt")
    n = 0
    for m in sample:
        if m["ticker"] in done:
            continue
        rows, cur, pages = [], "", 0
        while True:
            url = f"{BASE}/markets/trades?ticker={m['ticker']}&limit=1000"
            if cur:
                url += "&cursor=" + cur
            d = get(url)
            tr = (d or {}).get("trades", [])
            for t in tr:
                rows.append([t["created_time"],
                             int(round(float(t["yes_price_dollars"]) * 1000)),
                             float(t["count_fp"]),
                             1 if t["taker_side"] == "yes" else 0])
            cur = (d or {}).get("cursor")
            pages += 1
            if not cur or not tr or pages > 120:
                break
        out.write(json.dumps({"ticker": m["ticker"], "series": m["series"],
                              "cat": m["cat"], "close_ts": ts(m["close_time"]),
                              "gs": game_start_utc(m) if m["cat"].startswith("sports") else None,
                              "result": m["result"], "volume": m["volume"],
                              "trades": rows}) + "\n")
        dfh.write(m["ticker"] + "\n")
        dfh.flush()
        n += 1
        if n % 20 == 0:
            print(f"  {n} tapes ({m['cat']})")
            out.flush()
    out.close()
    print(f"done: {n} new tapes")


# ---------------------------------------------------------------- analyze
TAUS = {"t24h": 86400, "t6h": 21600, "t3h": 10800, "t1h": 3600, "t10m": 600}
MONTHS = {"JAN": 1, "FEB": 2, "MAR": 3, "APR": 4, "MAY": 5, "JUN": 6,
          "JUL": 7, "AUG": 8, "SEP": 9, "OCT": 10, "NOV": 11, "DEC": 12}


def weather_anchors(ticker):
    """KXHIGHNY-26AUG22-B78 -> event-day 13:00 and 16:00 UTC (morning/midday
    US; before the daily max is realized in all 7 cities)."""
    import re
    mm = re.match(r"^KXHIGH[A-Z]+-(\d\d)([A-Z]{3})(\d\d)", ticker)
    if not mm:
        return {}
    d = dt.datetime(2000 + int(mm.group(1)), MONTHS[mm.group(2)],
                    int(mm.group(3)), tzinfo=dt.timezone.utc)
    return {"morning": int(d.timestamp()) + 13 * 3600,
            "midday": int(d.timestamp()) + 16 * 3600}


def mid_at(cs, a, stale=2700):
    """last candle close-mid at or before ts a (staleness cap), cents."""
    lo, hi, best = 0, len(cs) - 1, None
    while lo <= hi:
        md = (lo + hi) // 2
        if cs[md][1] <= a:
            best = md
            lo = md + 1
        else:
            hi = md - 1
    if best is None:
        return None
    r = cs[best]
    if a - r[1] > stale:
        return None
    bid, ask = r[2] * 100, r[3] * 100
    if ask <= 0 or ask - bid > 10 or ask < bid:
        return None
    return (bid + ask) / 2


def build_obs():
    import pandas as pd
    meta = {m["ticker"]: m for m in load_markets()}
    rows = []
    for f in sorted(glob.glob(os.path.join(CAND_DIR, "part_*.jsonl.gz"))):
        try:
            lines = list(gzip.open(f, "rt"))
        except EOFError:
            # file still being written; read what decompressed cleanly
            import io
            buf = io.BytesIO(open(f, "rb").read())
            lines = []
            try:
                for line in gzip.GzipFile(fileobj=buf):
                    lines.append(line.decode())
            except Exception:
                pass
            lines = [l for l in lines if l.endswith("\n")]
        for line in lines:
            r = json.loads(line)
            cs = sorted([c for c in r["candles"] if c[0] == "1m"],
                        key=lambda c: c[1])
            if not cs:
                continue
            m = meta[r["ticker"]]
            anchors = {k: r["close_ts"] - v for k, v in TAUS.items()}
            if r["cat"].startswith("sports") and r.get("gs"):
                anchors["pregame"] = r["gs"] - 900
            if r["cat"] == "weather":
                anchors.update(weather_anchors(r["ticker"]))
            for an, ats in anchors.items():
                p = mid_at(cs, ats)
                if p is None or p < 0.5 or p > 99.5:
                    continue
                w = 1.0 if r["result"] == "yes" else 0.0
                rows.append((r["cat"], r["series"], r["ticker"],
                             m["event_ticker"], an, p, w,
                             m["close_time"], m["volume"]))
                rows.append((r["cat"], r["series"], r["ticker"] + "|NO",
                             m["event_ticker"], an, 100 - p, 1 - w,
                             m["close_time"], m["volume"]))
    # mentions: unbiased open-relative anchors from full-life hourly candles
    for f in sorted(glob.glob(os.path.join(CAND_DIR, "life_*.jsonl.gz"))):
        try:
            lines = list(gzip.open(f, "rt"))
        except EOFError:
            continue
        for line in lines:
            r = json.loads(line)
            cs = sorted(r["candles"], key=lambda c: c[1])
            if not cs:
                continue
            m = meta[r["ticker"]]
            for an, ats in (("o1d", r["open_ts"] + 86400),
                            ("o3d", r["open_ts"] + 3 * 86400)):
                if ats > r["close_ts"]:
                    continue
                p = mid_at(cs, ats, stale=2 * 3600)
                if p is None or p < 0.5 or p > 99.5:
                    continue
                w = 1.0 if r["result"] == "yes" else 0.0
                rows.append((r["cat"], r["series"], r["ticker"],
                             m["event_ticker"], an, p, w,
                             m["close_time"], m["volume"]))
                rows.append((r["cat"], r["series"], r["ticker"] + "|NO",
                             m["event_ticker"], an, 100 - p, 1 - w,
                             m["close_time"], m["volume"]))
    df = pd.DataFrame(rows, columns=["cat", "series", "tk", "event", "anchor",
                                     "p", "win", "close_time", "mvol"])
    df.to_parquet(os.path.join(SCRATCH, "xs_obs.parquet"))
    print(f"obs: {len(df)} rows, {df.tk.nunique()} sides, "
          f"{df.event.nunique()} events")
    return df


def clus_t(sub):
    """t-stat of mean(win*100 - p) with event-level clustering."""
    import numpy as np
    sub = sub.assign(e=sub.win * 100 - sub.p)
    ge = sub.groupby("event").e.mean()   # event-mean edge, equal event weight
    n = len(ge)
    if n < 3:
        return float("nan")
    se = ge.std(ddof=1) / (n ** 0.5)
    return float(ge.mean() / se) if se > 0 else float("nan")


MAKER_FEE_SERIES = set()   # filled in cmd_analyze from fee dump


def taker_fee_c(series, p):
    mult = FEE_MULT.get(series, 1.0)
    return mult * 7.0 * (p / 100) * (1 - p / 100)


def maker_fee_c(series, p):
    if series in MAKER_FEE_SERIES:
        return 1.75 * (p / 100) * (1 - p / 100)
    return 0.0


FEE_MULT = {}


def load_fees():
    fees = {}
    for fn in ("xs_fees.json", "xs_fees2.json"):
        fp = os.path.join(SCRATCH, fn)
        if os.path.exists(fp):
            fees.update(json.load(open(fp)))
    for s, v in fees.items():
        FEE_MULT[s] = v.get("mult", 1.0)
        if v.get("fee_type", "").startswith("quadratic_with_maker"):
            MAKER_FEE_SERIES.add(s)
    return fees


def cmd_analyze():
    import numpy as np
    import pandas as pd
    fees = load_fees()
    op = os.path.join(SCRATCH, "xs_obs.parquet")
    df = pd.read_parquet(op) if os.path.exists(op) and "--cached" in sys.argv \
        else build_obs()
    out = []

    # ---- fee map section
    for s, v in fees.items():
        out.append({"section": "fees", "cat": next(
            (c for c, ss in CATS.items() if s in ss), "?"), "series": s,
            "fee_type": v["fee_type"], "fee_mult": v["mult"],
            "taker_fee_c_at15": round(v["mult"] * 7 * .15 * .85, 3),
            "maker_fee_c_at15": round(1.75 * .15 * .85, 3)
            if v["fee_type"].startswith("quadratic_with_maker") else 0.0})

    # ---- calibration curves
    bins = [0, 3, 6, 11, 16, 21, 31, 41, 51, 61, 71, 81, 90, 95, 98, 100]
    df["bucket"] = pd.cut(df.p, bins, right=False)
    for (cat, an), sub in df.groupby(["cat", "anchor"], observed=True):
        for b, bs in sub.groupby("bucket", observed=True):
            if len(bs) < 5:
                continue
            out.append({"section": "calibration", "cat": cat, "anchor": an,
                        "bucket": str(b), "n": len(bs),
                        "n_events": bs.event.nunique(),
                        "mean_p": round(bs.p.mean(), 2),
                        "win_pct": round(100 * bs.win.mean(), 2),
                        "buyer_ev_c": round((bs.win * 100 - bs.p).mean(), 2)})

    # ---- longshot zone 3-20c
    half = "2026-07-20"
    ls = df[(df.p >= 3) & (df.p < 20)].copy()
    ls["tfee"] = [taker_fee_c(s, p) for s, p in zip(ls.series, ls.p)]
    ls["mfee"] = [maker_fee_c(s, p) for s, p in zip(ls.series, ls.p)]
    for (cat, an), sub in ls.groupby(["cat", "anchor"], observed=True):
        if len(sub) < 20:
            continue
        ev = (sub.win * 100 - sub.p)
        h1 = ev[sub.close_time < half]
        h2 = ev[sub.close_time >= half]
        out.append({
            "section": "longshot", "cat": cat, "anchor": an, "n": len(sub),
            "n_events": sub.event.nunique(), "mean_p": round(sub.p.mean(), 2),
            "win_pct": round(100 * sub.win.mean(), 2),
            "buyer_ev_c": round(ev.mean(), 2),
            "buyer_ev_net_c": round((ev - sub.tfee).mean(), 2),
            "maker_ev_c": round(-ev.mean(), 2),
            "maker_ev_net_c": round((-ev - sub.mfee).mean(), 2),
            "t_clus": round(clus_t(sub), 2),
            "ev_h1": round(h1.mean(), 2) if len(h1) > 10 else np.nan,
            "ev_h2": round(h2.mean(), 2) if len(h2) > 10 else np.nan,
            "n_h1": len(h1), "n_h2": len(h2)})

    pd.DataFrame(out).to_csv("reports/flb_crossseries.csv", index=False)
    print(f"wrote reports/flb_crossseries.csv ({len(out)} rows)")
    # console: longshot table
    t = pd.DataFrame([r for r in out if r["section"] == "longshot"])
    if len(t):
        print(t.drop(columns=["section"]).to_string(index=False))


def cmd_tape_analyze():
    import numpy as np
    import pandas as pd
    load_fees()
    meta = {m["ticker"]: m for m in load_markets()}
    rows = []
    for f in sorted(glob.glob(os.path.join(TAPE_DIR, "part_*.jsonl.gz"))):
        for line in gzip.open(f, "rt"):
            r = json.loads(line)
            m = meta[r["ticker"]]
            c1, gs = r["close_ts"], r.get("gs")
            wy = 1.0 if r["result"] == "yes" else 0.0
            for t_iso, ypd, cnt, tside in r["trades"]:
                tts = ts(t_iso) if isinstance(t_iso, str) else t_iso
                yp = ypd / 10.0          # deci-cent -> cents
                if tside == 1:
                    p, win = yp, wy
                else:
                    p, win = 100 - yp, 1 - wy
                if not (3 <= p < 20):
                    continue
                tau = c1 - tts
                if gs and tts < gs:
                    band = "pregame"
                elif tau > 6 * 3600:
                    band = ">6h"
                elif tau > 3600:
                    band = "1-6h"
                elif tau > 600:
                    band = "10m-1h"
                else:
                    band = "<10m"
                rows.append((r["cat"], r["series"], r["ticker"], band,
                             p, cnt, win, m["close_time"]))
    df = pd.DataFrame(rows, columns=["cat", "series", "tk", "band", "p",
                                     "q", "win", "close_time"])
    df.to_parquet(os.path.join(SCRATCH, "xs_tape_obs.parquet"))
    out = []
    for (cat, band), sub in df.groupby(["cat", "band"], observed=True):
        if sub.q.sum() < 1000:
            continue
        W = sub.q
        fwp = (sub.p * W).sum() / W.sum()
        fww = (sub.win * W).sum() / W.sum()
        mfee = np.mean([maker_fee_c(s, p) for s, p in
                        zip(sub.series, sub.p)])
        # per-market bootstrap-ish t: market-level maker pnl
        g = sub.assign(pnl=(sub.p - sub.win * 100) * sub.q).groupby("tk").pnl.sum()
        gq = sub.groupby("tk").q.sum()
        evs = g / gq
        tst = evs.mean() / (evs.std(ddof=1) / len(evs) ** .5) \
            if len(evs) > 3 else np.nan
        out.append({"section": "tape_flb", "cat": cat, "band": band,
                    "n_mkts": sub.tk.nunique(),
                    "fills_cts": round(W.sum()),
                    "fill_wt_p": round(fwp, 2),
                    "fill_wt_win_pct": round(100 * fww, 2),
                    "maker_ev_c": round(fwp - 100 * fww, 2),
                    "maker_ev_net_c": round(fwp - 100 * fww - mfee, 2),
                    "t_mkt": round(float(tst), 2),
                    "per_mkt_ev_c_mean": round(float(evs.mean()), 2)})
    # maker sketch: per-market $ if a maker had captured a queue share of all
    # longshot fills OUTSIDE the final 10 minutes (and for sports also a
    # pregame-only variant), at the fill prices, held to settlement.
    for cat, sub in df.groupby("cat", observed=True):
        for label, mask in (("ex_last10m", sub.band != "<10m"),
                            ("pregame_only", sub.band == "pregame")):
            ss = sub[mask]
            if len(ss) == 0 or ss.q.sum() < 1000:
                continue
            ss = ss.assign(
                pnl=(ss.p - ss.win * 100) * ss.q,
                fee=[maker_fee_c(s, p) * q for s, p, q in
                     zip(ss.series, ss.p, ss.q)])
            per = ss.groupby("tk").agg(pnl=("pnl", "sum"), fee=("fee", "sum"),
                                       q=("q", "sum"))
            nm = df[df.cat == cat].tk.nunique()   # incl. zero-fill markets
            per = per.reindex(df[df.cat == cat].tk.unique()).fillna(0)
            net = (per.pnl - per.fee) / 100.0     # dollars at 100% share
            tst = net.mean() / (net.std(ddof=1) / len(net) ** .5) \
                if len(net) > 3 else np.nan
            out.append({"section": "maker_sketch", "cat": cat, "band": label,
                        "n_mkts": nm,
                        "ls_fills_per_mkt": round(per.q.mean()),
                        "gross_$mkt_100pct": round(per.pnl.mean() / 100, 1),
                        "net_$mkt_100pct": round(net.mean(), 1),
                        "net_$mkt_10pct": round(net.mean() / 10, 2),
                        "t_mkt": round(float(tst), 2)})
    tdf = pd.DataFrame(out)
    tdf.to_csv(os.path.join(SCRATCH, "xs_tape_section.csv"), index=False)
    print(tdf.to_string(index=False))


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "markets":
        cmd_markets()
    elif cmd == "candles":
        cmd_candles()
    elif cmd == "candles2":
        cmd_candles2()
    elif cmd == "tapes":
        cmd_tapes()
    elif cmd == "analyze":
        cmd_analyze()
    elif cmd == "tape_analyze":
        cmd_tape_analyze()
    else:
        print("usage: flb_crossseries.py markets|candles|tapes|analyze|tape_analyze")

#!/usr/bin/env python
"""Kalshi vs Polymarket NON-crypto cross-book arb study.

Subcommands:
  kalshi   - pull ALL open Kalshi events with nested markets (skip KXMVE parlays)
             + full series list (category, settlement sources, fee type).
  pm       - pull ALL active Polymarket markets via gamma, recursive end-date
             windows to dodge the offset cap.
  match    - candidate pair generation: token-similarity + date blocking between
             non-crypto Kalshi markets and PM markets. Emits candidates for
             agent grading (template level: kalshi series/event x pm event).
  tob      - live top-of-book for verified pairs: Kalshi orderbook + PM clob book;
             sum-of-sides after Kalshi taker fee 0.07*p*(1-p) (PM taker fee only
             on crypto series; non-crypto PM taker fee = 0, gas = 0).
  hist     - settled recurring pairs (MLB game winners; Fed decision): Kalshi 1-min
             candlesticks vs PM prices-history fidelity=1; minute-level mid gap,
             executable-dislocation frequency and persistence.

Data: data/raw/event_arb/ (own study dir). Reports: reports/event_arb.csv.
"""
import argparse, glob, gzip, json, os, re, sys, time, urllib.request, urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed

import numpy as np
import pandas as pd

ROOT = "/home/user/quant"
OUT = os.path.join(ROOT, "data", "raw", "event_arb")
os.makedirs(OUT, exist_ok=True)
UA = {"User-Agent": "research-recon/0.1"}
GAMMA = "https://gamma-api.polymarket.com"
CLOB = "https://clob.polymarket.com"
KALSHI = "https://api.elections.kalshi.com/trade-api/v2"


def get(url, timeout=30, tries=4, quiet=False):
    for a in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 422:  # offset cap — permanent, don't retry
                if quiet:
                    return None
                raise
            if a == tries - 1:
                if quiet:
                    return None
                raise
            time.sleep(1.0 + a)
        except Exception as e:
            if a == tries - 1:
                if quiet:
                    return None
                raise
            time.sleep(1.0 + a)


# ------------------------------------------------------------------ kalshi
K_MARKET_FIELDS = [
    "ticker", "event_ticker", "market_type", "yes_sub_title", "no_sub_title",
    "open_time", "close_time", "expected_expiration_time", "expiration_time",
    "status", "yes_bid_dollars", "yes_ask_dollars", "no_bid_dollars",
    "no_ask_dollars", "last_price_dollars", "volume_fp", "volume_24h_fp",
    "open_interest_fp", "liquidity_dollars", "notional_value_dollars",
    "strike_type", "floor_strike", "cap_strike", "custom_strike",
    "rules_primary", "rules_secondary", "price_level_structure",
]


def cmd_kalshi(args):
    # 1) all series (one call, 13k+)
    js = get(f"{KALSHI}/series?limit=20000")
    with gzip.open(os.path.join(OUT, "kalshi_series.json.gz"), "wt") as f:
        json.dump(js["series"], f)
    print(f"series: {len(js['series'])}")
    # 2) open events with nested markets
    fout = gzip.open(os.path.join(OUT, "kalshi_events.jsonl.gz"), "wt")
    cur, n_ev, n_mkt, pages = "", 0, 0, 0
    while True:
        url = f"{KALSHI}/events?status=open&limit=200&with_nested_markets=true"
        if cur:
            url += "&cursor=" + cur
        j = get(url)
        for e in j.get("events", []):
            if e["series_ticker"].startswith("KXMVE"):
                continue
            ev = {k: e.get(k) for k in
                  ["event_ticker", "series_ticker", "title", "sub_title",
                   "category", "mutually_exclusive", "strike_date", "strike_period"]}
            ev["markets"] = [{k: m.get(k) for k in K_MARKET_FIELDS}
                             for m in e.get("markets", [])]
            n_mkt += len(ev["markets"])
            n_ev += 1
            fout.write(json.dumps(ev) + "\n")
        cur = j.get("cursor")
        pages += 1
        if pages % 20 == 0:
            print(f"  page {pages}: {n_ev} events, {n_mkt} markets")
        if not cur:
            break
    fout.close()
    print(f"kalshi done: {n_ev} non-MVE open events, {n_mkt} markets")


# ---------------------------------------------------------------------- pm
PM_FIELDS = [
    "id", "question", "slug", "groupItemTitle", "description", "endDate",
    "startDate", "gameStartTime", "volumeNum", "liquidityNum", "bestBid",
    "bestAsk", "lastTradePrice", "spread", "clobTokenIds", "conditionId",
    "negRisk", "feesEnabled", "feeSchedule", "feeType", "outcomes",
    "outcomePrices", "sportsMarketType", "eventSlug",
]


def pm_window(dmin, dmax, depth=0):
    """Fetch active markets with endDate in [dmin,dmax); recursively split if
    we hit the offset cap. Returns list of market dicts."""
    rows = []
    off = 0
    while True:
        url = (f"{GAMMA}/markets?active=true&closed=false&limit=100"
               f"&order=id&ascending=true&offset={off}"
               f"&end_date_min={dmin}&end_date_max={dmax}")
        j = get(url, quiet=True)
        if j is None:  # offset cap (422) -> split window
            if depth > 12:
                print(f"  !! give up splitting {dmin}..{dmax}")
                return rows
            t0 = pd.Timestamp(dmin)
            t1 = pd.Timestamp(dmax)
            mid = (t0 + (t1 - t0) / 2).strftime("%Y-%m-%dT%H:%M:%SZ")
            return pm_window(dmin, mid, depth + 1) + pm_window(mid, dmax, depth + 1)
        if not j:
            break
        rows.extend(j)
        if len(j) < 100:
            break
        off += 100
    return rows


def cmd_pm(args):
    now = pd.Timestamp.now(tz="UTC").floor("D").tz_localize(None)
    bounds = [now + pd.Timedelta(days=d) for d in range(0, 121)]
    b = now + pd.Timedelta(days=121)
    while b < now + pd.Timedelta(days=1100):
        bounds.append(b)
        b += pd.Timedelta(days=30)
    bounds.append(pd.Timestamp("2101-01-01"))
    # endDate slightly past (still-active near-dated); older stale = abandoned.
    bounds = [now - pd.Timedelta(days=30), now] + bounds
    wins = [(bounds[i].strftime("%Y-%m-%dT%H:%M:%SZ"),
             bounds[i + 1].strftime("%Y-%m-%dT%H:%M:%SZ"))
            for i in range(len(bounds) - 1)]
    seen = set()
    total = 0
    fout = gzip.open(os.path.join(OUT, "pm_markets.jsonl.gz"), "wt")
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(pm_window, a, b): (a, b) for a, b in wins}
        for fu in as_completed(futs):
            a, b = futs[fu]
            rows = fu.result()
            n = 0
            for m in rows:
                if m["id"] in seen:
                    continue
                seen.add(m["id"])
                fout.write(json.dumps({k: m.get(k) for k in PM_FIELDS},
                                      default=str) + "\n")
                n += 1
            total += n
            if n:
                print(f"  {a[:10]}..{b[:10]}: +{n} (total {total})", flush=True)
    fout.close()
    print(f"pm done: {total} active markets")


# ------------------------------------------------------------------- match
STOP = set("""the a an of in on at to for by with will be is are was were do
does did or and not no yes vs v over under above below more less than
what who when how much many market this that it its if any""".split())


def toks(s):
    s = re.sub(r"[^a-z0-9$.% ]", " ", (s or "").lower())
    return set(t for t in s.split() if t not in STOP and len(t) > 1)


def load_both():
    import math, collections
    series = {s["ticker"]: s for s in json.load(
        gzip.open(os.path.join(OUT, "kalshi_series.json.gz"), "rt"))}
    kal = []
    for line in gzip.open(os.path.join(OUT, "kalshi_events.jsonl.gz"), "rt"):
        e = json.loads(line)
        cat = (series.get(e["series_ticker"], {}) or {}).get("category") or e.get("category")
        if cat == "Crypto":
            continue
        kal.append((e, cat))
    pms = []
    try:
        for line in gzip.open(os.path.join(OUT, "pm_markets.jsonl.gz"), "rt"):
            try:
                pms.append(json.loads(line))
            except Exception:
                break
    except EOFError:
        print("  (pm file truncated — pull still running; using partial)")
    return series, kal, pms


def cmd_match(args):
    import math, collections
    series, kal, pms = load_both()
    print(f"kalshi non-crypto open events: {len(kal)}; pm active markets: {len(pms)}")

    pm_rows = []
    for m in pms:
        tk = toks(m.get("question"))
        if not tk:
            continue
        try:
            end = pd.Timestamp(m["endDate"])
        except Exception:
            end = None
        pm_rows.append((m, tk, end))
    N = len(pm_rows)
    df_cnt = collections.Counter()
    for _, tk, _ in pm_rows:
        for t in tk:
            df_cnt[t] += 1
    idf = {t: math.log(N / c) for t, c in df_cnt.items()}
    inv = collections.defaultdict(list)
    for i, (m, tk, end) in enumerate(pm_rows):
        for t in tk:
            if df_cnt[t] <= 4000:
                inv[t].append(i)

    now = pd.Timestamp.now(tz="UTC").tz_localize(None)
    cands = []
    for e, cat in kal:
        kt = toks(e["title"] + " " + (e.get("sub_title") or ""))
        if not kt:
            continue
        kw = sum(idf.get(t, math.log(N)) for t in kt)
        kend = None
        for mk in e["markets"]:
            try:
                kend = pd.Timestamp(mk.get("expected_expiration_time")
                                    or mk.get("close_time")).tz_localize(None)
                break
            except Exception:
                pass
        acc = collections.defaultdict(float)
        accn = collections.defaultdict(int)
        for t in kt:
            w = idf.get(t)
            if w is None:
                continue
            for i in inv.get(t, ()):
                acc[i] += w
                accn[i] += 1
        ev_vol = sum(float(mk.get("volume_fp") or 0) for mk in e["markets"])
        for i, wsh in acc.items():
            if accn[i] < 2:
                continue
            m, tk, pend = pm_rows[i]
            if pend is not None and pend.tzinfo is not None:
                pend = pend.tz_localize(None)
            uw = kw + sum(idf[t] for t in tk) - wsh
            sc = wsh / uw
            if sc < args.minjac:
                continue
            if kend is not None and pend is not None:
                dd = abs((kend - pend).total_seconds()) / 86400
                far = (kend - now).days > 180 and (pend - now).days > 180
                if dd > args.maxdd and not far:
                    continue
            else:
                dd = np.nan
            cands.append({
                "score": round(sc, 3), "k_cat": cat,
                "k_series": e["series_ticker"], "k_event": e["event_ticker"],
                "k_title": e["title"], "k_sub": e.get("sub_title"),
                "k_nmkt": len(e["markets"]), "k_ev_vol": round(ev_vol, 0),
                "k_close": str(kend),
                "pm_id": m["id"], "pm_q": m.get("question"),
                "pm_slug": m.get("slug"), "pm_end": str(pend),
                "pm_vol": m.get("volumeNum"), "pm_liq": m.get("liquidityNum"),
                "pm_neg": m.get("negRisk"), "pm_fee": m.get("feeType"),
                "dd_days": round(dd, 2) if dd == dd else None,
            })
    df = pd.DataFrame(cands).sort_values("score", ascending=False)
    df.to_csv(os.path.join(OUT, "candidates_raw.csv"), index=False)
    print(f"raw candidate (kalshi-event x pm-market) pairs: {len(df)}")
    print(df.groupby("k_cat").size().sort_values(ascending=False))
    # series-level template summary for grading
    g = df.groupby("k_series").agg(
        n_pairs=("score", "size"), best=("score", "max"),
        cat=("k_cat", "first"), k_vol=("k_ev_vol", "sum"),
        pm_vol=("pm_vol", "sum"),
        ex_k=("k_title", "first"), ex_pm=("pm_q", "first"),
    ).sort_values("pm_vol", ascending=False)
    g.to_csv(os.path.join(OUT, "templates.csv"))
    print(f"templates (kalshi series with >=1 candidate): {len(g)}")


# ------------------------------------------------------------------ sports
# Kalshi game event: KXMLBGAME-26AUG252140CHCAZ (date [+time] + away+home codes)
# market tickers end in -CHC / -AZ -> the two team codes.
# PM slug: mlb-chc-ari-2026-08-25 (league-away-home-date).
# Code alias map PM->Kalshi (per league) filled where they differ.
ALIAS = {
    "mlb": {"ari": "AZ", "cws": "CWS", "wsh": "WSH", "oak": "ATH", "ath": "ATH",
            "sf": "SF", "sd": "SD", "tb": "TB", "kc": "KC", "nyy": "NYY",
            "nym": "NYM", "laa": "LAA", "lad": "LAD", "stl": "STL",
            "bos": "BOS", "det": "DET", "min": "MIN", "phi": "PHI",
            "atl": "ATL", "bal": "BAL", "cin": "CIN", "cle": "CLE",
            "col": "COL", "hou": "HOU", "mia": "MIA", "mil": "MIL",
            "pit": "PIT", "sea": "SEA", "tex": "TEX", "tor": "TOR",
            "chc": "CHC"},
    "nfl": {"kc": "KC", "den": "DEN", "dal": "DAL", "nyg": "NYG",
            "was": "WAS", "wsh": "WAS", "phi": "PHI", "mia": "MIA",
            "lv": "LV", "gb": "GB", "min": "MIN", "ari": "ARI",
            "lac": "LAC", "tb": "TB", "cin": "CIN", "nyj": "NYJ",
            "ten": "TEN", "atl": "ATL", "bal": "BAL", "buf": "BUF",
            "car": "CAR", "chi": "CHI", "cle": "CLE", "det": "DET",
            "hou": "HOU", "ind": "IND", "jax": "JAX", "lar": "LAR",
            "ne": "NE", "no": "NO", "pit": "PIT", "sea": "SEA",
            "sf": "SF"},
}
K_SERIES_BY_LEAGUE = {"mlb": "KXMLBGAME", "nfl": "KXNFLGAME",
                      "nba": "KXNBAGAME", "nhl": "KXNHLGAME",
                      "wnba": "KXWNBAGAME", "cfb": "KXNCAAFGAME"}
K_EV_RE = re.compile(r"^(KX[A-Z]+GAME)-(\d\d)([A-Z]{3})(\d\d)")
MONTHS = {m: i + 1 for i, m in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN",
     "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"])}
PM_SLUG_RE = re.compile(r"^([a-z]+)-([a-z0-9]+)-([a-z0-9]+)-(\d{4})-(\d\d)-(\d\d)$")


def parse_k_game(e):
    mm = K_EV_RE.match(e["event_ticker"])
    if not mm:
        return None
    date = pd.Timestamp(2000 + int(mm.group(2)), MONTHS[mm.group(3)], int(mm.group(4)))
    codes = tuple(sorted(m["ticker"].rsplit("-", 1)[1] for m in e["markets"]))
    return date, codes


def cmd_sports(args):
    series, kal, pms = load_both()
    # index PM moneylines by (league, codes-set, date)
    pmidx = {}
    for m in pms:
        mm = PM_SLUG_RE.match(m.get("slug") or "")
        if not mm:
            continue
        lg = mm.group(1)
        if lg not in ALIAS or m.get("sportsMarketType") != "moneyline":
            continue
        a = ALIAS[lg].get(mm.group(2))
        h = ALIAS[lg].get(mm.group(3))
        if not a or not h:
            continue
        date = pd.Timestamp(int(mm.group(4)), int(mm.group(5)), int(mm.group(6)))
        pmidx[(lg, tuple(sorted((a, h))), str(date.date()))] = m
    print(f"pm moneylines indexed: {len(pmidx)}")
    rows = []
    unmatched = 0
    for e, cat in kal:
        st = e["series_ticker"]
        lg = next((l for l, s in K_SERIES_BY_LEAGUE.items() if s == st), None)
        if lg is None:
            continue
        pk = parse_k_game(e)
        if pk is None:
            continue
        date, codes = pk
        m = None
        for d in (0, -1, 1):
            m = pmidx.get((lg, codes, str((date + pd.Timedelta(days=d)).date())))
            if m is not None:
                break
        if m is None:
            unmatched += 1
            continue
        try:
            outs = json.loads(m.get("outcomes") or "[]")
        except Exception:
            outs = []
        for km in e["markets"]:
            code = km["ticker"].rsplit("-", 1)[1]
            rows.append({
                "league": lg, "k_event": e["event_ticker"],
                "k_ticker": km["ticker"], "k_team": km.get("yes_sub_title"),
                "code": code,
                "k_yes_bid": km.get("yes_bid_dollars"),
                "k_yes_ask": km.get("yes_ask_dollars"),
                "k_vol": km.get("volume_fp"),
                "pm_slug": m["slug"], "pm_q": m.get("question"),
                "pm_outcomes": m.get("outcomes"),
                "pm_bb": m.get("bestBid"), "pm_ba": m.get("bestAsk"),
                "pm_vol": m.get("volumeNum"),
                "pm_tokens": m.get("clobTokenIds"),
                "pm_end": m.get("endDate"), "pm_start": m.get("gameStartTime"),
            })
    df = pd.DataFrame(rows)
    df.to_csv(os.path.join(OUT, "sports_pairs.csv"), index=False)
    print(f"matched kalshi game-markets: {len(df)} "
          f"({df.k_event.nunique() if len(df) else 0} games; unmatched kalshi games: {unmatched})")
    if len(df):
        print(df.groupby("league").k_event.nunique())


# ------------------------------------------------------------------- pairs
def norm_name(s):
    s = re.sub(r"[^a-z ]", "", (s or "").lower().replace("-", " "))
    return " ".join(s.split())


def slug_name(slug, prefix, suffix):
    """extract the middle of a slug like will-<name>-win-the-... -> name"""
    s = slug
    if not (s.startswith(prefix) and suffix in s):
        return None
    return s[len(prefix):s.index(suffix)].replace("-", " ")


def cmd_pairs(args):
    """Mechanically align VERIFIED-IDENTICAL template families into market
    pairs. Family grades come from manual (agent) rules review — see
    findings/event-arb.md. Output: verified_pairs.csv (one row per
    kalshi-market x pm-market-side)."""
    series, kal, pms = load_both()
    pm_by_slug = {m.get("slug"): m for m in pms}
    rows = []

    def kmarkets(series_ticker, event_prefix=None):
        for e, cat in kal:
            if e["series_ticker"] != series_ticker:
                continue
            if event_prefix and not e["event_ticker"].startswith(event_prefix):
                continue
            for m in e["markets"]:
                yield e, m

    def add(fam, cat, e, km, pm, pm_side, note=""):
        rows.append({
            "family": fam, "cat": cat,
            "k_ticker": km["ticker"], "k_title": e["title"],
            "k_sub": km.get("yes_sub_title"),
            "k_yes_bid": km.get("yes_bid_dollars"), "k_yes_ask": km.get("yes_ask_dollars"),
            "k_vol": km.get("volume_fp"), "k_oi": km.get("open_interest_fp"),
            "k_close": km.get("close_time"),
            "pm_slug": pm.get("slug"), "pm_q": pm.get("question"),
            "pm_side": pm_side,  # which PM outcome equals Kalshi YES
            "pm_bb": pm.get("bestBid"), "pm_ba": pm.get("bestAsk"),
            "pm_vol": pm.get("volumeNum"), "pm_liq": pm.get("liquidityNum"),
            "pm_fee": pm.get("feeType"), "pm_tokens": pm.get("clobTokenIds"),
            "pm_outcomes": pm.get("outcomes"), "pm_end": pm.get("endDate"),
            "note": note,
        })

    # --- 1. Fed decision (per meeting) --------------------------------
    # kalshi outcome code -> pm slug fragment
    fed_map = {"H0": "no-change-in-fed-interest-rates-after-the-{m}-meeting",
               "C25": "fed-decrease-interest-rates-by-25-bps-after-{m}-meeting",
               "C26": "fed-decrease-interest-rates-by-50-bps-after-{m}-meeting",
               "H25": "fed-increase-interest-rates-by-25-bps-after-{m}-meeting"}
    months = {"26SEP": "september-2026", "26OCT": "october-2026", "26DEC": "december-2026"}
    for e, km in kmarkets("KXFEDDECISION"):
        ev = e["event_ticker"].split("-")[1]
        if ev not in months:
            continue
        code = km["ticker"].rsplit("-", 1)[1]
        frag = fed_map.get(code)
        if not frag:
            continue
        frag = frag.format(m=months[ev])
        pm = next((m for s, m in pm_by_slug.items() if s and frag in s), None)
        if pm is None:
            continue
        note = "" if code != "C26" else "PM 50bps vs K >25bps cut: K includes 75+"
        add("fed_decision", "econ", e, km, pm, "Yes", note)

    # --- 2. 2028 nominees per person ---------------------------------
    for st, pref in (("KXPRESNOMD", "democratic"), ("KXPRESNOMR", "republican")):
        pm_people = {}
        for s, m in pm_by_slug.items():
            n = slug_name(s or "", "will-", f"-win-the-2028-{pref}-presidential-nomination")
            if n:
                pm_people[norm_name(n)] = m
        for e, km in kmarkets(st):
            n = norm_name(km.get("yes_sub_title"))
            pm = pm_people.get(n)
            if pm is None and n:
                # try lastname-only unique match
                cand = [m for k2, m in pm_people.items()
                        if k2.split()[-1:] == n.split()[-1:]]
                pm = cand[0] if len(cand) == 1 else None
            if pm is not None:
                add("nominee_2028", "politics", e, km, pm, "Yes")

    # --- 3. 2028 party winner ----------------------------------------
    pmap = {"Democratic party": "will-the-democrats-win-the-2028-us-presidential-election",
            "Republican party": "will-the-republicans-win-the-2028-us-presidential-election"}
    for e, km in kmarkets("KXPRESPARTY", "KXPRESPARTY-2028"):
        pm = pm_by_slug.get(pmap.get(km.get("yes_sub_title") or ""))
        if pm is not None:
            add("party_2028", "politics", e, km, pm, "Yes",
                "K=inaugurated party; PM=AP/Fox/NBC call, fallback inauguration")

    # --- 4. F1 champion (driver + constructor) ------------------------
    for st, suf in (("KXF1", "-be-the-2026-f1-drivers-champion"),
                    ("KXF1CONSTRUCTORS", "-be-the-2026-f1-constructors-champion")):
        pm_names = {}
        for s, m in pm_by_slug.items():
            n = slug_name(s or "", "will-", suf)
            if n:
                pm_names[norm_name(n)] = m
        for e, km in kmarkets(st):
            n = norm_name(km.get("yes_sub_title"))
            pm = pm_names.get(n)
            if pm is None and n:
                cand = [m for k2, m in pm_names.items()
                        if n and (k2.split()[-1:] == n.split()[-1:] or n in k2 or k2 in n)]
                pm = cand[0] if len(cand) == 1 else None
            if pm is not None:
                add("f1", "sports", e, km, pm, "Yes")

    # --- 5. Soccer champions + NFL champ ------------------------------
    champ = [("KXPREMIERLEAGUE", "-win-the-2026-27-english-premier-league-epl-championship"),
             ("KXUCL", "-win-the-2026-27-uefa-champions-league-championship"),
             ("KXNFLCHAMP", "-win-the-2027-nfl-league-championship")]
    for st, suf in champ:
        pm_teams = {}
        for s, m in pm_by_slug.items():
            n = slug_name(s or "", "will-", suf) or slug_name(s or "", "will-the-", suf)
            if n:
                pm_teams[norm_name(n)] = m
        for e, km in kmarkets(st):
            n = norm_name(km.get("yes_sub_title"))
            pm = pm_teams.get(n)
            if pm is None and n:
                cand = [m for k2, m in pm_teams.items() if n in k2 or k2 in n]
                pm = cand[0] if len(cand) == 1 else None
            if pm is not None:
                add("champ_" + st[2:6].lower(), "sports", e, km, pm, "Yes")

    # --- 6. US Open singles -------------------------------------------
    for st, suf in (("KXATP", "-win-the-2026-mens-us-open"),
                    ("KXWTA", "-win-the-2026-womens-us-open")):
        pm_pl = {}
        for s, m in pm_by_slug.items():
            n = slug_name(s or "", "will-", suf)
            if n:
                pm_pl[norm_name(n)] = m
        for e, km in kmarkets(st):
            if "US Open" not in (e["title"] or ""):
                continue
            n = norm_name(km.get("yes_sub_title"))
            pm = pm_pl.get(n)
            if pm is None and n:
                cand = [m for k2, m in pm_pl.items()
                        if k2.split()[-1:] == n.split()[-1:]]
                pm = cand[0] if len(cand) == 1 else None
            if pm is not None:
                add("usopen", "sports", e, km, pm, "Yes")

    # --- 7. TIME person of the year -----------------------------------
    pm_time = {}
    for s, m in pm_by_slug.items():
        n = slug_name(s or "", "will-", "-be-time-person-of-the-year-2026")
        if n:
            pm_time[norm_name(n)] = m
    for e, km in kmarkets("KXTIME"):
        n = norm_name(km.get("yes_sub_title"))
        pm = pm_time.get(n)
        if pm is None and n:
            cand = [m for k2, m in pm_time.items()
                    if k2.split()[-1:] == n.split()[-1:]]
            pm = cand[0] if len(cand) == 1 else None
        if pm is not None:
            add("time_poy", "other", e, km, pm, "Yes",
                "joint-award tie-break rules differ (PM priority list)")

    # --- 8. Pokemon / collectibles (Collectr, same date) --------------
    # match product by normalized name from question; compare strikes.
    pm_cards = {}
    for s, m in pm_by_slug.items():
        q = m.get("question") or ""
        mm = re.match(r"(.*) Price Up/Down on (\w+ \d+)\?", q)
        if mm:
            pm_cards[norm_name(mm.group(1))] = m
    n_card_match, n_card_strike = 0, 0
    for e, km in kmarkets("KXPOKEMON"):
        t = re.sub(r"\s*Up or Down.*$", "", e["title"] or "")
        pm = pm_cards.get(norm_name(t))
        if pm is None:
            continue
        n_card_match += 1
        ks = re.search(r"\$([\d,.]+)", km.get("yes_sub_title") or "")
        ps = re.search(r"greater than \$([\d,.]+)", pm.get("description") or "")
        def _f(g):
            try:
                return float(g.replace(",", "").rstrip("."))
            except Exception:
                return None
        kv = _f(ks.group(1)) if ks else None
        pv = _f(ps.group(1)) if ps else None
        same = kv is not None and pv is not None and abs(kv - pv) < 0.01
        if same:
            n_card_strike += 1
        add("pokemon", "other", e, km, pm, "Up",
            "SAME strike" if same else
            f"strike differs K={ks.group(1) if ks else '?'} PM={ps.group(1) if ps else '?'}")
    print(f"pokemon: {n_card_match} product matches, {n_card_strike} same-strike")

    # --- 9. Rotten Tomatoes -------------------------------------------
    pm_rt = []
    for s, m in pm_by_slug.items():
        q = m.get("question") or ""
        mm = re.match(r'Will "(.*)" score at least (\d+) on the Rotten Tomatoes', q)
        if mm:
            pm_rt.append((norm_name(mm.group(1)), int(mm.group(2)), m))
    for e, km in kmarkets("KXRT"):
        t = norm_name(re.sub(r"\s*Rotten Tomatoes score.*$", "", e["title"] or ""))
        ks = re.search(r"Above (\d+)", km.get("yes_sub_title") or "")
        if not ks:
            continue
        thr = int(ks.group(1)) + 1  # "above 45" == "at least 46"
        for name, pthr, m in pm_rt:
            if name == t and pthr == thr:
                add("rotten_tomatoes", "other", e, km, m, "Yes",
                    "date align assumed: Monday after wide release")
    # --- 10. Strait traffic weekly ladders ----------------------------
    for st, strait in (("KXBABELMANDEBWEEKLY", "bab-el-mandeb"),
                       ("KXHORMUZWEEKLY", "hormuz")):
        pm_st = []
        for s, m in pm_by_slug.items():
            q = m.get("question") or ""
            mm = re.match(r"Will (\d+) or more ships transit the .* between (\w+ \d+)-", q)
            if mm and strait.replace("-", " ") in norm_name(q):
                pm_st.append((int(mm.group(1)), mm.group(2), m))
        for e, km in kmarkets(st):
            ks = re.search(r"Above (\d+)", km.get("yes_sub_title") or "")
            wk = re.search(r"\((\d+)/(\d+)\s*-", e["title"] or "")
            if not ks or not wk:
                continue
            thr = int(ks.group(1)) + 1
            mon_day = f"{['','January','February','March','April','May','June','July','August','September','October','November','December'][int(wk.group(1))]} {int(wk.group(2))}"
            for pthr, pstart, m in pm_st:
                if pthr == thr and pstart == mon_day:
                    add("strait_traffic", "other", e, km, m, "Yes")

    # --- 11. Unemployment exact buckets -------------------------------
    pm_u3 = []
    for s, m in pm_by_slug.items():
        q = m.get("question") or ""
        mm = re.match(r"Will the (\w+ \d{4}) unemployment rate be (\d+\.\d)%\?", q)
        if mm:
            pm_u3.append((mm.group(1).lower(), mm.group(2), m))
    for e, km in kmarkets("KXECONSTATU3"):
        mm = re.search(r"in (\w+) (\d{4})", e["title"] or "")
        ks = re.search(r"Exactly (\d+\.\d)%", km.get("yes_sub_title") or "")
        if not mm or not ks:
            continue
        key = f"{mm.group(1)} {mm.group(2)}".lower()
        for pkey, pv, m in pm_u3:
            if pkey.split()[0][:3] == key.split()[0][:3].lower() and \
               pkey.split()[1] == key.split()[1] and pv == ks.group(1):
                add("u3_exact", "econ", e, km, m, "Yes")

    df = pd.DataFrame(rows)
    df.to_csv(os.path.join(OUT, "verified_pairs.csv"), index=False)
    print(f"verified pairs: {len(df)}")
    if len(df):
        print(df.groupby("family").size())


# --------------------------------------------------------------------- tob
PM_RATE = {"sports_fees_v3": 0.05, "sports_fees_v2": 0.03, "crypto_fees_v2": 0.07,
           "finance_prices_fees": 0.04, "politics_fees": 0.04, "tech_fees": 0.04,
           "mentions_fees": 0.04, "economics_fees": 0.05, "culture_fees": 0.05,
           "weather_fees": 0.05, "None": 0.0, None: 0.0}


def kalshi_fee(p, mult=1.0):
    return mult * 0.07 * p * (1 - p)


def pm_fee(p, feetype):
    return PM_RATE.get(feetype, 0.05) * p * (1 - p)


def fetch_k_book(ticker):
    j = get(f"{KALSHI}/markets/{ticker}/orderbook?depth=10", quiet=True)
    if not j:
        return None
    ob = j.get("orderbook") or j.get("orderbook_fp") or {}
    if "yes_dollars" in ob or "no_dollars" in ob:
        ob = {"yes": ob.get("yes_dollars"), "no": ob.get("no_dollars")}
    def side(name):
        lv = ob.get(name) or []
        out = []
        for x in lv:
            try:
                pr = float(x[0]); q = float(x[1])
                if pr > 1.5:  # cents
                    pr /= 100.0
                out.append((pr, q))
            except Exception:
                pass
        return sorted(out, reverse=True)  # best (highest) bid first
    yes_bids = side("yes")
    no_bids = side("no")
    # dollars-format fallback
    if not yes_bids and (ob.get("yes_dollars") or ob.get("no_dollars")):
        def side_d(name):
            out = []
            for x in (ob.get(name) or []):
                try:
                    out.append((float(x[0]), float(x[1])))
                except Exception:
                    pass
            return sorted(out, reverse=True)
        yes_bids, no_bids = side_d("yes_dollars"), side_d("no_dollars")
    return yes_bids, no_bids


def fetch_pm_book(token):
    j = get(f"{CLOB}/book?token_id={token}", quiet=True)
    if not j:
        return None
    try:
        bids = sorted(((float(x["price"]), float(x["size"])) for x in j.get("bids") or []), reverse=True)
        asks = sorted(((float(x["price"]), float(x["size"])) for x in j.get("asks") or []))
        return bids, asks
    except Exception:
        return None


def cmd_tob(args):
    """Live top-of-book scan for verified pairs (verified_pairs.csv +
    sports_pairs.csv). Computes both-direction sum-of-sides after fees and
    depth at top."""
    vp = pd.read_csv(os.path.join(OUT, "verified_pairs.csv"))
    sp = pd.read_csv(os.path.join(OUT, "sports_pairs.csv"))
    # normalize sports rows into same schema
    sp2 = pd.DataFrame({
        "family": "moneyline_" + sp.league, "cat": "sports",
        "k_ticker": sp.k_ticker, "k_title": sp.pm_q, "k_sub": sp.k_team,
        "k_yes_bid": sp.k_yes_bid, "k_yes_ask": sp.k_yes_ask,
        "k_vol": sp.k_vol, "k_oi": np.nan, "k_close": sp.pm_end,
        "pm_slug": sp.pm_slug, "pm_q": sp.pm_q, "pm_side": sp.code,
        "pm_bb": sp.pm_bb, "pm_ba": sp.pm_ba, "pm_vol": sp.pm_vol,
        "pm_liq": np.nan, "pm_fee": "sports_fees_v3",
        "pm_tokens": sp.pm_tokens, "pm_outcomes": sp.pm_outcomes,
        "pm_end": sp.pm_end, "note": "moneyline",
    })
    allp = pd.concat([vp, sp2], ignore_index=True)
    smeta = {s["ticker"]: s for s in json.load(
        gzip.open(os.path.join(OUT, "kalshi_series.json.gz"), "rt"))}
    allp["k_fee_mult"] = [
        (smeta.get(str(t).split("-")[0], {}) or {}).get("fee_multiplier", 1)
        for t in allp.k_ticker]
    print(f"pairs to scan: {len(allp)}")
    out = []
    t0 = time.time()

    def pm_token_index(row):
        """index of the outcome equal to Kalshi YES."""
        try:
            outs = json.loads(row.pm_outcomes)
        except Exception:
            outs = []
        side = str(row.pm_side)
        if side in ("Yes", "Up"):
            for i, o in enumerate(outs):
                if o in ("Yes", "Up"):
                    return i
            return 0
        # sports: side is a kalshi team code; match against slug code order
        mm = PM_SLUG_RE.match(row.pm_slug or "")
        if mm:
            lg, c1, c2 = mm.group(1), mm.group(2), mm.group(3)
            k1 = ALIAS.get(lg, {}).get(c1)
            k2 = ALIAS.get(lg, {}).get(c2)
            if side == k1:
                return 0
            if side == k2:
                return 1
        return None

    def work(i_row):
        i, row = i_row
        kb = fetch_k_book(row.k_ticker)
        try:
            toks_ = json.loads(row.pm_tokens)
        except Exception:
            return None
        idx = pm_token_index(row)
        if idx is None or kb is None or not toks_ or len(toks_) < 2:
            return None
        pb_yes = fetch_pm_book(toks_[idx])       # PM book for the K-YES-equivalent outcome
        pb_no = fetch_pm_book(toks_[1 - idx])
        if pb_yes is None or pb_no is None:
            return None
        yes_bids, no_bids = kb
        k_yes_bid, k_yes_bid_q = (yes_bids[0] if yes_bids else (np.nan, 0))
        k_no_bid, k_no_bid_q = (no_bids[0] if no_bids else (np.nan, 0))
        k_yes_ask = 1 - k_no_bid if k_no_bid == k_no_bid else np.nan
        k_no_ask = 1 - k_yes_bid if k_yes_bid == k_yes_bid else np.nan
        pm_yes_bid, pm_yes_bid_q = ((pb_yes[0][0][0], pb_yes[0][0][1]) if pb_yes[0] else (np.nan, 0))
        pm_yes_ask, pm_yes_ask_q = ((pb_yes[1][0][0], pb_yes[1][0][1]) if pb_yes[1] else (np.nan, 0))
        pm_no_ask, pm_no_ask_q = ((pb_no[1][0][0], pb_no[1][0][1]) if pb_no[1] else (np.nan, 0))
        pm_no_bid = (pb_no[0][0][0] if pb_no[0] else np.nan)
        ft = row.pm_fee if isinstance(row.pm_fee, str) else None
        kmult = float(getattr(row, "k_fee_mult", 1) or 1)
        # direction A: buy YES on Kalshi at k_yes_ask, buy NO-equivalent on PM
        costA = k_yes_ask + pm_no_ask + kalshi_fee(k_yes_ask, kmult) + pm_fee(pm_no_ask, ft) \
            if k_yes_ask == k_yes_ask and pm_no_ask == pm_no_ask else np.nan
        # direction B: buy NO on Kalshi, buy YES-equivalent on PM
        costB = k_no_ask + pm_yes_ask + kalshi_fee(k_no_ask, kmult) + pm_fee(pm_yes_ask, ft) \
            if k_no_ask == k_no_ask and pm_yes_ask == pm_yes_ask else np.nan
        k_mid = (k_yes_bid + k_yes_ask) / 2 if k_yes_bid == k_yes_bid and k_yes_ask == k_yes_ask else np.nan
        pm_mid = (pm_yes_bid + pm_yes_ask) / 2 if pm_yes_bid == pm_yes_bid and pm_yes_ask == pm_yes_ask else np.nan
        # executable depth in $ at top for the cheaper direction
        depthA = min((k_no_bid_q if k_no_bid_q else 0) * 1.0,
                     pm_no_ask_q * 1.0) if costA == costA else 0
        depthB = min((k_yes_bid_q if k_yes_bid_q else 0) * 1.0,
                     pm_yes_ask_q * 1.0) if costB == costB else 0
        return dict(row._asdict() if hasattr(row, "_asdict") else row.to_dict(),
                    k_yes_bid_live=k_yes_bid, k_yes_ask_live=k_yes_ask,
                    pm_yes_bid_live=pm_yes_bid, pm_yes_ask_live=pm_yes_ask,
                    pm_no_ask_live=pm_no_ask, pm_no_bid_live=pm_no_bid,
                    costA=costA, costB=costB,
                    best_cost=np.nanmin([costA, costB]),
                    k_mid=k_mid, pm_mid=pm_mid,
                    gap=abs(k_mid - pm_mid) if k_mid == k_mid and pm_mid == pm_mid else np.nan,
                    depthA_contracts=depthA, depthB_contracts=depthB)

    with ThreadPoolExecutor(max_workers=6) as ex:
        for res in ex.map(work, allp.iterrows()):
            if res is not None:
                out.append(res)
    df = pd.DataFrame(out)
    df.to_csv(os.path.join(OUT, "tob_scan.csv"), index=False)
    print(f"scanned {len(df)} pairs in {time.time()-t0:.0f}s")
    if len(df):
        d = df.dropna(subset=["best_cost"])
        print("\nsum-of-sides (after fees) distribution:")
        print(d.best_cost.describe())
        arb = d[d.best_cost < 1.0]
        print(f"\nARB rows (cost<1): {len(arb)}")
        cols = ["family", "k_sub", "pm_q", "best_cost", "costA", "costB",
                "depthA_contracts", "depthB_contracts", "k_close"]
        if len(arb):
            print(arb[cols].sort_values("best_cost").head(40).to_string())


# -------------------------------------------------------------------- hist
def cmd_hist(args):
    """Settled MLB moneyline pairs, Aug 2026: Kalshi 1-min candles (bid+ask)
    vs PM prices-history (mid, 1-min fidelity). Dislocation frequency and
    persistence."""
    import datetime as dt
    rev = {v: k for k, v in ALIAS["mlb"].items()}
    # 1) settled kalshi MLB games since Aug 1
    ms = []
    cur = ""
    while True:
        url = (f"{KALSHI}/markets?series_ticker=KXMLBGAME&status=settled"
               f"&limit=1000&min_close_ts={int(pd.Timestamp('2026-08-01').timestamp())}")
        if cur:
            url += "&cursor=" + cur
        j = get(url)
        ms.extend(j["markets"])
        cur = j.get("cursor")
        if not cur:
            break
    print(f"settled kalshi MLB markets since Aug 1: {len(ms)}")
    # group by event
    ev = {}
    for m in ms:
        ev.setdefault(m["event_ticker"], []).append(m)
    # 2) find PM slug for each game
    def pm_slug_for(etk, markets):
        """Exact slug: away-home order comes from the event-ticker suffix
        (away+home concatenated); date is the ET game date in the ticker.
        NO +-1-day fuzz (MLB series play consecutive days -> wrong game)."""
        mm = re.match(r"^KXMLBGAME-(\d\d)([A-Z]{3})(\d\d)(\d{4})([A-Z]+)$", etk)
        if not mm:
            return None
        date = pd.Timestamp(2000 + int(mm.group(1)), MONTHS[mm.group(2)], int(mm.group(3)))
        blob = mm.group(5)
        codes = {m["ticker"].rsplit("-", 1)[1] for m in markets}
        # split blob into away+home using the two market codes
        away = home = None
        for c in codes:
            if blob.startswith(c) and blob[len(c):] in codes:
                away, home = c, blob[len(c):]
                break
        if away is None:
            return None
        pa, ph = rev.get(away), rev.get(home)
        if not pa or not ph:
            return None
        return [f"mlb-{pa}-{ph}-{date.date()}"]
    cand = {etk: pm_slug_for(etk, mm2) for etk, mm2 in ev.items()}
    cand = {k: v for k, v in cand.items() if v}
    print(f"kalshi games with slug candidates: {len(cand)}")

    # query gamma events by slug (markets?slug= does NOT return closed sports)
    def find_pm(slugs):
        for s in slugs:
            j = get(f"{GAMMA}/events?slug={s}", quiet=True)
            if j:
                e = j[0]
                for m in e.get("markets", []):
                    if m.get("slug") == e.get("slug"):
                        return m
        return None
    pairs = []
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(find_pm, v): k for k, v in cand.items()}
        for fu in as_completed(futs):
            etk = futs[fu]
            m = fu.result()
            if m is not None:
                pairs.append((etk, m))
    print(f"matched settled PM moneylines: {len(pairs)}")

    # 3) pull kalshi candlesticks + pm price history
    fout = gzip.open(os.path.join(OUT, "hist_mlb.jsonl.gz"), "wt")

    def pull_pair(etk_m):
        etk, pm = etk_m
        kms = ev[etk]
        # use the market whose team == outcomes[0]-equivalent? Just take both.
        mm = PM_SLUG_RE.match(pm["slug"])
        lg, c1 = mm.group(1), mm.group(2)
        k1 = ALIAS["mlb"].get(c1)
        km = next((m for m in kms if m["ticker"].endswith("-" + k1)), None)
        if km is None:
            return None
        try:
            toks_ = json.loads(pm.get("clobTokenIds") or "[]")
        except Exception:
            return None
        if not toks_:
            return None
        # window: 6h before scheduled first pitch to close (or +8h)
        gs = pm.get("gameStartTime") or km["close_time"]
        g0 = int(pd.Timestamp(gs).timestamp())
        t0 = g0 - 6 * 3600
        t1 = min(int(pd.Timestamp(km["close_time"]).timestamp()), g0 + 8 * 3600)
        cd = get(f"{KALSHI}/series/KXMLBGAME/markets/{km['ticker']}/candlesticks"
                 f"?start_ts={t0}&end_ts={t1}&period_interval=1", quiet=True)
        ph = get(f"{CLOB}/prices-history?market={toks_[0]}&startTs={t0}&endTs={t1}"
                 f"&fidelity=1", quiet=True)
        if not cd or not ph:
            return None
        return json.dumps({
            "etk": etk, "k_ticker": km["ticker"], "k_team": km.get("yes_sub_title"),
            "k_result": km.get("result"), "pm_slug": pm["slug"],
            "pm_outcomes": pm.get("outcomes"), "pm_prices": pm.get("outcomePrices"),
            "game_start": pm.get("gameStartTime"), "pm_vol": pm.get("volumeNum"),
            "candles": cd.get("candlesticks"), "pm_hist": ph.get("history"),
        })

    n = 0
    with ThreadPoolExecutor(max_workers=6) as ex:
        for res in ex.map(pull_pair, pairs):
            if res:
                fout.write(res + "\n")
                n += 1
    fout.close()
    print(f"pulled minute panels for {n} settled games -> hist_mlb.jsonl.gz")


# ----------------------------------------------------------------- analyze
K_MLB_MULT = 0.5   # KXMLBGAME fee_multiplier from /series
PM_MLB_RATE = 0.05  # sports_fees_v3
PM_HALF_SPREAD = 0.005  # assumed PM half-spread around prices-history mid


def cmd_analyze(args):
    """Minute-level overlap analysis of settled MLB pairs.
    HONESTY: PM side is a mid from prices-history (~1min snapshots); we charge
    an assumed 0.5c half-spread + the 0.05*p*(1-p) PM taker fee, and Kalshi
    side uses the candle CLOSE of yes_bid/yes_ask (executable quotes) + the
    0.5*0.07*p*(1-p) MLB fee. PM placeholder prints before the book goes live
    are trimmed (first move >1c from the opening print)."""
    rows = []
    events = []
    for line in gzip.open(os.path.join(OUT, "hist_mlb.jsonl.gz"), "rt"):
        d = json.loads(line)
        cd = d.get("candles") or []
        ph = d.get("pm_hist") or []
        if len(cd) < 10 or len(ph) < 10:
            continue
        kf = pd.DataFrame([{
            "ts": c["end_period_ts"],
            "kbid": (c.get("yes_bid") or {}).get("close_dollars"),
            "kask": (c.get("yes_ask") or {}).get("close_dollars"),
        } for c in cd])
        kf["kbid"] = pd.to_numeric(kf.kbid, errors="coerce")
        kf["kask"] = pd.to_numeric(kf.kask, errors="coerce")
        pf = pd.DataFrame(ph).rename(columns={"t": "ts", "p": "pmid"})
        # trim PM placeholder head: start at first move >1c from opening print
        p0 = pf.pmid.iloc[0]
        live = pf.index[(pf.pmid - p0).abs() > 0.01]
        if len(live) == 0:
            continue
        pf = pf.loc[live[0]:]
        pf["ts"] = (pf.ts // 60) * 60
        kf["ts"] = (kf.ts // 60) * 60
        f = kf.merge(pf.groupby("ts").pmid.last().reset_index(), on="ts", how="inner")
        f = f.dropna()
        f = f[(f.kbid > 0.01) & (f.kask < 0.99) & (f.pmid > 0.01) & (f.pmid < 0.99)]
        if len(f) < 10:
            continue
        gs = pd.Timestamp(d["game_start"]).timestamp() if d.get("game_start") else None
        f["ingame"] = (f.ts >= gs) if gs else False
        f["kmid"] = (f.kbid + f.kask) / 2
        f["gap"] = f.pmid - f.kmid
        # direction A: buy K YES at kask; buy PM opposite at (1-pmid)+half-spread
        pmA = (1 - f.pmid) + PM_HALF_SPREAD
        f["arbA"] = f.kask + K_MLB_MULT * 0.07 * f.kask * (1 - f.kask) \
            + pmA + PM_MLB_RATE * pmA * (1 - pmA)
        # direction B: buy K NO at (1-kbid); buy PM same-team at pmid+half-spread
        pmB = f.pmid + PM_HALF_SPREAD
        kno = 1 - f.kbid
        f["arbB"] = kno + K_MLB_MULT * 0.07 * kno * (1 - kno) \
            + pmB + PM_MLB_RATE * pmB * (1 - pmB)
        f["best"] = f[["arbA", "arbB"]].min(axis=1)
        thr = 1.0 - args.disloc  # e.g. 0.98 for >2c net edge
        hit = f.best < thr
        # persistence runs
        runs, run = [], 0
        for v in hit.values:
            if v:
                run += 1
            else:
                if run:
                    runs.append(run)
                run = 0
        if run:
            runs.append(run)
        for _, r in f[hit].iterrows():
            events.append({"k_ticker": d["k_ticker"], "ts": r.ts,
                           "best": r.best, "ingame": bool(r.ingame),
                           "kbid": r.kbid, "kask": r.kask, "pmid": r.pmid})
        rows.append({
            "k_ticker": d["k_ticker"], "pm_slug": d["pm_slug"],
            "n_min": len(f), "n_pre": int((~f.ingame).sum()),
            "gap_mean": f.gap.mean(), "gap_abs_med": f.gap.abs().median(),
            "gap_abs_p95": f.gap.abs().quantile(0.95),
            "best_min": f.best.min(),
            "n_disloc": int(hit.sum()), "n_runs": len(runs),
            "max_run_min": max(runs) if runs else 0,
            "med_run_min": float(np.median(runs)) if runs else 0,
            "pm_vol": d.get("pm_vol"),
            "gap_abs_med_pre": f[~f.ingame].gap.abs().median(),
            "gap_abs_med_in": f[f.ingame].gap.abs().median(),
            "n_disloc_pre": int((f[~f.ingame].best < thr).sum()),
            "n_disloc_in": int((f[f.ingame].best < thr).sum()),
        })
    df = pd.DataFrame(rows)
    df.to_csv(os.path.join(OUT, "hist_mlb_summary.csv"), index=False)
    pd.DataFrame(events).to_csv(os.path.join(OUT, "hist_mlb_events.csv"), index=False)
    print(f"games analyzed: {len(df)} | overlap minutes: {df.n_min.sum()}")
    print(df[["n_min", "gap_abs_med", "gap_abs_p95", "best_min",
              "n_disloc", "max_run_min"]].describe().round(4).to_string())
    print(f"\nthreshold: net sum-of-sides < {1-args.disloc:.2f} (>{args.disloc*100:.0f}c edge)")
    print("games with >=1 dislocation:", int((df.n_disloc > 0).sum()))
    print("total dislocation minutes:", int(df.n_disloc.sum()),
          "| runs:", int(df.n_runs.sum()),
          "| median run len:", df[df.n_runs > 0].med_run_min.median())
    print("pre vs in-game abs-gap median: ",
          round(df.gap_abs_med_pre.median(), 4), round(df.gap_abs_med_in.median(), 4))
    print("disloc minutes pre vs in-game:", int(df.n_disloc_pre.sum()), int(df.n_disloc_in.sum()))
    # what would capture have netted? sum over runs of edge at run start, at
    # $500 notional per leg (top-of-book scale from live scan)
    ev = pd.DataFrame(events)
    if len(ev):
        ev = ev.sort_values(["k_ticker", "ts"])
        ev["new_run"] = (ev.ts.diff() != 60) | (ev.k_ticker != ev.k_ticker.shift())
        starts = ev[ev.new_run]
        edge = (1 - starts.best)
        print(f"\ncapture accounting: {len(starts)} run-starts, "
              f"mean net edge {edge.mean()*100:.2f}c, "
              f"total edge*$500 = ${(edge.sum()*500):.0f} over 22 days")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd")
    ap.add_argument("--minjac", type=float, default=0.25)
    ap.add_argument("--maxdd", type=float, default=5.0)
    ap.add_argument("--disloc", type=float, default=0.02)
    args = ap.parse_args()
    {"kalshi": cmd_kalshi, "pm": cmd_pm, "match": cmd_match,
     "sports": cmd_sports, "pairs": cmd_pairs, "tob": cmd_tob,
     "hist": cmd_hist, "analyze": cmd_analyze}[args.cmd](args)

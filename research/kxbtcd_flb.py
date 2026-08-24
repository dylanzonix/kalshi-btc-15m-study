"""KXBTCD hourly-ladder maker-side favorite-longshot study (follow-up #4 of
findings/kalshi-flb-maker.md; mirrors research/kalshi_flb.py for KXBTC15M).

Series: KXBTCD — hourly BTC above/below ladders, ~40 strikes $100 apart,
settle on 60s BRTI average at the top of each hour EDT. Tape retention starts
~2026-06-19 (venue-recon).

Subcommands:
  markets  - download ALL settled KXBTCD markets (cursor paginated) ->
             scratch/kxbtcd_markets.jsonl (one json per market)
  tapes    - stratified sample of events; download full trade tapes of every
             traded strike in sampled events -> scratch/kxbtcd_tapes/part_*.parquet
             (resumable via done.txt)
  analyze  - FLB tables: fill-weighted vs quote-proxy win rate by price band x tau
  sim      - honest maker policy sim (same fill model as kalshi_flb.py:
             activation after side trades below p-1c, full fill on cross-through,
             opt/prorata/pess queue variants, cancel at tau_stop) -> reports/kxbtcd_flb.csv
  depth    - displayed depth per cent level + undercut frequency from
             data/recorder2 kalshi_hourly orderbook snapshots

Pacing: single global adaptive spacer (floor 0.30s) shared by all download
threads so recorder2 (which shares the venue budget at ~3 req/s) stays healthy.
"""
import glob
import gzip
import json
import os
import sys
import threading
import time
import urllib.request

SCRATCH = "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad"
BASE = "https://api.elections.kalshi.com/trade-api/v2"
UA = {"User-Agent": "research-recon/0.1"}
MARKETS_F = os.path.join(SCRATCH, "kxbtcd_markets.jsonl")
TAPE_DIR = os.path.join(SCRATCH, "kxbtcd_tapes")
DONE_F = os.path.join(TAPE_DIR, "done.txt")
REC2 = "/home/user/quant/data/recorder2"

# ---- adaptive pacer (pattern from findings/snapshot-recorder.md) ----
_pace_lock = threading.Lock()
_pace = {"spacing": 0.30, "next_t": 0.0, "n429": 0}


def _pace_wait():
    with _pace_lock:
        now = time.time()
        t = max(now, _pace["next_t"])
        _pace["next_t"] = t + _pace["spacing"]
    dt = t - time.time()
    if dt > 0:
        time.sleep(dt)


def _pace_429():
    with _pace_lock:
        _pace["spacing"] = min(1.5, _pace["spacing"] * 1.3)
        _pace["n429"] += 1


def _pace_ok():
    with _pace_lock:
        _pace["spacing"] = max(0.30, _pace["spacing"] * 0.98)


def get(url, timeout=25, tries=6):
    for a in range(tries):
        _pace_wait()
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                _pace_ok()
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429:
                _pace_429()
                time.sleep(1.0 + a)
                continue
            if a == tries - 1:
                raise
            time.sleep(1.0 + a)
        except Exception:
            if a == tries - 1:
                raise
            time.sleep(1.0 + a)


# ---------------- markets ----------------
def dl_markets():
    seen, cursor, n = set(), "", 0
    with open(MARKETS_F, "w") as f:
        while True:
            url = f"{BASE}/markets?series_ticker=KXBTCD&status=settled&limit=1000"
            if cursor:
                url += f"&cursor={cursor}"
            d = get(url)
            ms = d.get("markets", [])
            for m in ms:
                if m["ticker"] in seen:
                    continue
                seen.add(m["ticker"])
                f.write(json.dumps(m) + "\n")
            n += len(ms)
            cursor = d.get("cursor")
            if n % 10000 < 1000:
                print(f"{n} markets, last close {ms[-1]['close_time'] if ms else '?'}",
                      flush=True)
            if not cursor or not ms:
                break
    print(f"DONE markets: {len(seen)} unique, 429s={_pace['n429']}", flush=True)


def load_markets():
    ms = [json.loads(l) for l in open(MARKETS_F)]
    for m in ms:
        m["volume_fp"] = float(m.get("volume_fp", 0) or 0)
    return ms


# ---------------- tape sampling ----------------
RETENTION = "2026-06-19T00:00:00Z"


def sample_events():
    """Stratified sample of EVENTS (hour-ladders): every 4th event by close
    time among events closing after retention start (same chronological-stride
    protocol as the 15M study). Within each sampled event keep all strikes
    with volume>0 (tapes of zero-volume strikes are empty). No outcome/
    volume-based selection of events."""
    ms = load_markets()
    ms = [m for m in ms if m["close_time"] >= RETENTION
          and m["result"] in ("yes", "no")]
    by_ev = {}
    for m in ms:
        by_ev.setdefault(m["event_ticker"], []).append(m)
    evs = sorted(by_ev, key=lambda e: by_ev[e][0]["close_time"])
    sel_ev = evs[::4]
    out = []
    for e in sel_ev:
        for m in by_ev[e]:
            if m["volume_fp"] > 0:
                out.append(m)
    out.sort(key=lambda m: (m["close_time"], m["ticker"]))
    return sel_ev, out


def fetch_tape(tk):
    rows, cursor = [], ""
    while True:
        url = f"{BASE}/markets/trades?ticker={tk}&limit=1000"
        if cursor:
            url += f"&cursor={cursor}"
        d = get(url)
        ts = d.get("trades", [])
        for t in ts:
            yp = int(round(float(t["yes_price_dollars"]) * 1000))  # deci-cents
            rows.append((t["created_time"], yp, float(t["count_fp"]),
                         1 if t["taker_side"] == "yes" else 0))
        cursor = d.get("cursor")
        if not cursor or not ts:
            break
    return rows


def dl_tapes():
    import concurrent.futures as cf
    import pandas as pd
    os.makedirs(TAPE_DIR, exist_ok=True)
    done = set()
    if os.path.exists(DONE_F):
        done = set(x.strip() for x in open(DONE_F))
    sel_ev, mkts = sample_events()
    sel = [m for m in mkts if m["ticker"] not in done]
    print(f"events={len(sel_ev)} traded-strike markets={len(mkts)} "
          f"remaining={len(sel)}", flush=True)
    lock = threading.Lock()
    buf, buf_tickers = [], []
    existing = [f for f in os.listdir(TAPE_DIR) if f.startswith("part_")]
    part = [max([int(f[5:9]) for f in existing], default=-1) + 1]

    def flush():
        if not buf_tickers:
            return
        df = pd.DataFrame(buf, columns=["ticker", "created_time", "yp_dc",
                                        "count", "taker_yes"])
        p = os.path.join(TAPE_DIR, f"part_{part[0]:04d}.parquet")
        df.to_parquet(p, index=False)
        with open(DONE_F, "a") as f:
            for tk in buf_tickers:
                f.write(tk + "\n")
        print(f"flushed {p} rows={len(df)} markets={len(buf_tickers)} "
              f"spacing={_pace['spacing']:.2f}s 429s={_pace['n429']}",
              flush=True)
        part[0] += 1
        buf.clear()
        buf_tickers.clear()

    def work(m):
        tk = m["ticker"]
        rows = fetch_tape(tk)
        with lock:
            buf.extend((tk,) + r for r in rows)
            buf_tickers.append(tk)
            if len(buf_tickers) >= 150:
                flush()
        return len(rows)

    t0 = time.time()
    ndone = 0
    with cf.ThreadPoolExecutor(max_workers=4) as ex:
        for n in ex.map(work, sel):
            ndone += 1
            if ndone % 200 == 0:
                el = time.time() - t0
                print(f"{ndone}/{len(sel)} tapes, {el:.0f}s, "
                      f"eta {el/ndone*(len(sel)-ndone):.0f}s", flush=True)
    with lock:
        flush()
    print("DONE tapes", flush=True)


# ---------------- candles (quote history) ----------------
CAND_DIR = os.path.join(SCRATCH, "kxbtcd_candles")
CAND_DONE = os.path.join(CAND_DIR, "done.txt")


def dl_candles():
    """1-min candlesticks (yes_bid/yes_ask OHLC) for every sampled traded
    strike; one request per market (60-min life). Resumable."""
    import concurrent.futures as cf
    import pandas as pd
    os.makedirs(CAND_DIR, exist_ok=True)
    done = set()
    if os.path.exists(CAND_DONE):
        done = set(x.strip() for x in open(CAND_DONE))
    _, mkts = sample_events()
    sel = [m for m in mkts if m["ticker"] not in done]
    print(f"candles: {len(sel)} remaining of {len(mkts)}", flush=True)
    epoch = pd.Timestamp(0, tz="UTC")
    lock = threading.Lock()
    buf, buf_tk = [], []
    existing = [f for f in os.listdir(CAND_DIR) if f.startswith("part_")]
    part = [max([int(f[5:9]) for f in existing], default=-1) + 1]

    def flush():
        if not buf_tk:
            return
        df = pd.DataFrame(buf, columns=["ticker", "end_ts", "yes_bid_c",
                                        "yes_ask_c", "price_c", "vol"])
        p = os.path.join(CAND_DIR, f"part_{part[0]:04d}.parquet")
        df.to_parquet(p, index=False)
        with open(CAND_DONE, "a") as f:
            f.write("".join(t + "\n" for t in buf_tk))
        print(f"flushed {p} rows={len(df)} mkts={len(buf_tk)} "
              f"429s={_pace['n429']}", flush=True)
        part[0] += 1
        buf.clear()
        buf_tk.clear()

    def work(m):
        tk = m["ticker"]
        cts = int((pd.to_datetime(m["close_time"], utc=True)
                   - epoch).total_seconds())
        url = (f"{BASE}/series/KXBTCD/markets/{tk}/candlesticks?"
               f"start_ts={cts - 4200}&end_ts={cts}&period_interval=1")
        d = get(url)
        rows = []
        for c in d.get("candlesticks", []):
            def cc(key):
                v = (c.get(key) or {}).get("close_dollars")
                return float(v) * 100 if v is not None else None
            rows.append((tk, c["end_period_ts"], cc("yes_bid"),
                         cc("yes_ask"), cc("price"),
                         float(c.get("volume_fp") or 0)))
        with lock:
            buf.extend(rows)
            buf_tk.append(tk)
            if len(buf_tk) >= 300:
                flush()
        return len(rows)

    ndone, t0 = 0, time.time()
    with cf.ThreadPoolExecutor(max_workers=4) as ex:
        for n in ex.map(work, sel):
            ndone += 1
            if ndone % 400 == 0:
                el = time.time() - t0
                print(f"{ndone}/{len(sel)} candles, {el:.0f}s, "
                      f"eta {el/ndone*(len(sel)-ndone):.0f}s", flush=True)
    with lock:
        flush()
    print("DONE candles", flush=True)


# ---------------- analysis ----------------
def load_tape_df():
    import pandas as pd
    parts = sorted(glob.glob(os.path.join(TAPE_DIR, "part_*.parquet")))
    df = pd.concat([pd.read_parquet(p) for p in parts], ignore_index=True)
    import json as _j
    mk = pd.DataFrame(load_markets())
    mk = mk[mk.result.isin(["yes", "no"])]
    epoch = pd.Timestamp(0, tz="UTC")
    mk["close_ts"] = (pd.to_datetime(mk.close_time, utc=True) - epoch) \
        .dt.total_seconds()
    df = df.merge(mk[["ticker", "event_ticker", "close_ts", "result",
                      "floor_strike", "volume_fp"]], on="ticker", how="inner")
    df["t"] = (pd.to_datetime(df.created_time, format="mixed", utc=True)
               - epoch).dt.total_seconds()
    df["tau"] = (df.close_ts - df.t) / 60.0
    df["yes_won"] = (df.result == "yes").astype(int)
    return df


BANDS = [0, 2, 4.5, 9.5, 15.5, 25.5, 40.5, 55.01]
BAND_LABELS = ["0-2m", "2-4m", "5-9m", "10-15m", "16-25m", "26-40m", "41-55m"]


def analyze():
    import numpy as np
    import pandas as pd
    pd.set_option("display.width", 250)
    df = load_tape_df()
    print(f"tape: {len(df)} trades, {df.ticker.nunique()} markets, "
          f"{df.event_ticker.nunique()} events")
    # integrity: tape volume vs reported volume
    v = df.groupby("ticker").agg(tape=("count", "sum"),
                                 rep=("volume_fp", "first"))
    ratio = (v.tape / v.rep).replace([np.inf], np.nan)
    print(f"tape/reported volume: median={ratio.median():.4f} "
          f"frac within 0.1%={(abs(ratio-1)<.001).mean():.4f}")
    df = df[df.tau > 0].copy()
    df["side"] = np.where(df.taker_yes == 1, "yes", "no")
    df["q_dc"] = np.where(df.taker_yes == 1, df.yp_dc, 1000 - df.yp_dc)
    df["win"] = np.where(df.side == "yes", df.yes_won, 1 - df.yes_won)
    ls = df[(df.q_dc >= 15) & (df.q_dc <= 205)].copy()   # 1.5c-20.5c lifts
    ls["p_c"] = (ls.q_dc / 10).round().astype(int)
    ls["band"] = pd.cut(ls.tau, BANDS, labels=BAND_LABELS)

    def wavg(g):
        w = g["count"].sum()
        return pd.Series({
            "contracts": w, "n_trades": len(g),
            "n_mkts": g.ticker.nunique(), "n_evs": g.event_ticker.nunique(),
            "win_fw": np.average(g.win, weights=g["count"]),
            "q_mean": np.average(g.q_dc / 10, weights=g["count"])})
    fw = ls.groupby(["band", "p_c"], observed=True) \
           .apply(wavg, include_groups=False).reset_index()
    fw["ev_maker_c"] = fw.q_mean - 100 * fw.win_fw
    fw.to_csv(os.path.join(SCRATCH, "kxbtcd_fw_ev.csv"), index=False)
    print("\n=== fill-weighted maker EV by price x band ===")
    print(fw.to_string(index=False))

    # pooled bands, event-clustered t (cluster on EVENT: strikes in one
    # hour-ladder share the BTC path and are not independent)
    def clus_t(sub):
        pm = sub.groupby("event_ticker").apply(
            lambda g: pd.Series({
                "pnl": (g["count"] * (g.q_dc / 10 - 100 * g.win)).sum(),
                "ct": g["count"].sum()}), include_groups=False)
        x = pm.pnl / pm.ct
        return (x.mean() / (x.std() / np.sqrt(len(x)))
                if len(x) > 2 and x.std() > 0 else np.nan), len(x)

    # ---- quote-conditioned win rates from candles (Result-1 analog) ----
    cparts = sorted(glob.glob(os.path.join(CAND_DIR, "part_*.parquet")))
    if cparts:
        cd = pd.concat([pd.read_parquet(p) for p in cparts],
                       ignore_index=True)
        mk = pd.DataFrame(load_markets())
        mk = mk[mk.result.isin(["yes", "no"])]
        epoch = pd.Timestamp(0, tz="UTC")
        mk["close_ts"] = (pd.to_datetime(mk.close_time, utc=True) - epoch) \
            .dt.total_seconds()
        cd = cd.merge(mk[["ticker", "event_ticker", "close_ts", "result"]],
                      on="ticker", how="inner")
        cd["tau"] = (cd.close_ts - cd.end_ts) / 60.0
        cd = cd[(cd.tau >= 0) & (cd.tau <= 55)]
        cd["yes_won"] = (cd.result == "yes").astype(int)
        # one obs per market-minute-side where the side's ASK sits at level p
        qs = []
        for side in ("yes", "no"):
            ask = cd.yes_ask_c if side == "yes" else 100 - cd.yes_bid_c
            win = cd.yes_won if side == "yes" else 1 - cd.yes_won
            q = pd.DataFrame({"event_ticker": cd.event_ticker,
                              "ticker": cd.ticker, "tau": cd.tau,
                              "ask_c": ask, "win": win})
            qs.append(q.dropna(subset=["ask_c"]))
        qc = pd.concat(qs, ignore_index=True)
        qc = qc[(qc.ask_c >= 1.5) & (qc.ask_c <= 20.5)]
        qc["p_c"] = qc.ask_c.round().astype(int)
        qc["band"] = pd.cut(qc.tau, BANDS, labels=BAND_LABELS)
        qtab = qc.groupby(["band", "p_c"], observed=True).agg(
            n_obs=("win", "size"), n_mkts=("ticker", "nunique"),
            win_q=("win", "mean")).reset_index()
        qtab["ev_maker_q_c"] = qtab.p_c - 100 * qtab.win_q
        qtab.to_csv(os.path.join(SCRATCH, "kxbtcd_quote_ev.csv"), index=False)
        print("\n=== quote-conditioned win rate by price x band (candles) ===")
        print(qtab.to_string(index=False))
        # pooled comparison quote vs fill by band
        print("\n=== quote vs fill-weighted, pooled bands ===")
        for lo, hi in [(2, 9), (10, 17), (11, 17)]:
            sq = qc[(qc.p_c >= lo) & (qc.p_c <= hi)]
            sf = ls[(ls.p_c >= lo) & (ls.p_c <= hi)]
            for band in BAND_LABELS:
                a = sq[sq.band == band]
                b = sf[sf.band == band]
                if not len(a) or not len(b["count"]):
                    continue
                wq = a.win.mean()
                pq = a.p_c.mean()
                wf = np.average(b.win, weights=b["count"])
                pf = np.average(b.q_dc / 10, weights=b["count"])
                print(f"  {lo}-{hi}c {band}: win_q={wq:.3f}@{pq:.1f}c "
                      f"(n={len(a)}) win_f={wf:.3f}@{pf:.1f}c "
                      f"adv_sel={100*(wf-wq):+.1f}pp "
                      f"ev_q={pq-100*wq:+.2f} ev_f={pf-100*wf:+.2f}c/ct")

    print("\n=== pooled maker EV by band (event-clustered t) ===")
    for lo, hi, tag in [(2, 15, "2-15c"), (3, 9, "3-9c"), (10, 15, "10-15c"),
                        (11, 17, "11-17c"), (16, 20, "16-20c")]:
        print(f"-- {tag}")
        for band, sub in ls[(ls.p_c >= lo) & (ls.p_c <= hi)].groupby(
                "band", observed=True):
            w = sub["count"].sum()
            if w == 0:
                continue
            ev = np.average(sub.q_dc / 10 - 100 * sub.win, weights=sub["count"])
            t, ne = clus_t(sub)
            print(f"  {band}: contracts={w:>12.0f} ev={ev:+6.2f}c/ct "
                  f"t_ev={t:5.2f} events={ne}")
    return df, ls


# ---------------- policy sim ----------------
def simulate():
    """Same honest fill model as kalshi_flb.py, per STRIKE market, ladder
    aggregated per EVENT (hour). Levels = longshot cents; activation after the
    side prints below p-1c; fills = taker buys of the side in [p, p+0.9c]
    while tau>tau_stop; full fill on any cross-through print >= p+1c.
    P&L booked at p. Maker fee 0 (verified: series fee_type=quadratic)."""
    import numpy as np
    import pandas as pd
    df = load_tape_df()
    df = df[df.tau > 0].copy()
    df["side"] = np.where(df.taker_yes == 1, "yes", "no")

    dpth = {}
    dl = os.path.join(SCRATCH, "kxbtcd_depth_levels_active.csv")
    if not os.path.exists(dl):
        dl = os.path.join(SCRATCH, "kxbtcd_depth_levels.csv")
    if os.path.exists(dl):
        dd = pd.read_csv(dl)
        dpth = dd.groupby("p_c").sz.median().to_dict()
        print("depth per level:", {k: round(v) for k, v in sorted(dpth.items())})

    S_LIST = [250, 1000, 2500]
    WINDOWS = [(55, 0), (55, 4), (55, 8), (55, 15), (55, 20), (55, 25),
               (40, 15), (40, 20), (40, 25), (30, 10), (30, 15), (30, 20),
               (25, 8), (25, 15)]   # (tau_start, tau_stop): rest only inside
    LEVELS = list(range(2, 21))
    out = []
    ev_of = df.groupby("ticker").event_ticker.first().to_dict()
    for tk, g in df.groupby("ticker"):
        g = g.sort_values("t")
        g = g[g.tau <= 55.0]
        if not len(g):
            continue
        yes_won = g.yes_won.iloc[0]
        tau = g.tau.values
        yp = g.yp_dc.values
        cnt = g["count"].values
        tky = g.taker_yes.values == 1
        idx = np.arange(len(g))
        for s, win in (("yes", yes_won), ("no", 1 - yes_won)):
            q_all = yp if s == "yes" else 1000 - yp
            bought = tky if s == "yes" else ~tky
            for p in LEVELS:
                below = q_all < 10 * (p - 1)
                if not below.any():
                    continue
                at_lvl = bought & (q_all >= 10 * p) & (q_all <= 10 * p + 9)
                abv = q_all >= 10 * (p + 1)
                D = dpth.get(p, 400.0)
                for tau_start, tau_stop in WINDOWS:
                    inw = (tau > tau_stop) & (tau <= tau_start)
                    binw = below & inw
                    if not binw.any():
                        continue     # order never demonstrably rests in-window
                    i0 = binw.argmax()
                    mm = (idx > i0) & at_lvl & inw
                    tot = cnt[mm].sum()
                    crossed = bool((abv & inw & (idx > i0)).any())
                    if tot <= 0 and not crossed:
                        continue
                    for S in S_LIST:
                        if crossed:
                            fills = {"opt": S, "prorata": S, "pess": S}
                        else:
                            fills = {"opt": min(S, tot),
                                     "prorata": min(S, tot * S / (S + D)),
                                     "pess": min(S, max(0.0, tot - D))}
                        for var, f in fills.items():
                            if f <= 0:
                                continue
                            out.append((tk, ev_of[tk], s, p, tau_start,
                                        tau_stop, S, var, f,
                                        f * (p - 100 * win), win,
                                        int(crossed)))
    sim = pd.DataFrame(out, columns=["ticker", "event", "side", "p",
                                     "tau_start", "tau_stop", "S", "var",
                                     "filled", "pnl_c", "win", "crossed"])
    sim.to_parquet(os.path.join(SCRATCH, "kxbtcd_sim_fills.parquet"),
                   index=False)
    all_events = df.event_ticker.unique()
    print(f"simulated {df.ticker.nunique()} strike-markets, "
          f"{len(all_events)} events")

    def agg(sub):
        per_ev = sub.groupby("event").pnl_c.sum()
        full = per_ev.reindex(all_events).fillna(0.0)
        t = full.mean() / (full.std() / np.sqrt(len(full))) \
            if full.std() > 0 else np.nan
        xs = sub[sub.crossed == 1]
        return dict(evs_filled=(per_ev != 0).sum(), contracts=sub.filled.sum(),
                    ev_per_ct=sub.pnl_c.sum() / sub.filled.sum(),
                    cross_fill_frac=xs.filled.sum() / sub.filled.sum(),
                    cross_pnl_c=xs.pnl_c.sum() / max(sub.filled.sum(), 1e-9),
                    pnl_per_event_c=full.mean(), t_ev=t,
                    usd_per_month=full.mean() / 100 * 24 * 30)

    rows = []
    for (p, ts0, ts1, S, var), sub in sim.groupby(
            ["p", "tau_start", "tau_stop", "S", "var"]):
        rows.append(dict(policy=f"level_{p}", p=p, tau_start=ts0,
                         tau_stop=ts1, S=S, var=var, **agg(sub)))
    for lo, hi, name in [(2, 9, "ladder_2_9"), (10, 17, "ladder_10_17"),
                         (2, 17, "ladder_2_17"), (11, 17, "ladder_11_17"),
                         (13, 20, "ladder_13_20")]:
        sub_all = sim[(sim.p >= lo) & (sim.p <= hi)]
        for (ts0, ts1, S, var), sub in sub_all.groupby(
                ["tau_start", "tau_stop", "S", "var"]):
            rows.append(dict(policy=name, p=-1, tau_start=ts0, tau_stop=ts1,
                             S=S, var=var, **agg(sub)))
    res = pd.DataFrame(rows)
    res.to_csv(os.path.join(SCRATCH, "kxbtcd_policy_sim.csv"), index=False)
    res.to_csv("reports/kxbtcd_flb.csv", index=False)
    pd.set_option("display.width", 250)
    print(res[(res.S == 1000) & (res["var"] == "prorata")
              & (res.policy.str.startswith("ladder"))]
          .sort_values(["policy", "tau_start", "tau_stop"])
          .to_string(index=False))
    return res


# ---------------- depth from recorder2 ----------------
MONTHS = {m: i + 1 for i, m in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT",
     "NOV", "DEC"])}


def close_ts_from_ticker(tk):
    """KXBTCD-26AUG2302-T67599.99 -> close at 2026-08-23 02:00 EDT = 06:00 UTC."""
    import datetime as dt
    tok = tk.split("-")[1]
    yy = int(tok[:2]); mon = MONTHS[tok[2:5]]
    dd = int(tok[5:7]); hh = int(tok[7:9])
    d = dt.datetime(2000 + yy, mon, dd, hh, tzinfo=dt.timezone.utc)
    return (d + dt.timedelta(hours=4)).timestamp()   # EDT = UTC-4


def depth():
    """Displayed depth at ask cent levels + tick structure + undercut
    frequency from data/recorder2 kalshi_hourly orderbook snapshots.
    Record: {"t": ms, "kind": "ob", "ticker": ..., "d": {"orderbook_fp":
    {"yes_dollars": [[price, size], ...], "no_dollars": [...]}}} — Kalshi
    convention: yes_dollars = resting YES BIDS, no_dollars = NO bids.
    An ask on side s at price p == a bid on the other side at 1-p.
    Writes kxbtcd_depth_levels.csv (all books) and _active.csv (books of the
    live hour, 0<tau<=55min — the ones the sim's maker actually joins)."""
    import zlib
    import numpy as np
    import pandas as pd
    rows = []
    files = sorted(glob.glob(os.path.join(REC2, "*",
                                          "kalshi_hourly_*.jsonl.gz")))
    print(f"{len(files)} kalshi_hourly files")
    for fp in files:
        raw = open(fp, "rb").read()
        o = zlib.decompressobj(47)
        data = b""
        while raw:
            try:
                data += o.decompress(raw)
            except zlib.error:
                break
            raw = o.unused_data
            if raw:
                o = zlib.decompressobj(47)
        for line in data.decode(errors="ignore").splitlines():
            try:
                r = json.loads(line)
            except Exception:
                continue
            if r.get("kind") != "ob":
                continue
            ob = (r["d"] or {}).get("orderbook_fp") or {}
            tk = r.get("ticker", "")
            for key, bidside in (("yes_dollars", "yes"), ("no_dollars", "no")):
                for lvl in (ob.get(key) or []):
                    rows.append((r["t"] // 1000, tk, bidside,
                                 float(lvl[0]) * 100, float(lvl[1])))
    ob = pd.DataFrame(rows, columns=["t", "ticker", "bid_side", "price_c",
                                     "sz"])
    print(f"{len(ob)} levels, {ob.ticker.nunique()} strike-markets, "
          f"{ob.groupby(['t']).ngroups} snapshot-seconds, "
          f"span {pd.to_datetime(ob.t.min(), unit='s')} .. "
          f"{pd.to_datetime(ob.t.max(), unit='s')}")
    ob.to_parquet(os.path.join(SCRATCH, "kxbtcd_ob_levels.parquet"),
                  index=False)
    ob["close_ts"] = ob.ticker.map({tk: close_ts_from_ticker(tk)
                                    for tk in ob.ticker.unique()})
    ob["tau"] = (ob.close_ts - ob.t) / 60.0
    # tick granularity: sub-cent price levels present?
    subcent = (ob.price_c * 10 % 10 != 0).mean()
    print(f"fraction of book levels at sub-cent prices: {subcent:.5f}")
    # ask on side s at p == bid on other side at 100-p
    ob["ask_side"] = np.where(ob.bid_side == "yes", "no", "yes")
    ob["ask_p"] = 100.0 - ob.price_c
    asks = ob[(ob.ask_p >= 1.5) & (ob.ask_p <= 20.5)].copy()
    asks["p_c"] = asks.ask_p.round().astype(int)
    for tag, sub in (("all", asks),
                     ("active", asks[(asks.tau > 0) & (asks.tau <= 55)])):
        grp = sub.groupby(["t", "ticker", "ask_side", "p_c"]).sz.sum() \
                 .reset_index()
        med = grp.groupby("p_c").agg(sz=("sz", "median"), n=("sz", "size"),
                                     mean=("sz", "mean")).reset_index()
        fn = ("kxbtcd_depth_levels.csv" if tag == "all"
              else "kxbtcd_depth_levels_active.csv")
        med[["p_c", "sz"]].to_csv(os.path.join(SCRATCH, fn), index=False)
        print(f"displayed contracts per ask cent level [{tag}] (median "
              "across snapshot x strike x side):")
        print(med.to_string(index=False))
        med["sample"] = tag
        med.to_csv(os.path.join(SCRATCH, f"kxbtcd_depth_{tag}_full.csv"),
                   index=False)

    # undercut frequency in the ACTIVE hour: per (ticker, ask_side), how
    # often does the best ask in the 2-20c zone move DOWN between consecutive
    # snapshots (someone improving/undercutting), vs up/unchanged; split by
    # tick regime (<10c: 0.1c ticks; >=10c: 1c ticks) and move size.
    act = asks[(asks.tau > 0) & (asks.tau <= 55)]
    best = act.groupby(["t", "ticker", "ask_side"]).ask_p.min().reset_index()
    best = best.sort_values("t")
    recs = []
    for (tk, s), g in best.groupby(["ticker", "ask_side"]):
        d = g.ask_p.diff().dropna()
        prev = g.ask_p.shift(1).dropna()
        for dv, pv in zip(d.values, prev.values):
            recs.append((pv, dv))
    mv = pd.DataFrame(recs, columns=["prev_p", "d"])
    for tag, sub in (("<10c (0.1c ticks)", mv[mv.prev_p < 9.55]),
                     (">=10c (1c ticks)", mv[mv.prev_p >= 9.55]),
                     ("all 2-20c", mv)):
        if not len(sub):
            continue
        down = sub[sub.d < -1e-9]
        subcent_down = (down.d > -0.95).mean() if len(down) else np.nan
        print(f"best-ask transitions [{tag}]: n={len(sub)} "
              f"down-frac={(sub.d < -1e-9).mean():.3f} "
              f"up-frac={(sub.d > 1e-9).mean():.3f} "
              f"median down-move={down.d.median() if len(down) else np.nan:.2f}c "
              f"frac of down-moves <1c={subcent_down:.3f}")
    return ob


# ---------------- final sectioned report ----------------
def report():
    """Assemble reports/kxbtcd_flb.csv with sections mirroring
    reports/kalshi_flb.csv: fill_vs_quote, policy_sim, displayed_depth."""
    import pandas as pd
    fw = pd.read_csv(os.path.join(SCRATCH, "kxbtcd_fw_ev.csv"))
    q = pd.read_csv(os.path.join(SCRATCH, "kxbtcd_quote_ev.csv"))
    m = fw.merge(q.rename(columns={"n_obs": "n_q", "n_mkts": "n_mkts_q"}),
                 on=["band", "p_c"], how="left")
    m["adv_sel_pp"] = 100 * (m.win_fw - m.win_q)
    m = m.rename(columns={"win_q": "win_quote"})
    m.insert(0, "section", "fill_vs_quote")
    sim = pd.read_csv(os.path.join(SCRATCH, "kxbtcd_policy_sim.csv"))
    sim.insert(0, "section", "policy_sim")
    dparts = []
    for tag in ("all", "active"):
        fn = os.path.join(SCRATCH, f"kxbtcd_depth_{tag}_full.csv")
        if os.path.exists(fn):
            dparts.append(pd.read_csv(fn))
    dep = pd.concat(dparts, ignore_index=True) if dparts else pd.DataFrame()
    if len(dep):
        dep = dep.rename(columns={"sz": "depth_median", "n": "n_snapshots",
                                  "mean": "depth_mean"})
        dep.insert(0, "section", "displayed_depth")
    out = pd.concat([m, sim, dep], ignore_index=True)
    out.to_csv("reports/kxbtcd_flb.csv", index=False)
    print(f"wrote reports/kxbtcd_flb.csv: "
          f"{m.shape[0]} fill_vs_quote + {sim.shape[0]} policy_sim + "
          f"{len(dep)} displayed_depth rows")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "markets":
        dl_markets()
    elif cmd == "sample":
        ev, mk = sample_events()
        print(len(ev), "events,", len(mk), "traded strikes")
    elif cmd == "tapes":
        dl_tapes()
    elif cmd == "candles":
        dl_candles()
    elif cmd == "analyze":
        analyze()
    elif cmd == "sim":
        simulate()
    elif cmd == "depth":
        depth()
    else:
        print(__doc__)

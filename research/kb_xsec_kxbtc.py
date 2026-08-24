#!/usr/bin/env python
"""kb-xsec : the venue-GUARANTEED cross-series identity  KXBTC[A,B] == KXBTCD(A) - KXBTCD(B).

Both series settle on the identical BRTI 60-second print (proved by the k-ladders study
on all 1,593 shared expiries, exact float equality).  So a range bucket and the pair of
ladder digitals that bracket it are the same claim, with no basis, timing or
settlement-source risk.  This is the cleanest no-arb test on the venue.

The k-ladders corpus has KXBTCD candles but its KXBTC candle stage has not run, so this
module pulls a small PRE-REGISTERED sample of KXBTC bucket candles itself:

    sample = every k-th event (deterministic stride) among the KXBTCD events that are
             already complete on disk, restricted to buckets with volume > 0.

Read-only signed GETs via research/kalshi_client.py (no non-GET code path).
1 worker, >=0.50 s spacing, neighbour heartbeats checked every 25 requests.
"""
import os, sys, time, json, math, gzip
import numpy as np, pandas as pd

sys.path.insert(0, "/home/user/quant/research")
from kalshi_client import KalshiClient

ROOT = "/home/user/quant"
CORP = f"{ROOT}/data/kalshi_corpus"
SCRATCH = os.environ.get("KB_SCRATCH",
    "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad/kb_xsec")
RAW = f"{SCRATCH}/kxbtc_candles"
os.makedirs(RAW, exist_ok=True)
SPACING = 0.50
N_EVENTS = 60


def heartbeats_ok():
    ok = True
    for p in (f"{ROOT}/data/recorder2/recorder2.log",
              f"{ROOT}/data/kalshi-fine/kalshi_fine.log"):
        try:
            age = time.time() - os.path.getmtime(p)
            if age > 300:
                print(f"  [politeness] {os.path.basename(p)} heartbeat {age:.0f}s stale")
                ok = False
        except Exception:
            pass
    return ok


def pick_events():
    c = pd.read_parquet(f"{SCRATCH}/curves.parquet", columns=["event_id", "close_ts"])
    ev = sorted(c.event_id.unique())
    stride = max(1, len(ev) // N_EVENTS)
    return ev[::stride][:N_EVENTS]


def fetch():
    lm = pd.read_parquet(f"{CORP}/ladders_markets.parquet")
    evs = pick_events()
    keys = (lm[(lm.series == "KXBTCD") & (lm.event_id.isin(evs))]
            .groupby("event_id").expiry_key.first())
    want = lm[(lm.series == "KXBTC") & (lm.expiry_key.isin(set(keys.values)))
              & (lm.volume > 0) & (lm.strike_type == "between")].copy()
    print(f"{len(evs)} events -> {len(want)} traded KXBTC buckets to fetch")
    c = KalshiClient()
    n = 0; got = 0
    for r in want.itertuples():
        out = f"{RAW}/{r.ticker}.json.gz"
        if os.path.exists(out):
            got += 1
            continue
        start = int(r.close_ts) - 3720
        try:
            resp = c.get(f"/series/KXBTC/markets/{r.ticker}/candlesticks",
                         {"start_ts": start, "end_ts": int(r.close_ts),
                          "period_interval": 1})
        except Exception as e:
            print("  err", r.ticker, e); time.sleep(2.0); n += 1; continue
        with gzip.open(out + ".tmp", "wt") as f:
            json.dump(resp, f)
        os.replace(out + ".tmp", out)
        got += 1; n += 1
        time.sleep(SPACING)
        if n % 25 == 0:
            print(f"  {got}/{len(want)}")
            if not heartbeats_ok():
                time.sleep(10.0)
    print(f"fetched/present: {got}/{len(want)}")


def normalize():
    lm = pd.read_parquet(f"{CORP}/ladders_markets.parquet")
    meta = lm[lm.series == "KXBTC"].set_index("ticker")
    rows = []
    import glob
    for fp in glob.glob(f"{RAW}/*.json.gz"):
        tk = os.path.basename(fp)[:-8]
        try:
            with gzip.open(fp, "rt") as f:
                d = json.load(f)
        except Exception:
            continue
        cs = d.get("candlesticks") or []
        if tk not in meta.index:
            continue
        m = meta.loc[tk]
        for k in cs:
            # TRAP: the candlestick endpoint returns `close_dollars` (a string), not
            # `close`.  A .get("close") silently yields None on every bar.
            yb = (k.get("yes_bid") or {}).get("close_dollars")
            ya = (k.get("yes_ask") or {}).get("close_dollars")
            rows.append((tk, m.event_id, m.expiry_key, m.floor_strike, m.cap_strike,
                         int(m.close_ts), int(k["end_period_ts"]),
                         np.nan if yb is None else float(yb) * 100.0,
                         np.nan if ya is None else float(ya) * 100.0,
                         float(k.get("volume_fp") or 0)))
    b = pd.DataFrame(rows, columns=["ticker", "event_id", "expiry_key", "A", "B",
                                    "close_ts", "end_ts", "bkt_bid_c", "bkt_ask_c", "vol"])
    b.to_parquet(f"{SCRATCH}/kxbtc_buckets.parquet", index=False)
    print(f"KXBTC bucket candles: {len(b):,} rows / {b.ticker.nunique()} buckets / "
          f"{b.event_id.nunique()} events")
    return b


def fee_c(p):
    p = np.asarray(p, float) / 100.0
    return 7.0 * p * (1.0 - p)


def analyze():
    b = pd.read_parquet(f"{SCRATCH}/kxbtc_buckets.parquet")
    c = pd.read_parquet(f"{SCRATCH}/curves.parquet")
    lm = pd.read_parquet(f"{CORP}/ladders_markets.parquet")
    key = lm[lm.series == "KXBTCD"].groupby("event_id").expiry_key.first().reset_index()
    c = c.merge(key, on="event_id", how="left")
    L = c[["expiry_key", "minute_ts", "strike", "yes_bid_c", "yes_ask_c",
           "stale_s", "settle", "close_ts"]].copy()
    b = b.rename(columns={"end_ts": "minute_ts"})
    # forward-fill the (sparse, event-driven) bucket bars onto the same minute grid
    grids = []
    for tk, g in b.groupby("ticker", sort=False):
        ct = int(g.close_ts.iloc[0])
        grid = pd.DataFrame({"minute_ts": np.arange(ct - 3720, ct + 1, 60, dtype=np.int64)})
        grid["ticker"] = tk
        gg = g.sort_values("minute_ts")
        r = pd.merge_asof(grid.sort_values("minute_ts"),
                          gg[["minute_ts", "bkt_bid_c", "bkt_ask_c", "vol"]],
                          on="minute_ts", direction="backward")
        r["stale_bkt"] = r.minute_ts - pd.merge_asof(
            grid.sort_values("minute_ts"), gg[["minute_ts"]].assign(bts=gg.minute_ts),
            on="minute_ts", direction="backward")["bts"].values
        for col in ("event_id", "expiry_key", "A", "B", "close_ts"):
            r[col] = g[col].iloc[0]
        grids.append(r[r.bkt_bid_c.notna()])
    b = pd.concat(grids, ignore_index=True)
    # KXBTC floor_strike is the KXBTCD strike + $0.01 (grid offset), cap_strike matches
    b["A"] = (b.A - 0.01).round(2)
    m = b.merge(L.rename(columns={"strike": "A", "yes_bid_c": "bidA", "yes_ask_c": "askA",
                                  "stale_s": "staleA"}).drop(columns=["close_ts"]),
                on=["expiry_key", "minute_ts", "A"], how="inner")
    m = m.merge(L.rename(columns={"strike": "B", "yes_bid_c": "bidB", "yes_ask_c": "askB",
                                  "stale_s": "staleB"}).drop(columns=["close_ts", "settle"]),
                on=["expiry_key", "minute_ts", "B"], how="inner")
    m = m[m.bkt_bid_c.notna() & m.bkt_ask_c.notna()]
    print(f"joined bucket-minutes with BOTH ladder legs quoted: {len(m):,} "
          f"({m.ticker.nunique()} buckets, {m.event_id.nunique()} events)")
    # identity check on settled outcomes
    X = m.settle
    ident = ((X > m.A) & (X <= m.B)).astype(int) - ((X > m.A).astype(int) - (X > m.B).astype(int))
    print(f"payoff identity bucket == D(A)-D(B): violations {int((ident != 0).sum())} / {len(m)}")

    # tradeable legs (a missing quote is bid=0 / ask=100)
    m["ok_cheap"] = (m.bkt_ask_c < 100) & (m.bidA > 0) & (m.askB < 100)
    m["ok_rich"] = (m.bkt_bid_c > 0) & (m.askA < 100) & (m.bidB > 0)
    # bucket cheap: buy bucket, sell D(A), buy D(B)  -> payoff exactly 0
    m["net_cheap"] = (m.bidA - m.bkt_ask_c - m.askB) \
        - fee_c(m.bkt_ask_c) - fee_c(m.bidA) - fee_c(m.askB)
    # bucket rich: sell bucket, buy D(A), sell D(B)
    m["net_rich"] = (m.bkt_bid_c - m.askA + m.bidB) \
        - fee_c(m.bkt_bid_c) - fee_c(m.askA) - fee_c(m.bidB)
    m["gross_cheap"] = m.bidA - m.bkt_ask_c - m.askB
    m["gross_rich"] = m.bkt_bid_c - m.askA + m.bidB
    fresh = m[(m.staleA <= 120) & (m.staleB <= 120)]
    for nm, g in (("all", m), ("fresh<=120s", fresh)):
        ch = g[g.ok_cheap]; ri = g[g.ok_rich]
        print(f"[{nm}] n={len(g):,}")
        print(f"   bucket-cheap : gross>0 {(ch.gross_cheap>0).mean():.4%} "
              f"net>0 {(ch.net_cheap>0).sum()} maxnet {ch.net_cheap.max():.2f}c")
        print(f"   bucket-rich  : gross>0 {(ri.gross_rich>0).mean():.4%} "
              f"net>0 {(ri.net_rich>0).sum()} maxnet {ri.net_rich.max():.2f}c")
    # magnitude of the mispricing at mid
    m["bkt_mid"] = (m.bkt_bid_c + m.bkt_ask_c) / 2
    m["rep_mid"] = (m.bidA + m.askA) / 2 - (m.bidB + m.askB) / 2
    two = m[(m.bkt_bid_c > 0) & (m.bkt_ask_c < 100) & (m.bidA > 0) & (m.askA < 100)
            & (m.bidB > 0) & (m.askB < 100) & (m.staleA <= 120) & (m.staleB <= 120)]
    d = two.bkt_mid - two.rep_mid
    print(f"\ntwo-sided everywhere: n={len(two):,}  bucket_mid - replication_mid: "
          f"mean {d.mean():+.2f}c  sd {d.std():.2f}c  |d|>2c {float((d.abs()>2).mean()):.2%}")
    m.to_parquet(f"{SCRATCH}/kxbtc_join.parquet", index=False)
    return m


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "all"
    if cmd in ("fetch", "all"):
        fetch()
    if cmd in ("normalize", "all"):
        normalize()
    if cmd in ("analyze", "all"):
        analyze()

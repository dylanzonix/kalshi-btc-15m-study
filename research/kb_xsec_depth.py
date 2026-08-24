#!/usr/bin/env python
"""kb-xsec : resting depth on BOTH legs of the KXBTC15M <-> KXBTCD cross-market trade.

Reads (read-only) the two live book recorders owned by other studies:
  data/kalshi-fine/*/book_*.jsonl.gz     full KXBTC15M books, 5-10 s
  data/recorder2/*/kalshi_hourly_*.jsonl.gz  full 188-strike KXBTCD books
Kalshi book semantics: `yes_dollars` = resting YES bids, `no_dollars` = resting NO bids.
best yes ask = 100c - best no bid price, with that no bid's size.
"""
import gzip, json, glob, os, sys, math
import numpy as np, pandas as pd

ROOT = "/home/user/quant"
SCRATCH = os.environ.get("KB_SCRATCH",
    "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad/kb_xsec")


def top(levels):
    """levels = [[price_str_dollars, size_str], ...] -> (best_price_c, size, total_size)"""
    if not levels:
        return np.nan, 0.0, 0.0
    best_p, best_s = -1.0, 0.0
    tot = 0.0
    for p, s in levels:
        p = float(p) * 100.0; s = float(s)
        tot += s
        if p > best_p:
            best_p, best_s = p, s
    return best_p, best_s, tot


def parse_books(paths, series):
    rows = []
    for fp in paths:
        try:
            with gzip.open(fp, "rt") as f:
                for line in f:
                    try:
                        d = json.loads(line)
                    except Exception:
                        continue
                    if d.get("kind") != "ob":
                        continue
                    tk = d.get("ticker", "")
                    if not tk.startswith(series):
                        continue
                    ob = (d.get("d") or {}).get("orderbook_fp") or {}
                    yb, ybs, ybt = top(ob.get("yes_dollars") or [])
                    nb, nbs, nbt = top(ob.get("no_dollars") or [])
                    # Kalshi semantics: an empty side means NO resting order there.
                    # bid absent -> 0c (nothing to sell into); ask absent -> 100c.
                    yb = yb if yb == yb else 0.0
                    ya = (100.0 - nb) if nb == nb else 100.0
                    rows.append((d["t"] / 1000.0, tk, yb, ybs, ybt, ya, nbs, nbt))
        except Exception as e:
            print("skip", fp, e, file=sys.stderr)
    return pd.DataFrame(rows, columns=["ts", "ticker", "yes_bid_c", "bid_sz", "bid_tot",
                                       "yes_ask_c", "ask_sz", "ask_tot"])


def main():
    f15 = sorted(glob.glob(f"{ROOT}/data/kalshi-fine/2026-*/book_*.jsonl.gz"))
    d15 = parse_books(f15, "KXBTC15M")
    d15["close_ts"] = d15.ticker.map(lambda t: np.nan)
    print(f"KXBTC15M book snapshots: {len(d15):,} over {d15.ticker.nunique()} markets")

    mk = pd.read_parquet(f"{ROOT}/data/kalshi_corpus/markets.parquet",
                         columns=["ticker", "close_ts"])
    d15 = d15.drop(columns=["close_ts"]).merge(mk, on="ticker", how="left")
    # live markets not yet in the settled corpus: derive close from the ticker
    def tk_close(t):
        try:
            import datetime as dt, zoneinfo
            body = t.split("-")[1]                      # 26AUG232215
            d = dt.datetime.strptime(body[:9], "%y%b%d").replace(
                hour=int(body[9:11]), minute=int(body[11:13]),
                tzinfo=zoneinfo.ZoneInfo("US/Eastern"))
            return d.timestamp()
        except Exception:
            return np.nan
    miss = d15.close_ts.isna()
    d15.loc[miss, "close_ts"] = d15.loc[miss, "ticker"].map(tk_close)
    d15["tte"] = d15.close_ts - d15.ts
    d15 = d15[(d15.tte > 0) & (d15.tte <= 900)]
    d15["mid"] = (d15.yes_bid_c + d15.yes_ask_c) / 2

    fh = sorted(glob.glob(f"{ROOT}/data/recorder2/2026-*/kalshi_hourly_*.jsonl.gz"))
    dh = parse_books(fh, "KXBTCD")
    print(f"KXBTCD book snapshots: {len(dh):,} over {dh.ticker.nunique()} strikes")
    dh["event"] = dh.ticker.str.rsplit("-", n=1).str[0]
    lm = pd.read_parquet(f"{ROOT}/data/kalshi_corpus/ladders_markets.parquet",
                         columns=["ticker", "close_ts", "strike"])
    dh = dh.merge(lm, on="ticker", how="left")
    def ev_close(t):
        try:
            import datetime as dt, zoneinfo
            body = t.split("-")[1]                      # 26AUG2323
            d = dt.datetime.strptime(body[:7], "%y%b%d").replace(
                hour=int(body[7:9]), tzinfo=zoneinfo.ZoneInfo("US/Eastern"))
            return (d + dt.timedelta(hours=1)).timestamp() if False else d.timestamp()
        except Exception:
            return np.nan
    miss = dh.close_ts.isna()
    dh.loc[miss, "close_ts"] = dh.loc[miss, "ticker"].map(ev_close)
    dh["tte"] = dh.close_ts - dh.ts
    dh = dh[(dh.tte > 0) & (dh.tte <= 3600)]
    dh["mid"] = (dh.yes_bid_c + dh.yes_ask_c) / 2
    dh["two_sided"] = (dh.yes_bid_c > 0) & (dh.yes_ask_c < 100)

    rows = []
    for nm, d, tsel in (("KXBTC15M", d15, d15.tte <= 900),
                        ("KXBTCD", dh[dh.two_sided], dh[dh.two_sided].tte <= 900)):
        g = d[tsel]
        if not len(g):
            continue
        g = g[(g.yes_bid_c > 0) & (g.yes_ask_c < 100)]
        pb = pd.cut(g.mid, [0, 10, 25, 45, 55, 75, 90, 100],
                    labels=["<10", "10-25", "25-45", "45-55", "55-75", "75-90", ">90"])
        for lab, gg in g.groupby(pb, observed=True):
            rows.append(dict(inst=nm, price=str(lab), n=len(gg),
                             bid_sz_p25=gg.bid_sz.quantile(.25),
                             bid_sz_med=gg.bid_sz.median(),
                             bid_sz_p75=gg.bid_sz.quantile(.75),
                             ask_sz_med=gg.ask_sz.median(),
                             min_side_med=np.minimum(gg.bid_sz, gg.ask_sz).median()))
    r = pd.DataFrame(rows)
    print("\n=== top-of-book resting size (contracts), last 15 min of life ===")
    print(r.to_string(index=False))
    r.to_csv(f"{SCRATCH}/depth.csv", index=False)
    d15.to_parquet(f"{SCRATCH}/book15.parquet", index=False)
    dh.to_parquet(f"{SCRATCH}/bookD.parquet", index=False)

    # joint capacity: at a given instant, min(top-of-book on both legs)
    print("\ncoverage: 15m", pd.to_datetime(d15.ts.min(), unit="s"), "->",
          pd.to_datetime(d15.ts.max(), unit="s"),
          "| KXBTCD", pd.to_datetime(dh.ts.min(), unit="s"), "->",
          pd.to_datetime(dh.ts.max(), unit="s"))
    return d15, dh


if __name__ == "__main__":
    main()

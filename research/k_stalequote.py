#!/usr/bin/env python3
"""k-stalequote study: seconds-scale stale-quote / index-lead test on KXBTC15M.

Does Kalshi's quoted book lag the live BTC index (Bybit perp proxy) enough,
for long enough, to be picked off net of the 7% taker fee?

Reads (all read-only):
  data/kalshi-fine/<day>/book_*.jsonl.gz   5s/10s full-book snapshots (active mkt)
  scratchpad btc_1s_0823.parquet           1s Bybit BTC bars (built from public archive)
  data/kalshi_corpus/markets.parquet       settlement records (result, strike, close_ts)

Outputs: reports/k_stalequote.csv, findings via stdout.
No orders, no non-GET, no writes outside own files.
"""
import gzip, zlib, json, glob, os, sys
import numpy as np, pandas as pd

SCR = "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad"
ROOT = "/home/user/quant"


def read_multigzip(fn):
    data = open(fn, "rb").read()
    d = zlib.decompressobj(47)
    out = bytearray()
    while True:
        out += d.decompress(data)
        if not d.unused_data:
            break
        data = d.unused_data
        d = zlib.decompressobj(47)
    return out.decode().splitlines()


def parse_books(files):
    rows = []
    for fn in files:
        for line in read_multigzip(fn):
            if not line:
                continue
            r = json.loads(line)
            if r.get("role") != "active":
                continue
            ob = r["d"].get("orderbook_fp")
            if not ob:
                continue
            yes = ob.get("yes_dollars") or []
            no = ob.get("no_dollars") or []
            if not yes or not no:
                continue
            # prices in dollars; convert to cents. best bid = max price on each side.
            yb = max(float(p) for p, _ in yes) * 100.0
            nb = max(float(p) for p, _ in no) * 100.0
            # depth at best
            yb_sz = sum(float(s) for p, s in yes if abs(float(p) * 100 - yb) < 1e-6)
            nb_sz = sum(float(s) for p, s in no if abs(float(p) * 100 - nb) < 1e-6)
            yes_bid = yb
            yes_ask = 100.0 - nb
            rows.append((r["t"] / 1000.0, r["ticker"], yes_bid, yes_ask, yb_sz, nb_sz))
    df = pd.DataFrame(rows, columns=["ts", "ticker", "yes_bid", "yes_ask", "yes_bid_sz", "yes_ask_sz"])
    df = df.sort_values("ts").reset_index(drop=True)
    return df


def main():
    files = sorted(glob.glob(f"{ROOT}/data/kalshi-fine/2026-08-23/book_20260823_*.jsonl.gz"))
    # keep hours >=08 (recorder started 08:04); all present are >=08
    print(f"[parse] {len(files)} book files", file=sys.stderr)
    bk = parse_books(files)
    print(f"[parse] {len(bk)} active snapshots, {bk.ticker.nunique()} markets", file=sys.stderr)
    bk.to_parquet(f"{SCR}/kstale_books.parquet")

    # BTC 1s
    btc = pd.read_parquet(f"{SCR}/btc_1s_0823.parquet")
    btc = btc[["sec", "close_ff", "close"]].rename(columns={"close": "btc_real"})
    btc = btc.set_index("sec")

    # markets: settlement + strike + close_ts
    mk = pd.read_parquet(f"{ROOT}/data/kalshi_corpus/markets.parquet",
                         columns=["ticker", "strike", "result", "close_ts", "open_ts", "expiration_value"])
    mk = mk.set_index("ticker")

    bk = bk[bk.ticker.isin(mk.index)].copy()
    bk["close_ts"] = mk.loc[bk.ticker, "close_ts"].values
    bk["open_ts"] = mk.loc[bk.ticker, "open_ts"].values
    bk["strike"] = mk.loc[bk.ticker, "strike"].values
    bk["result"] = mk.loc[bk.ticker, "result"].values
    bk["tte"] = bk["close_ts"] - bk["ts"]
    bk["win_yes"] = (bk["result"] == "yes").astype(int)

    # attach BTC prices at t and lagged
    sec = np.floor(bk["ts"]).astype("int64").values
    def px_at(offset):
        idx = sec - offset
        return btc["close_ff"].reindex(idx).values
    bk["btc"] = px_at(0)
    for w in (5, 10, 30, 60):
        bk[f"btc_lag{w}"] = px_at(w)
        bk[f"r{w}"] = np.log(bk["btc"] / bk[f"btc_lag{w}"])
    # future BTC / future kalshi handled later
    bk.to_parquet(f"{SCR}/kstale_merged.parquet")
    print(bk[["tte", "yes_bid", "yes_ask", "btc", "r10", "strike", "win_yes"]].describe(), file=sys.stderr)
    print("SAVED", f"{SCR}/kstale_merged.parquet", file=sys.stderr)
    print(f"markets={bk.ticker.nunique()} snaps={len(bk)}", file=sys.stderr)


if __name__ == "__main__":
    main()

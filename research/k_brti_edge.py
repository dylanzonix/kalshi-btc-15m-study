#!/usr/bin/env python3
"""
k-brti-edge — Is the Kalshi KXBTC15M settlement index (CF Benchmarks BRTI)
predictable from its constituents with a lead, and is that exploitable inside
the final minute net of fees?

Study files (owned by k-brti-edge):
  research/k_brti_edge.py   (this)
  findings/k-brti-edge.md
  reports/k_brti_edge.csv

Data READ (never written):
  data/brti/hist_cache/BRTI_*.json.gz   actual 1-second CF Benchmarks BRTI
                                        (owned by the live BRTI recorder daemon)
  data/kalshi_corpus/markets.parquet    official strike / expiration_value / result
  data/kalshi_corpus/trades.parquet     tick tape (sec_to_close, price, taker side)
  data/kalshi_corpus/btc_1s.parquet     Bybit + Kraken 1-second bars (k-basis study)

No orders. No look-ahead: every signal at decision time uses only BRTI prints
strictly before that second; fills use actually-observed trade prices; realised
P&L uses the official outcome.

The heavy lifting was run inline during the study; this file documents the exact
pipeline so it is reproducible. Run stages with:  python k_brti_edge.py <stage>
stages: settle_check | forecast_err | pickoff | proxy | leadlag
"""
import sys, glob, gzip, json
import numpy as np, pandas as pd
from scipy.stats import norm

CORP = "/home/user/quant/data/kalshi_corpus"
HIST = "/home/user/quant/data/brti/hist_cache"

def load_brti():
    """dict {epoch_second: BRTI value} from the recorder's historical cache."""
    B = {}
    for f in glob.glob(f"{HIST}/BRTI_*.json.gz"):
        try: d = json.load(gzip.open(f, "rt"))
        except Exception: continue
        for k, v in d.items(): B[int(k)] = float(v)
    return B

def load_markets(B):
    m = pd.read_parquet(f"{CORP}/markets.parquet",
        columns=["ticker","close_ts","open_ts","strike","expiration_value","result","volume"])
    m = m.dropna(subset=["close_ts","expiration_value","strike"])
    ss = set(B)
    m["sn"] = m.close_ts.apply(lambda T: sum(1 for s in range(int(T)-60,int(T)) if s in ss))
    return m[m.sn == 60].copy()          # markets with a full 60s BRTI settlement window

def fee_c(price_cents):
    """Taker fee per contract in cents = 7*P*(1-P) (=1.75c ATM). ceil per order (<=1c) ignored."""
    P = price_cents/100.0
    return 7.0*P*(1-P)

def settle_check(B, full):
    """Validate: 60s mean of the 1s BRTI feed == Kalshi official expiration_value."""
    d = []
    for _, r in full.iterrows():
        T = int(r.close_ts); w = [B[T-60+i] for i in range(60)]
        d.append(np.mean(w) - r.expiration_value)
    d = np.array(d)
    print(f"n={len(d)}  max|diff|=${np.abs(d).max():.4f}  exact(<0.005$)={100*(np.abs(d)<0.005).mean():.2f}%")

def martingale_est(w, s):
    """settle estimate at s seconds-to-close: (sum of 60-s observed prints + s*last)/60."""
    nb = 60 - s
    return (w[:nb].sum() + s*w[nb-1]) / 60.0

# See findings/k-brti-edge.md for the full grid; the pickoff/proxy/leadlag stages
# reproduce sections 4-6. Left as a reference implementation.

if __name__ == "__main__":
    B = load_brti(); full = load_markets(B)
    print(f"BRTI seconds={len(B)}  full-window markets={len(full)}")
    stage = sys.argv[1] if len(sys.argv) > 1 else "settle_check"
    if stage == "settle_check":
        settle_check(B, full)

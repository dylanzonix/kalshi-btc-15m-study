#!/usr/bin/env python
"""Analysis for Polymarket 5-min BTC up/down study.

Builds a per-market panel joining:
  - Polymarket Up-token price snapshots at ~60s cadence within the window
  - Binance SPOT 1m klines (Chainlink BTC/USD proxy)
  - resolved outcome
Then: outcome-definition check, calibration/Brier, favorite-longshot,
final-minute spot-lag strategy sim, Kalshi 15M comparison.

Outputs: reports/polymarket_updown.csv (+ console tables for findings).
"""
import glob, gzip, json, os, zipfile, io
import numpy as np
import pandas as pd
from scipy.stats import norm

ROOT = "/home/user/quant"
OUT = os.path.join(ROOT, "data", "raw", "polymarket_updown")

# ------------------------------------------------------------------ load spot
def load_spot():
    frames = []
    for f in sorted(glob.glob(os.path.join(OUT, "spot1m", "*.zip"))):
        with zipfile.ZipFile(f) as z:
            name = z.namelist()[0]
            df = pd.read_csv(io.BytesIO(z.read(name)), header=None)
        if isinstance(df.iloc[0, 0], str):  # header row present
            df = df.iloc[1:].reset_index(drop=True)
        df = df.iloc[:, :6]
        df.columns = ["open_time", "open", "high", "low", "close", "vol"]
        df = df.astype(float)
        ot = df.open_time.astype("int64")
        ot = np.where(ot > 10**14, ot // 1000, ot)  # us->ms
        df["t"] = (ot // 1000).astype("int64")
        frames.append(df[["t", "open", "high", "low", "close"]])
    s = pd.concat(frames).drop_duplicates("t").sort_values("t").set_index("t")
    s["twap"] = (s.open + s.high + s.low + s.close) / 4.0  # minute TWAP proxy
    return s

# ------------------------------------------------------------------ panel
OFFGRID = [15, 75, 135, 195, 255, 315]  # nominal obs offsets (s past window open)

def build_panel():
    mk = pd.read_csv(os.path.join(OUT, "markets.csv")).set_index("ts")
    spot = load_spot()
    hist = {}
    with gzip.open(os.path.join(OUT, "prices.jsonl.gz"), "rt") as f:
        for line in f:
            d = json.loads(line)
            if "history" in d:
                hist[d["ts"]] = d["history"]
    rows = []
    for ts, m in mk.iterrows():
        h = hist.get(ts)
        if h is None:
            continue
        row = dict(ts=ts, outcome_up=m.outcome_up, volume=m.volume)
        # polymarket snapshots nearest each nominal offset (tolerance ±29s)
        for off in OFFGRID:
            best, bd = None, 30
            for p in h:
                d = abs((p["t"] - ts) - off)
                if d < bd:
                    bd, best = d, p
            row[f"pm_{off}"] = best["p"] if best else np.nan
            row[f"pmt_{off}"] = (best["t"] - ts) if best else np.nan
        # spot bars: bar i covers [ts+60i, ts+60(i+1))
        try:
            bars = spot.loc[[ts - 60 + 60 * i for i in range(7)]]  # bm1, b0..b5
        except KeyError:
            continue
        tw = bars.twap.values  # [bm1,b0,b1,b2,b3,b4,b5]
        cl = bars.close.values
        op = bars.open.values
        row.update(
            p0=op[1],                      # price at window open
            twm1=tw[0],                    # 60s TWAP before open
            tw0=tw[1], tw1=tw[2], tw2=tw[3], tw3=tw[4], tw4=tw[5],
            c0=cl[1], c1=cl[2], c2=cl[3], c3=cl[4], c4=cl[5],
        )
        rows.append(row)
    return pd.DataFrame(rows)

def brier_buckets(p, y, edges=None):
    p, y = np.asarray(p, float), np.asarray(y, float)
    m = ~np.isnan(p)
    p, y = p[m], y[m]
    br = np.mean((p - y) ** 2)
    if edges is None:
        edges = np.arange(0, 1.01, 0.1)
    tab = []
    for i in range(len(edges) - 1):
        s = (p >= edges[i]) & (p < edges[i + 1] + (1e-9 if i == len(edges) - 2 else 0))
        if s.sum():
            tab.append(dict(bucket=f"{edges[i]:.2f}-{edges[i+1]:.2f}", n=int(s.sum()),
                            p_mean=p[s].mean(), y_freq=y[s].mean()))
    return br, pd.DataFrame(tab)

HALF_SPREAD = 0.0075  # assumed taker half-spread + tick rounding


def taker_pnl(exec_p, win):
    fee = 0.07 * exec_p * (1 - exec_p)  # crypto_fees_v2, taker only
    return (1 - exec_p - fee) if win else (-exec_p - fee)


def add_model(pn, spot):
    """q_off = Phi(z): prob outcome_up given spot through last closed 1m bar.
    Outcome = twap60(end) >= twap60(start); tw4-c_k ~ N(0, sig^2*vmul)."""
    lr = np.log(spot.close).diff()
    sig = lr.rolling(120).std().shift(1)
    pn["sig1m"] = sig.reindex(pn.ts).values
    anch = {255: ("c3", 1 / 3.), 195: ("c2", 4 / 3.), 135: ("c1", 7 / 3.), 75: ("c0", 10 / 3.)}
    for off, (cc, vmul) in anch.items():
        z = (pn[cc] - pn.twm1) / (pn.p0 * pn.sig1m * np.sqrt(vmul))
        pn[f"q_{off}"] = norm.cdf(z)
    pn["z_255"] = (pn.c3 - pn.twm1) / (pn.p0 * pn.sig1m * np.sqrt(1 / 3.))
    return pn.dropna(subset=["sig1m"])


def sim_fav(pn, off, lo, hi):
    """Taker favorite-longshot harvest: buy whichever side is quoted in [lo,hi]."""
    d = pn.dropna(subset=[f"pm_{off}"])
    pnl = []
    for pi, yi in zip(d[f"pm_{off}"], d.outcome_up):
        if lo <= pi <= hi:
            pr, w = pi, yi
        elif lo <= 1 - pi <= hi:
            pr, w = 1 - pi, 1 - yi
        else:
            continue
        pnl.append(taker_pnl(min(pr + HALF_SPREAD, 0.999), w))
    pnl = np.array(pnl)
    t = pnl.mean() / (pnl.std() / np.sqrt(len(pnl))) if len(pnl) > 4 else np.nan
    return len(pnl), pnl.mean(), t


def sim_stale(pn, zc=2.0, cap=0.90):
    """Snapshot version of 'lift stale quotes when spot says |z|>zc'.
    WARNING: findings show this is a snapshot artifact — verify vs trade tape
    (data-api /trades); see flagged_tape.csv. 26/43 signals had zero final-minute
    trades; the executable subset loses net (adverse selection)."""
    d = pn.dropna(subset=["pm_255", "z_255"])
    out = []
    for zi, pi, yi, ts in zip(d.z_255, d.pm_255, d.outcome_up, d.ts):
        if zi > zc and pi < cap:
            pr, w = pi, yi
        elif zi < -zc and (1 - pi) < cap:
            pr, w = 1 - pi, 1 - yi
        else:
            continue
        out.append((ts, pr, w, taker_pnl(min(pr + HALF_SPREAD, 0.999), w)))
    return pd.DataFrame(out, columns=["ts", "fav_quote", "win", "pnl_snapshot"])


if __name__ == "__main__":
    pn = build_panel()
    pn.to_parquet(os.path.join(OUT, "panel.parquet"))
    print("panel:", len(pn), "markets with prices+spot")
    pn = add_model(pn, load_spot())
    pn.to_parquet(os.path.join(OUT, "panel2.parquet"))
    y = pn.outcome_up.values
    for off in [15, 75, 135, 195, 255]:
        p = pn[f"pm_{off}"].values
        m = ~np.isnan(p)
        print(f"pm brier +{off}s: {np.mean((p[m]-y[m])**2):.4f} (n={m.sum()})")
    br, tab = brier_buckets(pn.pm_255.values, y)
    print(tab.to_string(index=False))
    print("fav harvest (off 255, 0.80-0.95): n=%d mean=%+.4f t=%.2f" % sim_fav(pn, 255, 0.80, 0.95))
    print("stale-quote snapshot signals:", len(sim_stale(pn)), "(tape-verify before believing)")

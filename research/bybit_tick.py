"""
Seconds-scale sharp-move dynamics on Bybit BTCUSDT tick data.

Hypothesis (partial unblock of Q10): after a sharp 10-second move (>4x trailing
10-min stdev of 10s returns, past-only), is there measurable continuation or
reversal at +5s..+300s that survives costs — and how much of the move is already
done by the time a non-colocated reactor could act?

Data: public.bybit.com/trading/BTCUSDT daily tick archives (12 days: 9 volatile,
3 calm controls). 1-second bars built from ticks (last price, volume, trade count,
max trade size, taker-buy share).

Measurement only — no parameter tuning. Event def fixed a priori:
  trigger: |r10(t)| > 4 * std(r10 over [t-600s, t-1s]), min 300 obs warmup,
  min 5-min separation, direction = sign(r10).
Forward returns measured from close(t) (idealized instant entry) and from
close(t+1s) (1s reaction latency), in the move's direction, gross and net
of 14bps (taker round trip) and 4bps (maker-ish) costs.
"""
import glob
import os

import duckdb
import numpy as np
import pandas as pd

ROOT = "/home/user/quant"
TICK_DIR = f"{ROOT}/data/bybit_ticks"
VOL_DAYS = ["2026-06-02", "2026-06-05", "2026-06-24", "2026-07-01", "2026-07-14",
            "2026-07-31", "2026-08-19", "2026-08-20", "2026-08-21"]
CALM_DAYS = ["2026-07-12", "2026-07-19", "2026-07-25"]
ALL_DAYS = sorted(VOL_DAYS + CALM_DAYS)

TRIG_MULT = 4.0
VOL_WIN = 600          # 10-min trailing window (seconds) for stdev of r10
MIN_OBS = 300
SEP = 300              # min 5-min separation between events
HORIZONS = [5, 15, 30, 60, 300]
COST_TAKER = 14.0      # bps round trip (5+2 per side)
COST_MAKER = 4.0       # bps round trip, optimistic maker-ish


def load_day_bars(day: str) -> pd.DataFrame:
    """1-second bars from the gzipped tick file."""
    path = f"{TICK_DIR}/BTCUSDT{day}.csv.gz"
    q = f"""
    SELECT CAST(floor(timestamp) AS BIGINT) AS sec,
           arg_max(price, timestamp) AS close,
           sum(size) AS vol,
           count(*) AS ntrades,
           max(size) AS max_trade,
           sum(CASE WHEN side='Buy' THEN size ELSE 0 END) AS buy_vol
    FROM read_csv_auto('{path}')
    GROUP BY sec ORDER BY sec
    """
    df = duckdb.sql(q).df()
    full = pd.DataFrame({"sec": np.arange(df.sec.min(), df.sec.max() + 1)})
    df = full.merge(df, on="sec", how="left")
    df["close"] = df["close"].ffill()
    for c in ["vol", "ntrades", "max_trade", "buy_vol"]:
        df[c] = df[c].fillna(0.0)
    df["day"] = day
    return df


def find_events(df: pd.DataFrame) -> pd.DataFrame:
    c = df["close"].values
    n = len(df)
    r10 = np.full(n, np.nan)
    r10[10:] = c[10:] / c[:-10] - 1.0
    s = pd.Series(r10)
    sd = s.rolling(VOL_WIN, min_periods=MIN_OBS).std().shift(1).values  # strictly past
    trig = (np.abs(r10) > TRIG_MULT * sd) & (sd > 0) & ~np.isnan(sd)
    idx = np.where(trig)[0]
    # enforce separation and room for forward window
    keep, last = [], -10**9
    for i in idx:
        if i - last >= SEP and i + 300 < n and i >= VOL_WIN + 10:
            keep.append(i)
            last = i
    rows = []
    vol_roll = pd.Series(df["vol"]).rolling(11).sum().values      # [t-10, t]
    ntr_roll = pd.Series(df["ntrades"]).rolling(11).sum().values
    mx_roll = pd.Series(df["max_trade"]).rolling(11).max().values
    buy_roll = pd.Series(df["buy_vol"]).rolling(11).sum().values
    for i in keep:
        d = np.sign(r10[i])
        p0 = c[i - 10]           # pre-move price
        pt = c[i]                # trigger price
        # peak within +60s in move direction
        seg = c[i:i + 61]
        peak = seg.max() if d > 0 else seg.min()
        total = d * (peak / p0 - 1.0)
        row = dict(day=df["day"].iloc[0], sec=int(df["sec"].iloc[i]), dir=int(d),
                   r10_bps=r10[i] * 1e4, sd_bps=sd[i] * 1e4,
                   zscore=abs(r10[i]) / sd[i],
                   win_vol=vol_roll[i], win_ntrades=ntr_roll[i],
                   win_maxtrade=mx_roll[i],
                   maxtrade_share=mx_roll[i] / vol_roll[i] if vol_roll[i] > 0 else np.nan,
                   buy_share=buy_roll[i] / vol_roll[i] if vol_roll[i] > 0 else np.nan,
                   total_move_bps=total * 1e4)
        # completion fractions vs peak-within-60s
        for k in [0, 1, 5, 15, 30]:
            frac = d * (c[i + k] / p0 - 1.0) / total if total > 0 else np.nan
            row[f"comp_{k}s"] = frac
        # forward returns in move direction, from t and from t+1 (1s latency)
        for h in HORIZONS:
            row[f"fwd{h}"] = d * (c[i + h] / pt - 1.0) * 1e4
            row[f"fwd{h}_lat1"] = d * (c[min(i + 1 + h, n - 1)] / c[i + 1] - 1.0) * 1e4
        rows.append(row)
    return pd.DataFrame(rows)


def tstat(x):
    x = np.asarray(x, float)
    x = x[~np.isnan(x)]
    if len(x) < 2:
        return np.nan
    return x.mean() / (x.std(ddof=1) / np.sqrt(len(x)))


def summarize(ev: pd.DataFrame, label: str) -> list[dict]:
    out = []
    for h in HORIZONS:
        for entry, col in [("instant", f"fwd{h}"), ("lat1s", f"fwd{h}_lat1")]:
            g = ev[col].mean()
            out.append(dict(group=label, horizon_s=h, entry=entry, n=len(ev),
                            gross_bps=round(g, 2),
                            net_taker_bps=round(g - COST_TAKER, 2),
                            net_maker_bps=round(g - COST_MAKER, 2),
                            t_gross=round(tstat(ev[col]), 2),
                            median_bps=round(ev[col].median(), 2)))
    return out


def main():
    all_ev = []
    for day in ALL_DAYS:
        bars = load_day_bars(day)
        ev = find_events(bars)
        print(f"{day}: {len(bars)} secs, {len(ev)} events")
        all_ev.append(ev)
    ev = pd.concat(all_ev, ignore_index=True)
    ev["regime"] = np.where(ev.day.isin(CALM_DAYS), "calm", "volatile")
    ev.to_csv(f"{ROOT}/reports/bybit_tick_events.csv", index=False)

    rows = []
    rows += summarize(ev, "pooled")
    rows += summarize(ev[ev.regime == "volatile"], "volatile_days")
    rows += summarize(ev[ev.regime == "calm"], "calm_days")
    rows += summarize(ev[ev.dir > 0], "up_moves")
    rows += summarize(ev[ev.dir < 0], "down_moves")
    # split-half by interleaved dates
    days_sorted = ALL_DAYS
    h1 = days_sorted[0::2]
    rows += summarize(ev[ev.day.isin(h1)], "half_A")
    rows += summarize(ev[~ev.day.isin(h1)], "half_B")
    # trade-size signature: median split on max-trade share of window volume
    med = ev["maxtrade_share"].median()
    rows += summarize(ev[ev.maxtrade_share >= med], "whale_print")
    rows += summarize(ev[ev.maxtrade_share < med], "burst_small_prints")
    summ = pd.DataFrame(rows)
    summ.to_csv(f"{ROOT}/reports/bybit_tick.csv", index=False)

    print("\n=== Event stats ===")
    print(ev.groupby("regime").agg(n=("dir", "size"),
                                   med_z=("zscore", "median"),
                                   med_r10=("r10_bps", lambda x: np.median(np.abs(x)))))
    print("\n=== Completion profile (median frac of peak-within-60s move) ===")
    comp = ev[[f"comp_{k}s" for k in [0, 1, 5, 15, 30]]].median()
    print(comp.round(3))
    print("mean:", ev[[f"comp_{k}s" for k in [0, 1, 5, 15, 30]]].mean().round(3).to_dict())
    print("\n=== Summary ===")
    print(summ.to_string(index=False))
    print("\nmax-trade-share median split at", round(med, 3))
    print("\nwindow stats by signature:")
    ev["sig"] = np.where(ev.maxtrade_share >= med, "whale", "burst")
    print(ev.groupby("sig").agg(n=("dir", "size"), ntr=("win_ntrades", "median"),
                                vol=("win_vol", "median"),
                                mx=("win_maxtrade", "median")))


if __name__ == "__main__":
    main()

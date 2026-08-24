"""Robustness pass for seasonality study.

1. Pooled hourly t-stats in the main run treat 5 highly correlated symbols as
   independent (n=3600). Here: average the 5 symbols' return within each
   calendar hour -> one obs per hour -> honest t over ~720 days.
2. Net-of-cost strategy math for the surviving buckets.
3. DOGE Thursday check: pooled DOW and per-symbol detail.
"""
import glob
import os

import numpy as np
import pandas as pd

RAW = os.path.join(os.path.dirname(__file__), "..", "data", "raw")
SYMS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "DOGEUSDT", "XRPUSDT"]
KCOLS = ["open_time", "open", "high", "low", "close", "volume", "close_time",
         "quote_volume", "count", "taker_buy_volume", "taker_buy_quote_volume", "ignore"]
SPLIT = pd.Timestamp("2025-09-01")
COST = 14.0


def load_hourly(sym):
    files = sorted(glob.glob(f"{RAW}/monthly/klines/{sym}/1m/*.zip")) + \
            sorted(glob.glob(f"{RAW}/daily/klines/{sym}/1m/*.zip"))
    parts = []
    for f in files:
        d = pd.read_csv(f)
        if "open_time" not in d.columns:
            d = pd.read_csv(f, header=None, names=KCOLS)
        parts.append(d[["open_time", "close"]])
    df = pd.concat(parts, ignore_index=True)
    df["ts"] = pd.to_datetime(df["open_time"].astype("int64"), unit="ms")
    df = df.drop_duplicates("ts").set_index("ts").sort_index()
    r = np.log(df["close"].astype(float)).diff()
    return r.groupby(pd.Grouper(freq="1h")).sum() * 1e4  # hourly ret, bps


H = pd.DataFrame({s: load_hourly(s) for s in SYMS})
H["avg"] = H.mean(axis=1)  # equal-weight basket hourly return


def t(x):
    x = x.dropna()
    return x.mean(), x.mean() / (x.std(ddof=1) / np.sqrt(len(x))), len(x)


print("=== cross-symbol-average hourly return by UTC hour (honest pooled t) ===")
print(f"{'hr':>3} {'full_bps':>9} {'t':>6} {'H1_bps':>8} {'t1':>6} {'H2_bps':>8} {'t2':>6}")
keep = []
for h in range(24):
    x = H["avg"][H.index.hour == h]
    m, tf, n = t(x)
    m1, t1, _ = t(x[x.index < SPLIT])
    m2, t2, _ = t(x[x.index >= SPLIT])
    flag = " <-" if abs(tf) > 2 and np.sign(m1) == np.sign(m2) else ""
    if flag:
        keep.append(h)
    print(f"{h:3d} {m:9.2f} {tf:6.2f} {m1:8.2f} {t1:6.2f} {m2:8.2f} {t2:6.2f}{flag}")

print("\nsurviving hours:", keep)

# strategy: hold the equal-weight basket long (or short) during each surviving
# hour, one round trip per day per hour -> net per trade = |mean| - 14bps
print("\n=== net-of-cost, one round trip per day per hour bucket ===")
for h in keep:
    x = H["avg"][H.index.hour == h].dropna()
    m = x.mean()
    net = abs(m) - COST
    print(f"hour {h:02d}: gross {m:+.2f} bps/trade, net {net:+.2f} bps/trade "
          f"({net*365/100:+.1f}%/yr if daily)")

# combining adjacent positive hours 21-22 into one 2h hold (one round trip)
x = H["avg"][H.index.hour.isin([21, 22])].groupby(pd.Grouper(freq="1D")).sum().dropna()
m, tf, n = t(x)
print(f"hold 21:00-23:00 daily: gross {m:+.2f} bps/trade (t={tf:.2f}, n={n}), "
      f"net {m - COST:+.2f} bps -> {(m-COST)*365/100:+.1f}%/yr")
x2 = H["avg"][H.index.hour.isin([6, 13])]  # short each of the neg hours separately handled above

# DOGE Thursday
print("\n=== DOW cross-symbol-average daily return ===")
D = pd.DataFrame({s: H[s].groupby(pd.Grouper(freq="1D")).sum() for s in SYMS})
D["avg"] = D.mean(axis=1)
for dow in range(7):
    x = D["avg"][D.index.dayofweek == dow]
    m, tf, n = t(x)
    m1, t1, _ = t(x[x.index < SPLIT])
    m2, t2, _ = t(x[x.index >= SPLIT])
    print(f"dow {dow}: full {m:+7.2f} t={tf:+5.2f} | H1 {m1:+7.2f} t={t1:+5.2f} "
          f"| H2 {m2:+7.2f} t={t2:+5.2f} | n={n}")

x = D["DOGEUSDT"][D.index.dayofweek == 3]
m, tf, n = t(x)
print(f"\nDOGE Thursday: {m:+.1f} bps t={tf:.2f} n={n}; "
      f"net short = {abs(m)-COST:+.1f} bps/wk -> {(abs(m)-COST)*52/100:+.1f}%/yr IF real")
print("other symbols Thursday:",
      {s: round(t(D[s][D.index.dayofweek == 3])[0], 1) for s in SYMS})

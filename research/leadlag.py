"""Study: BTC leads alts at 1-minute scale (hypothesis 7).

Cross-correlation of BTC 1m return vs each alt's NEXT 1m (and next-5m) return,
full period + split halves. Then an honest event backtest:
  signal = sign(BTC last-1m move) when |move| > k * trailing sigma,
  enter alt at NEXT bar open, exit N minutes later at open, taker costs both sides.

Honesty: signal on bar t close -> fill at bar t+1 open; exit at bar t+1+N open.
Trailing sigma = rolling std of BTC 1m returns over past 24h, shifted (no lookahead).
Non-overlapping events only (skip signals while a trade is on).
Costs: 5bps fee + 2bps slip per side = 14 bps round trip.
"""
import io
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

DATA = Path("/home/user/quant/data/raw")
REPORTS = Path("/home/user/quant/reports")
SYMS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "DOGEUSDT", "XRPUSDT"]
COLS = ["open_time", "open", "high", "low", "close", "volume", "close_time",
        "quote_volume", "count", "taker_buy_volume", "taker_buy_quote_volume", "ignore"]
COST_PER_SIDE = 0.0007  # 5bps taker + 2bps slip
RT_COST = 2 * COST_PER_SIDE


def load_1m(sym: str) -> pd.DataFrame:
    files = sorted((DATA / "monthly/klines" / sym / "1m").glob("*.zip")) + \
            sorted((DATA / "daily/klines" / sym / "1m").glob("*.zip"))
    parts = []
    for f in files:
        with zipfile.ZipFile(f) as z:
            name = z.namelist()[0]
            raw = z.read(name)
        first = raw[:200].split(b"\n")[0]
        skip = 1 if first.startswith(b"open_time") else 0
        df = pd.read_csv(io.BytesIO(raw), header=None, skiprows=skip, names=COLS,
                         usecols=["open_time", "open", "close"])
        parts.append(df)
    out = pd.concat(parts, ignore_index=True)
    out = out.drop_duplicates("open_time").sort_values("open_time")
    # open_time in ms (some archives switched to us in 2025 — detect)
    ts = out["open_time"].to_numpy()
    unit = "us" if ts[0] > 1e14 else "ms"
    out.index = pd.to_datetime(out["open_time"], unit=unit, utc=True)
    return out[["open", "close"]].astype(float)


def corr_with_t(x: np.ndarray, y: np.ndarray) -> tuple[float, float, int]:
    m = np.isfinite(x) & np.isfinite(y)
    x, y = x[m], y[m]
    n = len(x)
    r = float(np.corrcoef(x, y)[0, 1])
    t = r * np.sqrt(n - 2) / np.sqrt(1 - r * r)
    return r, t, n


def main():
    px = {s: load_1m(s) for s in SYMS}
    for s, df in px.items():
        print(s, len(df), df.index[0], df.index[-1])

    # align on a common minute grid (inner join on BTC index union-safe: use BTC grid)
    grid = px["BTCUSDT"].index
    closes = pd.DataFrame({s: px[s]["close"].reindex(grid) for s in SYMS})
    opens = pd.DataFrame({s: px[s]["open"].reindex(grid) for s in SYMS})
    rets = closes.pct_change()

    btc_r = rets["BTCUSDT"]
    half = len(grid) // 2
    rows = []
    for s in SYMS:
        if s == "BTCUSDT":
            continue
        alt_next1 = rets[s].shift(-1)
        # next-5m: alt cumulative return over bars t+1..t+5
        alt_next5 = closes[s].shift(-6) / closes[s].shift(-1) - 1
        # contemporaneous for reference
        for name, y, seg in [
            ("same_1m", rets[s], slice(None)),
            ("next_1m", alt_next1, slice(None)),
            ("next_5m", alt_next5, slice(None)),
            ("next_1m_H1", alt_next1, slice(0, half)),
            ("next_1m_H2", alt_next1, slice(half, None)),
            ("next_5m_H1", alt_next5, slice(0, half)),
            ("next_5m_H2", alt_next5, slice(half, None)),
        ]:
            r, t, n = corr_with_t(btc_r.to_numpy()[seg], y.to_numpy()[seg])
            rows.append({"alt": s, "measure": name, "corr": round(r, 5),
                         "t_stat": round(t, 1), "n": n})
    corr_df = pd.DataFrame(rows)
    print(corr_df.to_string(index=False))

    # ---- event backtest ----
    # trailing sigma of BTC 1m returns, 1440-bar rolling, shifted 1 (known at bar t close)
    sigma = btc_r.rolling(1440, min_periods=720).std().shift(1)
    ev_rows = []
    for s in SYMS:
        if s == "BTCUSDT":
            continue
        alt_open = opens[s].to_numpy()
        btc = btc_r.to_numpy()
        sig = sigma.to_numpy()
        n = len(grid)
        for k in (2.0, 3.0, 4.0):
            for N in (1, 5):
                pnls = []
                times = []
                i = 0
                while i < n - N - 2:
                    b, sg = btc[i], sig[i]
                    if np.isfinite(b) and np.isfinite(sg) and sg > 0 and abs(b) > k * sg:
                        e_in = alt_open[i + 1]
                        e_out = alt_open[i + 1 + N]
                        if np.isfinite(e_in) and np.isfinite(e_out) and e_in > 0:
                            d = 1.0 if b > 0 else -1.0
                            pnls.append(d * (e_out / e_in - 1.0))
                            times.append(grid[i])
                            i += 1 + N  # non-overlapping
                            continue
                    i += 1
                p = np.array(pnls)
                if len(p) < 2:
                    continue
                gross = p.mean()
                net = gross - RT_COST
                t_gross = gross / (p.std(ddof=1) / np.sqrt(len(p)))
                t_net = net / (p.std(ddof=1) / np.sqrt(len(p)))
                # split halves by event time
                mid = grid[half]
                th = np.array(times) < mid
                g1 = p[th].mean() if th.sum() > 1 else np.nan
                g2 = p[~th].mean() if (~th).sum() > 1 else np.nan
                ev_rows.append({
                    "alt": s, "k": k, "N_min": N, "n_events": len(p),
                    "gross_bps": round(gross * 1e4, 2),
                    "net_bps": round(net * 1e4, 2),
                    "t_gross": round(t_gross, 2), "t_net": round(t_net, 2),
                    "gross_H1_bps": round(g1 * 1e4, 2),
                    "gross_H2_bps": round(g2 * 1e4, 2),
                    "win_rate": round((p > 0).mean(), 3),
                })
    ev_df = pd.DataFrame(ev_rows)
    print(ev_df.to_string(index=False))

    REPORTS.mkdir(exist_ok=True)
    out = pd.concat([corr_df.assign(section="correlation"),
                     ev_df.assign(section="event_backtest")], ignore_index=True)
    out.to_csv(REPORTS / "leadlag.csv", index=False)
    print("saved", REPORTS / "leadlag.csv")


if __name__ == "__main__":
    main()

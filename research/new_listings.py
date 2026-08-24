"""Study: new-perp-listing behavior (hypothesis 6).

Identify symbols whose earliest funding month in data/raw/monthly/fundingRate/
falls in 2025-10..2026-06 (newly listed Binance USDT perps), download daily
klines for listing month + next 2 months, and measure post-listing drift and
funding, testing 'short new listings' net of actual funding and costs.
"""
import io
import os
import sys
import zipfile

import numpy as np
import pandas as pd

ROOT = "/home/user/quant"
sys.path.insert(0, os.path.join(ROOT, "src"))
import download  # noqa: E402

FUND = os.path.join(ROOT, "data/raw/monthly/fundingRate")
KLINE_COLS = ["open_time", "open", "high", "low", "close", "volume", "close_time",
              "quote_volume", "count", "taker_buy_volume", "taker_buy_quote_volume", "ignore"]

# Tokenized equities / ETFs / commodities / indices (Binance "xStocks"-style
# products that track a traditional asset). Best-effort manual classification.
TRADFI = {
    "AAOI", "AAPL", "ADBE", "AMAT", "AMD", "AMZN", "ANTHROPIC", "ARM", "ASML",
    "ASTS", "AVGO", "AXTI", "BABA", "BILL", "BMNR", "BRKB", "BX", "BZ", "CIEN",
    "CLO", "COHR", "COIN", "COST", "COPPER", "CRCL", "CRDO", "CRM", "CRWD",
    "CRWV", "CSCO", "DELL", "DIS", "DKNG", "DRAM", "EBAY", "EWJ", "EWT", "EWY",
    "EWZ", "FLNC", "GLW", "GME", "GOOGL", "HD", "HIMS", "HOOD", "HPE",
    "HYUNDAI", "IBM", "INTC", "INX", "IREN", "IWM", "JPM", "KLAC", "LLY",
    "LRCX", "META", "MRVL", "MSFT", "MSTR", "MU", "NATGAS", "NBIS", "NFLX",
    "NOK", "NOW", "NVDA", "NVO", "ONDS", "OPENAI", "ORCL", "PAYP", "PLTR",
    "QCOM", "QQQ", "RIVN", "RKLB", "SAMSUNG", "SKHYNIX", "SMCI", "SNDK",
    "SONY", "SOXL", "SPCX", "SPY", "SQQQ", "TQQQ", "TSLA", "TSM", "UBER",
    "URNM", "USAR", "UVXY", "WDC", "WMT", "XAG", "XAU", "XAUT", "XLE", "XPD",
    "XPT", "CHIP", "SLX", "ROBO",
}


def month_range(first: str, n: int) -> list[str]:
    """first like '2026-03'; return n consecutive months starting there."""
    y, m = int(first[:4]), int(first[5:7])
    out = []
    for _ in range(n):
        out.append(f"{y:04d}-{m:02d}")
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out


def read_zip_csv(path: str) -> pd.DataFrame | None:
    if not os.path.exists(path):
        return None
    with zipfile.ZipFile(path) as z:
        name = z.namelist()[0]
        raw = z.read(name)
    head = raw[:200].decode("utf-8", "replace").split("\n")[0]
    has_header = any(c.isalpha() for c in head.split(",")[0])
    df = pd.read_csv(io.BytesIO(raw), header=0 if has_header else None)
    return df


def load_klines(sym: str, months: list[str]) -> pd.DataFrame:
    frames = []
    for mo in months:
        p = os.path.join(ROOT, f"data/raw/monthly/klines/{sym}/1d/{sym}-1d-{mo}.zip")
        df = read_zip_csv(p)
        if df is not None:
            df.columns = KLINE_COLS
            frames.append(df)
    if not frames:
        return pd.DataFrame()
    k = pd.concat(frames, ignore_index=True)
    # open_time may be ms or us
    ot = k["open_time"].astype(np.int64)
    unit = "us" if ot.iloc[0] > 10**14 else "ms"
    k["date"] = pd.to_datetime(ot, unit=unit)
    for c in ["open", "high", "low", "close", "quote_volume"]:
        k[c] = k[c].astype(float)
    return k.sort_values("date").reset_index(drop=True)


def load_funding(sym: str) -> pd.DataFrame:
    d = os.path.join(FUND, sym)
    frames = []
    for f in sorted(os.listdir(d)):
        df = read_zip_csv(os.path.join(d, f))
        if df is not None:
            df.columns = ["calc_time", "funding_interval_hours", "last_funding_rate"]
            frames.append(df)
    fu = pd.concat(frames, ignore_index=True)
    ct = fu["calc_time"].astype(np.int64)
    unit = "us" if ct.iloc[0] > 10**14 else "ms"
    fu["ts"] = pd.to_datetime(ct, unit=unit)
    fu["rate"] = fu["last_funding_rate"].astype(float)
    fu["ivl"] = fu["funding_interval_hours"].astype(float)
    return fu.sort_values("ts").reset_index(drop=True)


def main() -> None:
    # 1. find new listings
    syms = []
    for sym in sorted(os.listdir(FUND)):
        files = sorted(os.listdir(os.path.join(FUND, sym)))
        if not files:
            continue
        first = files[0].split("fundingRate-")[1][:7]
        if "2025-10" <= first <= "2026-06":
            syms.append((sym, first))
    print(f"{len(syms)} candidate new listings")

    # 2. download 1d klines: listing month + next 2 (skip months > 2026-07,
    #    monthly archive ends there)
    tasks = []
    for sym, first in syms:
        for mo in month_range(first, 3):
            if mo > "2026-07":
                continue
            tasks.append(f"data/futures/um/monthly/klines/{sym}/1d/{sym}-1d-{mo}.zip")
    print("downloading", len(tasks), "monthly kline files")
    print(download.fetch_all(tasks))

    # 3. per-symbol measurement
    rows = []
    for sym, first in syms:
        months = [m for m in month_range(first, 3) if m <= "2026-07"]
        k = load_klines(sym, months)
        if k.empty:
            rows.append(dict(sym=sym, first_month=first, status="no_klines"))
            continue
        fu = load_funding(sym)
        list_day = k["date"].iloc[0]
        # sanity: funding should start near kline start
        fu_start = fu["ts"].iloc[0]
        k = k.reset_index(drop=True)
        n = len(k)
        c = k["close"].values
        o = k["open"].values

        def ret(i0, i1, base=None):
            """close[i1]/close[i0]-1 (or vs base price), NaN if out of range."""
            if i1 >= n:
                return np.nan
            b = c[i0] if base is None else base
            return c[i1] / b - 1.0

        # descriptive windows, day 1 = listing day (index 0)
        r_d1 = c[0] / o[0] - 1.0                      # listing-day candle
        r_1_5 = ret(-1, 4, base=o[0])                 # open d1 -> close d5
        r_6_30 = ret(4, 29)
        r_31_60 = ret(29, 59)
        r_1_30 = ret(-1, 29, base=o[0])

        # tradeable short: enter day-2 open (no lookahead), exit day-30 close
        if n >= 2:
            entry_px = o[1]
            entry_ts = k["date"].iloc[1]
            exit_i = min(29, n - 1)
            exit_px = c[exit_i]
            exit_ts = k["date"].iloc[exit_i] + pd.Timedelta(hours=24)
            hold_days = exit_i - 1 + 1
            px_ret = exit_px / entry_px - 1.0
            f = fu[(fu["ts"] >= entry_ts) & (fu["ts"] < exit_ts)]
            cum_funding = f["rate"].sum()             # >0 => short receives
            short_gross = -px_ret
            short_net = -px_ret + cum_funding - 0.0014
            full30 = exit_i == 29
        else:
            px_ret = cum_funding = short_gross = short_net = np.nan
            hold_days = 0
            full30 = False

        # funding behavior: week 1 vs later, annualized
        wk1 = fu[fu["ts"] < fu_start + pd.Timedelta(days=7)]
        later = fu[(fu["ts"] >= fu_start + pd.Timedelta(days=7))
                   & (fu["ts"] < fu_start + pd.Timedelta(days=60))]

        def ann(g):
            if len(g) == 0:
                return np.nan
            return (g["rate"] / g["ivl"]).mean() * 24 * 365

        rows.append(dict(
            sym=sym, first_month=first, status="ok",
            asset_class="tradfi" if sym.removesuffix("USDT").removesuffix("1000")
            in TRADFI else "crypto",
            list_day=list_day.date(), n_days=n,
            fund_kline_gap_h=(fu_start - list_day).total_seconds() / 3600,
            day1_qvol_musd=k["quote_volume"].iloc[0] / 1e6,
            r_d1=r_d1, r_1_5=r_1_5, r_6_30=r_6_30, r_31_60=r_31_60, r_1_30=r_1_30,
            fund_wk1_ann=ann(wk1), fund_later_ann=ann(later),
            n_fund_wk1=len(wk1),
            short30_px_ret=px_ret, short30_cum_funding=cum_funding,
            short30_gross=short_gross, short30_net=short_net,
            short30_hold_days=hold_days, short30_full=full30,
        ))

    df = pd.DataFrame(rows)
    out = os.path.join(ROOT, "reports/listings.csv")
    df.to_csv(out, index=False)
    print("saved", out, len(df))

    # 4. summary
    ok = df[df.status == "ok"].copy()
    for cls, g in ok.groupby("asset_class"):
        print(f"\n===== {cls} (n={len(g)}) =====")
        for col in ["r_d1", "r_1_5", "r_6_30", "r_31_60", "r_1_30",
                    "short30_gross", "short30_net", "short30_cum_funding",
                    "fund_wk1_ann", "fund_later_ann"]:
            v = g[col].dropna()
            if len(v) == 0:
                continue
            t = v.mean() / (v.std(ddof=1) / np.sqrt(len(v))) if len(v) > 1 else np.nan
            print(f"{col:22s} n={len(v):3d} mean={v.mean():+.4f} med={v.median():+.4f} "
                  f"sd={v.std(ddof=1):.4f} t={t:+.2f} "
                  f"frac<0={(v < 0).mean():.2f}")
        full = g[g.short30_full]
        v = full["short30_net"].dropna()
        if len(v) > 1:
            print(f"short30_net FULL-30d only: n={len(v)} mean={v.mean():+.4f} "
                  f"med={v.median():+.4f} t={v.mean()/(v.std(ddof=1)/np.sqrt(len(v))):+.2f} "
                  f"frac>0={(v > 0).mean():.2f}")
        d30 = g[g.short30_full]["r_1_30"].dropna()
        if len(d30):
            print(f"frac down after 30d (close30 < open1): {(d30 < 0).mean():.2f} (n={len(d30)})")


def analyze2() -> None:
    """Part 2: benchmark-adjusted + overlap-aware daily portfolio view."""
    # benchmarks: BTC (market) and DOGE (high-beta meme proxy), daily klines
    bench_months = ["2025-09", "2025-10", "2025-11", "2025-12", "2026-01",
                    "2026-02", "2026-03", "2026-04", "2026-05", "2026-06", "2026-07"]
    tasks = [f"data/futures/um/monthly/klines/{s}/1d/{s}-1d-{mo}.zip"
             for s in ["BTCUSDT", "DOGEUSDT", "SOLUSDT"] for mo in bench_months]
    download.fetch_all(tasks)
    bench = {s: load_klines(s, bench_months).set_index("date")["close"]
             for s in ["BTCUSDT", "DOGEUSDT", "SOLUSDT"]}

    df = pd.read_csv(os.path.join(ROOT, "reports/listings.csv"))
    ok = df[(df.status == "ok") & (df.asset_class == "crypto")
            & (df.sym != "LITUSDT")].copy()   # LIT = suspect relisting
    print(f"crypto pool n={len(ok)} (LITUSDT excluded)")

    # per-symbol daily close series, day index from listing
    series = {}
    for _, r in ok.iterrows():
        months = [m for m in month_range(r.first_month, 3) if m <= "2026-07"]
        k = load_klines(r.sym, months)
        if k.empty:
            continue
        series[r.sym] = k.set_index("date")[["open", "close"]]

    # matched-window benchmark: same entry(day2 open ~ day1 close)/exit dates
    rows = []
    for _, r in ok.iterrows():
        k = series[r.sym]
        if len(k) < 2:
            continue
        d0, d1 = k.index[1], k.index[min(29, len(k) - 1)]
        for bn, bs in bench.items():
            if d0 in bs.index and d1 in bs.index:
                r[f"b_{bn[:3]}"] = bs.loc[d1] / bs.loc[d0] - 1.0
        rows.append(r)
    m = pd.DataFrame(rows)
    for bn in ["b_BTC", "b_DOG", "b_SOL"]:
        v = (m["short30_net"] + m[bn]).dropna()  # short listing, long bench hedge
        w = v.clip(lower=-1.0)
        print(f"short listing + long {bn}: n={len(v)} mean={v.mean():+.4f} "
              f"med={v.median():+.4f} t={v.mean()/(v.std(ddof=1)/np.sqrt(len(v))):+.2f} | "
              f"capped-100: mean={w.mean():+.4f} t={w.mean()/(w.std(ddof=1)/np.sqrt(len(w))):+.2f}")
        print(f"   bench alone same windows: mean={m[bn].mean():+.4f} med={m[bn].median():+.4f}")

    # overlap-aware: equal-weight daily portfolio short all listings on
    # post-listing days 2..30 (returns close-to-close, day2 uses open->close)
    rets = {}
    for sym, k in series.items():
        c = k["close"]
        r_ = c.pct_change()
        if len(k) >= 2:
            r_.iloc[1] = k["close"].iloc[1] / k["open"].iloc[1] - 1.0
        rets[sym] = r_.iloc[1:min(30, len(k))]  # days 2..30
    longmat = pd.DataFrame(rets)
    port = -longmat.clip(-0.9, 0.9).mean(axis=1)   # short, daily clip vs blowups
    port = port.dropna()
    nact = longmat.notna().sum(axis=1)
    print(f"\ndaily EW short portfolio, days 2-30 post-listing: "
          f"{len(port)} days, active names med={nact.median():.0f} "
          f"min={nact.min()} max={nact.max()}")
    mu, sd = port.mean(), port.std(ddof=1)
    print(f"mean daily={mu*1e4:+.1f}bps sd={sd*1e4:.0f}bps "
          f"t={mu/(sd/np.sqrt(len(port))):+.2f} ann_sharpe={mu/sd*np.sqrt(365):+.2f}")
    btc_d = bench["BTCUSDT"].pct_change()
    both = pd.concat([port, btc_d], axis=1, join="inner").dropna()
    both.columns = ["p", "b"]
    beta = both.p.cov(both.b) / both.b.var()
    resid = both.p + beta * 0 - 0  # report hedged: p + beta*b? short has neg beta
    hedged = both.p + (-beta) * (-both.b)  # p - beta*b... careful
    hedged = both.p - beta * both.b
    print(f"beta vs BTC={beta:+.2f}; BTC-hedged mean daily={hedged.mean()*1e4:+.1f}bps "
          f"t={hedged.mean()/(hedged.std(ddof=1)/np.sqrt(len(hedged))):+.2f}")
    # funding drag on the portfolio (mean daily funding received by shorts,
    # from per-event cum funding spread over hold)
    fdrag = (ok.short30_cum_funding / ok.short30_hold_days).mean()
    print(f"mean daily funding received by short (EW): {fdrag*1e4:+.1f}bps")
    # per-calendar-month portfolio returns
    pm = port.resample("MS").agg(["sum", "count"])
    print("\nmonthly portfolio sum-of-daily-returns (gross, pre-funding/costs):")
    print((pm["sum"] * 100).round(1).to_string())


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "part2":
        analyze2()
    else:
        main()

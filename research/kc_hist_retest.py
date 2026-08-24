"""kc-hist-retest: the DECISIVE re-test of the KXBTC15M maker longshot ladder
(flagship P3, findings/kalshi-flb-maker.md) on the 3.7x HISTORICAL corpus.

Data source: the /historical/* pull banked by another session in
  data/kalshi_corpus/hist/  (hist_markets.jsonl, trades/<tkr>.jsonl.gz,
  candles/<tkr>.json.gz)  -- 18,062 KXBTC15M markets back to 2025-12-10,
vs the 6,534-market live corpus (data/kalshi_corpus/*.parquet).

READ-ONLY on all shared corpus files. All OUTPUTS go to my own namespace:
  data/kc_hist/*.parquet   reports/kc_hist_retest.csv

Subcommands:
  markets   normalize hist_markets.jsonl -> data/kc_hist/hist_markets.parquet
  schema    compare historical-endpoint schema vs live-endpoint parquet
  retest    parallel streaming pass over trade shards; per-market CENSUS (the
            aggregate resting-side maker EV in the flagship band) + honest
            POLICY ladder sim (activation + cross-through + prorata queue),
            -> data/kc_hist/hist_retest_permarket.parquet
  report    aggregate by month & pre-registered volume regime; clustered t;
            decay fit + zero-crossing -> reports/kc_hist_retest.csv (+ stdout)

Flagship policy (verbatim from research/kalshi_flb.py simulate()):
  ladder levels 11..17c BOTH sides; a sell-limit at p "activates" only after
  side s demonstrably trades below p-1c; fills = later prints where a taker
  BUYS side s in the cent bucket [p, p+0.9]; if side s ever trades >= p+1
  after activation the whole size fills (cross-through, queue-independent);
  cancel at tau_stop minutes to close; maker fee = 0 (verified); pnl/ct =
  p - 100*win(s). S=1000, D=1750 (recorder2 median depth), prorata queue.
Census band (verbatim from findings/DECAY-VERIFIED.md): price 11-17c,
  sec_to_close in [240,900] (tau 4..15 min).
"""
import gzip, json, os, sys, glob, time
import numpy as np

HIST = "data/kalshi_corpus/hist"
OUT = "data/kc_hist"
MARK_PQ = os.path.join(OUT, "hist_markets.parquet")
PM_PQ = os.path.join(OUT, "hist_retest_permarket.parquet")

LEVELS = list(range(11, 18))     # 11..17c ladder
S = 1000.0                        # per level per side
D = 1750.0                        # recorder2 median displayed depth per cent
TAU_STOPS = [0, 4, 6]
CENS_LO, CENS_HI = 240.0, 900.0   # sec-to-close band for census (tau 4..15)


# ----------------------------------------------------------------------------
def norm_markets():
    import pandas as pd
    rows = []
    with open(os.path.join(HIST, "hist_markets.jsonl")) as f:
        for line in f:
            if not line.strip():
                continue
            m = json.loads(line)
            try:
                vol = float(m.get("volume_fp") or 0.0)
            except Exception:
                vol = 0.0
            rows.append(dict(
                ticker=m["ticker"],
                event_ticker=m.get("event_ticker"),
                open_time=m.get("open_time"),
                close_time=m.get("close_time"),
                result=m.get("result"),
                strike=(float(m["floor_strike"]) if m.get("floor_strike") is not None else np.nan),
                expiration_value=(float(m["expiration_value"]) if m.get("expiration_value") not in (None, "") else np.nan),
                volume=vol,
                open_interest=float(m.get("open_interest_fp") or 0.0),
                last_price_cents=(float(m["last_price_dollars"]) * 100 if m.get("last_price_dollars") not in (None, "") else np.nan),
                price_level_structure=m.get("price_level_structure"),
                strike_type=m.get("strike_type"),
                status=m.get("status"),
            ))
    df = pd.DataFrame(rows)
    df["close_ts"] = (pd.to_datetime(df.close_time, utc=True) - pd.Timestamp(0, tz="UTC")).dt.total_seconds()
    df["open_ts"] = (pd.to_datetime(df.open_time, utc=True) - pd.Timestamp(0, tz="UTC")).dt.total_seconds()
    df["month"] = pd.to_datetime(df.close_time, utc=True).dt.strftime("%Y-%m")
    df["date"] = pd.to_datetime(df.close_time, utc=True).dt.strftime("%Y-%m-%d")
    df["yes_won"] = (df.result == "yes").astype("float")
    df.loc[~df.result.isin(["yes", "no"]), "yes_won"] = np.nan
    os.makedirs(OUT, exist_ok=True)
    df.to_parquet(MARK_PQ, index=False)
    print(f"markets: {len(df)} rows -> {MARK_PQ}")
    print(df.month.value_counts().sort_index().to_string())
    print("close_time range:", df.close_time.min(), "->", df.close_time.max())
    print("volume median:", df.volume.median(), "mean:", df.volume.mean())
    print("result:", df.result.value_counts(dropna=False).to_dict())
    return df


# ----------------------------------------------------------------------------
def _read_tape(tk):
    """Return (iso_list, yp_cents, count, taker_yes) for a market, or None."""
    fp = os.path.join(HIST, "trades", tk + ".jsonl.gz")
    if not os.path.exists(fp):
        return None
    ts, yp, cnt, ty = [], [], [], []
    try:
        with gzip.open(fp, "rt") as fh:
            for line in fh:
                if not line.strip():
                    continue
                o = json.loads(line)
                ts.append(o["created_time"])
                yp.append(float(o["yes_price_dollars"]) * 100.0)
                cnt.append(float(o["count_fp"]))
                ty.append(1 if o["taker_side"] == "yes" else 0)
    except (EOFError, OSError):
        return None
    if not ts:
        return ([], np.array([]), np.array([]), np.array([]))
    return (ts, np.array(yp), np.array(cnt), np.array(ty, dtype=bool))


def _epoch(iso_list):
    import pandas as pd
    return (pd.to_datetime(pd.Series(iso_list), format="mixed", utc=True)
            - pd.Timestamp(0, tz="UTC")).dt.total_seconds().values


def _new_base(tk):
    base = dict(ticker=tk, tape_ct=0.0,
                cens_ct=0.0, cens_pnl=0.0, cens_win=0.0, missing=0)
    for tsn in TAU_STOPS:
        base[f"pol_fill_{tsn}"] = 0.0
        base[f"pol_pnl_{tsn}"] = 0.0
        base[f"pol_cross_{tsn}"] = 0.0
    return base


def _compute(base, yp, cnt, ty, sec, yes_won):
    """Fill census + policy fields of `base`. Inputs must be time-SORTED
    ascending (i.e. sec DESCENDING). yp cents, ty bool taker-bought-yes."""
    base["tape_ct"] = float(cnt.sum())
    if len(yp) == 0 or np.isnan(yes_won):
        return base
    # ---- CENSUS: aggregate resting-side maker EV, band 11-17c, sec in [240,900]
    q = np.where(ty, yp, 100.0 - yp)
    win = np.where(ty, yes_won, 1.0 - yes_won)
    qc = np.round(q).astype(int)
    cm = (qc >= 11) & (qc <= 17) & (sec >= CENS_LO) & (sec <= CENS_HI)
    if cm.any():
        w = cnt[cm]
        base["cens_ct"] = float(w.sum())
        base["cens_pnl"] = float((w * (q[cm] - 100.0 * win[cm])).sum())
        base["cens_win"] = float((w * win[cm]).sum())
    # ---- POLICY ladder sim (activation + cross-through + prorata queue)
    n = len(yp)
    idx = np.arange(n)
    tau = sec / 60.0
    for side_yes in (True, False):
        w_side = yes_won if side_yes else (1.0 - yes_won)
        q_all = yp if side_yes else (100.0 - yp)
        bought = ty if side_yes else ~ty
        for p in LEVELS:
            below = q_all < (p - 1)
            if not below.any():
                continue
            i0 = int(below.argmax())
            after = idx > i0
            m = after & bought & (q_all >= p) & (q_all < p + 1)
            above = after & (q_all >= p + 1)
            if not m.any() and not above.any():
                continue
            for tsn in TAU_STOPS:
                keep = tau > tsn
                mm = m & keep
                tot = float(cnt[mm].sum())
                crossed = bool((above & keep).any())
                if tot <= 0 and not crossed:
                    continue
                fill = S if crossed else min(S, tot * S / (S + D))
                if fill <= 0:
                    continue
                pnl = fill * (p - 100.0 * w_side)
                base[f"pol_fill_{tsn}"] += fill
                base[f"pol_pnl_{tsn}"] += pnl
                if crossed:
                    base[f"pol_cross_{tsn}"] += 1
    return base


def _one_market(args):
    tk, close_ts, yes_won = args
    tp = _read_tape(tk)
    base = _new_base(tk)
    if tp is None:
        base["missing"] = 1
        return base
    iso, yp, cnt, ty = tp
    if len(iso) == 0:
        return base
    t = _epoch(iso)
    sec = close_ts - t
    order = np.argsort(t)
    yp = yp[order]; cnt = cnt[order]; ty = ty[order]; sec = sec[order]
    return _compute(base, yp, cnt, ty, sec, yes_won)




def retest(nproc=14, limit=None):
    import pandas as pd
    from multiprocessing import Pool
    mk = pd.read_parquet(MARK_PQ)
    mk = mk[mk.result.isin(["yes", "no"])].copy()
    tasks = list(zip(mk.ticker, mk.close_ts, mk.yes_won))
    if limit:
        tasks = tasks[:limit]
    print(f"retest: {len(tasks)} markets, {nproc} procs", flush=True)
    t0 = time.time()
    out = []
    with Pool(nproc) as pool:
        for i, r in enumerate(pool.imap_unordered(_one_market, tasks, chunksize=32)):
            out.append(r)
            if (i + 1) % 1000 == 0:
                el = time.time() - t0
                print(f"  {i+1}/{len(tasks)} {el:.0f}s eta {el/(i+1)*(len(tasks)-i-1):.0f}s", flush=True)
    res = pd.DataFrame(out)
    res = res.merge(mk[["ticker", "month", "date", "close_ts", "close_time",
                        "volume", "result"]], on="ticker", how="left")
    res.to_parquet(PM_PQ, index=False)
    print(f"wrote {PM_PQ}: {len(res)} rows, {time.time()-t0:.0f}s")
    print("missing tapes:", int(res.missing.sum()))
    return res


def live_retest():
    """Run the identical census+policy on the LIVE corpus tape
    (data/kalshi_corpus/trades.parquet, 127M prints) so hist (Dec-Jun) and
    live (Jun-Aug) can be stitched into one panel. Streams by ticker."""
    import pandas as pd
    import pyarrow.parquet as pq
    LIVE_PM = os.path.join(OUT, "live_retest_permarket.parquet")
    mk = pd.read_parquet("data/kalshi_corpus/markets.parquet",
                         columns=["ticker", "close_time", "result", "volume"])
    mk = mk[mk.result.isin(["yes", "no"])].copy()
    mk["yes_won"] = (mk.result == "yes").astype(float)
    meta = mk.set_index("ticker")[["yes_won"]].to_dict("index")
    t0 = time.time()
    out = {}
    carry = None  # (ticker, list-of-arrays) spanning row-group boundary
    pf = pq.ParquetFile("data/kalshi_corpus/trades.parquet")
    cols = ["ticker", "sec_to_close", "yes_price_cents", "taker_side", "count"]
    nrg = pf.num_row_groups
    for rg in range(nrg):
        t = pf.read_row_group(rg, columns=cols).to_pandas()
        for tk, g in t.groupby("ticker", sort=False):
            if tk not in meta:
                continue
            sec = g.sec_to_close.values.astype(float)
            yp = g.yes_price_cents.values.astype(float)
            ty = (g.taker_side.values == "yes")
            cnt = g["count"].values.astype(float)
            # sort time-ascending = sec descending
            order = np.argsort(-sec)
            base = out.get(tk)
            if base is None:
                base = _new_base(tk)
            # accumulate across row groups: recompute needs full array, so
            # buffer instead. Simpler: collect then compute at flush.
            buf = base.setdefault("_buf", ([], [], [], []))
            buf[0].append(sec); buf[1].append(yp); buf[2].append(ty); buf[3].append(cnt)
            out[tk] = base
        if (rg + 1) % 5 == 0:
            print(f"  rg {rg+1}/{nrg} tickers={len(out)} {time.time()-t0:.0f}s", flush=True)
    # compute
    rows = []
    for tk, base in out.items():
        buf = base.pop("_buf")
        sec = np.concatenate(buf[0]); yp = np.concatenate(buf[1])
        ty = np.concatenate(buf[2]); cnt = np.concatenate(buf[3])
        order = np.argsort(-sec)
        _compute(base, yp[order], cnt[order], ty[order], sec[order],
                 meta[tk]["yes_won"])
        rows.append(base)
    res = pd.DataFrame(rows)
    res = res.merge(mk[["ticker", "close_time", "volume", "result"]],
                    on="ticker", how="left")
    res["close_ts"] = (pd.to_datetime(res.close_time, utc=True)
                       - pd.Timestamp(0, tz="UTC")).dt.total_seconds()
    res["month"] = pd.to_datetime(res.close_time, utc=True).dt.strftime("%Y-%m")
    res["date"] = pd.to_datetime(res.close_time, utc=True).dt.strftime("%Y-%m-%d")
    res.to_parquet(LIVE_PM, index=False)
    print(f"wrote {LIVE_PM}: {len(res)} markets, {time.time()-t0:.0f}s")
    return res


# ----------------------------------------------------------------------------
def _clus_t(x):
    x = np.asarray(x, float)
    x = x[~np.isnan(x)]
    if len(x) < 3 or x.std(ddof=1) == 0:
        return np.nan, len(x)
    return x.mean() / (x.std(ddof=1) / np.sqrt(len(x))), len(x)


VOL_EDGES = [0, 1e5, 3e5, 1e6, 2e6, 5e6, np.inf]
VOL_LABELS = ["<100k", "100-300k", "300k-1M", "1-2M", "2-5M", ">5M"]


def report():
    import pandas as pd
    pd.set_option("display.width", 240, "display.max_columns", 40)
    keep = ["ticker", "tape_ct", "cens_ct", "cens_pnl", "cens_win", "missing",
            "month", "date", "close_ts", "close_time", "volume", "result"] + \
        [f"pol_{a}_{b}" for a in ("fill", "pnl", "cross") for b in TAU_STOPS]
    parts = [pd.read_parquet(PM_PQ)[keep]]
    live_pm = os.path.join(OUT, "live_retest_permarket.parquet")
    src = ["hist"] * len(parts[0])
    if os.path.exists(live_pm):
        lv = pd.read_parquet(live_pm)[keep]
        # dedupe: hist wins on the Jun16-23 overlap
        lv = lv[~lv.ticker.isin(parts[0].ticker)]
        parts.append(lv)
        src += ["live"] * len(lv)
    df = pd.concat(parts, ignore_index=True)
    df["src"] = src
    df = df[df.result.isin(["yes", "no"])].copy()
    df["close_dt"] = pd.to_datetime(df.close_ts, unit="s", utc=True)
    df["month"] = df.close_dt.dt.strftime("%Y-%m")
    df["cens_evct"] = np.where(df.cens_ct > 0, df.cens_pnl / df.cens_ct, np.nan)
    df["day"] = (df.close_ts - df.close_ts.min()) / 86400.0
    df["vol_reg"] = pd.cut(df.volume, VOL_EDGES, labels=VOL_LABELS)

    lines = []
    def P(s=""):
        print(s); lines.append(str(s))

    P("=== KXBTC15M maker longshot ladder: FULL-PANEL RE-TEST (hist+live) ===")
    P(f"markets (settled): {len(df)}  [hist={ (df.src=='hist').sum() } live={ (df.src=='live').sum() }]  | with census fills: {(df.cens_ct>0).sum()}")
    P(f"date range: {df.close_dt.min()} -> {df.close_dt.max()}")
    P(f"total census contracts (11-17c, 240-900s): {df.cens_ct.sum():,.0f}")
    P("")

    P("=== CENSUS (aggregate resting-side maker EV, 11-17c band) BY MONTH ===")
    P("gross==net (maker fee=0). ev_c=contract-wtd; win_fw=fill-wtd buyer win%; t_clus=per-market EV/ct")
    rows = []
    for mo, g in df.groupby("month"):
        ct = g.cens_ct.sum()
        if ct == 0:
            continue
        t, n = _clus_t(g.cens_evct)
        rows.append(dict(month=mo, n_mkts=len(g), ct=ct,
                         ev_c=g.cens_pnl.sum()/ct, win_fw=g.cens_win.sum()/ct*100,
                         t_clus=t, med_vol=g.volume.median()))
    mtab = pd.DataFrame(rows)
    P(mtab.to_string(index=False, float_format=lambda x: f"{x:,.3f}"))
    P("")

    P("=== CENSUS BY PRE-REGISTERED VOLUME REGIME ===")
    rows = []
    for vr, g in df.groupby("vol_reg", observed=True):
        ct = g.cens_ct.sum()
        if ct == 0:
            continue
        t, n = _clus_t(g.cens_evct)
        rows.append(dict(vol_reg=vr, n_mkts=len(g), med_vol=g.volume.median(),
                         ct=ct, ev_c=g.cens_pnl.sum()/ct,
                         win_fw=g.cens_win.sum()/ct*100, t_clus=t))
    vtab = pd.DataFrame(rows)
    P(vtab.to_string(index=False, float_format=lambda x: f"{x:,.3f}"))
    P("")

    P("=== DECAY FITS (per-market census EV/ct, contract-weighted WLS, HC0 se) ===")
    sub = df[df.cens_ct > 0].copy()
    def wls(x, y, w):
        X = np.column_stack([np.ones_like(x), x])
        Xw = X * w[:, None]
        b = np.linalg.lstsq(Xw, y * w, rcond=None)[0]
        resid = y - X @ b
        XtWX_inv = np.linalg.inv(X.T @ Xw)
        S_meat = (X * (w * resid)[:, None]).T @ (X * (w * resid)[:, None])
        cov = XtWX_inv @ S_meat @ XtWX_inv
        return b, np.sqrt(np.diag(cov))
    x = sub.day.values; y = sub.cens_evct.values; w = sub.cens_ct.values
    b, se = wls(x, y, w)
    P(f"EV/ct vs day:  slope={b[1]:+.4f} c/day (t={b[1]/se[1]:+.2f}), intercept={b[0]:+.3f}c")
    if b[1] != 0:
        cross = -b[0] / b[1]
        cd = pd.Timestamp(df.close_ts.min() + cross * 86400, unit="s", tz="UTC")
        P(f"   linear zero-crossing at day {cross:.1f} = {cd.date()}")
    lv = np.log10(sub.volume.replace(0, np.nan)).values
    good = ~np.isnan(lv)
    b2, se2 = wls(lv[good], y[good], w[good])
    P(f"EV/ct vs log10(volume):  slope={b2[1]:+.3f} c/decade (t={b2[1]/se2[1]:+.2f}), intercept={b2[0]:+.3f}c")
    P("")

    P("=== HONEST POLICY LADDER SIM (11-17c both sides, S=1000, prorata, D=1750) ===")
    P("per-market $ P&L; gross==net (maker fee 0). $/mo @ 96 mkt/day scaling")
    for tsn in TAU_STOPS:
        pnl = df[f"pol_pnl_{tsn}"].values / 100.0
        fill = df[f"pol_fill_{tsn}"].sum()
        evct = df[f"pol_pnl_{tsn}"].sum() / fill if fill > 0 else np.nan
        t, n = _clus_t(pnl)
        P(f"tau_stop={tsn}: filled={fill:,.0f} ct  ev={evct:+.3f}c/ct  ${pnl.mean():+.2f}/mkt  "
          f"t={t:+.2f}  ${pnl.mean()*96*30:+,.0f}/mo")
    P("")

    P("=== POLICY $/mkt BY MONTH (tau_stop=6, S=1000, prorata) ===")
    rows = []
    for mo, g in df.groupby("month"):
        pnl = g["pol_pnl_6"].values / 100.0
        t, n = _clus_t(pnl)
        rows.append(dict(month=mo, n_mkts=len(g), usd_per_mkt=pnl.mean(),
                         t_clus=t, ev_ct=g.pol_pnl_6.sum()/max(g.pol_fill_6.sum(),1)))
    P(pd.DataFrame(rows).to_string(index=False, float_format=lambda v: f"{v:,.3f}"))
    P("")

    with open("reports/kc_hist_retest.csv", "w") as f:
        f.write("# stdout tables; per-market in data/kc_hist/hist_retest_permarket.parquet\n")
        mtab.to_csv(f, index=False)
        f.write("\n# volume regimes\n")
        vtab.to_csv(f, index=False)
    print("\nwrote reports/kc_hist_retest.csv")
    return df


# ----------------------------------------------------------------------------
def schema():
    import pandas as pd
    live = pd.read_parquet("data/kalshi_corpus/markets.parquet")
    m = json.loads(open(os.path.join(HIST, "hist_markets.jsonl")).readline())
    print("=== HIST market-object keys (raw /historical endpoint) ===")
    print(sorted(m.keys()))
    print("\n=== LIVE corpus markets.parquet columns ===")
    print(list(live.columns))
    lt = pd.read_parquet("data/kalshi_corpus/trades.parquet").head(1)
    print("\n=== LIVE trades.parquet columns ===")
    print(list(lt.columns))
    hf = glob.glob(os.path.join(HIST, "trades", "*.jsonl.gz"))
    for f in sorted(hf, key=os.path.getsize, reverse=True)[:1]:
        with gzip.open(f, "rt") as fh:
            for line in fh:
                if line.strip():
                    print("\n=== HIST trade-object keys (raw) ===")
                    print(sorted(json.loads(line).keys()))
                    break


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "markets":
        norm_markets()
    elif cmd == "schema":
        schema()
    elif cmd == "retest":
        lim = int(sys.argv[2]) if len(sys.argv) > 2 else None
        retest(limit=lim)
    elif cmd == "live":
        live_retest()
    elif cmd == "report":
        report()
    else:
        print(__doc__)

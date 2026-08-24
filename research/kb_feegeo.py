#!/usr/bin/env python
"""kb-feegeo — Kalshi taker-fee GEOMETRY study.

The taker fee on KXBTC15M / KXBTCD is  ceil(0.07 * C * P * (1-P))  cents, with
P the traded price in dollars.  Maker fee is 0 (verified in findings/kalshi-flb-maker.md).
That is a parabola in price: ~1.75c/contract at 50c, ~0.33c at 5c/95c, ~0.007c at 0.1c/99.9c.

This module maps that curvature exactly, then asks whether any dead taker result
comes back to life in the low-fee wings.

Subcommands  (`all` runs them in order; each is idempotent)
  tapecal   realized taker/maker P&L by traded price, off the 127M-print tape
  feemap    fee/tick/breakeven map + rounding, min-efficient-size, fee-burden tables
  quotecal  EV of crossing the quoted ask/bid, by price bucket x tau (candles)
  model     averaging-aware fair value (btc_1s bybit avg60 + published strike),
            train/test fit, then the pre-registered wing taker-policy grid
  tick      tick-taper discontinuity, KXBTC15M vs KXBTCD, cost-per-unit-of-delta
  wingtaker taker-at-the-ask EV across the whole KXBTCD hourly ladder
  deepwing  deep-wing cells with exact binomial + cluster-bootstrap rare-event stats
  multileg  replication vs direct fee: the super-additivity theorem + ladder empirics
  mirror    buy the cheap side at its OWN ask (real trade, not the negated favourite)
  favgrid   the whole 9x6 buy-the-favourite grid, split halves, ATM-fee counterfactual, BH
  final     drift-symmetric baskets, BH over the policy grid, empirical delta cost, moat
  pack      rebuild reports/kb_feegeo.csv from the staged JSONL

Outputs one long-format CSV: reports/kb_feegeo.csv (section column).
RESEARCH ONLY.  Offline: reads data/kalshi_corpus/ parquets.  No API calls.
"""
import os
import sys
import math
import numpy as np
import pandas as pd

ROOT = "/home/user/quant"
CORP = os.path.join(ROOT, "data/kalshi_corpus")
OUT = os.path.join(ROOT, "reports/kb_feegeo.csv")
SCRATCH = "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad"

# ---------------------------------------------------------------- fee mechanics


def fee_cents(px_c, contracts=1.0, ceil=False, grain_c=0.01):
    """Kalshi quadratic taker fee, in CENTS, for `contracts` at price `px_c` cents.

    docs.kalshi.com/getting_started/fee_rounding (fetched 2026-08-24):
      * trade fee is rounded UP to the nearest $0.0001 (= 0.01 cent), per ORDER
        across all its fills -- NOT up to the nearest whole cent as
        findings/kalshi-backtest.md and the corpus README assume;
      * separately the balance change of each fill is floored to the member's
        balance precision ($0.01 for non-direct members) and the shortfall goes
        into a per-order accumulator that rebates a whole cent whenever it
        exceeds $0.01.  Un-rebated residue is <= $0.0099 per order.
    `grain_c` = the fee-rounding grain in cents (0.01 = documented centi-cent;
    pass 1.0 to reproduce the old whole-cent assumption).
    """
    p = np.asarray(px_c, dtype=float) / 100.0
    raw = 0.07 * contracts * p * (1.0 - p) * 100.0  # cents
    if ceil:
        return np.ceil(raw / grain_c) * grain_c
    return raw


BAL_ROUND_C = 0.5   # expected un-rebated balance-rounding residue per ORDER, cents


def tick_c(px_c, structure="tapered_deci_cent"):
    """Minimum price increment in cents at price px_c."""
    px_c = np.asarray(px_c, dtype=float)
    if structure == "linear_cent":
        return np.ones_like(px_c)
    return np.where((px_c < 10.0) | (px_c > 90.0), 0.1, 1.0)


def _emit(rows, section, **kw):
    rows.append(dict(section=section, **kw))


JSONL = SCRATCH + "/kb_feegeo_rows.jsonl"


def write(rows, mode="a"):
    """Rows have heterogeneous columns per section -> stage as JSONL, pack to CSV later."""
    if mode == "w" and os.path.exists(JSONL):
        os.remove(JSONL)
    secs = sorted({r["section"] for r in rows})
    if mode == "a" and os.path.exists(JSONL):
        old = pd.read_json(JSONL, lines=True)
        old = old[~old.section.isin(secs)]
        old.to_json(JSONL, orient="records", lines=True)
    pd.DataFrame(rows).to_json(JSONL, orient="records", lines=True, mode="a")
    print(f"[write] {len(rows)} rows, sections={secs} -> {JSONL}")
    cmd_pack()


def cmd_pack():
    df = pd.read_json(JSONL, lines=True)
    cols = ["section"] + [c for c in df.columns if c != "section"]
    df[cols].to_csv(OUT, index=False)
    print(f"[pack] {len(df)} rows / {df.section.nunique()} sections -> {OUT}")


# ---------------------------------------------------------------- 1. fee map


def cmd_feemap():
    rows = []
    # ---- 1a. the map itself
    grid = [0.1, 0.2, 0.3, 0.5, 0.8, 1.0, 1.5, 2.0, 3.0, 4.0, 5.0, 7.0, 9.0, 9.9,
            10.0, 12.0, 15.0, 17.0, 20.0, 25.0, 30.0, 35.0, 40.0, 45.0, 50.0]
    grid = grid + [round(100.0 - g, 1) for g in grid if g != 50.0]
    grid = sorted(set(grid))
    for p in grid:
        f = float(fee_cents(p))
        t15 = float(tick_c(p, "tapered_deci_cent"))
        td = float(tick_c(p, "linear_cent"))
        _emit(rows, "feemap",
              px_c=p,
              fee_c_per_ct=f,
              fee_bps_of_notional=f / 100.0 * 10000.0,       # notional = $1 = 100c
              fee_bps_of_capital=f / p * 10000.0,            # capital at risk = px
              fee_bps_of_maxgain=f / (100.0 - p) * 10000.0,
              tick_15m_c=t15, tick_hourly_c=td,
              fee_over_tick_15m=f / t15, fee_over_tick_hourly=f / td,
              be_edge_c_15m=f + 0.5 * t15,                   # fee + half min spread
              be_edge_c_hourly=f + 0.5 * td,
              be_edge_pct_of_px_15m=100.0 * (f + 0.5 * t15) / p,
              roundtrip_be_c_15m=2 * f + t15)
    # ---- 1b. rounding effect: effective fee per contract vs order size
    for p in [0.1, 0.5, 1.0, 2.0, 5.0, 10.0, 20.0, 50.0, 80.0, 90.0, 95.0, 99.0, 99.9]:
        raw1 = float(fee_cents(p))
        for C in [1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000, 10000]:
            eff = float(fee_cents(p, C, ceil=True, grain_c=0.01)) / C
            eff_old = float(fee_cents(p, C, ceil=True, grain_c=1.0)) / C
            _emit(rows, "rounding", px_c=p, contracts=C, raw_fee_c_per_ct=raw1,
                  eff_fee_c_per_ct_centicent=eff,
                  overhead_pct_centicent=100.0 * (eff / raw1 - 1.0),
                  eff_fee_c_per_ct_wholecent=eff_old,
                  overhead_pct_wholecent=100.0 * (eff_old / raw1 - 1.0),
                  all_in_c_per_ct=eff + BAL_ROUND_C / C,
                  all_in_overhead_pct=100.0 * ((eff + BAL_ROUND_C / C) / raw1 - 1.0))
    # ---- 1c. minimum efficient order size
    for p in grid:
        raw1 = float(fee_cents(p))
        row = dict(px_c=p, raw_fee_c_per_ct=raw1)
        for tol in [0.50, 0.10, 0.05, 0.01]:
            # fee-grain overhead <= tol  ->  C >= grain/(tol*raw1)
            row[f"min_ct_feegrain_{int(tol*100)}pct"] = math.ceil(0.01 / (tol * raw1))
            # balance-rounding drag <= tol of the fee  ->  C >= BAL_ROUND/(tol*raw1)
            row[f"min_ct_balround_{int(tol*100)}pct"] = math.ceil(BAL_ROUND_C / (tol * raw1))
        row["fee_1ct_centicent_c"] = float(fee_cents(p, 1, ceil=True, grain_c=0.01))
        row["fee_1ct_wholecent_c"] = float(fee_cents(p, 1, ceil=True, grain_c=1.0))
        row["penalty_1ct_centicent_x"] = float(fee_cents(p, 1, True, 0.01)) / raw1
        row["penalty_1ct_wholecent_x"] = float(fee_cents(p, 1, True, 1.0)) / raw1
        _emit(rows, "ordersize", **row)
    # ---- 1d. what the venue actually collects: volume-weighted fee burden
    try:
        g = pd.read_parquet(SCRATCH + "/kb_feegeo_tape.parquet")
        g["fee"] = fee_cents(g.px.values) * g.ct
        tot_ct, tot_fee = g.ct.sum(), g.fee.sum()
        labs = _px_label(PX_BINS)
        g["lab"] = pd.cut(g.px, PX_BINS, labels=labs, right=False).astype(str)
        by = g.groupby("lab").agg(ct=("ct", "sum"), fee=("fee", "sum"))
        for lab, r in by.iterrows():
            _emit(rows, "fee_burden", px_bucket=lab, contracts=r.ct,
                  share_of_volume=r.ct / tot_ct, fee_dollars=r.fee / 100.0,
                  share_of_fees=r.fee / tot_fee,
                  fee_c_per_ct=r.fee / r.ct)
        _emit(rows, "fee_burden", px_bucket="TOTAL", contracts=tot_ct, share_of_volume=1.0,
              fee_dollars=tot_fee / 100.0, share_of_fees=1.0, fee_c_per_ct=tot_fee / tot_ct)
    except FileNotFoundError:
        print("[feemap] tape aggregate missing - run tapecal first for the fee_burden table")
    write(rows)

    # console summary
    d = pd.DataFrame([r for r in rows if r["section"] == "feemap"])
    print(d[["px_c", "fee_c_per_ct", "fee_bps_of_capital", "tick_15m_c",
             "fee_over_tick_15m", "be_edge_c_15m", "be_edge_pct_of_px_15m"]].to_string(index=False))


# ---------------------------------------------------------------- 2. tape calibration

PX_BINS = [0.0, 0.15, 0.35, 0.75, 1.5, 2.5, 3.5, 5.0, 7.0, 10.0, 13.0, 17.0, 22.0,
           30.0, 40.0, 50.0, 60.0, 70.0, 78.0, 83.0, 87.0, 90.0, 93.0, 95.0, 96.5,
           97.5, 98.5, 99.25, 99.65, 99.85, 100.01]
TAU_BINS = [-0.01, 60, 120, 240, 360, 540, 720, 901]
TAU_LAB = ["0-1m", "1-2m", "2-4m", "4-6m", "6-9m", "9-12m", "12-15m"]


def _px_label(edges):
    return [f"{edges[i]:g}-{edges[i+1]:g}" for i in range(len(edges) - 1)]


def cmd_tapecal():
    import duckdb
    con = duckdb.connect()
    con.execute("PRAGMA threads=4; PRAGMA memory_limit='8GB'")
    con.execute(f"""
      CREATE VIEW mk AS SELECT ticker, result, close_ts, volume
      FROM read_parquet('{CORP}/markets.parquet') WHERE result IN ('yes','no')
    """)
    q = f"""
    WITH t AS (
      SELECT t.ticker,
             CASE WHEN t.taker_side='yes' THEN t.yes_price_cents ELSE t.no_price_cents END AS tpx,
             CASE WHEN (t.taker_side='yes') = (m.result='yes') THEN 1.0 ELSE 0.0 END AS twin,
             t.sec_to_close AS s, t.count AS ct, m.close_ts AS close_ts
      FROM read_parquet('{CORP}/trades.parquet') t JOIN mk m USING (ticker)
    )
    SELECT ticker, close_ts, round(tpx,1) AS px, least(floor(s/60),15) AS minute,
           sum(ct) AS ct, sum(ct*twin) AS ct_win, count(*) AS prints
    FROM t GROUP BY 1,2,3,4
    """
    print("[tapecal] aggregating 127M prints ...")
    g = con.execute(q).df()
    print("[tapecal] groups:", g.shape)
    g.to_parquet(SCRATCH + "/kb_feegeo_tape.parquet")
    _tape_tables(g)


def _tape_tables(g):
    rows = []
    labs_px = _px_label(PX_BINS)
    g = g.copy()
    g["ct_px"] = g.ct * g.px
    g["px_lab"] = pd.cut(g.px, PX_BINS, labels=labs_px, right=False).astype(str)
    g["tau_lab"] = pd.cut(g.minute * 60 + 30, TAU_BINS, labels=TAU_LAB).astype(str)
    g["fee"] = fee_cents(g.px.values) * g.ct
    g["gross"] = 100.0 * g.ct_win - g.ct_px           # taker gross P&L, cents
    g["net"] = g.gross - g.fee
    g["day"] = pd.to_datetime(g.close_ts, unit="s", utc=True).dt.floor("D")

    def agg(sub, **keys):
        ct = sub.ct.sum()
        if ct <= 0:
            return None
        px = sub.ct_px.sum() / ct
        win = sub.ct_win.sum() / ct
        gross = sub.gross.sum() / ct
        fee = sub.fee.sum() / ct
        net = sub.net.sum() / ct
        # market-clustered ratio-estimator SE on NET per contract
        m = sub.groupby("ticker").agg(S=("net", "sum"), W=("ct", "sum"))
        R = m.S.sum() / m.W.sum()
        resid = m.S - R * m.W
        se = np.sqrt((resid ** 2).sum()) / m.W.sum() if len(m) > 1 else np.nan
        d = sub.groupby("day").agg(S=("net", "sum"), W=("ct", "sum"))
        residd = d.S - R * d.W
        sed = np.sqrt((residd ** 2).sum()) / d.W.sum() if len(d) > 1 else np.nan
        return dict(n_markets=len(m), n_days=len(d), contracts=ct, prints=sub.prints.sum(),
                    avg_px_c=px, taker_winrate=win, edge_pp=100 * win - px,
                    taker_gross_c=gross, fee_c=fee, taker_net_c=net,
                    se_market=se, t_market=net / se if se and se > 0 else np.nan,
                    se_day=sed, t_day=net / sed if sed and sed > 0 else np.nan,
                    maker_gross_c=-gross, **keys)

    for lab in labs_px:
        r = agg(g[g.px_lab == lab], px_bucket=lab)
        if r:
            _emit(rows, "tape_px", **r)
    for lab in labs_px:
        for tl in TAU_LAB:
            r = agg(g[(g.px_lab == lab) & (g.tau_lab == tl)], px_bucket=lab, tau=tl)
            if r:
                _emit(rows, "tape_px_tau", **r)
    # split-half by time
    med = g.close_ts.median()
    for lab in labs_px:
        for half, sel in [("H1", g.close_ts <= med), ("H2", g.close_ts > med)]:
            r = agg(g[(g.px_lab == lab) & sel], px_bucket=lab, half=half)
            if r:
                _emit(rows, "tape_px_half", **r)
    write(rows)
    d = pd.DataFrame([r for r in rows if r["section"] == "tape_px"])
    pd.set_option("display.width", 200)
    print(d[["px_bucket", "contracts", "avg_px_c", "taker_winrate", "edge_pp",
             "fee_c", "taker_net_c", "t_market", "t_day"]].to_string(index=False))


def cmd_tapetables():
    g = pd.read_parquet(SCRATCH + "/kb_feegeo_tape.parquet")
    _tape_tables(g)


# ---------------------------------------------------------------- 3. quote calibration

def load_quotes():
    """market x minute quote panel for KXBTC15M with official outcomes."""
    mk = pd.read_parquet(CORP + "/markets.parquet",
                         columns=["ticker", "result", "close_ts", "volume", "strike",
                                  "expiration_value"])
    mk = mk[mk.result.isin(["yes", "no"])].copy()
    mk["yes_win"] = (mk.result == "yes").astype(float)
    c = pd.read_parquet(CORP + "/candles.parquet",
                        columns=["ticker", "end_period_ts", "min_to_close",
                                 "yes_bid_close", "yes_ask_close", "price_close",
                                 "volume", "open_interest"])
    d = c.merge(mk, on="ticker", how="inner", suffixes=("_bar", "_mkt"))
    d = d.sort_values(["ticker", "end_period_ts"])
    # next-minute quote (delay=1 conservative fill)
    g = d.groupby("ticker")
    d["yes_ask_next"] = g.yes_ask_close.shift(-1)
    d["yes_bid_next"] = g.yes_bid_close.shift(-1)
    d["day"] = pd.to_datetime(d.close_ts, unit="s", utc=True).dt.floor("D")
    return d


def _cluster_stats(df, val, wt=None, cluster="ticker"):
    """cluster-robust mean (or ratio if wt given) and t-stat."""
    if wt is None:
        m = df.groupby(cluster)[val].agg(["sum", "count"])
        R = m["sum"].sum() / m["count"].sum()
        resid = m["sum"] - R * m["count"]
        se = np.sqrt((resid ** 2).sum()) / m["count"].sum()
    else:
        sub = df.copy()
        sub["_s"] = sub[val] * sub[wt]
        m = sub.groupby(cluster).agg(S=("_s", "sum"), W=(wt, "sum"))
        R = m.S.sum() / m.W.sum()
        resid = m.S - R * m.W
        se = np.sqrt((resid ** 2).sum()) / m.W.sum()
    return R, se, (R / se if se > 0 else np.nan), m.shape[0]


def cmd_quotecal():
    rows = []
    d = load_quotes()
    d = d[(d.min_to_close >= 1) & (d.min_to_close <= 14)].copy()
    labs = _px_label(PX_BINS)
    d["spread"] = d.yes_ask_close - d.yes_bid_close
    for delay in [0, 1]:
        for side in ["yes", "no"]:
            # selection price = the quote observed at the decision minute
            # fill price     = same minute (delay 0) or the NEXT minute's quote (delay 1)
            if side == "yes":
                sel = d.yes_ask_close.astype(float)
                fil = (d.yes_ask_close if delay == 0 else d.yes_ask_next).astype(float)
                win = d.yes_win
            else:
                sel = 100.0 - d.yes_bid_close.astype(float)
                fil = 100.0 - (d.yes_bid_close if delay == 0 else d.yes_bid_next).astype(float)
                win = 1.0 - d.yes_win
            sub = d.assign(sel=sel, px=fil, win=win)
            sub = sub[(sub.sel > 0) & (sub.sel < 100) & (sub.px > 0) & (sub.px < 100)].copy()
            sub["gross"] = 100.0 * sub.win - sub.px
            sub["fee"] = fee_cents(sub.px.values)
            sub["net"] = sub.gross - sub.fee
            sub["px_lab"] = pd.cut(sub.sel, PX_BINS, labels=labs, right=False).astype(str)
            sub["tau_lab"] = pd.cut(sub.min_to_close * 60 + 30, TAU_BINS, labels=TAU_LAB).astype(str)
            for lab in labs:
                s = sub[sub.px_lab == lab]
                if len(s) < 30:
                    continue
                Rn, sen, tn, nm = _cluster_stats(s, "net")
                Rg, seg, tg, _ = _cluster_stats(s, "gross")
                _emit(rows, "quote_px", delay=delay, side=side, px_bucket=lab,
                      n_obs=len(s), n_markets=nm, avg_px_c=s.px.mean(),
                      avg_spread_c=s.spread.mean(), med_spread_c=s.spread.median(),
                      winrate=s.win.mean(), edge_pp=100 * s.win.mean() - s.px.mean(),
                      gross_c=Rg, t_gross=tg, fee_c=s.fee.mean(), net_c=Rn,
                      se_net=sen, t_net=tn)
            for lab in labs:
                for tl in TAU_LAB:
                    s = sub[(sub.px_lab == lab) & (sub.tau_lab == tl)]
                    if len(s) < 30:
                        continue
                    Rn, sen, tn, nm = _cluster_stats(s, "net")
                    Rg, seg, tg, _ = _cluster_stats(s, "gross")
                    _emit(rows, "quote_px_tau", delay=delay, side=side, px_bucket=lab,
                          tau=tl, n_obs=len(s), n_markets=nm, avg_px_c=s.px.mean(),
                          winrate=s.win.mean(), gross_c=Rg, t_gross=tg,
                          fee_c=s.fee.mean(), net_c=Rn, t_net=tn)
    write(rows)
    q = pd.DataFrame([r for r in rows if r["section"] == "quote_px"])
    pd.set_option("display.width", 220)
    for dl in [0, 1]:
        for sd in ["yes", "no"]:
            print(f"--- delay={dl} side={sd}")
            print(q[(q.delay == dl) & (q.side == sd)][
                ["px_bucket", "n_obs", "n_markets", "avg_px_c", "winrate", "edge_pp",
                 "gross_c", "t_gross", "fee_c", "net_c", "t_net"]].to_string(index=False))


# ---------------------------------------------------------------- 4. model in the wings

# PRE-REGISTERED GRIDS (fixed before any P&L was inspected)
HL_GRID = [0.5, 1.0, 2.0, 4.0, 8.0, 24.0]          # EWMA halflife, hours
K_GRID = [0.5, 0.6, 0.7, 0.8, 0.9, 1.0, 1.1, 1.2, 1.3, 1.4]
MARGIN_GRID = [1.0, 2.0, 3.0, 5.0, 8.0, 12.0]      # cents
ZONES = {"ALL": (0.0, 100.0), "ATM": (10.0, 90.0), "WING": None, "DEEPWING": None}


def _norm_cdf(x):
    from scipy.special import ndtr
    return ndtr(x)


def build_proxy():
    """1-second Bybit tape -> (avg60 at any second, close_ff, 1-min EWMA vol)."""
    b = pd.read_parquet(CORP + "/btc_1s.parquet", columns=["sec", "close_ff", "stale_s"])
    sec0 = int(b.sec.iloc[0])
    c = b.close_ff.to_numpy(dtype=float)
    st = b.stale_s.to_numpy(dtype=float)
    ok = np.isfinite(c)
    # rolling 60s mean of close_ff ending at index i-1 (i.e. window [i-60, i) )
    cs = np.concatenate([[0.0], np.nancumsum(np.where(ok, c, 0.0))])
    on = np.concatenate([[0.0], np.cumsum(ok.astype(float))])
    avg60 = np.full(len(c), np.nan)
    n = len(c)
    idx = np.arange(60, n + 1)
    num = cs[idx] - cs[idx - 60]
    den = on[idx] - on[idx - 60]
    with np.errstate(invalid="ignore", divide="ignore"):
        avg60[idx - 1] = np.where(den > 0, num / den, np.nan)
    # avg60[i] = mean of close_ff over secs [i-59, i]  -> window ending AT i inclusive
    return dict(sec0=sec0, close_ff=c, stale=st, avg60=avg60, n=n)


def minute_vol(prox, halflife_h):
    """EWMA std of 1-minute log returns, indexed by minute; strictly causal."""
    sec0, c, n = prox["sec0"], prox["close_ff"], prox["n"]
    m0 = ((sec0 + 59) // 60) * 60
    msec = np.arange(m0, sec0 + n, 60)
    ci = c[msec - sec0]
    r = np.diff(np.log(ci))
    r = np.nan_to_num(r, nan=0.0, posinf=0.0, neginf=0.0)
    lam = 0.5 ** (1.0 / (halflife_h * 60.0))
    var = np.empty(len(r))
    v = np.nanvar(r[:1440]) if len(r) > 1440 else np.nanvar(r)
    for i in range(len(r)):
        v = lam * v + (1 - lam) * r[i] * r[i]
        var[i] = v
    # var[i] uses returns up to minute i+1 (msec[i+1]); expose as of that minute
    return msec[1:], np.sqrt(var)


def model_panel(prox, hl):
    """market x decision-minute panel with model inputs (no outcome-dependent info)."""
    d = load_quotes()
    d = d[(d.min_to_close >= 2) & (d.min_to_close <= 14)].copy()
    sec0, n = prox["sec0"], prox["n"]
    avg60, cff, stale = prox["avg60"], prox["close_ff"], prox["stale"]
    open_ts = (d.close_ts - 900).to_numpy()
    dec_ts = d.end_period_ts.to_numpy()
    ki = open_ts - 1 - sec0            # avg60 ending at open_ts-1  == window [open-60, open)
    di = dec_ts - sec0
    good = (ki >= 0) & (ki < n) & (di >= 0) & (di < n)
    d = d[good].copy()
    ki, di = ki[good], di[good]
    d["k_proxy"] = avg60[ki]
    d["s_now"] = cff[di]
    d["stale_now"] = stale[di]
    d = d[(d.k_proxy > 0) & (d.s_now > 0) & (d.stale_now >= 0) & (d.stale_now <= 300)].copy()
    msec, sig = minute_vol(prox, hl)
    mi = np.searchsorted(msec, d.end_period_ts.to_numpy(), side="right") - 1
    ok = mi >= 0
    d = d[ok].copy()
    d["sigma_1m"] = sig[mi[ok]]
    d = d[d.sigma_1m > 0].copy()
    d["tau_eff"] = (d.min_to_close - 2.0 / 3.0).clip(lower=0.1)
    d["z"] = np.log(d.s_now / d.k_proxy) / (d.sigma_1m * np.sqrt(d.tau_eff))
    return d


def cmd_model():
    rows = []
    prox = build_proxy()
    panels = {}
    # ---- fit halflife x k on TRAIN half only, by Brier score
    d0 = model_panel(prox, 2.0)
    med = d0.close_ts.median()
    best = None
    for hl in HL_GRID:
        d = model_panel(prox, hl)
        panels[hl] = d
        tr = d[d.close_ts <= med]
        te = d[d.close_ts > med]
        for k in K_GRID:
            p_tr = _norm_cdf(tr.z.to_numpy() / k)
            p_te = _norm_cdf(te.z.to_numpy() / k)
            b_tr = np.mean((p_tr - tr.yes_win.to_numpy()) ** 2)
            b_te = np.mean((p_te - te.yes_win.to_numpy()) ** 2)
            mid_tr = ((tr.yes_bid_close + tr.yes_ask_close) / 200.0).to_numpy()
            mid_te = ((te.yes_bid_close + te.yes_ask_close) / 200.0).to_numpy()
            bm_tr = np.mean((mid_tr - tr.yes_win.to_numpy()) ** 2)
            bm_te = np.mean((mid_te - te.yes_win.to_numpy()) ** 2)
            _emit(rows, "model_fit", halflife_h=hl, k=k, n_train=len(tr), n_test=len(te),
                  brier_train=b_tr, brier_test=b_te,
                  brier_mkt_train=bm_tr, brier_mkt_test=bm_te)
            if best is None or b_tr < best[0]:
                best = (b_tr, hl, k)
    b_tr, HL, KV = best
    print(f"[model] train-selected halflife={HL}h k={KV} (train Brier {b_tr:.5f})")
    d = panels[HL]
    d["p_model"] = _norm_cdf(d.z.to_numpy() / KV)
    d.to_parquet(SCRATCH + "/kb_feegeo_model.parquet")
    _policy_grid(d, rows, med)
    write(rows)


def _zone_mask(px, zone):
    if zone == "ALL":
        return np.ones(len(px), bool)
    if zone == "ATM":
        return (px >= 10.0) & (px <= 90.0)
    if zone == "WING":
        return (px < 10.0) | (px > 90.0)
    if zone == "DEEPWING":
        return (px < 3.0) | (px > 97.0)
    raise ValueError(zone)


def _policy_grid(d, rows, med):
    """One position per market: first decision minute (tau 14->2) where the model
    clears the quoted price by `margin`, restricted to a fee zone.  Hold to settle."""
    d = d.sort_values(["ticker", "min_to_close"], ascending=[True, False])
    for delay in [0, 1]:
        ask_f = d.yes_ask_close if delay == 0 else d.yes_ask_next
        bid_f = d.yes_bid_close if delay == 0 else d.yes_bid_next
        base = d.assign(ask_fill=ask_f.astype(float), bid_fill=bid_f.astype(float))
        base = base[np.isfinite(base.ask_fill) & np.isfinite(base.bid_fill)]
        for margin in MARGIN_GRID:
            buy_yes = base.p_model * 100.0 > base.yes_ask_close + margin
            buy_no = base.p_model * 100.0 < base.yes_bid_close - margin
            sig = base[buy_yes | buy_no].copy()
            sig["side"] = np.where(buy_yes[buy_yes | buy_no], "yes", "no")
            sig["px"] = np.where(sig.side == "yes", sig.ask_fill, 100.0 - sig.bid_fill)
            sig["sel_px"] = np.where(sig.side == "yes", sig.yes_ask_close,
                                     100.0 - sig.yes_bid_close)
            sig = sig[(sig.px > 0) & (sig.px < 100)]
            sig["win"] = np.where(sig.side == "yes", sig.yes_win, 1.0 - sig.yes_win)
            sig["gross"] = 100.0 * sig.win - sig.px
            sig["fee"] = fee_cents(sig.px.values)
            sig["net"] = sig.gross - sig.fee
            for zone in ZONES:
                z = sig[_zone_mask(sig.sel_px.values, zone)]
                # first trigger per market only
                z = z.drop_duplicates("ticker", keep="first")
                for half, sel in [("train", z.close_ts <= med), ("test", z.close_ts > med),
                                  ("all", np.ones(len(z), bool))]:
                    s = z[sel]
                    if len(s) < 20:
                        continue
                    Rn, sen, tn, nm = _cluster_stats(s, "net")
                    Rg, seg, tg, _ = _cluster_stats(s, "gross")
                    _emit(rows, "policy", delay=delay, margin=margin, zone=zone, half=half,
                          n=len(s), n_markets=nm, avg_px_c=s.px.mean(), hit=s.win.mean(),
                          gross_c=Rg, t_gross=tg, fee_c=s.fee.mean(), net_c=Rn, t_net=tn)


# ---------------------------------------------------------------- 5. tick taper

FINE_BINS = [0.05, 0.15, 0.25, 0.45, 0.75, 1.5, 2.5, 3.5, 4.5, 5.5, 6.5, 7.5, 8.5,
             9.5, 10.5, 11.5, 12.5, 14.5, 17.5, 22.5, 30.0, 40.0, 50.0, 60.0, 70.0,
             77.5, 82.5, 85.5, 87.5, 88.5, 89.5, 90.5, 91.5, 92.5, 93.5, 94.5, 95.5,
             96.5, 97.5, 98.5, 99.25, 99.55, 99.75, 99.85, 99.95]


def cmd_tick():
    rows = []
    labs = _px_label(FINE_BINS)
    # ---------- KXBTC15M (tapered_deci_cent)
    d = load_quotes()
    d = d[(d.min_to_close >= 1) & (d.min_to_close <= 14)].copy()
    d = d[(d.yes_bid_close > 0) & (d.yes_ask_close < 100)].copy()   # two-sided only
    d["mid"] = (d.yes_bid_close + d.yes_ask_close) / 2.0
    d["spread"] = d.yes_ask_close - d.yes_bid_close
    d["on_deci"] = (np.abs(d.yes_ask_close * 10 - np.round(d.yes_ask_close * 10)) < 1e-6) & \
                   (np.abs(d.yes_ask_close - np.round(d.yes_ask_close)) > 1e-6)
    d["lab"] = pd.cut(d.mid, FINE_BINS, labels=labs, right=False).astype(str)
    for lab in labs:
        s = d[d.lab == lab]
        if len(s) < 30:
            continue
        Rn, sen, tn, nm = _cluster_stats(s.assign(err=s.yes_win * 100 - s.mid), "err")
        _emit(rows, "tick_spread", series="KXBTC15M", tick_regime="tapered_deci_cent",
              px_bucket=lab, n_obs=len(s), n_events=nm, avg_mid_c=s.mid.mean(),
              med_spread_c=s.spread.median(), mean_spread_c=s.spread.mean(),
              p10_spread_c=s.spread.quantile(.10), frac_spread_le_0p2=(s.spread <= 0.2).mean(),
              frac_quote_off_cent_grid=s.on_deci.mean(),
              winrate=s.yes_win.mean(), mid_err_pp=Rn, t_mid_err=tn,
              fee_at_mid_c=float(fee_cents(s.mid.mean())),
              be_edge_c=float(fee_cents(s.mid.mean())) + s.spread.median() / 2.0)
    # ---------- KXBTCD hourly ladder (linear_cent)
    ls = pd.read_parquet(CORP + "/ladder_snapshots.parquet",
                         columns=["event_id", "close_ts", "minute_ts", "tte_s", "strike",
                                  "yes_bid_c", "yes_ask_c", "mid_c", "spread_c", "stale_s",
                                  "two_sided", "expiration_value"])
    ls = ls[(ls.two_sided) & (ls.tte_s >= 60) & (ls.tte_s <= 3600) & (ls.stale_s <= 600)].copy()
    ls["yes_win"] = (ls.expiration_value > ls.strike).astype(float)
    ls["lab"] = pd.cut(ls.mid_c, FINE_BINS, labels=labs, right=False).astype(str)
    ls["on_deci"] = False
    for lab in labs:
        s = ls[ls.lab == lab]
        if len(s) < 30:
            continue
        Rn, sen, tn, nm = _cluster_stats(s.assign(err=s.yes_win * 100 - s.mid_c),
                                         "err", cluster="event_id")
        _emit(rows, "tick_spread", series="KXBTCD", tick_regime="linear_cent",
              px_bucket=lab, n_obs=len(s), n_events=nm, avg_mid_c=s.mid_c.mean(),
              med_spread_c=s.spread_c.median(), mean_spread_c=s.spread_c.mean(),
              p10_spread_c=s.spread_c.quantile(.10),
              frac_spread_le_0p2=(s.spread_c <= 0.2).mean(),
              frac_quote_off_cent_grid=0.0,
              winrate=s.yes_win.mean(), mid_err_pp=Rn, t_mid_err=tn,
              fee_at_mid_c=float(fee_cents(s.mid_c.mean())),
              be_edge_c=float(fee_cents(s.mid_c.mean())) + s.spread_c.median() / 2.0)
    # ---------- theoretical cost of directional exposure per unit of delta
    from scipy.stats import norm
    for u in np.arange(-4.0, 4.01, 0.125):
        p = 1.0 - norm.cdf(u)
        pc = 100.0 * p
        dens = norm.pdf(u)                      # d p / d(u)  -> delta per sigma of log-spot
        if dens < 1e-9:
            continue
        for reg, tk in [("tapered_deci_cent", float(tick_c(pc, "tapered_deci_cent"))),
                        ("linear_cent", 1.0)]:
            f = float(fee_cents(pc))
            _emit(rows, "delta_cost", tick_regime=reg, u_sigma=u, px_c=pc,
                  delta_pp_per_sigma=100.0 * dens, tick_c=tk, fee_c=f,
                  halfspread_c=tk / 2.0,
                  fee_per_delta=f / (100.0 * dens),
                  spread_per_delta=(tk / 2.0) / (100.0 * dens),
                  total_cost_per_delta=(f + tk / 2.0) / (100.0 * dens))
    write(rows)
    t = pd.DataFrame([r for r in rows if r["section"] == "tick_spread"])
    pd.set_option("display.width", 250)
    for sr in ["KXBTC15M", "KXBTCD"]:
        print(f"--- {sr}")
        print(t[t.series == sr][["px_bucket", "n_obs", "n_events", "avg_mid_c", "med_spread_c",
                                 "mean_spread_c", "frac_spread_le_0p2", "frac_quote_off_cent_grid",
                                 "winrate", "mid_err_pp", "t_mid_err", "be_edge_c"]].to_string(index=False))


# ---------------------------------------------------------------- 6. wing taker on the ladder

def cmd_wingtaker():
    rows = []
    labs = _px_label(FINE_BINS)
    ls = pd.read_parquet(CORP + "/ladder_snapshots.parquet",
                         columns=["event_id", "close_ts", "minute_ts", "tte_s", "strike",
                                  "yes_bid_c", "yes_ask_c", "spread_c", "stale_s",
                                  "two_sided", "expiration_value", "cum_volume"])
    ls = ls[(ls.two_sided) & (ls.tte_s >= 60) & (ls.tte_s <= 3600)].copy()
    ls["yes_win"] = (ls.expiration_value > ls.strike).astype(float)
    ls["day"] = pd.to_datetime(ls.close_ts, unit="s", utc=True).dt.floor("D")
    med = ls.close_ts.median()
    for stale_max, stag in [(0, "fresh"), (60, "le60s"), (600, "le600s")]:
        s0 = ls[ls.stale_s <= stale_max]
        for samp, s1 in [("all_minutes", s0),
                         ("one_per_strike", s0.sort_values("tte_s")
                          .drop_duplicates(["event_id", "strike"], keep="first"))]:
            for side in ["yes", "no"]:
                if side == "yes":
                    px = s1.yes_ask_c.astype(float)
                    win = s1.yes_win
                else:
                    px = 100.0 - s1.yes_bid_c.astype(float)
                    win = 1.0 - s1.yes_win
                sub = s1.assign(px=px, win=win)
                sub = sub[(sub.px > 0) & (sub.px < 100)].copy()
                sub["gross"] = 100.0 * sub.win - sub.px
                sub["fee"] = fee_cents(sub.px.values)
                sub["net"] = sub.gross - sub.fee
                sub["lab"] = pd.cut(sub.px, FINE_BINS, labels=labs, right=False).astype(str)
                for lab in labs:
                    s = sub[sub.lab == lab]
                    if len(s) < 50:
                        continue
                    Rn, sen, tn, ne = _cluster_stats(s, "net", cluster="event_id")
                    Rg, seg, tg, _ = _cluster_stats(s, "gross", cluster="event_id")
                    Rd, sed, td, nd = _cluster_stats(s, "net", cluster="day")
                    h1 = s[s.close_ts <= med]
                    h2 = s[s.close_ts > med]
                    n1 = _cluster_stats(h1, "net", cluster="event_id") if len(h1) > 50 else (np.nan,)*4
                    n2 = _cluster_stats(h2, "net", cluster="event_id") if len(h2) > 50 else (np.nan,)*4
                    _emit(rows, "ladder_taker", stale=stag, sample=samp, side=side,
                          px_bucket=lab, n_obs=len(s), n_events=ne, n_days=nd,
                          avg_px_c=s.px.mean(), winrate=s.win.mean(),
                          gross_c=Rg, t_gross=tg, fee_c=s.fee.mean(),
                          net_c=Rn, t_net_event=tn, t_net_day=td,
                          h1_net=n1[0], h1_t=n1[2], h2_net=n2[0], h2_t=n2[2])
    write(rows)
    t = pd.DataFrame([r for r in rows if r["section"] == "ladder_taker"])
    pd.set_option("display.width", 250)
    for stag in ["le600s", "fresh"]:
        for samp in ["all_minutes", "one_per_strike"]:
            print(f"--- stale={stag} sample={samp}")
            print(t[(t.stale == stag) & (t["sample"] == samp)][
                ["side", "px_bucket", "n_obs", "n_events", "avg_px_c", "winrate", "gross_c",
                 "fee_c", "net_c", "t_net_event", "t_net_day", "h1_net", "h1_t",
                 "h2_net", "h2_t"]].to_string(index=False))


# ---------------------------------------------------------------- 7. deep-wing rare-event stats

def _boot_ratio(df, val, cluster, B=2000, seed=7):
    """cluster bootstrap CI for mean(val) (equal weight per obs, resampling clusters)."""
    rng = np.random.default_rng(seed)
    keys = df[cluster].to_numpy()
    uk, inv = np.unique(keys, return_inverse=True)
    v = df[val].to_numpy(dtype=float)
    sums = np.bincount(inv, weights=v, minlength=len(uk))
    cnts = np.bincount(inv, minlength=len(uk)).astype(float)
    out = np.empty(B)
    n = len(uk)
    for b in range(B):
        idx = rng.integers(0, n, n)
        out[b] = sums[idx].sum() / max(cnts[idx].sum(), 1e-9)
    return float(np.percentile(out, 2.5)), float(np.percentile(out, 97.5)), float((out <= 0).mean())


def _binom_ci(k, n):
    from scipy.stats import beta
    lo = 0.0 if k == 0 else float(beta.ppf(0.025, k, n - k + 1))
    hi = 1.0 if k == n else float(beta.ppf(0.975, k + 1, n - k))
    return lo, hi


def _deep_cell(rows, sec, sub, cluster, **keys):
    if len(sub) < 20:
        return
    px = sub.px.mean()
    win = sub.win.mean()
    fee = float(np.mean(fee_cents(sub.px.values)))
    net = float(sub.net.mean())
    be_loss = (100.0 - px - fee) / 100.0        # loss rate at which net EV = 0
    k = int((sub.win == 0).sum())
    lo, hi = _binom_ci(k, len(sub))
    # cluster-level loss count (an event/market is a "loss event" if any obs lost)
    cl = sub.groupby(cluster).win.min()
    kc, nc = int((cl == 0).sum()), len(cl)
    clo, chi = _binom_ci(kc, nc)
    bl, bh, pneg = _boot_ratio(sub, "net", cluster)
    _emit(rows, sec, n_obs=len(sub), n_clusters=nc, avg_px_c=px, winrate=win,
          n_losses=k, loss_rate=1 - win, be_loss_rate=be_loss,
          loss_ci_lo=lo, loss_ci_hi=hi,
          n_loss_clusters=kc, cluster_loss_rate=kc / nc,
          cluster_loss_ci_lo=clo, cluster_loss_ci_hi=chi,
          gross_c=float(sub.gross.mean()), fee_c=fee, net_c=net,
          boot_lo=bl, boot_hi=bh, boot_p_net_le0=pneg, **keys)


DEEP_THRESH = [97.0, 98.0, 99.0, 99.5, 99.8]


def cmd_deepwing():
    rows = []
    # ---------------- KXBTC15M, quote-based, favourite side
    d = load_quotes()
    d = d[(d.min_to_close >= 1) & (d.min_to_close <= 14)].copy()
    for thr in DEEP_THRESH:
        for side in ["yes", "no"]:
            px = d.yes_ask_close if side == "yes" else 100.0 - d.yes_bid_close
            win = d.yes_win if side == "yes" else 1.0 - d.yes_win
            s = d.assign(px=px.astype(float), win=win)
            s = s[(s.px >= thr) & (s.px < 100)].copy()
            s["gross"] = 100.0 * s.win - s.px
            s["net"] = s.gross - fee_cents(s.px.values)
            for samp, ss in [("all_min", s),
                             ("first_per_mkt", s.sort_values("min_to_close", ascending=False)
                              .drop_duplicates("ticker", keep="first"))]:
                for tb in ["ALL"] + TAU_LAB:
                    t = ss if tb == "ALL" else ss[pd.cut(ss.min_to_close * 60 + 30, TAU_BINS,
                                                         labels=TAU_LAB).astype(str) == tb]
                    _deep_cell(rows, "deep_15m", t, "ticker", thr=thr, side=side,
                               sample=samp, tau=tb)
            # mirror: buy the LONGSHOT at <= 100-thr
            sl = d.assign(px=(100.0 - px).astype(float), win=1.0 - win)
            sl = sl[(sl.px > 0) & (sl.px <= 100 - thr)].copy()
            sl["gross"] = 100.0 * sl.win - sl.px
            sl["net"] = sl.gross - fee_cents(sl.px.values)
            _deep_cell(rows, "deep_15m_longshot", sl, "ticker", thr=100 - thr, side=side,
                       sample="all_min", tau="ALL")

    # ---------------- KXBTCD hourly ladder, quote-based, with a CAUSAL universe filter
    ls = pd.read_parquet(CORP + "/ladder_snapshots.parquet",
                         columns=["event_id", "close_ts", "minute_ts", "tte_s", "strike",
                                  "yes_bid_c", "yes_ask_c", "stale_s", "two_sided",
                                  "expiration_value", "cum_volume"])
    ls = ls[(ls.two_sided) & (ls.tte_s >= 60) & (ls.tte_s <= 3600)].copy()
    ls["yes_win"] = (ls.expiration_value > ls.strike).astype(float)
    for uni, lu in [("traded_so_far", ls[ls.cum_volume > 0]), ("all_band", ls)]:
        for stale_max, stag in [(60, "le60s"), (600, "le600s")]:
            lz = lu[lu.stale_s <= stale_max]
            for thr in [96.0, 97.0, 98.0, 99.0]:
                for side in ["yes", "no"]:
                    px = lz.yes_ask_c if side == "yes" else 100.0 - lz.yes_bid_c
                    win = lz.yes_win if side == "yes" else 1.0 - lz.yes_win
                    s = lz.assign(px=px.astype(float), win=win)
                    s = s[(s.px >= thr) & (s.px < 100)].copy()
                    s["gross"] = 100.0 * s.win - s.px
                    s["net"] = s.gross - fee_cents(s.px.values)
                    for samp, ss in [("all_min", s),
                                     ("one_per_strike_mid", s.assign(
                                         _d=(s.tte_s - 1800).abs()).sort_values("_d")
                                      .drop_duplicates(["event_id", "strike"], keep="first"))]:
                        _deep_cell(rows, "deep_ladder", ss, "event_id", universe=uni,
                                   stale=stag, thr=thr, side=side, sample=samp)
                    # mirror longshot
                    sl = lz.assign(px=(100.0 - px).astype(float), win=1.0 - win)
                    sl = sl[(sl.px > 0) & (sl.px <= 100 - thr)].copy()
                    sl["gross"] = 100.0 * sl.win - sl.px
                    sl["net"] = sl.gross - fee_cents(sl.px.values)
                    _deep_cell(rows, "deep_ladder_longshot", sl, "event_id", universe=uni,
                               stale=stag, thr=100 - thr, side=side, sample="all_min")
    write(rows)
    t = pd.DataFrame([r for r in rows if r["section"] == "deep_ladder"])
    pd.set_option("display.width", 250)
    print(t[(t["sample"] == "all_min")][
        ["universe", "stale", "thr", "side", "n_obs", "n_clusters", "avg_px_c", "winrate",
         "n_losses", "loss_rate", "be_loss_rate", "n_loss_clusters", "gross_c", "fee_c",
         "net_c", "boot_lo", "boot_hi", "boot_p_net_le0"]].to_string(index=False))


# ---------------------------------------------------------------- 8. multi-leg fee geometry

def cmd_multileg():
    """Is there a cheaper way to buy an ATM exposure out of wing-priced legs?

    fee(C contracts at price p) = 0.07 * C * p * (1-p) = 0.07 * C * Var(payoff).
    For ANY portfolio of binaries the venue charges 0.07 * sum_i |c_i| * Var(leg_i)
    -- GROSS leg variance, never net portfolio variance.  For a ladder decomposition
    of a single digital into n disjoint buckets with probabilities q_j summing to P:
        fee_repl - fee_direct = 0.07 * (P^2 - sum_j q_j^2)  >= 0, always.
    """
    rows = []
    # ---- 8a. n-way bucket decomposition of one digital
    for P in [0.02, 0.05, 0.10, 0.20, 0.30, 0.50, 0.70, 0.90, 0.95, 0.98]:
        direct = 0.07 * P * (1 - P) * 100.0
        for n in [1, 2, 3, 5, 10, 20, 40]:
            q = P / n
            repl = n * 0.07 * q * (1 - q) * 100.0
            _emit(rows, "multileg_decomp", P=P, n_legs=n, direct_fee_c=direct,
                  repl_fee_c=repl, excess_fee_c=repl - direct,
                  ratio=repl / direct,
                  extra_halfspreads_1c=(n - 1) * 0.5,
                  total_extra_c=(repl - direct) + (n - 1) * 0.5)
    # ---- 8b. best possible 2-leg replication of a digital worth P (grid over the
    #          upper leg's probability); shows the infimum is the direct fee itself
    for P in [0.05, 0.20, 0.50, 0.80, 0.95]:
        direct = 0.07 * P * (1 - P) * 100.0
        best, bestpa = None, None
        for pa in np.arange(P, 1.0001, 0.005):
            pb = pa - P
            f = 0.07 * (pa * (1 - pa) + pb * (1 - pb)) * 100.0
            if best is None or f < best:
                best, bestpa = f, pa
        _emit(rows, "multileg_2leg", P=P, direct_fee_c=direct, best_2leg_fee_c=best,
              best_upper_leg_p=bestpa, ratio=best / direct)
    # ---- 8c. cross-series bucket arb budget (KXBTC bucket == KXBTCD(A) - KXBTCD(B))
    for q, pa in [(0.02, 0.55), (0.05, 0.55), (0.05, 0.90), (0.10, 0.60), (0.20, 0.70)]:
        pb = pa - q
        f = 0.07 * (q * (1 - q) + pa * (1 - pa) + pb * (1 - pb)) * 100.0
        _emit(rows, "multileg_xseries", bucket_p=q, digA_p=pa, digB_p=pb,
              three_leg_fee_c=f, three_halfspreads_c=1.5, total_cost_c=f + 1.5,
              cost_as_pct_of_bucket_price=100.0 * (f + 1.5) / (q * 100.0))
    # ---- 8d. empirical: 2-leg vertical spread on the real KXBTCD ladder
    ls = pd.read_parquet(CORP + "/ladder_snapshots.parquet",
                         columns=["event_id", "minute_ts", "tte_s", "strike", "yes_bid_c",
                                  "yes_ask_c", "two_sided", "stale_s"])
    ls = ls[(ls.two_sided) & (ls.tte_s >= 300) & (ls.tte_s <= 3600) & (ls.stale_s <= 300)]
    ls = ls.sort_values(["event_id", "minute_ts", "strike"])
    key = ls.groupby(["event_id", "minute_ts"])
    recs = []
    for (_, _), c in key:
        if len(c) < 2:
            continue
        a = c.iloc[:-1].reset_index(drop=True)   # lower strike (leg you buy)
        b = c.iloc[1:].reset_index(drop=True)    # next strike up (leg you sell)
        buy_px = a.yes_ask_c.values              # taker buys YES at strike A
        sell_px = 100.0 - b.yes_bid_c.values     # taker sells YES at B == buys NO at 100-bid
        bucket_p = (a.yes_bid_c.values + a.yes_ask_c.values) / 2.0 - \
                   (b.yes_bid_c.values + b.yes_ask_c.values) / 2.0
        two_leg_fee = fee_cents(buy_px) + fee_cents(sell_px)
        two_leg_spread = (a.yes_ask_c.values - a.yes_bid_c.values) / 2.0 + \
                         (b.yes_ask_c.values - b.yes_bid_c.values) / 2.0
        one_leg_fee = fee_cents(np.clip(bucket_p, 0.01, 99.99))
        recs.append(pd.DataFrame(dict(bucket_p=bucket_p, two_leg_fee=two_leg_fee,
                                      one_leg_fee=one_leg_fee, two_leg_spread=two_leg_spread)))
    e = pd.concat(recs, ignore_index=True)
    e = e[(e.bucket_p > 0) & (e.bucket_p < 100)]
    e["lab"] = pd.cut(e.bucket_p, [0, 1, 2, 3, 5, 8, 12, 20, 35, 100],
                      labels=["0-1", "1-2", "2-3", "3-5", "5-8", "8-12", "12-20", "20-35",
                              "35-100"]).astype(str)
    for lab, s in e.groupby("lab"):
        _emit(rows, "multileg_ladder", bucket_bucket=lab, n=len(s),
              mean_bucket_p_c=s.bucket_p.mean(),
              two_leg_fee_c=s.two_leg_fee.mean(), one_leg_fee_c=s.one_leg_fee.mean(),
              fee_ratio=s.two_leg_fee.mean() / s.one_leg_fee.mean(),
              two_leg_halfspread_c=s.two_leg_spread.mean(),
              two_leg_total_cost_c=(s.two_leg_fee + s.two_leg_spread).mean(),
              cost_as_pct_of_bucket=100.0 * (s.two_leg_fee + s.two_leg_spread).mean()
              / s.bucket_p.mean())
    write(rows)
    for sec in ["multileg_decomp", "multileg_2leg", "multileg_xseries", "multileg_ladder"]:
        d = pd.DataFrame([r for r in rows if r["section"] == sec])
        print(f"--- {sec}")
        print(d.drop(columns=["section"]).to_string(index=False))


# ---------------------------------------------------------------- 9. longshot mirror + drift split

def cmd_mirror():
    """Buy the CHEAP side at its own quoted ask (a real trade, not the negated
    favourite), and split each result into a tick-symmetric and a directional part."""
    rows = []
    d = load_quotes()
    d = d[(d.min_to_close >= 1) & (d.min_to_close <= 14)].copy()
    for thr in [0.2, 0.5, 1.0, 2.0, 3.0]:
        for side in ["yes", "no"]:
            px = d.yes_ask_close if side == "yes" else 100.0 - d.yes_bid_close
            win = d.yes_win if side == "yes" else 1.0 - d.yes_win
            s = d.assign(px=px.astype(float), win=win)
            s = s[(s.px > 0) & (s.px <= thr)].copy()
            s["gross"] = 100.0 * s.win - s.px
            s["net"] = s.gross - fee_cents(s.px.values)
            _deep_cell(rows, "mirror_15m", s, "ticker", thr=thr, side=side, series="KXBTC15M")
    ls = pd.read_parquet(CORP + "/ladder_snapshots.parquet",
                         columns=["event_id", "close_ts", "tte_s", "strike", "yes_bid_c",
                                  "yes_ask_c", "stale_s", "two_sided", "expiration_value",
                                  "cum_volume"])
    ls = ls[(ls.two_sided) & (ls.tte_s >= 60) & (ls.tte_s <= 3600) & (ls.stale_s <= 60)].copy()
    ls["yes_win"] = (ls.expiration_value > ls.strike).astype(float)
    for uni, lu in [("traded_so_far", ls[ls.cum_volume > 0]), ("all_band", ls)]:
        for thr in [1.0, 2.0, 3.0, 4.0]:
            for side in ["yes", "no"]:
                px = lu.yes_ask_c if side == "yes" else 100.0 - lu.yes_bid_c
                win = lu.yes_win if side == "yes" else 1.0 - lu.yes_win
                s = lu.assign(px=px.astype(float), win=win)
                s = s[(s.px > 0) & (s.px <= thr)].copy()
                s["gross"] = 100.0 * s.win - s.px
                s["net"] = s.gross - fee_cents(s.px.values)
                _deep_cell(rows, "mirror_ladder", s, "event_id", thr=thr, side=side,
                           universe=uni, series="KXBTCD")
    write(rows)
    for sec in ["mirror_15m", "mirror_ladder"]:
        d2 = pd.DataFrame([r for r in rows if r["section"] == sec])
        print(f"--- {sec}")
        cols = [c for c in ["thr", "side", "universe", "n_obs", "n_clusters", "avg_px_c",
                            "winrate", "n_losses", "gross_c", "fee_c", "net_c", "boot_lo",
                            "boot_hi", "boot_p_net_le0"] if c in d2.columns]
        print(d2[cols].to_string(index=False))


FAV_BANDS = [(1, 3), (3, 6), (6, 9), (9, 13), (13, 17), (17, 22), (22, 30), (30, 40), (40, 50)]
FAV_TAUS = {"1-2m": (1, 2), "2-4m": (2, 4), "4-6m": (4, 6), "6-9m": (6, 9),
            "9-12m": (9, 12), "12-15m": (12, 14)}


def cmd_favgrid():
    """The whole 9 x 6 grid for the buy-the-FAVOURITE taker policy (both directions
    pooled so BTC drift cancels), with split halves, an ATM-fee counterfactual and
    Benjamini-Hochberg over all cells.  Report the grid, never the best cell."""
    from scipy.stats import norm
    rows = []
    d = load_quotes()
    d = d[(d.min_to_close >= 1) & (d.min_to_close <= 14)].copy()
    med = d.close_ts.median()
    for lo, hi in FAV_BANDS:
        for tb, (t0, t1) in FAV_TAUS.items():
            s0 = d[(d.min_to_close >= t0) & (d.min_to_close <= t1)]
            a = s0[(s0.yes_ask_close >= lo) & (s0.yes_ask_close < hi)].copy()
            a["px"] = 100 - a.yes_bid_close
            a["win"] = 1 - a.yes_win
            b = s0[((100 - s0.yes_bid_close) >= lo) & ((100 - s0.yes_bid_close) < hi)].copy()
            b["px"] = b.yes_ask_close
            b["win"] = b.yes_win
            s = pd.concat([a, b])
            if len(s) < 150:
                continue
            s["gross"] = 100 * s.win - s.px
            s["net"] = s.gross - fee_cents(s.px.values)
            Rn, _, tn, nm = _cluster_stats(s, "net")
            Rg, _, tg, _ = _cluster_stats(s, "gross")
            h1, h2 = s[s.close_ts <= med], s[s.close_ts > med]
            r1 = _cluster_stats(h1, "net") if len(h1) > 50 else (np.nan,) * 4
            r2 = _cluster_stats(h2, "net") if len(h2) > 50 else (np.nan,) * 4
            rows.append(dict(section="fav_grid", longshot_band=f"{lo}-{hi}", tau=tb,
                             n=len(s), n_markets=nm, fav_px_c=s.px.mean(),
                             gross_c=Rg, t_gross=tg,
                             fee_c=float(np.mean(fee_cents(s.px.values))), net_c=Rn, t_net=tn,
                             h1_net=r1[0], h1_t=r1[2], h2_net=r2[0], h2_t=r2[2],
                             net_at_ATM_fee_c=Rg - 1.75))
    g = pd.DataFrame(rows)
    g["p_one_sided"] = 1 - norm.cdf(g.t_net)
    g = g.sort_values("p_one_sided").reset_index(drop=True)
    g["bh_thresh"] = (g.index + 1) / len(g) * 0.05
    g["bh_reject"] = g.p_one_sided <= g.bh_thresh
    g["bonferroni_reject"] = g.p_one_sided <= 0.05 / len(g)
    write(g.to_dict("records"))
    print(f"cells={len(g)} positive gross={int((g.gross_c>0).sum())} positive net={int((g.net_c>0).sum())} "
          f"BH survivors={int(g.bh_reject.sum())} Bonferroni={int(g.bonferroni_reject.sum())}")
    print(g.head(10).round(3).to_string(index=False))


def cmd_final():
    """(a) drift-stripped deep-favourite basket, (b) BH over the policy grid,
    (c) empirical-spread cost-per-delta, (d) the fee+spread 'moat' that separates
    the maker edge from the taker edge on the SAME quote panel."""
    rows = []
    # ---- (a) symmetric (tick) vs antisymmetric (drift) split, both series
    d = load_quotes()
    d = d[(d.min_to_close >= 1) & (d.min_to_close <= 14)].copy()
    ls = pd.read_parquet(CORP + "/ladder_snapshots.parquet",
                         columns=["event_id", "close_ts", "tte_s", "strike", "yes_bid_c",
                                  "yes_ask_c", "stale_s", "two_sided", "expiration_value",
                                  "cum_volume"])
    ls = ls[(ls.two_sided) & (ls.tte_s >= 60) & (ls.tte_s <= 3600) & (ls.stale_s <= 60)
            & (ls.cum_volume > 0)].copy()
    ls["yes_win"] = (ls.expiration_value > ls.strike).astype(float)

    def sides(df, thr, ask_col, bid_col, wincol, cluster):
        out = []
        for side in ["yes", "no"]:
            px = df[ask_col] if side == "yes" else 100.0 - df[bid_col]
            win = df[wincol] if side == "yes" else 1.0 - df[wincol]
            s = df.assign(px=px.astype(float), win=win)
            s = s[(s.px >= thr) & (s.px < 100)].copy()
            s["net"] = 100.0 * s.win - s.px - fee_cents(s.px.values)
            s["side"] = side
            out.append(s)
        return out

    for label, df, ac, bc, wc, cl, thrs in [
            ("KXBTC15M", d, "yes_ask_close", "yes_bid_close", "yes_win", "ticker",
             [97.0, 98.0, 99.0, 99.5]),
            ("KXBTCD", ls, "yes_ask_c", "yes_bid_c", "yes_win", "event_id",
             [96.0, 97.0, 98.0, 99.0])]:
        for thr in thrs:
            sy, sn = sides(df, thr, ac, bc, wc, cl)
            if len(sy) < 50 or len(sn) < 50:
                continue
            wy, wn = 0.5 / len(sy), 0.5 / len(sn)
            pool = pd.concat([sy.assign(w=wy), sn.assign(w=wn)])
            sym = (pool.net * pool.w).sum() / pool.w.sum()
            anti = (sy.net.mean() - sn.net.mean()) / 2.0
            # cluster bootstrap on the symmetric (drift-neutral) basket
            rng = np.random.default_rng(11)
            keys = pool[cl].to_numpy()
            uk, inv = np.unique(keys, return_inverse=True)
            num = np.bincount(inv, weights=(pool.net * pool.w).to_numpy(), minlength=len(uk))
            den = np.bincount(inv, weights=pool.w.to_numpy(), minlength=len(uk))
            bs = np.empty(2000)
            for b in range(2000):
                i = rng.integers(0, len(uk), len(uk))
                bs[b] = num[i].sum() / max(den[i].sum(), 1e-12)
            _emit(rows, "symmetric", series=label, thr=thr, n_yes=len(sy), n_no=len(sn),
                  n_clusters=len(uk), net_yes=sy.net.mean(), net_no=sn.net.mean(),
                  symmetric_net_c=sym, antisymmetric_c=anti,
                  boot_lo=float(np.percentile(bs, 2.5)), boot_hi=float(np.percentile(bs, 97.5)),
                  boot_p_le0=float((bs <= 0).mean()))
    # ---- (b) Benjamini-Hochberg over the pre-registered policy grid (test half only)
    pol = pd.read_json(JSONL, lines=True)
    pol = pol[(pol.section == "policy") & (pol.half == "test")].copy()
    from scipy.stats import norm as _n
    pol["p_one_sided"] = 1.0 - _n.cdf(pol.t_net.astype(float))
    pol = pol.sort_values("p_one_sided").reset_index(drop=True)
    m = len(pol)
    pol["bh_thresh"] = (pol.index + 1) / m * 0.05
    pol["bh_reject"] = pol.p_one_sided <= pol.bh_thresh
    pol["bonferroni_reject"] = pol.p_one_sided <= 0.05 / m
    for _, r in pol.iterrows():
        _emit(rows, "policy_bh", delay=r.delay, margin=r.margin, zone=r.zone, n=r.n,
              net_c=r.net_c, t_net=r.t_net, p_one_sided=r.p_one_sided,
              bh_thresh=r.bh_thresh, bh_reject=bool(r.bh_reject),
              bonferroni_reject=bool(r.bonferroni_reject), n_tests=m)
    # ---- (c) empirical-spread cost per unit of delta (KXBTC15M observed spreads)
    obs = pd.read_json(JSONL, lines=True)
    obs = obs[(obs.section == "tick_spread") & (obs.series == "KXBTC15M")]
    from scipy.stats import norm
    for _, r in obs.iterrows():
        p = float(r.avg_mid_c) / 100.0
        if not (1e-6 < p < 1 - 1e-6):
            continue
        u = norm.ppf(1 - p)
        dens = norm.pdf(u) * 100.0            # pp of prob per sigma of log-spot
        if dens < 1e-4:
            continue
        hs = float(r.mean_spread_c) / 2.0
        f = float(fee_cents(r.avg_mid_c))
        _emit(rows, "delta_cost_emp", px_bucket=r.px_bucket, avg_mid_c=r.avg_mid_c,
              u_sigma=u, delta_pp_per_sigma=dens, mean_spread_c=r.mean_spread_c,
              fee_c=f, fee_per_delta=f / dens, spread_per_delta=hs / dens,
              total_cost_per_delta=(f + hs) / dens)
    # ---- (d) the moat: same quote panel, maker sells the longshot vs taker buys the favourite
    for lo, hi in [(3, 9), (11, 17), (18, 25), (30, 45), (45, 55)]:
        s = d[(d.yes_ask_close >= lo) & (d.yes_ask_close <= hi)].copy()
        if len(s) < 100:
            continue
        s["maker_gross"] = s.yes_ask_close - 100.0 * s.yes_win        # sell YES at ask, fee 0
        s["taker_fav_gross"] = s.yes_bid_close - 100.0 * s.yes_win    # buy NO at 100-bid
        s["taker_fav_net"] = s.taker_fav_gross - fee_cents(100.0 - s.yes_bid_close.values)
        Rm, _, tm, nm = _cluster_stats(s, "maker_gross")
        Rt, _, tt, _ = _cluster_stats(s, "taker_fav_net")
        Rtg, _, ttg, _ = _cluster_stats(s, "taker_fav_gross")
        _emit(rows, "moat", ask_lo=lo, ask_hi=hi, n_obs=len(s), n_markets=nm,
              avg_ask_c=s.yes_ask_close.mean(), avg_spread_c=(s.yes_ask_close - s.yes_bid_close).mean(),
              maker_gross_c=Rm, t_maker=tm, taker_fav_gross_c=Rtg, t_taker_gross=ttg,
              fee_c=float(np.mean(fee_cents(100.0 - s.yes_bid_close.values))),
              taker_fav_net_c=Rt, t_taker_net=tt,
              moat_c=float(np.mean(fee_cents(100.0 - s.yes_bid_close.values))) +
              (s.yes_ask_close - s.yes_bid_close).mean())
    write(rows)
    for sec in ["symmetric", "moat"]:
        dd = pd.DataFrame([r for r in rows if r["section"] == sec])
        print(f"--- {sec}")
        print(dd.drop(columns=["section"]).to_string(index=False))
    bh = pd.DataFrame([r for r in rows if r["section"] == "policy_bh"])
    print(f"--- policy_bh: {int(bh.bh_reject.sum())} of {len(bh)} test-half cells survive BH(0.05); "
          f"{int(bh.bonferroni_reject.sum())} survive Bonferroni; best p={bh.p_one_sided.min():.3f}")
    dce = pd.DataFrame([r for r in rows if r["section"] == "delta_cost_emp"])
    print("--- delta_cost_emp (min = cheapest place to buy directional exposure)")
    print(dce.sort_values("total_cost_per_delta").head(12)[
        ["px_bucket", "avg_mid_c", "u_sigma", "mean_spread_c", "fee_c",
         "fee_per_delta", "spread_per_delta", "total_cost_per_delta"]].round(4).to_string(index=False))


def cmd_all():
    if os.path.exists(JSONL):
        os.remove(JSONL)
    for c in ["tapecal", "feemap", "quotecal", "model", "tick", "wingtaker",
              "deepwing", "multileg", "mirror", "favgrid", "final"]:
        print(f"\n######## {c}")
        globals()["cmd_" + c]()


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "feemap"
    globals()["cmd_" + cmd]()

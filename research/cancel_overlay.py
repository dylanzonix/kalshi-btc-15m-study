"""Cancel-on-spot-move overlay for the KXBTC15M maker FLB ladder (follow-up #3
of findings/kalshi-flb-maker.md).

Question: the base ladder abandons the final 4 minutes (tau_stop=4) because
fills there lose -8.4c/ct to informed takers. If "informed" mostly means
"watching BTC move faster than resting makers cancel", a maker who cancels the
threatened side within 1-5s of an adverse spot move could keep resting to
expiry and recover part of that band. Offline backtest, no API calls:

  1. Spot path: Bybit BTCUSDT perp tick archives -> 1s last-price series
     (12 days from the bybit-tick study in data/bybit_ticks/ + 5 more days
     downloaded to data/cancel_overlay/), rolling 1s-return sigma (300s window
     lagged so the signal window never contaminates its own normalizer).
  2. Tape: the FLB study's 952-market /markets/trades cache (scratchpad,
     complete tapes, integrity verified in that study). Subset = markets whose
     full life + 400s warmup is covered by a downloaded spot day.
  3. Warning analysis: for every final-4-min longshot print (11-17c), the
     side-adverse spot z-move in the seconds before the print, split by
     whether the longshot won (maker loss) or lost (maker profit).
  4. Policy sim: extend the base ladder past T-4 with a cancel-on-move rule:
     from T-4 monitor each second u; if adverse z(u;w) >= thr for side s,
     cancel s's asks effective u+latency. Fills/crossings before the
     effective cancel still hit us (we never win a race we didn't start
     early). Sweep thr x window x latency, decompose avoided losses vs
     forgone winners, compare to the hard T-4 cutoff.

Side conventions (strike_type=greater_or_equal on all 952 markets):
  YES longshot: spot below strike, adverse move for the maker short YES = UP.
  NO  longshot: spot above strike, adverse move for the maker short NO = DOWN.

Usage: .venv/bin/python research/cancel_overlay.py [spot|analyze]
"""
import glob
import json
import os
import sys

import duckdb
import numpy as np
import pandas as pd

ROOT = "/home/user/quant"
SCRATCH = ("/tmp/claude-1000/-home-user-quant/"
           "54e10503-a72d-40c1-a406-f79320afa684/scratchpad")
TAPE_DIR = os.path.join(SCRATCH, "tapes")
MARKETS_F = os.path.join(SCRATCH, "kxbtc15m_markets.jsonl")
DEPTH_F = os.path.join(SCRATCH, "depth_levels.csv")
SPOT_CACHE = os.path.join(ROOT, "data", "cancel_overlay", "spot_1s.parquet")
TICK_DIRS = [os.path.join(ROOT, "data", "bybit_ticks"),
             os.path.join(ROOT, "data", "cancel_overlay")]

# ---- sweep grid ----
WINDOWS = [10, 30, 60]            # seconds of spot move measured
THRESHOLDS = [1.5, 2.0, 2.5, 3.0, 4.0]   # z of the w-second move
KDIST = [0.75, 1.0, 1.5, 2.0, 2.5]  # moneyness trigger: dist < k*sigma*sqrt(tau)
LATENCIES = [0.0, 1.0, 3.0, 5.0]  # s from signal-second end to cancel done
SIG_WIN = 300                     # sigma: trailing 300s of 1s log returns
SIG_LAG = 61                      # ... ending 61s before u (> max window)
SIG_FLOOR = 1e-5                  # log-ret floor (0.1bp/s) against dead calm
LEVELS = list(range(11, 18))      # the ladder levels
S = 1000.0                        # contracts per level per side (base study)
TAU_BASE = 240.0                  # base ladder hard cutoff (seconds)

EPOCH = pd.Timestamp(0, tz="UTC")


def tick_days():
    out = {}
    for d in TICK_DIRS:
        for f in glob.glob(os.path.join(d, "BTCUSDT????-??-??.csv.gz")):
            out[os.path.basename(f)[7:17]] = f
    return dict(sorted(out.items()))


def build_spot():
    """1s bars per day -> single parquet with sec, close, plus per-day row
    counts printed for integrity."""
    days = tick_days()
    frames = []
    for day, path in days.items():
        q = f"""
        SELECT CAST(floor(timestamp) AS BIGINT) AS sec,
               arg_max(price, timestamp) AS close, count(*) AS ntr
        FROM read_csv_auto('{path}')
        GROUP BY sec ORDER BY sec
        """
        df = duckdb.sql(q).df()
        d0 = int(pd.Timestamp(day, tz="UTC").timestamp())
        cov = len(df) / 86400.0
        print(f"{day}: {df.ntr.sum():>9.0f} trades, sec coverage {cov:.3f}, "
              f"range [{df.sec.min()-d0},{df.sec.max()-d0}]", flush=True)
        frames.append(df[["sec", "close"]])
    allb = pd.concat(frames, ignore_index=True).sort_values("sec")
    allb = allb.drop_duplicates("sec")
    allb.to_parquet(SPOT_CACHE, index=False)
    print(f"wrote {SPOT_CACHE} rows={len(allb)}")


class SpotIndex:
    """Contiguous 1s spot blocks with lagged rolling sigma and w-second
    log-move arrays. Lookup by epoch second."""

    def __init__(self):
        df = pd.read_parquet(SPOT_CACHE)
        sec = df.sec.values
        brk = np.where(np.diff(sec) > 120)[0]  # >2min gap = new block
        starts = np.r_[0, brk + 1]
        ends = np.r_[brk, len(sec) - 1]
        self.blocks = []
        for a, b in zip(starts, ends):
            s0, s1 = int(sec[a]), int(sec[b])
            full = np.arange(s0, s1 + 1)
            px = pd.Series(df.close.values[a:b + 1], index=sec[a:b + 1]) \
                .reindex(full).ffill().values
            ln = np.log(px)
            lr = pd.Series(np.diff(ln, prepend=ln[0]))
            sig = lr.rolling(SIG_WIN, min_periods=200).std() \
                .shift(SIG_LAG).clip(lower=SIG_FLOOR).values
            mv = {w: ln - np.r_[np.full(w, np.nan), ln[:-w]] for w in WINDOWS}
            self.blocks.append(dict(s0=s0, s1=s1, ln=ln, sig=sig, mv=mv,
                                    px=px))

    def cover(self, t0, t1):
        for b in self.blocks:
            if b["s0"] <= t0 and t1 <= b["s1"]:
                return b
        return None


def load_markets():
    ms = [json.loads(l) for l in open(MARKETS_F)]
    mk = pd.DataFrame(ms)
    mk = mk[mk.result.isin(["yes", "no"])].copy()
    for c in ("open_time", "close_time"):
        mk[c + "_s"] = (pd.to_datetime(mk[c], utc=True) - EPOCH) \
            .dt.total_seconds()
    mk["exp_val"] = pd.to_numeric(mk.expiration_value, errors="coerce")
    return mk


def load_tape():
    parts = sorted(glob.glob(os.path.join(TAPE_DIR, "part_*.parquet")))
    df = pd.concat([pd.read_parquet(p) for p in parts], ignore_index=True)
    df["t"] = (pd.to_datetime(df.created_time, format="mixed", utc=True)
               - EPOCH).dt.total_seconds()
    return df


def analyze():
    pd.set_option("display.width", 240)
    spot = SpotIndex()
    mk = load_markets()
    tape = load_tape()
    have = set(tape.ticker.unique())
    mk = mk[mk.ticker.isin(have)].copy()

    # ---- subset: markets fully covered by spot (incl 400s sigma warmup) ----
    rows_align = []
    cov = {}
    for m in mk.itertuples():
        b = spot.cover(m.open_time_s - (SIG_WIN + SIG_LAG + 60),
                       m.close_time_s)
        if b is not None:
            cov[m.ticker] = b
    mk = mk[mk.ticker.isin(cov)].copy()
    print(f"markets with spot coverage: {len(mk)}")

    # ---- alignment check: bybit price at close vs expiration_value ----
    for m in mk.itertuples():
        b = cov[m.ticker]
        px = b["px"][int(m.close_time_s) - b["s0"]]
        pred = "yes" if px >= m.floor_strike else "no"
        rows_align.append(dict(ticker=m.ticker, bybit_close=px,
                               exp_val=m.exp_val,
                               basis_bps=(px / m.exp_val - 1) * 1e4,
                               agree=int(pred == m.result)))
    al = pd.DataFrame(rows_align)
    print(f"alignment: median |basis| {al.basis_bps.abs().median():.1f}bps, "
          f"p90 {al.basis_bps.abs().quantile(.9):.1f}bps, result agreement "
          f"{al.agree.mean():.3f} (n={len(al)})")

    tape = tape[tape.ticker.isin(cov)].merge(
        mk[["ticker", "close_time_s", "result", "floor_strike"]], on="ticker")
    tape["tau_s"] = tape.close_time_s - tape.t
    tape = tape[tape.tau_s > 0].copy()
    tape["side"] = np.where(tape.taker_yes == 1, "yes", "no")
    tape["q_dc"] = np.where(tape.taker_yes == 1, tape.yp_dc,
                            1000 - tape.yp_dc)
    tape["win"] = np.where(tape.side == "yes",
                           (tape.result == "yes").astype(int),
                           (tape.result == "no").astype(int))
    tape["p_c"] = (tape.q_dc / 10).round().astype(int)

    # ================= part 3: warning analysis on raw prints =============
    ls = tape[(tape.p_c >= 11) & (tape.p_c <= 17)
              & (tape.tau_s <= 270)].copy()
    warn_rows = []
    for tk, g in ls.groupby("ticker"):
        b = cov[tk]
        s0 = b["s0"]
        lnK = np.log(g.floor_strike.iloc[0])
        for r in g.itertuples():
            u = int(np.floor(r.t)) - 1 - s0   # last full second before print
            if u < 0:
                continue
            d = 1.0 if r.side == "yes" else -1.0
            # moneyness of the longshot: distance to strike in sigma*sqrt(tau)
            dist = d * (lnK - b["ln"][u])
            mny = dist / (b["sig"][u] * np.sqrt(max(r.tau_s, 1.0)))
            rec = dict(ticker=tk, t=r.t, tau_s=r.tau_s, side=r.side,
                       p_c=r.p_c, count=r.count, win=r.win, mny=mny)
            for w in WINDOWS:
                z = d * b["mv"][w][u] / (b["sig"][u] * np.sqrt(w))
                rec[f"z{w}"] = z
                # earliest warning: first sec in [u-120, u] with z>=2
                lo = max(0, u - 120)
                zs = d * b["mv"][w][lo:u + 1] / (b["sig"][lo:u + 1]
                                                 * np.sqrt(w))
                hit = np.where(zs >= 2.0)[0]
                rec[f"lead{w}"] = (r.t - (s0 + lo + hit[0])) if len(hit) \
                    else np.nan
            warn_rows.append(rec)
    wr = pd.DataFrame(warn_rows)
    wr["band"] = pd.cut(wr.tau_s, [0, 120, 270], labels=["0-2m", "2-4m"])

    warn_list = []
    for (band, win), g in wr.groupby(["band", "win"], observed=True):
        w = g["count"]
        out = {"band": band, "win": win, "contracts": w.sum(),
               "n_prints": len(g), "n_mkts": g.ticker.nunique(),
               "ev_maker_c": np.average(g.p_c - 100 * win, weights=w),
               "mny_med": np.median(np.repeat(
                   g.mny.values, np.maximum(w.astype(int), 1))),
               "frac_mny_lt1": np.average(g.mny < 1.0, weights=w),
               "frac_mny_lt2": np.average(g.mny < 2.0, weights=w)}
        for ww in WINDOWS:
            out[f"z{ww}_med"] = np.median(np.repeat(
                g[f"z{ww}"].values, np.maximum(w.astype(int), 1)))
            out[f"frac_z{ww}ge2"] = np.average(g[f"z{ww}"] >= 2, weights=w)
            ld = g[f"lead{ww}"].fillna(-1)
            out[f"frac_lead{ww}ge3s"] = np.average(ld >= 3, weights=w)
            out[f"frac_lead{ww}ge5s"] = np.average(ld >= 5, weights=w)
        warn_list.append(out)
    warn = pd.DataFrame(warn_list)
    print("\n=== warning stats: final-4-min 11-17c prints, by outcome ===")
    print("(win=1 rows are the fills that cost the maker 100-p)")
    print(warn.to_string(index=False))

    # ================= part 4: policy sim =================================
    dd = pd.read_csv(DEPTH_F)
    dpth = dd.groupby("p_c").sz.median().to_dict()

    cfgs = [("move", (w, th), la) for w in WINDOWS for th in THRESHOLDS
            for la in LATENCIES] \
        + [("dist", (k,), la) for k in KDIST for la in LATENCIES] \
        + [("none", (), 0.0)]  # no-cancel extension
    base_pnl = {}                       # ticker -> base ladder pnl (tau4)
    ext = {c: {} for c in cfgs}         # cfg -> ticker -> extension pnl
    ext_dec = {c: dict(avoid_loss=0.0, forgone_win=0.0, kept_ct=0.0,
                       kept_pnl=0.0, avoided_ct=0.0)
               for c in cfgs}
    nc = (0, np.inf, 0.0)

    for tk, g in tape.groupby("ticker"):
        g = g.sort_values("t")
        b = cov[tk]
        s0 = b["s0"]
        close_s = g.close_time_s.iloc[0]
        yes_won = int(g.result.iloc[0] == "yes")
        t_arr = g.t.values
        tau = g.tau_s.values
        yp = g.yp_dc.values
        cnt = g["count"].values
        tky = g.taker_yes.values == 1
        idx = np.arange(len(g))
        base_pnl[tk] = 0.0
        for c in cfgs:
            ext[c].setdefault(tk, 0.0)
        tT4 = close_s - TAU_BASE

        # per-side first-trigger second per config, monitored from T-4
        u0 = int(np.floor(tT4)) - s0
        u1 = int(np.ceil(close_s)) - s0
        sig = b["sig"][u0:u1 + 1]
        trig = {}
        lnK = np.log(g.floor_strike.iloc[0])
        distY = lnK - b["ln"][u0:u1 + 1]          # >0: yes longshot OOM
        tau_rem = np.maximum(close_s - (s0 + u0 + np.arange(u1 - u0 + 1)),
                             1.0)
        for w in WINDOWS:
            zw = b["mv"][w][u0:u1 + 1] / (sig * np.sqrt(w))
            for sd, dsign in (("yes", 1.0), ("no", -1.0)):
                zz = dsign * zw
                for th in THRESHOLDS:
                    hit = np.where(zz >= th)[0]
                    # end of signal second = s0+u0+hit+1
                    trig[("move", (w, th), sd)] = (s0 + u0 + hit[0] + 1) \
                        if len(hit) else np.inf
        for sd, dsign in (("yes", 1.0), ("no", -1.0)):
            mny = dsign * distY / (sig * np.sqrt(tau_rem))
            for k in KDIST:
                hit = np.where(mny < k)[0]
                trig[("dist", (k,), sd)] = (s0 + u0 + hit[0] + 1) \
                    if len(hit) else np.inf
        trig[("none", (), "yes")] = np.inf
        trig[("none", (), "no")] = np.inf

        for sd, win in (("yes", yes_won), ("no", 1 - yes_won)):
            q_all = yp if sd == "yes" else 1000 - yp
            bought = tky if sd == "yes" else ~tky
            for p in LEVELS:
                below = q_all < 10 * (p - 1)
                if not below.any():
                    continue
                i0 = below.argmax()
                D = dpth.get(p, 1750.0)
                act = idx > i0
                bucket = act & bought & (q_all >= 10 * p) \
                    & (q_all <= 10 * p + 9)
                above = act & (q_all >= 10 * (p + 1))
                # ---- base window (tau > 240s), original study's logic ----
                m4 = bucket & (tau > TAU_BASE)
                x4 = above & (tau > TAU_BASE)
                if x4.any():
                    f_base = S
                else:
                    tot4 = cnt[m4].sum()
                    f_base = min(S, tot4 * S / (S + D))
                base_pnl[tk] += f_base * (p - 100 * win)
                s_rem = S - f_base
                if s_rem <= 0:
                    continue
                share = s_rem / (s_rem + D)
                # ---- extension window (0 < tau <= 240s) ----
                mext = bucket & (tau <= TAU_BASE)
                xext = above & (tau <= TAU_BASE)
                if not mext.any() and not xext.any():
                    continue
                tx_first = t_arr[xext].min() if xext.any() else np.inf
                tb = t_arr[mext]
                cb = cnt[mext]
                for c in cfgs:
                    fam, prm, la = c
                    cancel_t = trig[(fam, prm, sd)] + la
                    if tx_first < cancel_t:
                        f = s_rem
                    else:
                        f = min(s_rem, cb[tb < cancel_t].sum() * share)
                    pnl = f * (p - 100 * win)
                    ext[c][tk] += pnl
                    d = ext_dec[c]
                    d["kept_ct"] += f
                    d["kept_pnl"] += pnl
                # decomposition vs no-cancel
                if xext.any() or mext.any():
                    fnc = s_rem if tx_first < np.inf \
                        else min(s_rem, cb.sum() * share)
                    for c in cfgs:
                        fam, prm, la = c
                        cancel_t = trig[(fam, prm, sd)] + la
                        if tx_first < cancel_t:
                            f = s_rem
                        else:
                            f = min(s_rem, cb[tb < cancel_t].sum() * share)
                        av = fnc - f
                        if av > 0:
                            d = ext_dec[c]
                            d["avoided_ct"] += av
                            if win:
                                d["avoid_loss"] += av * (100 - p)
                            else:
                                d["forgone_win"] += av * p

        # end sides/levels
    tickers = sorted(base_pnl)
    bp = pd.Series(base_pnl).reindex(tickers).fillna(0.0)
    n = len(bp)

    def tstat(x):
        return x.mean() / (x.std() / np.sqrt(len(x))) if x.std() > 0 \
            else np.nan

    print(f"\nsim markets: {n}; base ladder (tau_stop=4, S={S:.0f}, "
          f"pro-rata): {bp.mean()/100:+.0f} $/mkt, t={tstat(bp):.2f}")

    out = []
    for c in cfgs:
        fam, prm, la = c
        ep = pd.Series(ext[c]).reindex(tickers).fillna(0.0)
        tot = bp + ep
        d = ext_dec[c]
        kept_ct = d["kept_ct"]
        out.append(dict(
            section="sweep", family=fam,
            window_s=prm[0] if fam == "move" else -1,
            thr=(prm[1] if fam == "move" else
                 (prm[0] if fam == "dist" else -1)),
            latency_s=la, n_mkts=n,
            ext_pnl_mkt_usd=ep.mean() / 100, ext_t=tstat(ep),
            ext_ct_per_mkt=kept_ct / n,
            ext_ev_c_per_ct=d["kept_pnl"] / kept_ct if kept_ct else np.nan,
            avoided_ct_mkt=d["avoided_ct"] / n,
            avoided_loss_mkt_usd=d["avoid_loss"] / n / 100,
            forgone_win_mkt_usd=d["forgone_win"] / n / 100,
            total_pnl_mkt_usd=tot.mean() / 100, total_t=tstat(tot),
            delta_vs_base_usd=ep.mean() / 100,
            monthly_delta_usd=ep.mean() / 100 * 96 * 30))
    res = pd.DataFrame(out)

    # print the interesting slices
    ncrow = res[res.family == "none"]
    print("\n=== no-cancel extension (rest to expiry, no overlay) ===")
    print(ncrow.drop(columns="section").to_string(index=False))
    print("\n=== overlay sweep (extension pnl $/mkt vs 0 for hard cutoff) ===")
    piv = res[res.family != "none"].pivot_table(
        index=["family", "window_s", "thr"], columns="latency_s",
        values="ext_pnl_mkt_usd")
    print(piv.round(1).to_string())
    print("\n(avoided loss vs forgone winners, latency=1s)")
    sl = res[(res.family != "none") & (res.latency_s == 1.0)]
    print(sl[["family", "window_s", "thr", "ext_pnl_mkt_usd", "ext_t",
              "avoided_loss_mkt_usd", "forgone_win_mkt_usd",
              "ext_ev_c_per_ct", "ext_ct_per_mkt"]]
          .to_string(index=False))

    # ---- regime split (day classification from the bybit-tick study's
    # daily-range labels; 07-26 & 07-02 labeled by same daily-range rule) ----
    CALM = {"2026-07-12", "2026-07-19", "2026-07-25", "2026-07-26"}
    day_of = mk.set_index("ticker").close_time.str[:10].to_dict()
    regime = pd.Series({tk: ("calm" if day_of[tk] in CALM else "volatile")
                        for tk in tickers})
    reg_rows = []
    for cname, c in (("none", (0, np.inf, 0.0)), ("dist_k1.5_lat1",
                                                  ("dist", (1.5,), 1.0))):
        c = ("none", (), 0.0) if cname == "none" else c
        ep = pd.Series(ext[c]).reindex(tickers).fillna(0.0)
        for rg in ("calm", "volatile"):
            sel = regime == rg
            reg_rows.append(dict(
                section="regime", family=cname, regime=rg,
                n_mkts=int(sel.sum()),
                base_pnl_mkt_usd=bp[sel.values].mean() / 100,
                ext_pnl_mkt_usd=ep[sel.values].mean() / 100,
                ext_t=tstat(ep[sel.values])))
    reg = pd.DataFrame(reg_rows)
    print("\n=== regime split ===")
    print(reg.to_string(index=False))

    # ---- write report ----
    warn.insert(0, "section", "warning")
    al_sum = pd.DataFrame([dict(
        section="alignment", n_mkts=len(al),
        median_abs_basis_bps=al.basis_bps.abs().median(),
        p90_abs_basis_bps=al.basis_bps.abs().quantile(.9),
        result_agreement=al.agree.mean())])
    base_row = pd.DataFrame([dict(
        section="base", n_mkts=n, base_pnl_mkt_usd=bp.mean() / 100,
        base_t=tstat(bp))])
    rep = pd.concat([al_sum, base_row, warn, res, reg], ignore_index=True)
    rep.to_csv(os.path.join(ROOT, "reports", "cancel_overlay.csv"),
               index=False)
    print("\nwrote reports/cancel_overlay.csv")
    return wr, res


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "spot":
        build_spot()
    elif cmd == "analyze":
        analyze()
    else:
        print(__doc__)

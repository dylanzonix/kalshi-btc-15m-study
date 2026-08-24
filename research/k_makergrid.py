"""Exhaustive maker-side policy grid on the FULL KXBTC15M corpus.

Generalises findings/kalshi-flb-maker.md (single 11-17c ladder, 953-market
sample) to every price level x time band on all ~6,431 markets with tapes.

PRE-REGISTERED GRID (fixed before any results were looked at):
  side        : yes , no                    (a resting ASK selling side s at p)
  level p     : integer cents 2 .. 97       (FULL range; NOT just longshots)
  band        : 3c windows 2-4,5-7,...,95-97 (32 bands; the multiplicity unit)
  start       : order eligible to rest once tau <= START in {15,12,10,8,6} min
  stop        : cancel survivors at tau = STOP in {8,6,5,4,3,2,0} (0 = hold)
  fill variant: prorata (primary) vs displayed depth D ; opt/pess as robustness

DUALITY (why one ASK sweep over the full range == "both sides, asks AND bids"):
  On Kalshi's combined book "sell YES at p" IS the same book entry as "buy NO at
  100-p".  Sweeping ASKS on BOTH sides across 2..97c == {asks both sides} UNION
  {bids both sides}, no double count.  Low p = harvest an over-priced longshot;
  high p = the "buy the cheap other side where the tilt reverses" leg.

FILL MODEL (honest, from kalshi_flb.py):
  activation a_idx(p) = first print with side-s price < p-1 (order would REST).
  queue fill  : later taker BUY of side s at [p,p+1) -> lifts our ask, capped:
                opt=min(S,Qtot) prorata=min(S,Qtot*S/(S+D)) pess=min(S,max(0,Qtot-D))
  cross-through: side-s price prints >= p+1 while resting -> FULL S fills at p
                (adverse path; modelling it is what kills the naive version).
  start gates fills to tau<=START ; cancel drops fills with tau<=STOP.
  maker fee = 0 (re-verified: /series/KXBTC15M fee_type "quadratic").  NET==GROSS.

P&L/contract (cents) = p - 100*won(s).  Within one (market,side,level) every fill
settles on the same won(s); crossing/S/D change only the *weighting* (how many
contracts, in which markets) -- and that weighting IS the adverse selection.

Table A queue-only S/D-free "does the bias exist" (optimistic).
Table B crossing-aware sim (S,D fixed): realistic, drives verdict + multiplicity.
"""
import os, sys, time, math, pickle
import numpy as np
import pandas as pd
import pyarrow.parquet as pq

Q = "/home/user/quant"
CORP = Q + "/data/kalshi_corpus"
SCRATCH = "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad"
REPORT = Q + "/reports/k_makergrid.csv"

SIDES = ["yes", "no"]
LMIN, LMAX = 2, 97
LEVELS = np.arange(LMIN, LMAX + 1)
STARTS = [15, 12, 10, 8, 6]
STOPS = [8, 6, 5, 4, 3, 2, 0]
S_PRIMARY = 250.0
D_DEFAULT = 1700.0
BANDS = [(lo, lo + 2) for lo in range(2, 96, 3)]   # 2-4 .. 95-97  (32 bands)
NBAND = len(BANDS)
def bidx(p):  # cent -> band index
    return (p - 2) // 3


def load_meta():
    m = pd.read_parquet(CORP + "/markets.parquet",
                        columns=["ticker", "result", "close_ts", "volume"])
    m = m[m.result.isin(["yes", "no"])].copy()
    m["won_yes"] = (m.result == "yes").astype(np.int64)
    return m.set_index("ticker")


def iter_markets(max_markets=None):
    pf = pq.ParquetFile(CORP + "/trades.parquet")
    cols = ["ticker", "yes_price_cents", "count", "taker_side", "sec_to_close"]
    carry, n = None, 0
    for rg in range(pf.metadata.num_row_groups):
        df = pf.read_row_group(rg, columns=cols).to_pandas()
        if carry is not None:
            df = pd.concat([carry, df], ignore_index=True); carry = None
        last = df.ticker.iloc[-1]
        m = df.ticker.values == last
        carry = df[m]
        df = df[~m]
        for tk, g in df.groupby("ticker", sort=False):
            yield tk, g; n += 1
            if max_markets and n >= max_markets:
                return
    if carry is not None and len(carry):
        for tk, g in carry.groupby("ticker", sort=False):
            yield tk, g; n += 1
            if max_markets and n >= max_markets:
                return


def market_cells(g, won_yes, S, D):
    """Return per-market contributions as two dicts keyed (side, bandidx, si, ti):
    A[cell] = (q_contracts, q_pnl_cents)           queue-only
    B[cell] = (filled_contracts, sim_pnl_cents)    crossing-aware
    si,ti index STARTS,STOPS.  Only nonzero cells present."""
    yp = g.yes_price_cents.values.astype(np.float64)
    cnt = g["count"].values.astype(np.float64)
    tky = g.taker_side.values == "yes"
    tau = g.sec_to_close.values.astype(np.float64) / 60.0
    N = len(g)
    idx = np.arange(N)
    A, B = {}, {}
    for side in SIDES:
        if side == "yes":
            q = yp; bought = tky; won = won_yes
        else:
            q = 100.0 - yp; bought = ~tky; won = 1 - won_yes
        cp = np.floor(q).astype(np.int32)
        cummin = np.minimum.accumulate(q)
        a_idx = np.searchsorted(-cummin, -(LEVELS - 1.0), side="right")
        plo = max(LMIN, int(math.floor(q.min())) + 1)
        phi = min(LMAX, int(math.ceil(q.max())))
        for p in range(plo, phi + 1):
            ai = a_idx[p - LMIN]
            if ai >= N:
                continue
            after = idx > ai
            qsel = after & bought & (cp == p)
            csel = after & (q >= p + 1.0)
            hq = qsel.any(); hc = csel.any()
            if not (hq or hc):
                continue
            q_tau = tau[qsel]; q_cnt = cnt[qsel]
            c_tau = tau[csel]
            pmc = p - 100.0 * won
            bi = bidx(p)
            for si, start in enumerate(STARTS):
                qt = q_tau[q_tau <= start] if hq else None
                qc = q_cnt[q_tau <= start] if hq else None
                ct = c_tau[c_tau <= start] if hc else None
                for ti, stop in enumerate(STOPS):
                    Qtot = qc[qt > stop].sum() if hq and qt.size else 0.0
                    crossed = bool(hc and ct.size and (ct > stop).any())
                    if Qtot <= 0 and not crossed:
                        continue
                    cell = (side, bi, si, ti)
                    if Qtot > 0:
                        a = A.get(cell)
                        if a is None:
                            A[cell] = [Qtot, Qtot * pmc, Qtot * won]
                        else:
                            a[0] += Qtot; a[1] += Qtot * pmc; a[2] += Qtot * won
                    filled = S if crossed else min(S, Qtot * S / (S + D))
                    b = B.get(cell)
                    if b is None:
                        B[cell] = [filled, filled * pmc]
                    else:
                        b[0] += filled; b[1] += filled * pmc
    return A, B


def run(max_markets=None, S=S_PRIMARY, D=D_DEFAULT, tag=""):
    meta = load_meta()
    # accumulators
    # A: cell -> [n_mkt, sum_x, sum_x2, sum_c, sum_c_win]  (x = per-mkt ct-wtd pmc)
    # B: cell -> [ H1[spnl,spnl2,sfill,nfill] , H2[...] ]
    accA, accB = {}, {}
    close_ts = meta.close_ts
    median_close = None
    # first pass to get median close for split-half: use meta over markets w/ trades
    med = meta.close_ts.median()
    nH1 = nH2 = 0
    t0 = time.time(); n = 0
    for tk, g in iter_markets(max_markets):
        if tk not in meta.index:
            continue
        won_yes = int(meta.at[tk, "won_yes"])
        half = "H1" if meta.at[tk, "close_ts"] <= med else "H2"
        if half == "H1": nH1 += 1
        else: nH2 += 1
        A, B = market_cells(g, won_yes, S, D)
        for cell, (qc, qp, qw) in A.items():
            x = qp / qc                       # market ct-weighted per-contract pmc
            a = accA.get(cell)
            if a is None:
                accA[cell] = [1, x, x * x, qc, qp, qw]
            else:
                a[0] += 1; a[1] += x; a[2] += x * x; a[3] += qc; a[4] += qp; a[5] += qw
        for cell, (fill, pnl) in B.items():
            b = accB.get(cell)
            if b is None:
                b = accB[cell] = {"H1": [0.0, 0.0, 0.0, 0], "H2": [0.0, 0.0, 0.0, 0]}
            bh = b[half]
            bh[0] += pnl; bh[1] += pnl * pnl; bh[2] += fill; bh[3] += 1
        n += 1
        if n % 500 == 0:
            el = time.time() - t0
            print(f"{n} markets {el:.0f}s eta {el/n*((max_markets or 6431)-n):.0f}s "
                  f"cellsB={len(accB)}", flush=True)
    print(f"done {n} markets in {time.time()-t0:.0f}s  H1={nH1} H2={nH2}", flush=True)
    with open(SCRATCH + f"/mg_acc{tag}.pkl", "wb") as f:
        pickle.dump({"accA": accA, "accB": accB, "n": n, "nH1": nH1, "nH2": nH2,
                     "S": S, "D": D, "med": float(med)}, f)
    print("saved", SCRATCH + f"/mg_acc{tag}.pkl", flush=True)
    return accA, accB, n, nH1, nH2


def _t(mean, m2, nfull):
    """t-stat of a mean given sum contributes 0 for missing markets.
    mean already divided by nfull; m2 = sum of squares over ALL nfull."""
    if nfull < 3:
        return np.nan
    var = m2 / nfull - mean * mean
    if var <= 0:
        return np.nan
    return mean / math.sqrt(var / nfull)


def report(tag=""):
    with open(SCRATCH + f"/mg_acc{tag}.pkl", "rb") as f:
        D = pickle.load(f)
    accA, accB = D["accA"], D["accB"]
    n, nH1, nH2 = D["n"], D["nH1"], D["nH2"]
    print(f"markets n={n} H1={nH1} H2={nH2}  S={D['S']} D={D['D']}")
    rows = []
    for cell in set(accA) | set(accB):
        side, bi, si, ti = cell
        lo, hi = BANDS[bi]
        start, stop = STARTS[si], STOPS[ti]
        r = dict(side=side, band=f"{lo}-{hi}", band_lo=lo, start=start, stop=stop)
        a = accA.get(cell)
        if a:
            nm, sx, sx2, sc, sqp, sqw = a
            r["A_nmkt"] = nm
            r["A_contracts"] = sc
            r["A_winrate"] = sqw / sc
            r["A_ev_ct"] = sqp / sc                      # fill-wtd gross c/ct
            meanx = sx / nm
            varx = sx2 / nm - meanx * meanx
            r["A_t_clus"] = meanx / math.sqrt(varx / nm) if nm > 2 and varx > 0 else np.nan
        b = accB.get(cell)
        if b:
            h1, h2 = b["H1"], b["H2"]
            spnl = h1[0] + h2[0]; spnl2 = h1[1] + h2[1]
            sfill = h1[2] + h2[2]; nfill = h1[3] + h2[3]
            mean = spnl / n
            r["B_ev_ct"] = spnl / sfill if sfill > 0 else np.nan   # net==gross (fee0)
            r["B_c_per_mkt"] = mean                                # cents/market
            r["B_usd_month"] = mean / 100 * 96 * 30
            r["B_contracts"] = sfill
            r["B_nfill_mkt"] = nfill
            r["B_t_clus"] = _t(mean, spnl2, n)
            # split-half
            m1 = h1[0] / nH1 if nH1 else np.nan
            m2 = h2[0] / nH2 if nH2 else np.nan
            r["B_t_H1"] = _t(m1, h1[1], nH1)
            r["B_t_H2"] = _t(m2, h2[1], nH2)
            r["B_ct_H1"] = m1; r["B_ct_H2"] = m2
        rows.append(r)
    df = pd.DataFrame(rows)
    df.to_csv(REPORT, index=False)
    print("wrote", REPORT, "cells=", len(df))
    return df, n


def show(tag=""):
    df, n = report(tag)
    pd.set_option("display.width", 240); pd.set_option("display.max_rows", 60)
    # sanity: longshot band, both sides pooled-ish
    print("\n=== Table A (queue-only) longshot bands, start=15 ===")
    sub = df[(df.start == 15) & (df.band_lo.between(8, 19))]
    print(sub.sort_values(["band_lo", "side", "stop"])[
        ["side", "band", "stop", "A_contracts", "A_winrate", "A_ev_ct", "A_t_clus"]]
        .to_string(index=False))
    print("\n=== Table B best cells by clustered t (min 20 fill-mkts) ===")
    d2 = df[df.B_nfill_mkt >= 20].dropna(subset=["B_t_clus"])
    print(d2.sort_values("B_t_clus", ascending=False).head(15)[
        ["side", "band", "start", "stop", "B_contracts", "B_ev_ct",
         "B_c_per_mkt", "B_usd_month", "B_t_clus", "B_t_H1", "B_t_H2"]].to_string(index=False))
    # multiplicity
    print("\n=== MULTIPLICITY (Table B clustered t) ===")
    tv = d2.B_t_clus.values
    K = len(tv)
    print(f"populated cells K={K}  mean|t|={np.abs(tv).mean():.2f}  "
          f"frac|t|>1.96={np.mean(np.abs(tv)>1.96):.3f} (null 0.05)  "
          f"frac t>1.96={np.mean(tv>1.96):.3f}  frac t<-1.96={np.mean(tv<-1.96):.3f}")
    from scipy import stats
    p2 = 2 * (1 - stats.norm.cdf(np.abs(tv)))
    bonf = 0.05 / K
    print(f"Bonferroni alpha={bonf:.2e}; cells passing (two-sided): "
          f"{int((p2 < bonf).sum())}")
    # BH-FDR
    order = np.argsort(p2)
    ps = p2[order]; m = len(ps)
    thr = 0.05 * (np.arange(1, m + 1) / m)
    passed = ps <= thr
    kmax = np.where(passed)[0].max() + 1 if passed.any() else 0
    print(f"BH-FDR q=0.05: {kmax} cells discovered")
    if kmax > 0:
        cut = ps[kmax - 1]
        disc = d2.iloc[order[:kmax]]
        print(disc[["side", "band", "start", "stop", "B_ev_ct", "B_c_per_mkt",
                    "B_usd_month", "B_t_clus", "B_t_H1", "B_t_H2"]].to_string(index=False))
    return df


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "test"
    if cmd == "test":
        N = int(sys.argv[2]) if len(sys.argv) > 2 else 300
        run(max_markets=N, tag="_test")
    elif cmd == "run":
        run(tag="")
    elif cmd == "report":
        report(sys.argv[2] if len(sys.argv) > 2 else "")
    elif cmd == "show":
        show(sys.argv[2] if len(sys.argv) > 2 else "")
    else:
        print(__doc__)


def market_levels(g, won_yes, S, D, combos):
    """Per-market fill pnl for a set of (start,stop) combos, per (side,level).
    combos: list of (start,stop). Returns dict (side,p,start,stop)->(filled,pnl_c)."""
    yp = g.yes_price_cents.values.astype(np.float64)
    cnt = g["count"].values.astype(np.float64)
    tky = g.taker_side.values == "yes"
    tau = g.sec_to_close.values.astype(np.float64) / 60.0
    N = len(g); idx = np.arange(N)
    out = {}
    for side in SIDES:
        if side == "yes":
            q = yp; bought = tky; won = won_yes
        else:
            q = 100.0 - yp; bought = ~tky; won = 1 - won_yes
        cp = np.floor(q).astype(np.int32)
        cummin = np.minimum.accumulate(q)
        a_idx = np.searchsorted(-cummin, -(LEVELS - 1.0), side="right")
        plo = max(LMIN, int(math.floor(q.min())) + 1)
        phi = min(LMAX, int(math.ceil(q.max())))
        for p in range(plo, phi + 1):
            ai = a_idx[p - LMIN]
            if ai >= N:
                continue
            after = idx > ai
            qsel = after & bought & (cp == p); csel = after & (q >= p + 1.0)
            hq = qsel.any(); hc = csel.any()
            if not (hq or hc):
                continue
            q_tau = tau[qsel]; q_cnt = cnt[qsel]; c_tau = tau[csel]
            pmc = p - 100.0 * won
            for (start, stop) in combos:
                Qtot = q_cnt[(q_tau <= start) & (q_tau > stop)].sum() if hq else 0.0
                crossed = bool(hc and ((c_tau <= start) & (c_tau > stop)).any())
                if Qtot <= 0 and not crossed:
                    continue
                filled = S if crossed else min(S, Qtot * S / (S + D))
                out[(side, p, start, stop)] = (filled, filled * pmc)
    return out


def ladders(S=1000.0, D=D_DEFAULT):
    """Replicate prior study's pre-chosen ladder + side-split diagnostics on FULL
    data, with correct per-market clustering.  Answers: was 11-17c cherry-picked?"""
    meta = load_meta(); med = meta.close_ts.median()
    # pre-registered named policies: (name, sides, level_lo, level_hi)
    POLI = [
        ("flb_prior_11_17_both", ("yes", "no"), 11, 17),
        ("no_11_19",  ("no",),  11, 19),
        ("yes_11_19", ("yes",), 11, 19),
        ("no_8_25",   ("no",),  8, 25),
        ("yes_8_25",  ("yes",), 8, 25),
        ("both_2_49", ("yes", "no"), 2, 49),
        ("both_51_97",("yes", "no"), 51, 97),
    ]
    STOPSET = [6, 4, 0]
    combos = [(15, st) for st in STOPSET]
    # per policy per stop: per-market pnl arrays
    keys = [(nm, st) for (nm, *_ ) in POLI for st in STOPSET]
    pnl = {k: np.zeros(6431) for k in keys}
    fil = {k: np.zeros(6431) for k in keys}
    half = np.zeros(6431, dtype=np.int8)
    tickers = []
    i = 0; t0 = time.time()
    for tk, g in iter_markets():
        if tk not in meta.index:
            continue
        won_yes = int(meta.at[tk, "won_yes"])
        half[i] = 1 if meta.at[tk, "close_ts"] <= med else 2
        lv = market_levels(g, won_yes, S, D, combos)
        for (nm, sides, lo, hi) in POLI:
            for st in STOPSET:
                pp = ff = 0.0
                for s in sides:
                    for p in range(lo, hi + 1):
                        v = lv.get((s, p, 15, st))
                        if v:
                            ff += v[0]; pp += v[1]
                pnl[(nm, st)][i] = pp; fil[(nm, st)][i] = ff
        i += 1
        if i % 1000 == 0:
            print(f"{i} {time.time()-t0:.0f}s", flush=True)
    n = i
    for a in list(pnl):
        pnl[a] = pnl[a][:n]; fil[a] = fil[a][:n]
    half = half[:n]
    print(f"\nladders on n={n} markets  S={S} D={D}  (per-mkt $ = pnl_c/100)")
    print(f"{'policy':22s} {'stop':>4s} {'contracts':>12s} {'ev_ct':>7s} "
          f"{'$/mkt':>7s} {'$/mo':>9s} {'t_clus':>7s} {'t_H1':>6s} {'t_H2':>6s} "
          f"{'wkNeg':>6s}")
    rows = []
    for (nm, sides, lo, hi) in POLI:
        for st in STOPSET:
            x = pnl[(nm, st)]; f = fil[(nm, st)]
            m = x.mean(); sd = x.std()
            t = m / (sd / math.sqrt(n)) if sd > 0 else float('nan')
            h1 = x[half == 1]; h2 = x[half == 2]
            t1 = h1.mean() / (h1.std() / math.sqrt(len(h1))) if h1.std() > 0 else float('nan')
            t2 = h2.mean() / (h2.std() / math.sqrt(len(h2))) if h2.std() > 0 else float('nan')
            evct = x.sum() / f.sum() if f.sum() > 0 else float('nan')
            usdmkt = m / 100; usdmo = usdmkt * 96 * 30
            rows.append((nm, st, f.sum(), evct, usdmkt, usdmo, t, t1, t2))
            print(f"{nm:22s} {st:>4d} {f.sum():>12.0f} {evct:>7.2f} "
                  f"{usdmkt:>7.2f} {usdmo:>9.0f} {t:>7.2f} {t1:>6.2f} {t2:>6.2f}")
    pd.DataFrame(rows, columns=["policy","stop","contracts","ev_ct","usd_mkt",
                 "usd_mo","t_clus","t_H1","t_H2"]).to_csv(
                 Q+"/reports/k_makergrid_ladders.csv", index=False)
    np.save(SCRATCH+"/mg_ladder_pnl.npy", pnl["flb_prior_11_17_both", 6])
    return rows


if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] == "ladders":
    ladders(S=float(sys.argv[2]) if len(sys.argv) > 2 else 1000.0)

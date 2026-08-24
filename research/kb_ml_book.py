"""kb-ml: the one feature class the corpus does not have — resting DEPTH.

READ-ONLY over data/kalshi-fine/*/book_*.jsonl.gz (another study's live recorder;
files are read, the daemon is never touched).

Two questions, both with honest sample sizes:
  Q1 (microstructure, n = thousands of snapshots / ~100 markets)
      does top-of-book imbalance predict the binary's own mid over the next 30-60 s,
      and is the effect bigger than spread + 2 taker fees?
  Q2 (settlement, n = ~100 markets — UNDERPOWERED, reported for completeness)
      does the size-weighted microprice beat the plain mid at predicting settlement?
"""
import gzip, glob, json, os, sys
import numpy as np
import pandas as pd

SCRATCH = "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad/kbml"
FINE = "/home/user/quant/data/kalshi-fine"
OUT = os.path.join(SCRATCH, "book.parquet")
REPORT = "/home/user/quant/reports/kb_ml_book.csv"


def side_arrays(levels):
    if not levels:
        return np.zeros(0), np.zeros(0)
    p = np.array([float(a) for a, _ in levels])
    s = np.array([float(b) for _, b in levels])
    o = np.argsort(-p)
    return p[o], s[o]          # descending price = best bid first


def parse():
    rows = []
    for f in sorted(glob.glob(os.path.join(FINE, "2026-*", "book_*.jsonl.gz"))):
        # the newest file is still being written by the live recorder: a truncated
        # gzip member raises EOFError mid-iteration, so stop cleanly at that point.
        try:
            fh = gzip.open(f, "rt")
            lines = iter(fh.readline, "")
            for line in lines:
                try:
                    o = json.loads(line)
                except Exception:
                    continue
                if o.get("kind") != "ob":
                    continue
                ob = o.get("d", {}).get("orderbook_fp") or {}
                yp, ys = side_arrays(ob.get("yes_dollars") or [])
                npr, ns = side_arrays(ob.get("no_dollars") or [])
                if len(yp) == 0 or len(npr) == 0:
                    continue
                yb = yp[0] * 100.0                     # best YES bid, cents
                ya = 100.0 - npr[0] * 100.0            # best YES ask, cents
                if not (0 < yb < ya < 100):
                    continue
                r = dict(t=o["t"] / 1000.0, ticker=o["ticker"], role=o.get("role"),
                         yb=yb, ya=ya, mid=(yb + ya) / 2.0, spread=ya - yb)
                for k in (1, 3, 5):
                    dy = float(ys[(yp * 100.0) >= yb - k].sum())
                    dn = float(ns[(npr * 100.0) >= npr[0] * 100.0 - k].sum())
                    r[f"dy{k}"] = dy
                    r[f"dn{k}"] = dn
                    r[f"imb{k}"] = (dy - dn) / (dy + dn) if dy + dn > 0 else np.nan
                r["dy_all"] = float(ys.sum())
                r["dn_all"] = float(ns.sum())
                r["imb_all"] = ((r["dy_all"] - r["dn_all"]) / (r["dy_all"] + r["dn_all"])
                                if r["dy_all"] + r["dn_all"] > 0 else np.nan)
                # microprice: best quote weighted by the OPPOSITE side's size
                d1y, d1n = r["dy1"], r["dn1"]
                r["micro"] = ((yb * d1n + ya * d1y) / (d1y + d1n)) if d1y + d1n > 0 else np.nan
                rows.append(r)
        except (EOFError, OSError) as e:
            print(f"  truncated (live file), stopped: {os.path.basename(f)} {e}")
        finally:
            try:
                fh.close()
            except Exception:
                pass
    b = pd.DataFrame(rows)
    b.to_parquet(OUT, index=False)
    print(f"book snapshots: {len(b)}  markets: {b.ticker.nunique()}  "
          f"span {pd.Timestamp(b.t.min(), unit='s', tz='UTC')} -> "
          f"{pd.Timestamp(b.t.max(), unit='s', tz='UTC')}")
    return b


def cluster_t(x, g):
    x = np.asarray(x, float)
    ok = np.isfinite(x)
    x, g = x[ok], np.asarray(g)[ok]
    if len(x) < 10:
        return np.nan, np.nan, 0
    mu = x.mean()
    c, _ = pd.factorize(g)
    G = c.max() + 1
    S = np.bincount(c, weights=x, minlength=G)
    n_ = np.bincount(c, minlength=G).astype(float)
    var = np.sum((S - n_ * mu) ** 2) / len(x) ** 2 * G / max(G - 1, 1)
    se = np.sqrt(var)
    return mu, (mu / se if se > 0 else np.nan), G


def analyse():
    b = pd.read_parquet(OUT) if os.path.exists(OUT) else parse()
    mk = pd.read_parquet("/home/user/quant/data/kalshi_corpus/markets.parquet",
                         columns=["ticker", "close_ts", "open_ts", "result", "strike_filled"])
    mk["y"] = (mk.result == "yes").astype(float)
    b = b.merge(mk[["ticker", "close_ts", "open_ts", "y"]], on="ticker", how="left")
    # close_ts for markets not yet in the corpus: parse from the ticker date+suffix
    b = b[b.close_ts.notna()].copy()
    b["sec_to_close"] = b.close_ts - b.t
    b = b[(b.sec_to_close >= 0) & (b.sec_to_close <= 900)]
    b = b.sort_values(["ticker", "t"]).reset_index(drop=True)
    print(f"usable: {len(b)} snaps, {b.ticker.nunique()} markets, "
          f"median cadence {b.groupby('ticker').t.diff().median():.1f}s")

    rows = []
    # ---- Q1: forward mid change
    for H in (30, 60, 120):
        fwd = []
        for tk, sub in b.groupby("ticker", sort=False):
            tt = sub.t.to_numpy()
            mm = sub.mid.to_numpy()
            j = np.searchsorted(tt, tt + H, side="left")
            j = np.minimum(j, len(tt) - 1)
            # require a real bar at or after t+H (<=20s late).  Without the lower
            # bound, searchsorted clipped at the end of a market would label a 5s
            # change as a 30s one.
            ok = (tt[j] >= tt + H) & (tt[j] - (tt + H) <= 20)
            v = np.where(ok, mm[j] - mm, np.nan)
            fwd.append(pd.Series(v, index=sub.index))
        b[f"fmid{H}"] = pd.concat(fwd).sort_index()
        for col in ("imb1", "imb3", "imb5", "imb_all"):
            x = b[col].to_numpy()
            yv = b[f"fmid{H}"].to_numpy()
            ok = np.isfinite(x) & np.isfinite(yv)
            r = np.corrcoef(x[ok], yv[ok])[0, 1]
            # sign strategy: trade in the direction of the imbalance when |imb|>thr
            for thr in (0.2, 0.5, 0.8):
                sig = np.where(x > thr, 1.0, np.where(x < -thr, -1.0, 0.0))
                m = ok & (sig != 0)
                mu, t, G = cluster_t(sig[m] * yv[m], b.ticker.to_numpy()[m])
                rows.append(dict(section="q1_fwdmid", H=H, feat=col, thr=thr,
                                 corr=r, n=int(m.sum()), markets=G,
                                 gross_c=mu, t_mkt=t,
                                 mean_spread=float(b.spread[m].mean())))
        # microprice as a forecast of the forward mid
        x = (b.micro - b.mid).to_numpy()
        yv = b[f"fmid{H}"].to_numpy()
        ok = np.isfinite(x) & np.isfinite(yv)
        rows.append(dict(section="q1_micro", H=H, feat="micro-mid", thr=np.nan,
                         corr=float(np.corrcoef(x[ok], yv[ok])[0, 1]), n=int(ok.sum()),
                         markets=b.ticker[ok].nunique(),
                         gross_c=float(np.mean(np.sign(x[ok]) * yv[ok])),
                         t_mkt=cluster_t(np.sign(x[ok]) * yv[ok], b.ticker.to_numpy()[ok])[1],
                         mean_spread=float(b.spread[ok].mean())))
    # ---- Q2: settlement, microprice vs mid  (UNDERPOWERED)
    q = b[b.y.notna() & b.micro.notna()].copy()
    eps = 0.005
    for name, col in (("mid", "mid"), ("micro", "micro")):
        p = np.clip(q[col] / 100.0, eps, 1 - eps)
        ll = -(q.y * np.log(p) + (1 - q.y) * np.log(1 - p))
        q["ll_" + name] = ll
        q["br_" + name] = (p - q.y) ** 2
    d = (q.ll_mid - q.ll_micro).to_numpy()
    mu, t, G = cluster_t(d, q.ticker.to_numpy())
    rows.append(dict(section="q2_settle", H=np.nan, feat="micro_vs_mid", thr=np.nan,
                     corr=np.nan, n=len(q), markets=G, gross_c=mu, t_mkt=t,
                     mean_spread=float(q.spread.mean())))
    print(f"\nQ2 settlement (n={len(q)} snaps, {G} markets): "
          f"logloss mid={q.ll_mid.mean():.5f} micro={q.ll_micro.mean():.5f} "
          f"d={mu:+.5f} t_mkt={t:+.2f}")
    # by tau band
    for lo, hi in ((0, 120), (120, 300), (300, 600), (600, 900)):
        s = q[(q.sec_to_close >= lo) & (q.sec_to_close < hi)]
        if len(s) < 200:
            continue
        dd = (s.ll_mid - s.ll_micro).to_numpy()
        m2, t2, G2 = cluster_t(dd, s.ticker.to_numpy())
        rows.append(dict(section="q2_settle_band", H=f"{lo}-{hi}s", feat="micro_vs_mid",
                         thr=np.nan, corr=np.nan, n=len(s), markets=G2,
                         gross_c=m2, t_mkt=t2, mean_spread=float(s.spread.mean())))
    R = pd.DataFrame(rows)
    R.to_csv(REPORT, index=False)
    print("\n=== Q1: book imbalance -> forward mid change ===")
    print(R[R.section == "q1_fwdmid"].round(4).to_string(index=False))
    print("\n=== microprice deviation -> forward mid change ===")
    print(R[R.section == "q1_micro"].round(4).to_string(index=False))
    print("\n=== Q2 by time-to-close band ===")
    print(R[R.section == "q2_settle_band"].round(5).to_string(index=False))
    print("\ndepth (contracts) at best +/-1c: yes med %.0f  no med %.0f" %
          (b.dy1.median(), b.dn1.median()))
    return R


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "parse":
        parse()
    else:
        analyse()

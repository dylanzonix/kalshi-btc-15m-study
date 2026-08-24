#!/usr/bin/env python
"""kb-micro part 4: ORDER-BOOK IMBALANCE in the Kalshi binary's own book.

Reads data/kalshi-fine/*/book_*.jsonl.gz (another study's recorder -- read only),
which holds full-depth KXBTC15M order books at ~6 s cadence.  Kalshi publishes the
book as two lists of RESTING BIDS: `yes_dollars` (bids to buy YES at p) and
`no_dollars` (bids to buy NO at p == an offer of YES at 1-p).  So
    best yes bid = max p in yes_dollars
    best yes ask = 100 - max p in no_dollars      (cents)

Signals, all pre-registered before any P&L was looked at:
    I1   = (Qbid - Qask)/(Qbid + Qask)               at the touch
    I3   = same over the best 3 price levels a side
    I5c  = same over every level within 5c of the touch
    Iw   = distance-weighted over +-10c (weight 1/(1+|p - touch|))
Targets: mid change over the next h in {6, 30, 60, 120} seconds.
Controls: BTC move over the PREVIOUS h seconds (delta-scaled, from the Bybit
1-second tape), lagged mid change, tte.  A second spec adds the CONCURRENT BTC
move over [t, t+h] -- that isolates the pure-microstructure part but is not
tradeable, and is flagged as diagnostic.

Output: reports/kb_micro_book.csv, reports/kb_micro_book_panel.parquet
"""
import gzip
import glob
import json
import os
import numpy as np
import pandas as pd
from scipy.stats import norm
from kb_micro_ac import ols_cluster
from kb_micro_pnl import cluster_t, taker_fee_c

ROOT = "/home/user/quant"
FINE = os.path.join(ROOT, "data/kalshi-fine")
OUT = os.path.join(ROOT, "reports", "kb_micro_book.csv")
PAN = os.path.join(ROOT, "reports", "kb_micro_book_panel.parquet")
BYBIT = os.path.join(ROOT, "data/kb_micro/BTCUSDT2026-08-23.csv.gz")


def btc_1s():
    """1-second last-price grid for 2026-08-23 UTC from the Bybit public archive."""
    cache = os.path.join(ROOT, "data/kb_micro/btc_1s_0823.parquet")
    if os.path.exists(cache):
        return pd.read_parquet(cache)
    df = pd.read_csv(BYBIT, usecols=["timestamp", "price", "size"])
    df["sec"] = np.floor(df["timestamp"].to_numpy()).astype(np.int64)
    gb = df.groupby("sec")
    out = pd.DataFrame({"last": gb["price"].last(),
                        "vwap": (gb.apply(lambda x: np.average(x["price"], weights=x["size"]))
                                 if False else gb["price"].mean())}).reset_index()
    full = pd.DataFrame({"sec": np.arange(out["sec"].min(), out["sec"].max() + 1)})
    out = full.merge(out, on="sec", how="left")
    out["last"] = out["last"].ffill()
    out.to_parquet(cache, index=False)
    return out


def parse_books():
    cache = os.path.join(ROOT, "data/kb_micro/books.parquet")
    if os.path.exists(cache):
        return pd.read_parquet(cache)
    files = sorted(glob.glob(os.path.join(FINE, "2026-*", "book_*.jsonl.gz")))
    rows = []
    for f in files:
        # the newest file is being appended to by the live recorder; read what is
        # there and stop cleanly at the truncated frame.  Never touch the process.
        try:
            with gzip.open(f, "rt") as fh:
                lines = fh.readlines()
        except EOFError:
            lines = []
            try:
                with gzip.open(f, "rt") as fh:
                    while True:
                        try:
                            ln = fh.readline()
                        except EOFError:
                            break
                        if not ln:
                            break
                        lines.append(ln)
            except EOFError:
                pass
        for line in lines:
                try:
                    d = json.loads(line)
                except Exception:
                    continue
                if d.get("kind") != "ob":
                    continue
                ob = (d.get("d") or {}).get("orderbook_fp") or {}
                yes = ob.get("yes_dollars") or []
                no = ob.get("no_dollars") or []
                if not yes or not no:
                    continue
                yp = np.array([float(p) for p, _ in yes]) * 100.0     # cents
                yq = np.array([float(q) for _, q in yes])
                np_ = np.array([float(p) for p, _ in no]) * 100.0
                nq = np.array([float(q) for _, q in no])
                bid = yp.max()
                ask = 100.0 - np_.max()
                if not (0 < bid < ask < 100):
                    continue
                # ask-side book expressed in YES price space
                ap = 100.0 - np_
                aq = nq
                mid = (bid + ask) / 2.0

                def side_stats(px, qq, touch, sign):
                    # sign=+1 bids (px<=touch), -1 asks (px>=touch)
                    dist = sign * (touch - px)
                    o = np.argsort(dist)
                    px, qq, dist = px[o], qq[o], dist[o]
                    l1 = qq[dist <= 1e-9].sum()
                    l3 = qq[:3].sum()
                    w5 = qq[dist <= 5.0 + 1e-9].sum()
                    ww = (qq[dist <= 10.0 + 1e-9] /
                          (1.0 + dist[dist <= 10.0 + 1e-9])).sum()
                    return l1, l3, w5, ww

                b1, b3, b5, bw = side_stats(yp, yq, bid, +1)
                a1, a3, a5, aw = side_stats(ap, aq, ask, -1)
                rows.append((d["t"], d.get("ticker"), bid, ask, mid,
                             b1, a1, b3, a3, b5, a5, bw, aw,
                             yq.sum(), aq.sum()))
    cols = ["t_ms", "ticker", "bid", "ask", "mid", "b1", "a1", "b3", "a3",
            "b5", "a5", "bw", "aw", "tot_b", "tot_a"]
    bk = pd.DataFrame(rows, columns=cols)
    bk.to_parquet(cache, index=False)
    return bk


def build_panel():
    bk = parse_books()
    print("book snapshots:", len(bk), "markets:", bk.ticker.nunique())
    mk = pd.read_parquet(os.path.join(ROOT, "data/kalshi_corpus/markets.parquet"),
                         columns=["ticker", "close_ts", "strike_filled",
                                  "expiration_value_filled", "result"])
    mk = mk.rename(columns={"strike_filled": "K", "expiration_value_filled": "settle"})
    bk = bk.merge(mk, on="ticker", how="left")
    bk["sec"] = (bk["t_ms"] // 1000).astype(np.int64)
    bk = bk.dropna(subset=["close_ts"])
    bk["tte"] = bk["close_ts"] - bk["sec"]
    bk = bk[(bk.tte > 0) & (bk.tte <= 900)]

    b = btc_1s()
    smin, smax = int(b["sec"].min()), int(b["sec"].max())
    arr = np.full(smax - smin + 1, np.nan)
    arr[b["sec"].to_numpy() - smin] = b["last"].to_numpy()

    def px_at(secs):
        i = np.asarray(secs, dtype=np.int64) - smin
        o = np.full(len(i), np.nan)
        m = (i >= 0) & (i < len(arr))
        o[m] = arr[i[m]]
        return o

    bk = bk.sort_values(["ticker", "sec"]).reset_index(drop=True)
    bk["btc"] = px_at(bk["sec"].to_numpy())
    bk = bk[np.isfinite(bk["btc"])].copy()
    print("after BTC join:", len(bk), "markets:", bk.ticker.nunique())

    # vol: realised sd of 1-min BTC log returns over the trailing 2h, in bps
    bmin = b.iloc[::60].reset_index(drop=True)
    r = np.diff(np.log(bmin["last"].to_numpy())) * 1e4
    sd = pd.Series(r).rolling(120, min_periods=30).std().shift(1).to_numpy()
    sdser = pd.Series(np.concatenate([[np.nan], sd]), index=bmin["sec"].to_numpy())
    bk["sig1m"] = np.interp(bk["sec"], sdser.index.to_numpy(),
                            pd.Series(sdser).ffill().bfill().to_numpy())

    # level basis: use the median over this window of ln(bybit_at_close / settle)
    cl = bk.groupby("ticker").agg(close_ts=("close_ts", "first"),
                                  settle=("settle", "first")).reset_index()
    cl["btc_cl"] = px_at(cl["close_ts"].to_numpy())
    cl["basis"] = 1e4 * np.log(cl["btc_cl"] / cl["settle"])
    cl = cl.sort_values("close_ts")
    cl["basis_tr"] = cl["basis"].shift(1).rolling(4, min_periods=2).median()
    bk = bk.merge(cl[["ticker", "basis_tr"]], on="ticker", how="left")

    bk["m_bps"] = 1e4 * np.log(bk["btc"] / bk["K"]) - bk["basis_tr"]
    tau_min = np.maximum(bk["tte"] / 60.0 - 2.0 / 3.0, 1.0 / 60.0)
    sdb = 0.75 * bk["sig1m"] * np.sqrt(tau_min)
    z = bk["m_bps"] / np.maximum(sdb, 1e-9)
    bk["pfair_c"] = 100 * norm.cdf(z)
    bk["delta_c_per_bp"] = 100 * norm.pdf(z) / np.maximum(sdb, 1e-9)

    # imbalances
    for lab, (bc, ac) in {"I1": ("b1", "a1"), "I3": ("b3", "a3"),
                          "I5": ("b5", "a5"), "Iw": ("bw", "aw")}.items():
        tot = bk[bc] + bk[ac]
        bk[lab] = np.where(tot > 0, (bk[bc] - bk[ac]) / tot, np.nan)

    # forward / backward mid and BTC over h seconds (as-of on the 6s grid)
    bk = bk.sort_values(["ticker", "sec"]).reset_index(drop=True)
    for h in (6, 30, 60, 120):
        f_mid, f_bid, f_ask, ok = [], [], [], []
        for tk, s in bk.groupby("ticker", sort=False):
            sec = s["sec"].to_numpy()
            idx = np.searchsorted(sec, sec + h, side="left")
            good = (idx < len(sec)) & (np.take(sec, np.minimum(idx, len(sec) - 1)) - sec <= h + 8)
            j = np.minimum(idx, len(sec) - 1)
            f_mid.append(np.where(good, s["mid"].to_numpy()[j], np.nan))
            f_bid.append(np.where(good, s["bid"].to_numpy()[j], np.nan))
            f_ask.append(np.where(good, s["ask"].to_numpy()[j], np.nan))
            ok.append(good)
        bk[f"mid_f{h}"] = np.concatenate(f_mid)
        bk[f"bid_f{h}"] = np.concatenate(f_bid)
        bk[f"ask_f{h}"] = np.concatenate(f_ask)
        bk[f"dmid_f{h}"] = bk[f"mid_f{h}"] - bk["mid"]
        # BTC over [t, t+h] and [t-h, t], delta-scaled to cents
        fwd = 1e4 * np.log(px_at(bk["sec"].to_numpy() + h) / bk["btc"].to_numpy())
        bwd = 1e4 * np.log(bk["btc"].to_numpy() / px_at(bk["sec"].to_numpy() - h))
        bk[f"dbtc_f{h}"] = np.clip(fwd * bk["delta_c_per_bp"], -100, 100)
        bk[f"dbtc_b{h}"] = np.clip(bwd * bk["delta_c_per_bp"], -100, 100)
    bk["dmid_b6"] = bk.groupby("ticker", sort=False)["mid"].diff()
    bk["spread"] = bk["ask"] - bk["bid"]
    bk.to_parquet(PAN, index=False)
    return bk


def main():
    bk = build_panel()
    rows = []
    sigs = ["I1", "I3", "I5", "Iw"]
    bk["mkt_i"] = pd.factorize(bk["ticker"])[0]
    bk["half"] = np.where(bk["close_ts"] < bk["close_ts"].median(), 1, 2)
    for sig in sigs:
        for h in (6, 30, 60, 120):
            for spec in ("pred", "pred_btcnow"):
                cols = [sig, f"dbtc_b{h}", "dmid_b6"]
                if spec == "pred_btcnow":
                    cols = [sig, f"dbtc_b{h}", "dmid_b6", f"dbtc_f{h}"]
                s = bk.dropna(subset=[f"dmid_f{h}"] + cols)
                if len(s) < 500:
                    continue
                X = np.column_stack([np.ones(len(s))] + [s[c].to_numpy() for c in cols])
                b, se, n, ng = ols_cluster(s[f"dmid_f{h}"].to_numpy(), X,
                                           s["ticker"].to_numpy())
                rows.append(dict(section="obi_reg", sig=sig, h=h, spec=spec, n=n,
                                 n_mkt=ng, beta=b[1], t=b[1] / se[1],
                                 sd_sig=s[sig].std(), sd_y=s[f"dmid_f{h}"].std(),
                                 pred_1sd_c=b[1] * s[sig].std()))
            # split-half on the tradeable spec
            for hh in (1, 2):
                s = bk[bk.half == hh].dropna(subset=[f"dmid_f{h}", sig, f"dbtc_b{h}", "dmid_b6"])
                if len(s) < 300:
                    continue
                X = np.column_stack([np.ones(len(s)), s[sig], s[f"dbtc_b{h}"], s["dmid_b6"]])
                b, se, n, ng = ols_cluster(s[f"dmid_f{h}"].to_numpy(), X, s["ticker"].to_numpy())
                rows.append(dict(section="obi_half", sig=sig, h=h, half=hh, n=n, n_mkt=ng,
                                 beta=b[1], t=b[1] / se[1], pred_1sd_c=b[1] * s[sig].std()))

    # ---- decile / tradeability of the best imbalance signal ----
    for sig in sigs:
        for h in (6, 30, 60):
            s = bk.dropna(subset=[sig, f"dmid_f{h}", f"bid_f{h}", f"ask_f{h}"]).copy()
            if len(s) < 500:
                continue
            q = pd.qcut(s[sig].rank(method="first"), 10, labels=False)
            side = np.where(q >= 9, 1.0, np.where(q <= 0, -1.0, 0.0))
            m = side != 0
            sd_ = side[m]
            ss = s[m]
            gross = sd_ * ss[f"dmid_f{h}"].to_numpy()
            entry = np.where(sd_ > 0, ss["ask"], ss["bid"])
            exitp = np.where(sd_ > 0, ss[f"bid_f{h}"], ss[f"ask_f{h}"])
            net = sd_ * (exitp - entry) - taker_fee_c(entry) - taker_fee_c(exitp)
            entry_mk = np.where(sd_ > 0, ss["bid"], ss["ask"])
            netmk = sd_ * (exitp - entry_mk) - taker_fee_c(exitp)
            for lab, v in (("gross_mid", gross), ("net_taker", net), ("net_makerin", netmk)):
                mu, t, n, ng = cluster_t(v, ss["ticker"].to_numpy())
                rows.append(dict(section="obi_ls", sig=sig, h=h, cost=lab,
                                 mean_c=mu, t=t, n=n, n_mkt=ng))

    # ---- latency robustness: act L seconds late ----
    bk = bk.sort_values(["ticker", "sec"]).reset_index(drop=True)
    for L in (6, 12, 30):
        for h in (6, 30, 60):
            lab = f"dmid_L{L}_{h}"
            outs = []
            for tk, s in bk.groupby("ticker", sort=False):
                sec = s["sec"].to_numpy()
                mid = s["mid"].to_numpy()
                i0 = np.searchsorted(sec, sec + L, side="left")
                i1 = np.searchsorted(sec, sec + L + h, side="left")
                ok = (i1 < len(sec))
                i0c, i1c = np.minimum(i0, len(sec) - 1), np.minimum(i1, len(sec) - 1)
                ok &= (sec[i0c] - (sec + L) <= 8) & (sec[i1c] - (sec + L + h) <= 8)
                outs.append(np.where(ok, mid[i1c] - mid[i0c], np.nan))
            bk[lab] = np.concatenate(outs)
            for sig in sigs:
                s = bk.dropna(subset=[lab, sig, f"dbtc_b{h}", "dmid_b6"])
                if len(s) < 500:
                    continue
                X = np.column_stack([np.ones(len(s)), s[sig], s[f"dbtc_b{h}"], s["dmid_b6"]])
                b, se, n, ng = ols_cluster(s[lab].to_numpy(), X, s["ticker"].to_numpy())
                rows.append(dict(section="obi_latency", sig=sig, h=h, lat=L, n=n, n_mkt=ng,
                                 beta=b[1], t=b[1] / se[1], pred_1sd_c=b[1] * s[sig].std()))

    # ---- what actually moves, and how much size is at the touch, by decile ----
    s = bk.dropna(subset=["I1", "bid_f6", "ask_f6"]).copy()
    s["q"] = pd.qcut(s["I1"].rank(method="first"), 10, labels=False)
    for qq, g2 in s.groupby("q"):
        rows.append(dict(section="obi_decile_desc", decile=int(qq),
                         mean_I1=g2["I1"].mean(),
                         med_bid_size=g2["b1"].median(), med_ask_size=g2["a1"].median(),
                         d_bid=(g2["bid_f6"] - g2["bid"]).mean(),
                         d_ask=(g2["ask_f6"] - g2["ask"]).mean(),
                         d_mid=(g2["mid_f6"] - g2["mid"]).mean(),
                         n=len(g2)))

    # ---- conditioning: spread, time to expiry ----
    for lab, mask in [("spread_1c", bk["spread"] >= 0.999),
                      ("spread_lt1c", bk["spread"] < 0.999),
                      ("tte>=600", bk["tte"] >= 600),
                      ("tte300-600", (bk["tte"] >= 300) & (bk["tte"] < 600)),
                      ("tte<300", bk["tte"] < 300)]:
        s = bk[mask].dropna(subset=["dmid_f6", "I1", "dbtc_b6", "dmid_b6"])
        if len(s) < 400:
            continue
        X = np.column_stack([np.ones(len(s)), s["I1"], s["dbtc_b6"], s["dmid_b6"]])
        b, se, n, ng = ols_cluster(s["dmid_f6"].to_numpy(), X, s["ticker"].to_numpy())
        rows.append(dict(section="obi_cond", cond=lab, n=n, n_mkt=ng, beta=b[1],
                         t=b[1] / se[1], pred_1sd_c=b[1] * s["I1"].std(),
                         mean_spread=s["spread"].mean()))

    # ---- descriptive: depth, spread, quote flicker ----
    rows.append(dict(section="desc", stat="n_snapshots", val=len(bk)))
    rows.append(dict(section="desc", stat="n_markets", val=bk.ticker.nunique()))
    for c, lab in [("b1", "touch_bid_size"), ("a1", "touch_ask_size"),
                   ("b5", "bid_size_within_5c"), ("a5", "ask_size_within_5c"),
                   ("spread", "spread_c")]:
        rows.append(dict(section="desc", stat=lab + "_median", val=float(bk[c].median())))
        rows.append(dict(section="desc", stat=lab + "_mean", val=float(bk[c].mean())))
    for sig in sigs:
        rows.append(dict(section="desc", stat=sig + "_sd", val=float(bk[sig].std())))
        rows.append(dict(section="desc", stat=sig + "_ac1",
                         val=float(bk.groupby("ticker")[sig].apply(
                             lambda v: v.autocorr(1) if len(v) > 5 else np.nan).mean())))

    out = pd.DataFrame(rows)
    out.to_csv(OUT, index=False)
    print("wrote", OUT, out.shape)
    print("\n=== OBI predictive regressions (dep = mid change over next h sec, cents) ===")
    print(out[out.section == "obi_reg"][["sig", "h", "spec", "n", "n_mkt", "beta", "t",
                                         "sd_sig", "pred_1sd_c", "sd_y"]].round(3).to_string(index=False))
    print("\n=== split-half (tradeable spec) ===")
    print(out[out.section == "obi_half"][["sig", "h", "half", "n", "n_mkt", "beta", "t",
                                          "pred_1sd_c"]].round(3).to_string(index=False))
    print("\n=== top-minus-bottom decile P&L, cents/contract ===")
    print(out[out.section == "obi_ls"].pivot_table(index=["sig", "h"], columns="cost",
                                                   values=["mean_c", "t"]).round(3).to_string())
    print("\n=== latency robustness (act L sec after seeing the imbalance) ===")
    print(out[out.section == "obi_latency"].pivot_table(index=["sig", "h"], columns="lat",
          values=["beta", "t"]).round(3).to_string())
    print("\n=== decile descriptives (I1, h=6s) ===")
    print(out[out.section == "obi_decile_desc"][["decile","mean_I1","med_bid_size",
          "med_ask_size","d_bid","d_ask","d_mid","n"]].round(3).to_string(index=False))
    print("\n=== conditioning ===")
    print(out[out.section == "obi_cond"][["cond","n","n_mkt","beta","t","pred_1sd_c","mean_spread"]].round(3).to_string(index=False))
    print("\n=== descriptives ===")
    print(out[out.section == "desc"][["stat", "val"]].round(4).to_string(index=False))


if __name__ == "__main__":
    main()

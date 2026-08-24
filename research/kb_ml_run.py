"""kb-ml driver: main walk-forward experiment, null test, P&L, secondary target.

Usage:
  python research/kb_ml_run.py main      # the headline experiment
  python research/kb_ml_run.py null N    # N market-label-shuffled replications
  python research/kb_ml_run.py pnl       # convert OOS predictions to net P&L
  python research/kb_ml_run.py fwd       # target 2: next-minute binary mid change
  python research/kb_ml_run.py ladder    # ladder-feature subsample
"""
import os, sys, json, time
import numpy as np
import pandas as pd
import kb_ml_fit as K

MODELS = ("A", "B", "C", "D", "E", "F", "G", "H")

SCRATCH = K.SCRATCH
OUTDIR = "/home/user/quant/reports"


def feats(d, want_ladder=False):
    cols = [c for c in d.columns if c not in K.DROP_ALWAYS]
    btc, kal, tape, ctx, lad = K.feature_groups(cols)
    base = btc + kal + tape + ctx
    if want_ladder:
        base = base + lad
    noquote = btc + ctx + (lad if want_ladder else [])
    return base, noquote, dict(btc=btc, kalshi=kal, tape=tape, ctx=ctx, ladder=lad)


def main():
    t0 = time.time()
    d = K.load()
    fa, fn, groups = feats(d)
    print(f"rows={len(d)} markets={d.ticker.nunique()} feats_all={len(fa)} feats_noquote={len(fn)}")
    P, folds, imp = K.run(d, fa, fn)
    P.to_parquet(os.path.join(SCRATCH, "preds_main.parquet"), index=False)
    print(folds.to_string(index=False))
    tab = K.score_table(P)
    print("\n=== OOS scores, all tau 1-14 ===")
    print(tab.round(6).to_string(index=False))
    # per-tau
    per = []
    for m in MODELS:
        for tau, sub in P.groupby("m"):
            r = K.score_table(sub, models=(m,)).iloc[1].to_dict()
            r["tau"] = tau
            per.append(r)
    per = pd.DataFrame(per)
    print("\n=== d_logloss by tau (positive = model beats mid) ===")
    piv = per.pivot(index="tau", columns="model", values="d_logloss")
    pivt = per.pivot(index="tau", columns="model", values="t_mkt")
    print(piv.round(5).to_string())
    print("\n=== market-clustered t by tau ===")
    print(pivt.round(2).to_string())
    # per-fold
    perf = []
    for m in MODELS:
        for f, sub in P.groupby("fold"):
            r = K.score_table(sub, models=(m,)).iloc[1].to_dict()
            r["fold"] = f
            perf.append(r)
    perf = pd.DataFrame(perf)
    print("\n=== d_logloss by fold ===")
    print(perf.pivot(index="fold", columns="model", values="d_logloss").round(5).to_string())
    print("\n=== top-25 gain importance ===")
    for nm in ("A", "B", "C"):
        print(f"-- model {nm} --")
        print(imp[nm].head(25).round(4).to_string())
    # persist
    rows = []
    tab["section"] = "main_scores"; rows.append(tab)
    per["section"] = "by_tau"; rows.append(per)
    perf["section"] = "by_fold"; rows.append(perf)
    folds["section"] = "folds"; rows.append(folds)
    for nm in ("A", "B", "C"):
        g = imp[nm].reset_index()
        g.columns = ["feature", "gain_share"]
        g["model"] = nm
        g["section"] = "importance"
        rows.append(g)
    gs = pd.DataFrame([dict(section="feature_groups", model=k, n=len(v),
                            feature=";".join(v)) for k, v in groups.items()])
    rows.append(gs)
    pd.concat(rows, ignore_index=True).to_csv(os.path.join(OUTDIR, "kb_ml.csv"), index=False)
    print(f"\nwrote reports/kb_ml.csv in {time.time()-t0:.0f}s")


def null(reps=15):
    """THE CORRECT NULL for this study.

    A market-level LABEL shuffle is not a valid null here: it destroys the baseline as
    well as the signal, so every model 'beats' a now-meaningless mid by shrinking to the
    base rate.  The null that answers the actual question - "what does apparent
    incremental skill look like when the extra features carry nothing?" - permutes the
    FEATURE matrix across markets (preserving each market's own 14-minute feature path
    and the tau alignment) while leaving (quoted mid, settlement outcome) exactly as
    they are.  Models F and G use only the mid, so they are unchanged by construction
    and act as a fixed reference line."""
    d = K.load()
    fa, fn, _ = feats(d)
    shuf_cols = sorted(set(fa) | set(fn))
    rng = np.random.default_rng(12345)
    tick = d.ticker.unique()
    res = []
    for r in range(reps):
        donor = pd.Series(rng.permutation(tick), index=tick)
        src = d[["ticker", "m"] + shuf_cols].rename(columns={"ticker": "donor"})
        dd = d.drop(columns=shuf_cols).copy()
        dd["donor"] = dd.ticker.map(donor)
        dd = dd.merge(src, on=["donor", "m"], how="left").drop(columns=["donor"])
        P, _, _ = K.run(dd, fa, fn, tag="null%d" % r, seed0=1000 * (r + 1))
        t = K.score_table(P)
        row = {"d_%s" % m["model"]: m["d_logloss"] for _, m in t.iterrows()}
        row.update({"t_%s" % m["model"]: m["t_mkt"] for _, m in t.iterrows()})
        row["rep"] = r
        res.append(row)
        print("null rep %d: " % r + " ".join("%s=%+.5f" % (k, v) for k, v in row.items()
                                             if k.startswith("d_p")), flush=True)
    N = pd.DataFrame(res)
    N.to_csv(os.path.join(OUTDIR, "kb_ml_null.csv"), index=False)
    print("\n=== NULL: OOS d_logloss with the feature matrix permuted across markets ===")
    cols = [c for c in N.columns if c.startswith("d_p")]
    print(N[cols].describe().round(6).to_string())
    print("\nnull t_mkt:")
    print(N[[c for c in N.columns if c.startswith("t_p")]].describe().round(3).to_string())




# ------------------------------------------------------------------ P&L
def fee_cents(price_c):
    """Kalshi taker fee per contract, cents.  fee$ = ceil(0.07*C*P*(1-P)) with P in
    dollars, so per contract = 7*P*(1-P) cents (ceiling amortises away at size)."""
    P = np.clip(price_c, 0, 100) / 100.0
    return 7.0 * P * (1 - P)


MARGINS = [0.02, 0.03, 0.05, 0.08, 0.10, 0.15]


def pnl(P=None, models=MODELS, tag="pnl"):
    if P is None:
        P = pd.read_parquet(os.path.join(SCRATCH, "preds_main.parquet"))
    rows = []
    P = P.sort_values(["ticker", "m"], ascending=[True, False])
    for m in models:
        col = f"p_{m}"
        if col not in P.columns:
            continue
        p = P[col].to_numpy()
        ask, bid, y = P.k_ask.to_numpy(), P.k_bid.to_numpy(), P.y.to_numpy()
        for mg in MARGINS:
            buy_yes = (p * 100 - ask) >= mg * 100
            buy_no = (bid - p * 100) >= mg * 100
            side = np.where(buy_yes, 1, np.where(buy_no, -1, 0))
            px = np.where(side == 1, ask, np.where(side == -1, 100 - bid, np.nan))
            payoff = np.where(side == 1, 100.0 * y, np.where(side == -1, 100.0 * (1 - y), np.nan))
            gross = payoff - px
            net = gross - fee_cents(px)
            for once in (True, False):
                T = P.assign(side=side, px=px, gross=gross, net=net)
                T = T[T.side != 0]
                if once:
                    T = T.groupby("ticker", as_index=False).first()   # rows are tau-descending
                if len(T) < 20:
                    continue
                mu_g, t_g, G = K.cluster_t(T.gross.to_numpy(), T.ticker.to_numpy())
                mu_n, t_n, _ = K.cluster_t(T.net.to_numpy(), T.ticker.to_numpy())
                _, t_nd, _ = K.cluster_t(T.net.to_numpy(), T.day_i.to_numpy())
                rows.append(dict(section=tag, model=col, margin=mg,
                                 one_per_market=once, n=len(T), markets=G,
                                 hit=float((T.gross > 0).mean()),
                                 mean_px=float(T.px.mean()),
                                 gross_ct=mu_g, net_ct=mu_n, t_gross=t_g,
                                 t_net=t_n, t_net_day=t_nd))
    R = pd.DataFrame(rows)
    print(R.round(4).to_string(index=False))
    R.to_csv(os.path.join(OUTDIR, f"kb_ml_{tag}.csv"), index=False)
    return R


# ------------------------------------------------------------------ hyper-parameter grid
GRID = [dict(learning_rate=lr, num_leaves=nl, min_data_in_leaf=md, lambda_l2=l2)
        for lr in (0.01, 0.03, 0.10)
        for nl in (7, 31)
        for md in (200, 1000)
        for l2 in (1.0, 100.0)]


def grid():
    d = K.load()
    fa, fn, _ = feats(d)
    folds = K.make_folds(d)
    rows = []
    for gi, gp in enumerate(GRID):
        pr = dict(K.GBM_PARAMS); pr.update(gp)
        preds = []
        for k, (tr_t, te_t, _) in enumerate(folds):
            dtr = d[d.ticker.isin(set(tr_t))]; dte = d[d.ticker.isin(set(te_t))]
            pa, bst = K.fit_gbm(dtr, dte, fa, init_train=K.logit(dtr.p_mid.to_numpy()),
                                init_test=K.logit(dte.p_mid.to_numpy()), seed=k, params=pr)
            o = dte[["ticker", "day_i", "m", "y", "p_mid"]].copy(); o["p_A"] = pa
            o["best_iter"] = bst.best_iteration
            preds.append(o)
        Pp = pd.concat(preds, ignore_index=True)
        t = K.score_table(Pp, models=("A",)).iloc[1]
        rows.append(dict(section="grid_A", **gp, d_logloss=t.d_logloss, t_mkt=t.t_mkt,
                         d_brier=t.d_brier, mean_best_iter=float(Pp.best_iter.mean())))
        print(f"[{gi+1}/{len(GRID)}] {gp} -> d_ll={t.d_logloss:+.5f} t={t.t_mkt:+.2f}")
    R = pd.DataFrame(rows)
    R.to_csv(os.path.join(OUTDIR, "kb_ml_grid.csv"), index=False)
    print("\n=== full pre-registered grid, model A (residual GBM) ===")
    print(R.round(5).to_string(index=False))
    print(f"\ncells with d_logloss>0: {(R.d_logloss>0).sum()} / {len(R)}")


# ------------------------------------------------------------------ conditional slices
def slices():
    P = pd.read_parquet(os.path.join(SCRATCH, "preds_main.parquet"))
    P["midbin"] = pd.cut(P.p_mid, [0, .05, .10, .20, .35, .50, .65, .80, .90, .95, 1.0])
    out = []
    for m in MODELS:
        for b, sub in P.groupby("midbin", observed=True):
            r = K.score_table(sub, models=(m,)).iloc[1].to_dict()
            r["bin"] = str(b); r["mid_mean"] = sub.p_mid.mean(); r["win"] = sub.y.mean()
            out.append(r)
    O = pd.DataFrame(out)
    print("\n=== d_logloss by quoted-mid bucket ===")
    print(O.pivot(index="bin", columns="model", values="d_logloss").round(5).to_string())
    print("\n=== market-clustered t by quoted-mid bucket ===")
    print(O.pivot(index="bin", columns="model", values="t_mkt").round(2).to_string())
    cal = P.groupby("midbin", observed=True).agg(n=("y", "size"), mid=("p_mid", "mean"),
                                                 win=("y", "mean"),
                                                 pA=("p_A", "mean"), pF=("p_F", "mean"))
    print("\n=== calibration of the mid on the OOS rows ===")
    print(cal.round(4).to_string())
    O["section"] = "by_midbin"
    O.to_csv(os.path.join(OUTDIR, "kb_ml_slices.csv"), index=False)



# ------------------------------------------------------------------ target 2: forward mid move
def fwd():
    """Can anything predict the BINARY's own next-minute mid change?
    Baseline = the martingale (predict 0).  Cost bar = spread + 2 taker fees."""
    import lightgbm as lgb
    d = K.load()
    d = d[d.y_dmid1.notna()].copy()
    fa, fn, _ = feats(d)
    folds = K.make_folds(d)
    preds = []
    for k, (tr_t, te_t, _) in enumerate(folds):
        dtr = d[d.ticker.isin(set(tr_t))]; dte = d[d.ticker.isin(set(te_t))]
        mk = dtr.groupby("ticker", sort=False).close_ts.first().sort_values()
        cut = mk.iloc[int(len(mk) * 0.85)]
        va = dtr.close_ts >= cut
        pr = dict(K.GBM_PARAMS); pr["objective"] = "regression"; pr["seed"] = k
        ds_tr = lgb.Dataset(K.build_X(dtr[~va], fa), dtr.y_dmid1[~va].to_numpy())
        ds_va = lgb.Dataset(K.build_X(dtr[va], fa), dtr.y_dmid1[va].to_numpy(), reference=ds_tr)
        bst = lgb.train(pr, ds_tr, num_boost_round=2000, valid_sets=[ds_va],
                        callbacks=[lgb.early_stopping(100, verbose=False)])
        o = dte[["ticker", "day_i", "m", "y_dmid1", "k_mid", "k_bid", "k_ask",
                 "fwd_mid1", "fwd_bid1", "fwd_ask1", "k_spread", "k_dmid1"]].copy()
        o["dhat"] = bst.predict(K.build_X(dte, fa), num_iteration=bst.best_iteration)
        o["fold"] = k; o["best_iter"] = bst.best_iteration
        preds.append(o)
    P = pd.concat(preds, ignore_index=True)
    P.to_parquet(os.path.join(SCRATCH, "preds_fwd.parquet"), index=False)
    yv = P.y_dmid1.to_numpy(); dh = P.dhat.to_numpy()
    sse = np.sum((yv - dh) ** 2); sst = np.sum(yv ** 2)          # baseline = 0 (martingale)
    print(f"n={len(P)}  markets={P.ticker.nunique()}  mean|dmid1|={np.abs(yv).mean():.3f}c")
    print(f"OOS R^2 vs martingale = {1 - sse/sst:+.5f}   IC = {np.corrcoef(yv, dh)[0,1]:+.4f}")
    print(f"mean best_iter = {P.best_iter.mean():.0f}")
    # lag-1 autocorrelation of the mid change (is the binary mid a martingale?)
    ok = P.k_dmid1.notna()
    print(f"corr(dmid_t, dmid_t+1) = {np.corrcoef(P.k_dmid1[ok], P.y_dmid1[ok])[0,1]:+.4f}  n={ok.sum()}")
    rows = []
    for th in (0.25, 0.5, 1.0, 1.5, 2.0, 3.0):
        sig = np.where(dh >= th, 1, np.where(dh <= -th, -1, 0))
        T = P[sig != 0].copy(); T["sd"] = sig[sig != 0]
        if len(T) < 50: continue
        gross = T.sd * (T.fwd_mid1 - T.k_mid)                      # maker/mid-to-mid, no cost
        # taker round trip: buy at ask now, sell at next bid  (or reverse)
        tk = np.where(T.sd > 0, T.fwd_bid1 - T.k_ask, T.k_bid - T.fwd_ask1)
        px_in = np.where(T.sd > 0, T.k_ask, 100 - T.k_bid)
        px_out = np.where(T.sd > 0, 100 - T.fwd_bid1, T.fwd_ask1)
        net = tk - fee_cents(px_in) - fee_cents(px_out)
        mg, tg, G = K.cluster_t(gross.to_numpy(), T.ticker.to_numpy())
        mn, tn, _ = K.cluster_t(net, T.ticker.to_numpy())
        rows.append(dict(section="fwd_trade", thresh=th, n=len(T), markets=G,
                         mid_to_mid_c=mg, t_mid=tg, taker_net_c=mn, t_net=tn,
                         mean_spread=float(T.k_spread.mean())))
    R = pd.DataFrame(rows)
    print(R.round(4).to_string(index=False))
    R.to_csv(os.path.join(OUTDIR, "kb_ml_fwd.csv"), index=False)


# ------------------------------------------------------------------ ladder subsample
def ladder():
    d = K.load()
    d = d[d.lad_M.notna()].copy()
    print(f"ladder rows={len(d)} markets={d.ticker.nunique()} "
          f"same-print rows={(d.quarter_of_hour==0).sum()}")
    fa, fn, _ = feats(d, want_ladder=True)
    P, folds, imp = K.run(d, fa, fn)
    P = P.merge(d[["ticker", "m", "lad_p", "lad_logit", "quarter_of_hour", "lad_tte_s",
                   "lad_n", "lad_ivrv"]], on=["ticker", "m"], how="left")
    P["p_LAD"] = P.lad_p
    P["p_BLEND"] = 0.5 * P.p_mid + 0.5 * P.lad_p
    P.to_parquet(os.path.join(SCRATCH, "preds_ladder.parquet"), index=False)
    print("\n=== ladder subsample, OOS scores ===")
    print(K.score_table(P, models=MODELS, extra=("LAD", "BLEND")).round(6).to_string(index=False))
    sp = P[P.quarter_of_hour == 0]
    print(f"\n=== SAME-SETTLEMENT-PRINT rows only (15m close == hourly close), n={len(sp)} ===")
    print(K.score_table(sp, models=MODELS, extra=("LAD", "BLEND")).round(6).to_string(index=False))
    print("\ndisagreement |lad_p - mid| on same-print rows: "
          f"mean={np.abs(sp.lad_p-sp.p_mid).mean():.4f} p90={np.abs(sp.lad_p-sp.p_mid).quantile(.9):.4f}")
    print("\n=== top-15 gain importance, ladder model A ===")
    print(imp["A"].head(15).round(4).to_string())
    out = K.score_table(P, models=MODELS, extra=("LAD", "BLEND")); out["section"] = "ladder_all"
    out2 = K.score_table(sp, models=MODELS, extra=("LAD", "BLEND")); out2["section"] = "ladder_sameprint"
    g = imp["A"].reset_index(); g.columns = ["feature", "gain_share"]; g["section"] = "ladder_importance"
    pd.concat([out, out2, g], ignore_index=True).to_csv(
        os.path.join(OUTDIR, "kb_ml_ladder.csv"), index=False)



# ------------------------------------------------------------------ POWER / positive control
def power():
    """How big an edge would this pipeline have found?

    Inject a synthetic informative feature  X = a*(y - p_mid) + N(0,1).  Given a
    calibrated market, X|y=1 ~ N(a(1-p),1) and X|y=0 ~ N(-a p,1), so the exact
    Bayes posterior is   logit(p*) = logit(p_mid) + a*X + (mu0^2 - mu1^2)/2.
    That gives the ATTAINABLE d_logloss for each a.  We then run the identical
    walk-forward pipeline (model A, the residual GBM) with X added to the feature
    matrix and report what fraction of the attainable edge it RECOVERS out of sample.
    A null result is only meaningful next to this curve."""
    d = K.load()
    fa, fn, _ = feats(d)
    folds = K.make_folds(d)
    rng = np.random.default_rng(7)
    rows = []
    for a in (0.10, 0.20, 0.50):
        dd = d.copy()
        y = dd.y.to_numpy(float); pm = dd.p_mid.to_numpy()
        # ONE draw per market (the label is per-market, so the signal must be too,
        # otherwise 14 independent draws hand the model a free variance reduction)
        base = pd.Series(rng.normal(size=dd.ticker.nunique()),
                         index=dd.groupby("ticker", sort=False).size().index)
        X = a * (y - pm) + dd.ticker.map(base).to_numpy()
        dd["synth"] = X
        mu1 = a * (1 - pm); mu0 = -a * pm
        lg = K.logit(pm) + a * X + (mu0 ** 2 - mu1 ** 2) / 2.0
        p_star = 1 / (1 + np.exp(-lg))
        att = (K.logloss(y, pm) - K.logloss(y, p_star)).mean()
        preds = []
        for k, (tr_t, te_t, _) in enumerate(folds):
            dtr = dd[dd.ticker.isin(set(tr_t))]; dte = dd[dd.ticker.isin(set(te_t))]
            pa, _ = K.fit_gbm(dtr, dte, fa + ["synth"],
                              init_train=K.logit(dtr.p_mid.to_numpy()),
                              init_test=K.logit(dte.p_mid.to_numpy()), seed=k)
            ph, _ = K.fit_offset_logit(dtr, dte, fa + ["synth"])
            o = dte[["ticker", "day_i", "m", "y", "p_mid"]].copy()
            o["p_A"] = pa
            o["p_H"] = ph
            preds.append(o)
        P = pd.concat(preds, ignore_index=True)
        st = K.score_table(P, models=("A", "H"))
        t = st.iloc[1]
        th = st.iloc[2]
        # attainable on the same OOS rows
        idx = P.set_index(["ticker", "m"]).index
        ds = dd.set_index(["ticker", "m"]).loc[idx]
        att_oos = (K.logloss(ds.y.to_numpy(), ds.p_mid.to_numpy()) -
                   K.logloss(ds.y.to_numpy(),
                             1 / (1 + np.exp(-(K.logit(ds.p_mid.to_numpy())
                                               + a * ds.synth.to_numpy()
                                               + ((-a * ds.p_mid.to_numpy()) ** 2
                                                  - (a * (1 - ds.p_mid.to_numpy())) ** 2) / 2)))
                             )).mean()
        rows.append(dict(section="power", a=a, attainable_d_logloss=att_oos,
                         rec_gbm=t.d_logloss, t_gbm=t.t_mkt,
                         rec_lin=th.d_logloss, t_lin=th.t_mkt,
                         frac_gbm=t.d_logloss / att_oos if att_oos > 0 else np.nan,
                         frac_lin=th.d_logloss / att_oos if att_oos > 0 else np.nan,
                         mean_abs_edge_pp=float(np.abs(p_star - pm).mean() * 100)))
        print("a=%.2f attainable=%+.5f | GBM %+.5f t=%+.2f | LIN %+.5f t=%+.2f | edge=%.2fpp"
              % (a, att_oos, t.d_logloss, t.t_mkt, th.d_logloss, th.t_mkt,
                 rows[-1]["mean_abs_edge_pp"]), flush=True)
    R = pd.DataFrame(rows)
    R.to_csv(os.path.join(OUTDIR, "kb_ml_power.csv"), index=False)
    print("\n=== POWER CURVE (model A, identical pipeline, synthetic feature injected) ===")
    print(R.round(5).to_string(index=False))


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "main"
    if cmd == "main":
        main()
    elif cmd == "pnl":
        pnl()
    elif cmd == "grid":
        grid()
    elif cmd == "slices":
        slices()
    elif cmd == "fwd":
        fwd()
    elif cmd == "ladder":
        ladder()
    elif cmd == "power":
        power()
    elif cmd == "null":
        null(int(sys.argv[2]) if len(sys.argv) > 2 else 20)

"""kb-ml: the ML attempt on KXBTC15M — walk-forward, embargoed, market-clustered.

Owned by study `kb-ml`.

THE BAR IS THE QUOTED MID, not a naive model.  Everything is scored as an
improvement over `p_mid = yes_mid/100` on the same rows, out of sample.

Design (pre-registered before any test-fold number was looked at):
  * unit          (market, minute) with tau = min_to_close in 1..14
  * label         official settlement outcome  (one label per MARKET, shared by its 14 rows)
  * split         6 walk-forward folds, expanding training window, chronological
  * embargo       EMBARGO_DAYS of markets dropped from the end of every training window
  * purge         grouping is by market, so no row of a test market is ever in train
  * baseline      quoted mid at the decision minute (also: last trade price)
  * models        A  GBM residual   (init_score = logit(mid))  <- the honest test
                  B  GBM with logit(mid) as a plain feature
                  C  GBM with NO Kalshi quote/tape features    (can it price from BTC alone?)
                  D  L2 logistic on logit(mid) + standardised features
                  E  L2 logistic on standardised features only
                  F  per-tau-band Platt recalibration of the MID ALONE
                  G  per-tau-band isotonic recalibration of the MID ALONE
                  H  L2 logistic with a fixed logit(mid) OFFSET (linear residual)
  * null          the identical pipeline with the FEATURE matrix permuted across
                  markets (a label shuffle would destroy the baseline too - see
                  kb_ml_run.null)
  * stats         market-clustered and day-clustered t on the per-observation
                  log-loss difference; Holm correction over the reported family
"""
import os, sys, json, time, itertools, warnings
import numpy as np
import pandas as pd
from scipy.stats import norm
import lightgbm as lgb
from sklearn.linear_model import LogisticRegression

warnings.filterwarnings("ignore")

SCRATCH = "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad/kbml"
PANEL = os.path.join(SCRATCH, "panel.parquet")
LADDER = os.path.join(SCRATCH, "ladder_curve.parquet")
REPORT = "/home/user/quant/reports/kb_ml.csv"

N_FOLDS = 6
EMBARGO_DAYS = 1.0
TAU_MIN, TAU_MAX = 1, 14
EPS = 0.005

GBM_PARAMS = dict(objective="binary", learning_rate=0.03, num_leaves=15,
                  min_data_in_leaf=400, feature_fraction=0.6, bagging_fraction=0.7,
                  bagging_freq=1, lambda_l2=10.0, verbose=-1, num_threads=12,
                  max_bin=127)
GBM_ROUNDS = 3000
EARLY_STOP = 100

# ------------------------------------------------------------------ feature sets
def feature_groups(cols):
    btc, kal, tape, ctx, lad = [], [], [], [], []
    intra = {"price_open", "price_high", "price_low", "price_mean", "price_prev",
             "yes_bid_open", "yes_bid_high", "yes_bid_low",
             "yes_ask_open", "yes_ask_high", "yes_ask_low"}
    for c in cols:
        if c in intra:
            kal.append(c)
        elif c.startswith("lad_"):
            lad.append(c)
        elif c.startswith(("mny", "z", "fv_", "sig1s_")) or c.startswith("b_"):
            btc.append(c)
        elif c.startswith(("tr_", "cum_tr_")):
            tape.append(c)
        elif c.startswith("k_"):
            kal.append(c)
        elif c.startswith("prev_") or c in ("tau_min", "hour_utc", "dow", "quarter_of_hour",
                                            "tau_eff_s"):
            ctx.append(c)
    return btc, kal, tape, ctx, lad


DROP_ALWAYS = {
    # absolute levels that encode calendar time -> a tree would use them as a fold index
    "b_p", "b_avg5", "b_avg10", "b_avg30", "b_avg60", "b_strike_px",
    "lad_M", "lad_S", "lad_sig_tau",
    # Kraken coverage is a strict calendar block (June-early July only): its
    # missingness is a fold indicator, so it is excluded from the feature set.
    "b_kr_basis_bps",
    # END-OF-MARKET totals -> pure look-ahead
    "mkt_volume", "mkt_oi",
    # targets / forward
    "fwd_mid1", "fwd_mid2", "fwd_mid3", "fwd_bid1", "fwd_ask1",
    "y_dmid1", "y_dmid2", "y_dmid3",
    # leakage / identity
    "y", "ticker", "close_ts", "open_ts", "t_sec", "m", "min_to_close", "end_period_ts",
    "end_time", "day", "day_i", "mkt_idx", "expiration_value_filled", "strike_filled",
    "result", "settlement_value", "p_mid", "p_last", "logit_mid", "logit_last",
    # raw duplicates of k_* columns
    "volume", "open_interest", "yes_bid_close", "yes_ask_close", "price_close",
}


# ------------------------------------------------------------------ stats helpers
def cluster_t(x, groups):
    """t-stat for mean(x)=0 with clustering on `groups` (cluster-robust)."""
    x = np.asarray(x, float)
    ok = np.isfinite(x)
    x, g = x[ok], np.asarray(groups)[ok]
    n = len(x)
    if n < 5:
        return np.nan, np.nan, 0
    mu = x.mean()
    codes, _ = pd.factorize(g)
    G = codes.max() + 1
    Sg = np.bincount(codes, weights=x, minlength=G)
    ng = np.bincount(codes, minlength=G).astype(float)
    var = np.sum((Sg - ng * mu) ** 2) / n ** 2
    var *= G / max(G - 1, 1)
    se = np.sqrt(var)
    return mu, (mu / se if se > 0 else np.nan), G


def logloss(y, p):
    p = np.clip(p, EPS, 1 - EPS)
    return -(y * np.log(p) + (1 - y) * np.log(1 - p))


def logit(p):
    p = np.clip(p, EPS, 1 - EPS)
    return np.log(p / (1 - p))


# ------------------------------------------------------------------ data
def load(with_ladder=True):
    d = pd.read_parquet(PANEL)
    d = d[(d.m >= TAU_MIN) & (d.m <= TAU_MAX)].copy()
    d["p_mid"] = np.clip(d.k_mid / 100.0, EPS, 1 - EPS)
    d["p_last"] = np.clip(d.k_last / 100.0, EPS, 1 - EPS)
    d["logit_mid"] = logit(d.p_mid)
    d["logit_last"] = logit(d.p_last.fillna(d.p_mid))
    d["day_i"] = (d.close_ts // 86400).astype(int)
    if with_ladder and os.path.exists(LADDER):
        lc = pd.read_parquet(LADDER)
        # the hourly event that covers the decision instant = first hourly close >= t
        lc = lc.rename(columns={"minute_ts": "t_sec"})
        lc["t_sec"] = lc.t_sec.astype(np.int64)
        # a decision second t belongs to the hourly close ceil(t/3600)*3600
        lc = lc[lc.lad_close_ts == ((lc.t_sec + 3599) // 3600) * 3600]
        lc = lc.drop_duplicates(["t_sec"])
        d = d.merge(lc.drop(columns=["event_id", "lad_close_ts"]), on="t_sec", how="left")
        # basis-FREE moneyness: the ladder median is quoted in BRTI dollars, like the strike
        d["lad_mny_usd"] = d.lad_M - d.strike_filled
        d["lad_sig_tau"] = d.lad_sig_per_sqrt_s * np.sqrt(d.tau_eff_s)
        d["lad_z"] = d.lad_mny_usd / d.lad_sig_tau
        d["lad_p"] = norm.cdf(d.lad_z)
        d["lad_logit"] = logit(d.lad_p)
        # implied-vs-realised vol ratio (per sqrt second, both in bps)
        d["lad_ivrv"] = (1e4 * d.lad_sig_per_sqrt_s / d.strike_filled) / d.sig1s_900
        d["lad_edge"] = d.lad_p - d.p_mid
    return d


def build_X(d, cols):
    X = d[cols].astype(np.float32).copy()
    return X


# ------------------------------------------------------------------ folds
def make_folds(d, n_folds=N_FOLDS):
    """chronological, expanding train, contiguous test blocks over the last 2/3."""
    mk = d.groupby("ticker", sort=False).close_ts.first().sort_values()
    tick = mk.index.to_numpy()
    ts = mk.to_numpy()
    n = len(tick)
    start = n // 3                       # first third is train-only warm-up
    edges = np.linspace(start, n, n_folds + 1).astype(int)
    folds = []
    for k in range(n_folds):
        te = tick[edges[k]:edges[k + 1]]
        t_start = ts[edges[k]]
        tr_mask = ts < (t_start - EMBARGO_DAYS * 86400)
        folds.append((tick[tr_mask], te, t_start))
    return folds


# ------------------------------------------------------------------ one fit
def fit_gbm(dtr, dte, feats, init_train=None, init_test=None, seed=0, params=None):
    p = dict(GBM_PARAMS) if params is None else dict(params)
    p["seed"] = seed
    p["bagging_seed"] = seed + 1
    p["feature_fraction_seed"] = seed + 2
    # inner validation = last 15% of the training MARKETS (chronological), for early stop
    mk = dtr.groupby("ticker", sort=False).close_ts.first().sort_values()
    cut = mk.iloc[int(len(mk) * 0.85)]
    va = dtr.close_ts >= cut
    Xtr, Xva = build_X(dtr[~va], feats), build_X(dtr[va], feats)
    ytr, yva = dtr.y[~va].to_numpy(), dtr.y[va].to_numpy()
    itr = None if init_train is None else init_train[~va.to_numpy()]
    iva = None if init_train is None else init_train[va.to_numpy()]
    ds_tr = lgb.Dataset(Xtr, ytr, init_score=itr, free_raw_data=False)
    ds_va = lgb.Dataset(Xva, yva, init_score=iva, reference=ds_tr, free_raw_data=False)
    bst = lgb.train(p, ds_tr, num_boost_round=GBM_ROUNDS, valid_sets=[ds_va],
                    callbacks=[lgb.early_stopping(EARLY_STOP, verbose=False)])
    raw = bst.predict(build_X(dte, feats), num_iteration=bst.best_iteration, raw_score=True)
    if init_test is not None:
        raw = raw + init_test
    return 1.0 / (1.0 + np.exp(-raw)), bst


def _prep_lin(dtr, dte, cols):
    Xtr = build_X(dtr, cols).to_numpy(np.float64)
    Xte = build_X(dte, cols).to_numpy(np.float64)
    med = np.nanmedian(Xtr, axis=0)
    med = np.where(np.isfinite(med), med, 0.0)
    Xtr = np.where(np.isfinite(Xtr), Xtr, med)
    Xte = np.where(np.isfinite(Xte), Xte, med)
    mu, sd = Xtr.mean(0), Xtr.std(0)
    sd = np.where(sd > 0, sd, 1.0)
    return np.clip((Xtr - mu) / sd, -8, 8), np.clip((Xte - mu) / sd, -8, 8)


def fit_offset_logit(dtr, dte, feats, lam=50.0):
    """L2 logistic on `feats` with a FIXED offset of logit(mid): the linear residual test."""
    from scipy.optimize import minimize
    Xtr, Xte = _prep_lin(dtr, dte, feats)
    Xtr = np.column_stack([np.ones(len(Xtr)), Xtr])
    Xte = np.column_stack([np.ones(len(Xte)), Xte])
    y = dtr.y.to_numpy(float)
    off = logit(dtr.p_mid.to_numpy())

    def nll(w):
        z = off + Xtr @ w
        # stable log(1+exp(z))
        ll = np.sum(np.logaddexp(0, z) - y * z)
        pen = lam * np.sum(w[1:] ** 2)
        g = Xtr.T @ (1.0 / (1.0 + np.exp(-z)) - y)
        g[1:] += 2 * lam * w[1:]
        return ll + pen, g

    r = minimize(nll, np.zeros(Xtr.shape[1]), jac=True, method="L-BFGS-B",
                 options=dict(maxiter=500))
    z = logit(dte.p_mid.to_numpy()) + Xte @ r.x
    return 1.0 / (1.0 + np.exp(-z)), r.x


TAU_BANDS = [(1, 2), (3, 5), (6, 9), (10, 14)]


def fit_recal(dtr, dte):
    """Model F: parametric recalibration of the mid alone (Platt, per tau band).
    This is the minimal 'the mid is biased' model - it encodes the favourite-longshot
    tilt and nothing else."""
    out = np.empty(len(dte))
    ltr, lte = logit(dtr.p_mid.to_numpy()), logit(dte.p_mid.to_numpy())
    mtr, mte = dtr.m.to_numpy(), dte.m.to_numpy()
    for lo, hi in TAU_BANDS:
        a = (mtr >= lo) & (mtr <= hi)
        b = (mte >= lo) & (mte <= hi)
        if a.sum() < 200 or b.sum() == 0:
            out[b] = 1 / (1 + np.exp(-lte[b]))
            continue
        lr = LogisticRegression(C=1e6, max_iter=1000)
        lr.fit(ltr[a].reshape(-1, 1), dtr.y.to_numpy()[a])
        out[b] = lr.predict_proba(lte[b].reshape(-1, 1))[:, 1]
    return out


def fit_isotonic(dtr, dte):
    """Model G: non-parametric isotonic recalibration of the mid, per tau band."""
    from sklearn.isotonic import IsotonicRegression
    out = np.empty(len(dte))
    ptr, pte = dtr.p_mid.to_numpy(), dte.p_mid.to_numpy()
    mtr, mte = dtr.m.to_numpy(), dte.m.to_numpy()
    for lo, hi in TAU_BANDS:
        a = (mtr >= lo) & (mtr <= hi)
        b = (mte >= lo) & (mte <= hi)
        if a.sum() < 500 or b.sum() == 0:
            out[b] = pte[b]
            continue
        ir = IsotonicRegression(y_min=0.001, y_max=0.999, out_of_bounds="clip")
        ir.fit(ptr[a], dtr.y.to_numpy()[a])
        out[b] = ir.predict(pte[b])
    return out


def fit_logit(dtr, dte, feats, use_mid, C=0.05):
    cols = (["logit_mid"] if use_mid else []) + feats
    Xtr, Xte = _prep_lin(dtr, dte, cols)
    lr = LogisticRegression(C=C, max_iter=2000, solver="lbfgs")
    lr.fit(Xtr, dtr.y.to_numpy())
    return lr.predict_proba(Xte)[:, 1], lr


# ------------------------------------------------------------------ main experiment
def run(d, feats_all, feats_noquote, tag="main", null_reps=0, seed0=0):
    folds = make_folds(d)
    rows = []
    preds = []
    imps = {}
    for k, (tr_t, te_t, t_start) in enumerate(folds):
        dtr = d[d.ticker.isin(set(tr_t))]
        dte = d[d.ticker.isin(set(te_t))]
        if len(dtr) < 5000 or len(dte) < 500:
            continue
        out = dte[["ticker", "close_ts", "day_i", "m", "y", "p_mid", "p_last",
                   "k_bid", "k_ask", "k_mid", "fv_model"]].copy()
        out["fold"] = k
        # A: residual GBM
        pa, bst_a = fit_gbm(dtr, dte, feats_all,
                            init_train=logit(dtr.p_mid.to_numpy()),
                            init_test=logit(dte.p_mid.to_numpy()), seed=seed0 + k)
        out["p_A"] = pa
        # B: GBM with mid as feature
        pb, bst_b = fit_gbm(dtr, dte, ["logit_mid"] + feats_all, seed=seed0 + 100 + k)
        out["p_B"] = pb
        # C: GBM with no Kalshi info at all
        pc, bst_c = fit_gbm(dtr, dte, feats_noquote, seed=seed0 + 200 + k)
        out["p_C"] = pc
        # D/E: regularised logistic
        out["p_D"], _ = fit_logit(dtr, dte, feats_all, use_mid=True)
        out["p_E"], _ = fit_logit(dtr, dte, feats_all, use_mid=False)
        # F/G: recalibration of the mid ALONE (no other information at all)
        out["p_F"] = fit_recal(dtr, dte)
        out["p_G"] = fit_isotonic(dtr, dte)
        # H: LINEAR residual on top of logit(mid)
        out["p_H"], _ = fit_offset_logit(dtr, dte, feats_all)
        preds.append(out)
        for nm, bst, fl in (("A", bst_a, feats_all), ("B", bst_b, ["logit_mid"] + feats_all),
                            ("C", bst_c, feats_noquote)):
            g = pd.Series(bst.feature_importance("gain"), index=fl)
            imps.setdefault(nm, []).append(g / max(g.sum(), 1e-9))
        rows.append(dict(fold=k, n_tr=len(dtr), n_te=len(dte),
                         tr_markets=dtr.ticker.nunique(), te_markets=dte.ticker.nunique(),
                         test_start=pd.Timestamp(t_start, unit="s", tz="UTC").isoformat(),
                         best_iter_A=bst_a.best_iteration, best_iter_B=bst_b.best_iteration,
                         best_iter_C=bst_c.best_iteration))
    P = pd.concat(preds, ignore_index=True)
    imp = {k: pd.concat(v, axis=1).mean(axis=1).sort_values(ascending=False)
           for k, v in imps.items()}
    return P, pd.DataFrame(rows), imp


def score_table(P, models=("A", "B", "C", "D", "E", "F", "G", "H"), extra=()):
    y = P.y.to_numpy()
    ll_mid = logloss(y, P.p_mid.to_numpy())
    br_mid = (P.p_mid.to_numpy() - y) ** 2
    rows = []
    rows.append(dict(model="mid (baseline)", n=len(P), markets=P.ticker.nunique(),
                     logloss=ll_mid.mean(), brier=br_mid.mean(),
                     d_logloss=0.0, t_mkt=np.nan, t_day=np.nan, d_brier=0.0))
    for m in list(models) + list(extra):
        col = f"p_{m}" if f"p_{m}" in P.columns else m
        p = P[col].to_numpy()
        ll = logloss(y, p)
        br = (p - y) ** 2
        d = ll_mid - ll                      # >0 = model better
        mu, t_m, G = cluster_t(d, P.ticker.to_numpy())
        _, t_d, _ = cluster_t(d, P.day_i.to_numpy())
        rows.append(dict(model=col, n=len(P), markets=G, logloss=ll.mean(), brier=br.mean(),
                         d_logloss=mu, t_mkt=t_m, t_day=t_d,
                         d_brier=(br_mid - br).mean()))
    return pd.DataFrame(rows)

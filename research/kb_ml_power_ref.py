"""kb-ml: the DETECTABILITY CEILING.

`kb_ml_run.py power` asks what the full 118-feature search recovers from an injected
edge.  This asks the prior question: what could ANY estimator recover, given this
sample size, if it already knew exactly which single feature carried the edge?
Same folds, same embargo, same clustered statistics - but the model is an offset
logistic on the ONE synthetic feature.  The gap between this curve and the
118-feature curve is the price of searching; the point where THIS curve stops being
significant is the hard detection floor of the data set.
"""
import os, sys
import numpy as np
import pandas as pd
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kb_ml_fit as K

OUT = "/home/user/quant/reports/kb_ml_power_ref.csv"


def main():
    d = K.load()
    folds = K.make_folds(d)
    rng = np.random.default_rng(7)
    tick = d.ticker.unique()
    rows = []
    for a in (0.02, 0.05, 0.10, 0.15, 0.20, 0.30, 0.50, 0.80):
        y = d.y.to_numpy(float)
        pm = d.p_mid.to_numpy()
        base = pd.Series(rng.normal(size=len(tick)), index=tick)
        X = a * (y - pm) + d.ticker.map(base).to_numpy()
        dd = d.copy()
        dd["synth"] = X
        preds = []
        for k, (tr_t, te_t, _) in enumerate(folds):
            dtr = dd[dd.ticker.isin(set(tr_t))]
            dte = dd[dd.ticker.isin(set(te_t))]
            p1, _ = K.fit_offset_logit(dtr, dte, ["synth"], lam=1.0)
            o = dte[["ticker", "day_i", "m", "y", "p_mid", "synth"]].copy()
            o["p_ORA"] = p1
            preds.append(o)
        P = pd.concat(preds, ignore_index=True)
        st = K.score_table(P, models=("ORA",)).iloc[1]
        mu1 = a * (1 - P.p_mid.to_numpy())
        mu0 = -a * P.p_mid.to_numpy()
        lg = (K.logit(P.p_mid.to_numpy()) + a * P.synth.to_numpy()
              + (mu0 ** 2 - mu1 ** 2) / 2.0)
        ps = 1 / (1 + np.exp(-lg))
        att = (K.logloss(P.y.to_numpy(), P.p_mid.to_numpy())
               - K.logloss(P.y.to_numpy(), ps)).mean()
        rows.append(dict(section="power_ref", a=a, attainable=att,
                         recovered=st.d_logloss, t_mkt=st.t_mkt,
                         frac=st.d_logloss / att if att > 0 else np.nan,
                         mean_abs_edge_pp=float(np.abs(ps - P.p_mid.to_numpy()).mean() * 100)))
        print("a=%.2f attainable=%+.5f  oracle-support recovered=%+.5f  t=%+.2f  "
              "edge=%.2fpp" % (a, att, st.d_logloss, st.t_mkt, rows[-1]["mean_abs_edge_pp"]),
              flush=True)
    R = pd.DataFrame(rows)
    R.to_csv(OUT, index=False)
    print("\n=== detectability ceiling (1-feature offset logistic, same folds) ===")
    print(R.round(5).to_string(index=False))


if __name__ == "__main__":
    main()

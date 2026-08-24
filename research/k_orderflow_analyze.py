"""
k-orderflow analysis: does the KXBTC15M tape predict settlement BEYOND price?

Reads reports/k_orderflow_feat.parquet (one row/market, from
k_orderflow_features.py). All tests price-conditioned and market-clustered
(one obs per market at a given tau, so ordinary cross-market t-stats ARE
event-clustered). Split-half by calendar (H1 = first half of markets
chronologically, H2 = second half).

Parts:
  A. calibration of the market mid (baseline)
  B. does trailing taker imbalance predict residual outcome beyond price?
     - logistic  y ~ logit(mid) + imbalance   (coef/t on imbalance)
     - within-price-bucket win-rate sort by imbalance
     - economic: taker acts on imbalance sign, net of fee
"""
import duckdb, numpy as np, sys

FEAT = "reports/k_orderflow_feat.parquet"
TAUS = [12,10,8,6,5,4,3,2]

def logit(p):
    p = np.clip(p, 1e-6, 1-1e-6); return np.log(p/(1-p))

def logreg_irls(X, y, iters=50):
    """plain logistic regression via IRLS. X includes intercept col. returns
    beta, se (from inverse Fisher info = model-based == clustered for 1 obs/cluster)."""
    n,k = X.shape
    beta = np.zeros(k)
    for _ in range(iters):
        eta = X@beta; eta = np.clip(eta,-30,30)
        mu = 1/(1+np.exp(-eta))
        W = mu*(1-mu); W = np.clip(W,1e-8,None)
        z = eta + (y-mu)/W
        XtW = X.T*W
        H = XtW@X
        try: beta_new = np.linalg.solve(H, XtW@z)
        except np.linalg.LinAlgError: break
        if np.max(np.abs(beta_new-beta))<1e-8: beta=beta_new; break
        beta = beta_new
    eta = np.clip(X@beta,-30,30); mu=1/(1+np.exp(-eta)); W=np.clip(mu*(1-mu),1e-8,None)
    cov = np.linalg.inv((X.T*W)@X)
    se = np.sqrt(np.diag(cov))
    return beta, se

def main():
    con = duckdb.connect()
    df = con.execute(f"select * from '{FEAT}'").df()
    n = len(df)
    # chronological split
    df = df.sort_values("close_ts").reset_index(drop=True)
    half = n//2
    h1 = np.zeros(n,bool); h1[:half]=True
    print(f"n_markets={n}  base yes rate={df.y.mean():.4f}")
    print(f"H1 {df.close_ts[:half].min()}..{df.close_ts[:half-1].max()}  H2 rest\n")

    print("="*90)
    print("PART A — market mid calibration (baseline: is the mid already efficient?)")
    print("="*90)
    for t in TAUS:
        mid = df[f"mid_{t}"].values/100.0
        ok = np.isfinite(mid)
        y = df.y.values[ok]; p = mid[ok]
        brier = np.mean((p-y)**2)
        # calibration slope: y ~ logit(p)
        X = np.column_stack([np.ones(ok.sum()), logit(p)])
        b,se = logreg_irls(X,y.astype(float))
        print(f"tau={t:2d}  n={ok.sum():5d}  mid_mean={p.mean():.3f}  Brier={brier:.4f}  "
              f"calib_slope={b[1]:.3f}(se{se[1]:.3f})  intercept={b[0]:+.3f}")
    print()

    print("="*90)
    print("PART B1 — logistic y ~ logit(mid) + IMBALANCE  (coef/t on imbalance = content beyond price)")
    print("  imbalance = signed taker volume / total volume, in [-1,1]. window variants.")
    print("="*90)
    windows = ["all","3m","1m"]
    for win in windows:
      print(f"\n--- imbalance window = {win} ---")
      print(f"{'tau':>4} {'n':>6} | {'FULL coef':>10} {'t':>6} | {'H1 coef':>9} {'t':>6} | {'H2 coef':>9} {'t':>6}")
      for t in TAUS:
        mid = df[f"mid_{t}"].values/100.0
        imb = df[f"imb_{win}_{t}"].values
        vol = df[f"vol_{win}_{t}"].values
        ratio = np.where(vol>0, imb/vol, 0.0)
        ok = np.isfinite(mid) & (vol>0)
        def fit(mask):
            m = ok & mask
            if m.sum()<50: return (np.nan,np.nan,0)
            X = np.column_stack([np.ones(m.sum()), logit(mid[m]), ratio[m]])
            b,se = logreg_irls(X, df.y.values[m].astype(float))
            return (b[2], b[2]/se[2] if se[2]>0 else np.nan, m.sum())
        cf,ct,nn = fit(np.ones(n,bool))
        h1f,h1t,_ = fit(h1)
        h2f,h2t,_ = fit(~h1)
        print(f"{t:>4} {nn:>6} | {cf:>10.3f} {ct:>6.2f} | {h1f:>9.3f} {h1t:>6.2f} | {h2f:>9.3f} {h2t:>6.2f}")
    print()

    print("="*90)
    print("PART B2 — within-price-bucket win rate sorted by imbalance (window=all)")
    print("  price bucket = round(mid to 5c). tercile of imbalance ratio within bucket.")
    print("="*90)
    t = 5
    mid = df[f"mid_{t}"].values/100.0
    imb = df[f"imb_all_{t}"].values; vol=df[f"vol_all_{t}"].values
    ratio = np.where(vol>0, imb/vol, 0.0)
    ok = np.isfinite(mid)&(vol>0)
    sub = df[ok].copy(); sub["mid"]=mid[ok]; sub["ratio"]=ratio[ok]
    sub["pbucket"]=(np.round(sub["mid"]*20)/20)  # 5c buckets
    print(f"tau={t}. columns: price bucket | n | mid | win(low-imb tercile) | win(high-imb tercile) | Δ")
    for pb,g in sub.groupby("pbucket"):
        if len(g)<90: continue
        lo = g[g.ratio<=g.ratio.quantile(1/3)]
        hi = g[g.ratio>=g.ratio.quantile(2/3)]
        print(f"  {pb:.2f} | n={len(g):5d} | mid={g.mid.mean():.3f} | "
              f"lo={lo.y.mean():.3f}(n{len(lo)}) | hi={hi.y.mean():.3f}(n{len(hi)}) | "
              f"Δ={hi.y.mean()-lo.y.mean():+.3f}")

if __name__=="__main__":
    main()

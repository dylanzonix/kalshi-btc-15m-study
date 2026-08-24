import numpy as np, pandas as pd
from scipy.stats import norm

SCRATCH = "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad"
o = pd.read_parquet(f"{SCRATCH}/congeal_obs.parquet")

# market implied prob from reconstructed book mid
o["mid"] = (o.ask + o.bid)/2.0
o["market_P"] = o["mid"]/100.0
o["z_congel"] = (o.ES - o.Kp)/o.SD            # before k multiplier
o["z_naive"]  = (o.spot - o.Kp)/(o.sig_p*np.sqrt(o.s))  # pure terminal diffusion

# train/test split on days (first half of retention = train)
dmax = o.day.max(); dmin = o.day.min(); dmid = (dmin+dmax)/2
o["train"] = o.day <= dmid
print(f"days {dmin}..{dmax}, split at {dmid:.0f}; train markets {o[o.train].ticker.nunique()}, test {o[~o.train].ticker.nunique()}")

def brier(p,y): return np.mean((p-y)**2)

# ---- fit k (congel) and kn (naive) on TRAIN, minimizing Brier vs official outcome ----
def fit_k(df, zcol, kgrid):
    best=None
    for k in kgrid:
        p = norm.cdf(df[zcol].values/k)
        b = brier(p, df.y.values)
        if best is None or b<best[1]: best=(k,b)
    return best
tr = o[o.train & o.z_congel.notna() & np.isfinite(o.z_congel)]
kc,_ = fit_k(tr, "z_congel", np.arange(0.4,1.61,0.05))
trn = o[o.train & np.isfinite(o.z_naive)]
kn,_ = fit_k(trn, "z_naive", np.arange(0.4,1.61,0.05))
print(f"fitted k_congel={kc:.2f}  k_naive={kn:.2f}  (train, Brier-min vs official)")

o["congel_P"] = norm.cdf(o.z_congel.values/kc)
o["naive_P"]  = norm.cdf(o.z_naive.values/kn)

# ================= Result 1: does the congel model beat the market? (Brier, OOS) =====
print("\n=== Brier by seconds-to-expiry (TEST half only; lower=better) ===")
print(f"{'s':>4} {'n':>6} {'market':>8} {'congel':>8} {'naive':>8} {'mkt-cong':>9}")
te = o[~o.train]
for s in sorted(o.s.unique(), reverse=True):
    d = te[(te.s==s) & te.market_P.notna() & te.congel_P.notna()]
    if len(d)<50: continue
    bm=brier(d.market_P.values,d.y.values); bc=brier(d.congel_P.values,d.y.values)
    bn=brier(d.naive_P.values,d.y.values)
    print(f"{s:>4} {len(d):>6} {bm:>8.4f} {bc:>8.4f} {bn:>8.4f} {bm-bc:>+9.4f}")

# pooled
d = te[te.market_P.notna() & te.congel_P.notna()]
print(f"\nPOOLED test n={len(d)}: market {brier(d.market_P.values,d.y.values):.4f}  "
      f"congel {brier(d.congel_P.values,d.y.values):.4f}  naive {brier(d.naive_P.values,d.y.values):.4f}")

# ================= Result 2: signed mispricing — does (congel-market) predict (y-market)? ====
# If market underprices the congealing info, congel_P - market_P should positively
# predict realized (y - market_P). Regression slope + market-clustered check.
print("\n=== Signed edge: mean(y-market_P) bucketed by (congel_P - market_P) sign, TEST ===")
d = te[te.market_P.notna() & te.congel_P.notna()].copy()
d["edge"] = d.congel_P - d.market_P
for s in [300,180,120,90,60,45,30,20,10,5]:
    ds = d[d.s==s]
    if len(ds)<50: continue
    pos = ds[ds.edge>0.02]; neg = ds[ds.edge<-0.02]
    def rz(x):
        # market-clustered by day mean then t across days
        return x.groupby(ds.loc[x.index,"day"]).mean()
    r_pos = (pos.y-pos.market_P); r_neg=(neg.y-neg.market_P)
    mp = r_pos.mean() if len(pos) else np.nan
    mn = r_neg.mean() if len(neg) else np.nan
    print(f" s={s:>3}: edge>+2%  n={len(pos):>5} realized(y-mkt)={mp:+.4f} | "
          f"edge<-2% n={len(neg):>5} realized(y-mkt)={mn:+.4f}")

o.to_parquet(f"{SCRATCH}/congeal_scored.parquet")
print("\nsaved scored obs")

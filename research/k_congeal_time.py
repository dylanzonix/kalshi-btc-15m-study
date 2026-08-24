import numpy as np, pandas as pd
from scipy.stats import norm
SCRATCH="/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad"
o=pd.read_parquet(f"{SCRATCH}/congeal_obs.parquet")
book=pd.read_parquet(f"{SCRATCH}/book_last300.parquet")
ad={}; bd={}
for tk,g in book.groupby("ticker",sort=False):
    a=g.ask_last.values; b=g.bid_last.values; bb=g.b.values
    ad[tk]=dict(zip(bb[np.isfinite(a)], a[np.isfinite(a)]))
    bd[tk]=dict(zip(bb[np.isfinite(b)], b[np.isfinite(b)]))
def fresh(d,tk,s,offs):
    dd=d.get(tk)
    if dd is None:return np.nan
    for off in offs:
        v=dd.get(s+off)
        if v is not None:return v
    return np.nan
OFFS=[-1,-2,-3,-4]  # STRICTLY after decision instant
kc=0.80
o["z_congel"]=(o.ES-o.Kp)/o.SD
o["congel_P"]=norm.cdf(o.z_congel.values/kc)
def fee_c(pc):P=pc/100.0;return 7.0*P*(1-P)
SGRID=[50,45,40,35,30,25,20,15,10,5]
o=o[o.s.isin(SGRID)&o.good_strike&np.isfinite(o.z_congel)].copy()
o["fa"]=[fresh(ad,tk,s,OFFS) for tk,s in zip(o.ticker,o.s)]
o["fb"]=[fresh(bd,tk,s,OFFS) for tk,s in zip(o.ticker,o.s)]
o["week"]=(o.day//7)

thr=0.05
yb=o[(o.fa.notna())&(o.congel_P>o.fa/100.0+thr)].copy()
yb["net"]=100*yb.y-yb.fa-fee_c(yb.fa)
nb=o[(o.fb.notna())&((1-o.congel_P)>(100-o.fb)/100.0+thr)].copy()
nb["net"]=100*(1-nb.y)-(100-nb.fb)-fee_c(100-nb.fb)
tr=pd.concat([yb[["week","day","ticker","net","s"]],nb[["week","day","ticker","net","s"]]])
print(f"STRICTLY-AFTER fill, thr={thr}, s<=50.  total trades={len(tr)}")
print("\n=== by week (net cents/contract, market-clustered t) ===")
for w,g in tr.groupby("week"):
    cm=g.groupby("ticker").net.mean()
    t=cm.mean()/(cm.std(ddof=1)/np.sqrt(len(cm))) if len(cm)>1 else np.nan
    d0=g.day.min();d1=g.day.max()
    print(f" week {w} (days {d0}-{d1}): n={len(g):>5} net={g.net.mean():+6.2f}c  t={t:+.2f}")
cm=tr.groupby("ticker").net.mean()
t=cm.mean()/(cm.std(ddof=1)/np.sqrt(len(cm)))
print(f"\nPOOLED: n={len(tr)} net={tr.net.mean():+.2f}c market-clustered t={t:+.2f} (n_mkts={len(cm)})")

# by seconds-to-expiry
print("\n=== by s (strictly-after, thr=0.05) ===")
for s in SGRID:
    g=tr[tr.s==s]
    if len(g)<30:continue
    cm=g.groupby("ticker").net.mean()
    t=cm.mean()/(cm.std(ddof=1)/np.sqrt(len(cm))) if len(cm)>1 else np.nan
    print(f" s={s:>3}: n={len(g):>4} net={g.net.mean():+6.2f}c t={t:+.2f}")

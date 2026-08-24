"""kd-mmmodel step 3: is the DLP averaging-aware? estimate effective time-removed 'a'
in  effvar(tau) = sigma^2 * (tau - a).  a=0 naive point-terminal, a~40 full 60s-avg aware."""
import pandas as pd, numpy as np
from scipy.stats import norm
pd.set_option('display.width',200)

m=pd.read_parquet('reports/kd_mmmodel_panel.parquet')
m=m[(m.tau>=60)&(m.tau<=840)&(m.spot_stale<=120)&m.spot.notna()&m.rv15m.notna()&(m.rv15m>0)].copy()
m['money_log']=np.log(m.spot/m.K)
m['q']=norm.ppf(m.p.clip(1e-4,1-1e-4))
m['day']=pd.to_datetime(m.close_ts,unit='s').dt.date
sel=(m.q.abs()>0.2)&(m.money_log.abs()>2e-5)
d=m[sel].copy()
# effective variance implied by the quote (per contract), backed out WITHOUT a tau assumption:
# q = money/sqrt(effvar)  ->  effvar = (money/q)^2
d['effvar']=(d.money_log/d.q)**2
d=d[(d.effvar>0)&(d.effvar<1e-4)]
# normalize by market realized variance so sigma-level differences don't drive the regression
d['Y']=d.effvar/(d.rv15m**2)     # ~ (sigma_eff/rv)^2 * (tau - a)

def fit_a(sub, label):
    # robust: bin by tau, take median Y per bin, weighted OLS Y=slope*tau+intercept
    sub=sub.copy()
    sub['tb']=pd.cut(sub.tau,[60,90,120,150,180,240,300,360,420,480,540,600,660,720,780,840])
    g=sub.groupby('tb',observed=True).agg(tau=('tau','median'),Y=('Y','median'),n=('Y','size')).dropna()
    if len(g)<4:
        print(label,'too few bins'); return None
    b1,b0=np.polyfit(g.tau,g.Y,1)
    a=-b0/b1
    k=np.sqrt(b1)              # sigma_eff/rv slope
    yhat=b1*g.tau+b0; r2=1-((g.Y-yhat)**2).sum()/((g.Y-g.Y.mean())**2).sum()
    print(f'{label:22s} n={len(sub):6d}  a={a:6.1f}s  k(sig/rv)={k:.3f}  R2={r2:.4f}')
    return a,k

print('THEORY: a=0 naive point-terminal ; a=40s full 60s-TWAP-aware\n')
fit_a(d,'ALL')
print()
# stability over time: weekly
d['week']=pd.to_datetime(d.close_ts,unit='s').dt.to_period('W').astype(str)
for wk,sub in d.groupby('week'):
    fit_a(sub,'week '+wk)

print('\n=== raw median Y (=effvar/rv15m^2) by tau, ALL ===')
d['tb']=pd.cut(d.tau,[60,90,120,180,300,420,600,840])
print(d.groupby('tb',observed=True).agg(tau=('tau','median'),Y=('Y','median'),n=('Y','size')))

"""kd-mmmodel step 2: fit the implied model family from quotes."""
import pandas as pd, numpy as np
from scipy.stats import norm
pd.set_option('display.width',200)

m=pd.read_parquet('reports/kd_mmmodel_panel.parquet')
# gates
m=m[(m.tau>=60)&(m.tau<=840)&(m.spot_stale<=120)&m.spot.notna()&m.rv60m.notna()].copy()
m['money_log']=np.log(m.spot/m.K)          # signed log-moneyness
m['money_abs']=(m.spot-m.K)/m.K            # ~ same first order
m['q']=norm.ppf(m.p.clip(1e-4,1-1e-4))     # inverse-normal of implied prob
m['day']=pd.to_datetime(m.close_ts,unit='s').dt.date

print('rows after gate',len(m),'markets',m.ticker.nunique())

# ---- implied instantaneous sigma per sqrt-second: p = Phi(money/(sig*sqrt(tau)))
sel=(m.q.abs()>0.15)&(m.money_log.abs()>1e-4)
d=m[sel].copy()
d['sig_impl']=d.money_log/(d.q*np.sqrt(d.tau))
d=d[(d.sig_impl>0)&(d.sig_impl<0.001)]     # keep physical positives
print('\n=== implied sigma (per sqrt-sec) by tau bucket (median) vs realized ===')
d['taub']=pd.cut(d.tau,[59,120,180,300,420,600,840])
g=d.groupby('taub',observed=True).agg(n=('sig_impl','size'),
      sig_impl_med=('sig_impl','median'),
      rv5m=('rv5m','median'),rv60m=('rv60m','median'),rv4h=('rv4h','median'))
print(g)

# ratio implied/realized by tau -> term structure signature
print('\n=== ratio sig_impl / rv (median) by tau ===')
for w in ['rv5m','rv15m','rv60m','rv4h','rv12h']:
    d['r_'+w]=d.sig_impl/d[w]
gg=d.groupby('taub',observed=True).agg(**{w:('r_'+w,'median') for w in ['rv5m','rv15m','rv60m','rv4h','rv12h']})
print(gg)

# which realized window best explains implied sigma? regress log(sig_impl) on log(rv_w), pick best R2
print('\n=== fit: sig_impl ~ realized window (OLS on logs, per-window R2) ===')
import numpy as np
for w in ['rv5m','rv15m','rv60m','rv4h','rv12h']:
    x=np.log(d[w].clip(1e-9)); y=np.log(d.sig_impl)
    ok=np.isfinite(x)&np.isfinite(y)
    x,y=x[ok],y[ok]
    bx=np.polyfit(x,y,1); yhat=np.polyval(bx,x)
    r2=1-((y-yhat)**2).sum()/((y-y.mean())**2).sum()
    print(f'  {w:6s} slope={bx[0]:.3f} intercept={bx[1]:.3f} R2={r2:.4f} corr={np.corrcoef(x,y)[0,1]:.3f}')

"""kd-mmmodel step 4: blind-spot hunt. The fitted model uses ~1.07*trailing-15m RV and is
TWAP-aware. Its provable omission: forward vol != trailing vol. Test conditional calibration
of the DLP mid at a fixed decision time against realized outcomes, keyed to variables the
model omits. Market-clustered SE, pre-registered grid, BH correction."""
import pandas as pd, numpy as np
from scipy.stats import norm
pd.set_option('display.width',220)

DEC=10   # decision at min_to_close (tau ~ 600s)

pan=pd.read_parquet('reports/kd_mmmodel_panel.parquet')
# decision-time slice: one row per market at min_to_close==DEC
d=pan[pan.min_to_close==DEC].copy()
d=d[(d.spot_stale<=120)&d.spot.notna()&d.rv15m.notna()&(d.rv15m>0)&(d.rv5m>0)&(d.rv60m>0)].copy()
d['p']=d.mid/100.0
d['yes']=d.yes.astype(float)
d['money']=np.log(d.spot/d.K)
d['hour']=pd.to_datetime(d.close_ts,unit='s').dt.hour
d['dow']=pd.to_datetime(d.close_ts,unit='s').dt.dayofweek   # 0=Mon
d['weekend']=d.dow.isin([5,6])
d['volsig']=np.log(d.rv5m/d.rv60m)          # >0 recent spike (model likely over-prices vol)
d['rv15_q']=pd.qcut(d.rv15m,5,labels=False)
d['day']=pd.to_datetime(d.close_ts,unit='s').dt.date
print('decision rows (markets)',len(d),'  base yes rate',d.yes.mean().round(4),
      '  mean price',d.p.mean().round(4))

# forward realized vol over [decision_end, close] for DIAGNOSIS of the model's vol error
s=pd.read_parquet('data/kalshi_corpus/btc_1s.parquet',columns=['sec','close_ff'])
lp=np.log(s['close_ff'].values); r2=np.diff(lp,prepend=lp[0])**2
sec0=int(s['sec'].iloc[0]); csum=np.concatenate([[0.0],np.cumsum(r2)]); N=len(r2)
def fwd_rv(end_sec,close_sec):
    j0=end_sec-sec0; j1=close_sec-sec0
    if j0<0 or j1>=N or j1<=j0: return np.nan
    return np.sqrt((csum[j1+1]-csum[j0+1])/(j1-j0))
d['fwd_rv']=[fwd_rv(int(e),int(c)) for e,c in zip(d.end_period_ts,d.close_ts)]
d['volerr']=np.log(1.07*d.rv15m/d.fwd_rv)   # model vol / forward vol; >0 model over-priced vol

# ---- (0) diagnosis: is the model's vol error predictable ex-ante by volsig? (mean reversion)
print('\n=== model vol-error (log[1.07*rv15m/fwd_rv]) by volsig quintile ===')
d['volsig_q']=pd.qcut(d.volsig,5,labels=False)
print(d.groupby('volsig_q').agg(volsig=('volsig','median'),volerr=('volerr','median'),
      fwd_over_trail=('volerr',lambda x:np.exp(-x.median())),n=('volerr','size')))

# ---- clustered calibration helper: mean(yes-p) with SE clustered by day
def cal(sub):
    g=sub.groupby('day').agg(n=('yes','size'),dy=('yes','sum'),dp=('p','sum'))
    # per-day mean of (yes-p)
    daymean=(g.dy-g.dp)/g.n
    w=g.n/g.n.sum()
    est=(daymean*w).sum()
    # clustered SE across days (weighted)
    v=((w**2)*((daymean-est)**2)).sum()
    return est*100, np.sqrt(v)*100, len(sub)   # in cents

print('\n=== CONDITIONAL CALIBRATION: (realized yes - implied p) in cents, clustered by day ===')
rows=[]
def test(name,sub):
    if len(sub)<200: return
    e,se,n=cal(sub); rows.append((name,e,se,n,e/se if se>0 else 0))

# pre-registered grid
for q in range(5): test(f'rv15m_q{q}',d[d.rv15_q==q])
for q in range(5): test(f'volsig_q{q}',d[d.volsig_q==q])
for h0 in range(0,24,4): test(f'hour_{h0}-{h0+3}',d[(d.hour>=h0)&(d.hour<h0+4)])
test('weekend',d[d.weekend]); test('weekday',d[~d.weekend])
# moneyness (signed) buckets
d['mb']=pd.cut(d.p,[0,.1,.25,.4,.6,.75,.9,1.0])
for b in d.mb.cat.categories: test(f'price{b}',d[d.mb==b])
# interactions: vol spike x wing
test('volsig_hi & wing(p<.25|p>.75)',d[(d.volsig_q==4)&((d.p<.25)|(d.p>.75))])
test('volsig_lo & wing',d[(d.volsig_q==0)&((d.p<.25)|(d.p>.75))])
test('volsig_hi & atm(.4<p<.6)',d[(d.volsig_q==4)&(d.p>.4)&(d.p<.6)])

R=pd.DataFrame(rows,columns=['cell','err_c','se_c','n','t'])
# BH correction
from scipy.stats import norm as N
R['p_two']=2*(1-N.cdf(R.t.abs()))
R=R.sort_values('p_two').reset_index(drop=True)
mtests=len(R); R['bh_thresh']=(np.arange(1,mtests+1)/mtests)*0.05
R['bh_sig']=R.p_two<=R.bh_thresh
print(R.to_string(index=False))
print(f'\n{mtests} cells tested; BH q=0.05 survivors:', R[R.bh_sig].cell.tolist())
d.to_parquet('reports/kd_mmblind_decision.parquet')

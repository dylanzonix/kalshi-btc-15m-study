"""k-condcalib clean pass: (1) FDR over CLEAN (no-look-ahead) dims only,
(2) shrink-to-50 slope test, (3) longshot band crossed by clean regimes w/
split-half, (4) tradeable net-of-cost for the favorite-longshot tilt."""
import numpy as np, pandas as pd
from scipy import stats

def ols_hc0(x, y):
    """simple OLS y~a+b*x with HC0 robust SEs. returns a,b,se_b."""
    X=np.column_stack([np.ones_like(x), x])
    XtXi=np.linalg.inv(X.T@X)
    beta=XtXi@(X.T@y)
    resid=y-X@beta
    S=(X*resid[:,None])
    meat=S.T@S
    cov=XtXi@meat@XtXi
    return beta[0],beta[1],np.sqrt(cov[1,1])

BANDS=[0,5,10,20,30,40,50,60,70,80,90,95,100]
LAB=[f'{BANDS[i]}-{BANDS[i+1]}' for i in range(len(BANDS)-1)]
def band_of(x): return pd.cut(x,bins=BANDS,right=False,labels=LAB,include_lowest=True)
def qb(s,q=5,l=None):
    try: return pd.qcut(s,q,labels=l,duplicates='drop')
    except: return pd.Series(index=s.index,dtype='object')
def cell(df,mc):
    p=df[mc].to_numpy()/100; o=df.outcome.to_numpy().astype(float); d=(o-p)*100
    n=len(d); mean=d.mean(); se=d.std(ddof=1)/np.sqrt(n) if n>1 else np.nan
    return n,mean,(mean/se if se else np.nan),p.mean()*100,o.mean()*100
def bh(p,q=0.10):
    p=np.asarray(p); o=np.argsort(p); m=len(p); th=q*np.arange(1,m+1)/m
    ok=p[o]<=th
    if not ok.any(): return np.zeros(m,bool)
    return p<=p[o][np.max(np.where(ok))]

df=pd.read_parquet('reports/k_condcalib_features.parquet')
df=df[df.mid_10.notna()&df.rv_1h.notna()&df.trend_1h_bps.notna()].copy()
df=df.sort_values('close_ts')
df['rv_q']=qb(df.rv_1h,5,['rv_Q1','rv_Q2','rv_Q3','rv_Q4','rv_Q5'])
df['vol_q']=qb(df.trail_vol_10,5,['tv_Q1','tv_Q2','tv_Q3','tv_Q4','tv_Q5'])
df['amv_q']=qb(df.trend_1h_bps.abs(),5,['am_Q1','am_Q2','am_Q3','am_Q4','am_Q5'])
df['smv_q']=qb(df.trend_1h_bps,5,['sm_Q1','sm_Q2','sm_Q3','sm_Q4','sm_Q5'])
df['hblock']=(df.hour_utc//4).map({0:'utc00',1:'utc04',2:'utc08',3:'utc12',4:'utc16',5:'utc20'})
CLEAN={'rv':'rv_q','trailvol':'vol_q','absmove':'amv_q','signmove':'smv_q',
       'session':'session','hblock':'hblock'}

# ---------- 1. FDR over CLEAN dims only ----------
grid=[]
for dn,col in CLEAN.items():
    for g,sub in df.groupby(col,observed=True):
        s=sub.copy(); s['b']=band_of(s.mid_10)
        for lab in LAB:
            ss=s[s.b==lab]
            if len(ss)<50: continue
            n,mean,t,pm,wr=cell(ss,'mid_10')
            grid.append(dict(dim=dn,group=str(g),band=lab,n=n,mean_mid=pm,winrate=wr,gap=mean,t=t))
grid=pd.DataFrame(grid)
grid['p']=2*stats.norm.sf(np.abs(grid.t))
grid['bh']=bh(grid.p.values,0.10)
print(f'CLEAN grid: {len(grid)} cells tested, {grid.bh.sum()} survive BH-FDR q=0.10')
print(grid[grid.bh].sort_values('p')[['dim','group','band','n','mean_mid','winrate','gap','t','p']].to_string(index=False))
print('\n-- top 12 by |t| (clean) --')
print(grid.reindex(grid.t.abs().sort_values(ascending=False).index).head(12)
      [['dim','group','band','n','mean_mid','winrate','gap','t','bh']].to_string(index=False))
grid.to_csv('reports/k_condcalib_clean_grid.csv',index=False)

# ---------- 2. shrink-to-50 slope test (whole sample + split-half) ----------
print('\n===== shrink-to-50: outcome ~ a + b*(mid/100); b>1 => quotes too timid =====')
def slope(d,mc='mid_10'):
    a,b,se=ols_hc0(d[mc].to_numpy()/100, d.outcome.to_numpy().astype(float))
    return b,(b-1)/se,a
for tag,d in [('ALL',df),('H1',df[df.close_ts<=df.close_ts.median()]),
              ('H2',df[df.close_ts>df.close_ts.median()])]:
    b,tb,a=slope(d); print(f'{tag}: n={len(d)} slope={b:.4f} intercept={a:.4f} t(slope-1)={tb:.2f}')
for tau in (5,2):
    b,tb,a=slope(df,f'mid_{tau}'); print(f'tau={tau}: slope={b:.4f} t(b-1)={tb:.2f}')

# ---------- 3. longshot band (mid 10-20 & 80-90) by clean regime, split-half ----------
print('\n===== does any clean regime SHARPEN the extreme-band tilt? (split-half) =====')
med=df.close_ts.median()
for band,lo,hi in [('LS 10-20',10,20),('FAV 80-90',80,90)]:
    print(f'-- {band} --')
    for dn,col in [('rv','rv_q'),('trailvol','vol_q'),('absmove','amv_q'),('session','session')]:
        for g,sub in df.groupby(col,observed=True):
            ss=sub[(sub.mid_10>=lo)&(sub.mid_10<hi)]
            if len(ss)<60: continue
            n,mean,t,pm,wr=cell(ss,'mid_10')
            h1=ss[ss.close_ts<=med]; h2=ss[ss.close_ts>med]
            g1=cell(h1,'mid_10')[1] if len(h1)>=20 else np.nan
            g2=cell(h2,'mid_10')[1] if len(h2)>=20 else np.nan
            print(f'  {dn}:{g:<10} n={n:4d} gap={mean:+6.2f}c t={t:+5.2f}  H1={g1:+6.2f} H2={g2:+6.2f}')

# ---------- 4. tradeable net for the unconditional extreme-band tilt ----------
print('\n===== tradeable net-of-cost (taker) for extreme bands, tau=10 =====')
def taker_fee(P): return 0.07*P*(1-P)*100  # cents/contract, un-ceiled (<=~1.75c)
for lab,lo,hi,side in [('10-20',10,20,'sell_yes'),('80-90',80,90,'buy_yes'),
                        ('5-10',5,10,'sell_yes'),('90-95',90,95,'buy_yes')]:
    ss=df[(df.mid_10>=lo)&(df.mid_10<hi)]
    if len(ss)<30: continue
    wr=ss.outcome.mean()
    bid=ss.bid_10.mean(); ask=ss.ask_10.mean(); P=ss.mid_10.mean()/100
    if side=='sell_yes':   # taker sells YES at bid; pays fee; wins keep (bid-100) loses keep bid
        ev=bid-wr*100
    else:                  # taker buys YES at ask
        ev=wr*100-ask
    fee=taker_fee(P)
    print(f'{lab} {side}: n={len(ss)} winrate={wr*100:.1f} bid={bid:.1f} ask={ask:.1f} '
          f'gross={ev:+.2f}c fee={fee:.2f}c NET={ev-fee:+.2f}c')

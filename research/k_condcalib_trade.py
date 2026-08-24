"""k-condcalib tradeable test: the shrink-to-50 tilt as a TAKER strategy,
walk-forward, honest fills + ceiled fee + per-market t-stats.

Rule: at tau=10, fair_i = a + b*(mid_i/100) with (a,b) fit on the OTHER half.
 - buy YES at ask_10  if fair - ask/100  > margin
 - sell YES at bid_10 if bid/100 - fair  > margin
Hold to settlement. Net EV/contract in cents, market = obs unit (one per market).
Fee: ceil(0.07*N*P*(1-P)) cents per order; per-contract at size = 0.07*P*(1-P)*100
(amortized; also report a pessimistic +1c/ct fixed for the ceiling at tiny size).
"""
import numpy as np, pandas as pd

def ols(x,y):
    X=np.column_stack([np.ones_like(x),x]); XtXi=np.linalg.inv(X.T@X)
    beta=XtXi@(X.T@y); r=y-X@beta; S=X*r[:,None]; cov=XtXi@(S.T@S)@XtXi
    return beta[0],beta[1],np.sqrt(cov[1,1])
def tstat(v):
    v=np.asarray(v,float); n=len(v)
    return v.mean(), v.std(ddof=1)/np.sqrt(n) if n>1 else np.nan, \
           (v.mean()/(v.std(ddof=1)/np.sqrt(n)) if n>1 and v.std()>0 else np.nan), n

df=pd.read_parquet('reports/k_condcalib_features.parquet')
df=df[df.mid_10.notna()&df.bid_10.notna()&df.ask_10.notna()].copy().sort_values('close_ts')
df['fee_c']=0.07*(df.mid_10/100)*(1-df.mid_10/100)*100  # amortized taker fee, cents/ct

def run(train,test,margin,tag,pess_fee=0.0):
    a,b,_=ols(train.mid_10.to_numpy()/100, train.outcome.to_numpy().astype(float))
    t=test.copy()
    t['fair']=a+b*(t.mid_10/100)
    ev=[]; side=[]
    for _,r in t.iterrows():
        f=r.fair
        if f - r.ask_10/100 > margin:          # buy YES at ask
            e=100*r.outcome - r.ask_10 - r.fee_c - pess_fee; ev.append(e); side.append('buyY')
        elif r.bid_10/100 - f > margin:         # sell YES at bid
            e=r.bid_10 - 100*r.outcome - r.fee_c - pess_fee; ev.append(e); side.append('sellY')
        else:
            ev.append(np.nan); side.append('none')
    t['ev']=ev; t['side']=side
    tr=t[t.side!='none']
    m,se,ts,n=tstat(tr.ev.values)
    hit=(tr.ev>0).mean() if n else np.nan
    return dict(tag=tag,a=a,b=b,margin=margin,n=n,net_ct=m,se=se,t=ts,hit=hit,
                frac_traded=n/len(t)), t

med=df.close_ts.median()
H1=df[df.close_ts<=med]; H2=df[df.close_ts>med]

print('===== walk-forward TAKER on shrink-to-50 fair value (tau=10) =====')
print('margin = required edge (prob) beyond crossing the quote, BEFORE fee\n')
rows=[]
for margin in (0.0,0.01,0.02,0.03,0.05):
    r1,_=run(H1,H2,margin,f'H1->H2 m={margin}')
    r2,_=run(H2,H1,margin,f'H2->H1 m={margin}')
    rows+=[r1,r2]
res=pd.DataFrame(rows)
print(res[['tag','b','n','frac_traded','net_ct','t','hit']].to_string(index=False,
      float_format=lambda x:f'{x:.3f}'))

print('\n===== pooled OOS (both directions concatenated) per margin =====')
for margin in (0.0,0.01,0.02,0.03,0.05):
    _,t2=run(H1,H2,margin,'')
    _,t1=run(H2,H1,margin,'')
    ev=np.concatenate([t2[t2.side!='none'].ev.values, t1[t1.side!='none'].ev.values])
    m,se,ts,n=tstat(ev)
    # pessimistic ceiling: add 1c/ct
    evp=ev-1.0; mp,_,tsp,_=tstat(evp)
    print(f'margin={margin}: n={n} net={m:+.3f}c t={ts:.2f} hit={(ev>0).mean():.3f} | '
          f'pess(+1c ceil) net={mp:+.3f}c t={tsp:.2f}')

print('\n===== robustness: unconditional band rule (no model), full sample =====')
def band_rule():
    out=[]
    # sell longshots 10-20, buy favorites 80-95
    ls=df[(df.mid_10>=10)&(df.mid_10<20)]
    ev_ls=ls.bid_10 - 100*ls.outcome - ls.fee_c
    fav=df[(df.mid_10>=80)&(df.mid_10<95)]
    ev_fav=100*fav.outcome - fav.ask_10 - fav.fee_c
    for nm,ev in [('sell_LS_10-20',ev_ls.values),('buy_FAV_80-95',ev_fav.values),
                  ('combined',np.concatenate([ev_ls.values,ev_fav.values]))]:
        m,se,ts,n=tstat(ev)
        # split half
        print(f'{nm:16s} n={n:4d} net={m:+.3f}c t={ts:.2f} hit={(ev>0).mean():.3f}')
band_rule()

print('\n-- combined band rule split-half --')
for hn,h in [('H1',H1),('H2',H2)]:
    ls=h[(h.mid_10>=10)&(h.mid_10<20)]; fav=h[(h.mid_10>=80)&(h.mid_10<95)]
    ev=np.concatenate([(ls.bid_10-100*ls.outcome-ls.fee_c).values,
                       (100*fav.outcome-fav.ask_10-fav.fee_c).values])
    m,se,ts,n=tstat(ev); print(f'{hn}: n={n} net={m:+.3f}c t={ts:.2f}')

res.to_csv('reports/k_condcalib_trade.csv',index=False)
print('\nwrote reports/k_condcalib_trade.csv')

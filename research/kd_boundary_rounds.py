import duckdb, numpy as np, pandas as pd
from scipy import stats
con=duckdb.connect()
m=con.execute('''SELECT ticker, strike, expiration_value, result, volume, open_interest,
   last_price_cents, close_time, close_ts FROM 'data/kalshi_corpus/markets.parquet'
   WHERE result IN ('yes','no') AND strike IS NOT NULL''').df()
m['yes']=(m.result=='yes').astype(int)
def dist_to_mult(x,q): 
    r=np.mod(x,q); return np.minimum(r,q-r)
for q in [1000,500,100,50,25,10]:
    m[f'd{q}']=dist_to_mult(m.strike,q)
print('n',len(m),' strike range',m.strike.min(),m.strike.max())
# distribution of how close strikes get to round numbers
for q in [1000,500,100]:
    for thr in [1,2,5,10]:
        c=(m[f'd{q}']<thr).sum()
        print(f'within ${thr} of $%d multiple: %d (%.2f%%)'%(q,c,100*c/len(m)))
print('---- up-rate & volume by roundness ($100 grid) ----')
# roundness class: nearest 100 within $5 = "round", control = rest
m['round100']=(m.d100<5).astype(int)
m['round1000']=(m.d1000<10).astype(int)   # within $10 of a round thousand
for col in ['round100','round1000']:
    for v,g in m.groupby(col):
        print(f'{col}={v}: n={len(g)} uprate={g.yes.mean():.4f} med_vol={g.volume.median():.0f} mean_vol={g.volume.mean():.0f} med_OI={g.open_interest.median():.0f}')
    a=m[m[col]==1].yes; b=m[m[col]==0].yes
    t,p=stats.ttest_ind(a,b,equal_var=False)
    print(f'  uprate diff t={t:.2f} p={p:.3f}')
    # volume test (log)
    va=np.log1p(m[m[col]==1].volume); vb=np.log1p(m[m[col]==0].volume)
    t2,p2=stats.ttest_ind(va,vb,equal_var=False)
    print(f'  log-volume diff t={t2:.2f} p={p2:.3f}  meanlogvol round={va.mean():.3f} other={vb.mean():.3f}')

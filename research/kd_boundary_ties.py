import duckdb, numpy as np, pandas as pd
con=duckdb.connect()
m=con.execute('''SELECT ticker, strike, expiration_value, result, close_time,
   last_price_cents, volume FROM 'data/kalshi_corpus/markets.parquet'
   WHERE result IN ('yes','no') AND strike IS NOT NULL AND expiration_value IS NOT NULL''').df()
m['diff_usd']=m.expiration_value - m.strike           # >=0 => yes by rule
m['diff_bps']=1e4*m.diff_usd/m.strike
m['yes']=(m.result=='yes').astype(int)
print('n',len(m))
# rule check
print('rule holds (result==yes iff ev>=strike):', ((m.diff_usd>=0).astype(int)==m.yes).mean())
# exact ties
exact=m[np.abs(m.diff_usd)<1e-9]
print('EXACT ties (|ev-strike|<1e-9):', len(exact), 'of', len(m), ' -> all yes?', exact.yes.mean() if len(exact) else 'na')
# rounding: ev and strike both 2 decimals?
print('strike has >2 decimals:', (np.abs(m.strike*100-np.round(m.strike*100))>1e-6).mean())
print('ev has >2 decimals:', (np.abs(m.expiration_value*100-np.round(m.expiration_value*100))>1e-6).mean())
# near-tie yes rate in fine bins of diff_bps
bins=[-100,-5,-2,-1,-0.5,-0.25,-0.1,0,0.1,0.25,0.5,1,2,5,100]
m['b']=pd.cut(m.diff_bps,bins)
g=m.groupby('b',observed=True).agg(n=('yes','size'),yesrate=('yes','mean'),mean_diffbps=('diff_bps','mean')).reset_index()
pd.set_option('display.width',200)
print(g.to_string())
# how many within X bps
for x in [0.1,0.5,1,2,5]:
    print(f'|diff|<{x}bps: {(m.diff_bps.abs()<x).mean()*100:.2f}%  yes-rate={m[m.diff_bps.abs()<x].yes.mean():.4f}  n={(m.diff_bps.abs()<x).sum()}')
# asymmetry test: among |diff|<1bps, is yes-rate > 50%? (rule gives ties to yes)
near=m[m.diff_bps.abs()<1]
from scipy import stats
k=near.yes.sum();nn=len(near)
print(f'near<1bps yes={k}/{nn}={k/nn:.4f}, binom p(>0.5)={stats.binomtest(k,nn,0.5,alternative="greater").pvalue:.4f}')
# does the quoted price (last_price) reflect near-tie? for near-strike markets, last price vs 50
print('near<1bps last_price_cents mean/median:', near.last_price_cents.mean(), near.last_price_cents.median())

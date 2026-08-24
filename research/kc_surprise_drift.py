"""kc-surprise-drift: does the FLB longshot-band maker edge depend on whether the
price reached 11-17c via a SHARP BTC move (surprise) or a slow DRIFT?

Maker P&L convention (matches findings/DECAY-VERIFIED.md): a taker buying the
longshot side at price p means a resting maker SOLD it at p; maker pnl/contract =
p - 100*[longshot side wins]. Fill-weighted by contracts actually lifted.

Surprise = trailing BTC move over w sec in units of trailing realized vol.
Pre-registered split (fixed before any outcome was looked at):
  |z| > 2  = SURPRISE ;  |z| < 0.5 = DRIFT ; 0.5<=|z|<=2 = MID (excluded from split).
Windows w in {60,120,300}s. All inference market-clustered via bootstrap over tickers.
"""
import numpy as np, pandas as pd, sys
SC='/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad'
RNG=np.random.default_rng(20260824)
B=4000
SURP=2.0; DRIFT=0.5
DECAY_TS=pd.Timestamp('2026-08-10',tz='UTC').timestamp()

df=pd.read_parquet(f'{SC}/merged.parquet')
df=df[(df['stale_s']<=30)&df['z60'].notna()&df['z120'].notna()&df['z300'].notna()].copy()
print(f'usable prints {len(df):,}  contracts {df.ct.sum():,.0f}  markets {df.ticker.nunique()}',file=sys.stderr)

tickers=df['ticker'].unique(); tix={t:i for i,t in enumerate(tickers)}; M=len(tickers)
df['mi']=df['ticker'].map(tix).values
BOOT=RNG.integers(0,M,size=(B,M))   # shared resample indices

def cell_stats(sub, regmask):
    """fill-weighted maker pnl for rows in sub[regmask], market-clustered bootstrap."""
    s=sub[regmask]
    if len(s)==0: return None
    num=np.bincount(s['mi'].values, weights=(s['ct']*s['pnl']).values, minlength=M)
    den=np.bincount(s['mi'].values, weights=s['ct'].values, minlength=M)
    tot_ct=den.sum()
    if tot_ct<=0: return None
    ev=num.sum()/tot_ct
    bn=num[BOOT].sum(1); bd=den[BOOT].sum(1)
    ok=bd>0
    bev=bn[ok]/bd[ok]
    se=bev.std()
    lo,hi=np.percentile(bev,[2.5,97.5])
    return dict(ev=ev, se=se, t=ev/se if se>0 else np.nan, lo=lo, hi=hi,
                n_ct=tot_ct, n_mkt=int((den>0).sum()), p_boot=2*min((bev>0).mean(),(bev<0).mean()))

def regimes(sub,w):
    z=sub[f'z{w}'].abs().values
    return {'surprise':z>SURP,'drift':z<DRIFT,'mid':(z>=DRIFT)&(z<=SURP)}

def run_block(sub,label,windows=(60,120,300)):
    rows=[]
    tot=sub['ct'].sum()
    for w in windows:
        R=regimes(sub,w)
        for name,mask in R.items():
            st=cell_stats(sub,mask)
            if st is None: continue
            st.update(block=label,window=w,regime=name,vol_share=st['n_ct']/tot)
            rows.append(st)
    return rows

allrows=[]
# --- full corpus, all tte
allrows+=run_block(df,'ALL_tte-all')
# --- core band tte 240-900 (the flagship band), by era
core=df[(df['tte']>=240)&(df['tte']<=900)]
allrows+=run_block(core,'CORE_240-900_full')
allrows+=run_block(core[core['close_ts']<DECAY_TS],'CORE_240-900_preAug10')
allrows+=run_block(core[core['close_ts']>=DECAY_TS],'CORE_240-900_postAug10')
# --- tte cross-cut (full corpus)
bands=[('0-2m',0,120),('2-4m',120,240),('4-9m',240,540),('9-15m',540,900)]
for nm,a,b in bands:
    sb=df[(df['tte']>=a)&(df['tte']<b)]
    allrows+=run_block(sb,f'TTE_{nm}')

res=pd.DataFrame(allrows)
res=res[['block','window','regime','ev','se','t','lo','hi','p_boot','n_ct','n_mkt','vol_share']]
res.to_csv('reports/kc_surprise_drift.csv',index=False)
pd.set_option('display.width',200,'display.max_rows',200,'display.float_format',lambda x:f'{x:8.3f}')
print(res.to_string(index=False))

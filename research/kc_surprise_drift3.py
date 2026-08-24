"""Part 3: robustness — classify by the BINARY's OWN recent price move (candles.parquet,
mid = (yes_bid_close+yes_ask_close)/2) instead of BTC z. Orthogonal check on the
surprise-vs-drift split. Also a signed-surprise check (does the direction matter)."""
import numpy as np, pandas as pd
SC='/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad'
RNG=np.random.default_rng(20260824); B=4000
DECAY=pd.Timestamp('2026-08-10',tz='UTC').timestamp()

# ---- binary own mid-move per (ticker, minute) ----
c=pd.read_parquet('data/kalshi_corpus/candles.parquet',
    columns=['ticker','min_to_close','yes_bid_close','yes_ask_close'])
c['mid']=(c['yes_bid_close']+c['yes_ask_close'])/2.0
c=c.sort_values(['ticker','min_to_close'])   # min_to_close: 14 (open)..-1 ; larger=earlier
# move over last ~1min = mid[m] - mid at (m one minute earlier = min_to_close+1)
c['mid_prev1']=c.groupby('ticker')['mid'].shift(-1)   # shift(-1) => next row = larger min_to_close = earlier in time
c['dmid1']=(c['mid']-c['mid_prev1']).abs()
cm=c[['ticker','min_to_close','dmid1']]

df=pd.read_parquet(f'{SC}/merged.parquet')
df=df[(df['stale_s']<=30)&df['z60'].notna()].copy()
df['min_to_close']=np.clip(np.round(df['tte']/60.0),-1,14).astype(int)
df=df.merge(cm,on=['ticker','min_to_close'],how='left')
core=df[(df.tte>=240)&(df.tte<=900)].copy()

tickers=core['ticker'].unique(); tix={t:i for i,t in enumerate(tickers)}; M=len(tickers)
core['mi']=core['ticker'].map(tix).values
BOOT=RNG.integers(0,M,size=(B,M))
def fw(sub,mask):
    s=sub[mask]; num=np.bincount(s.mi.values,weights=(s.ct*s.pnl).values,minlength=M)
    den=np.bincount(s.mi.values,weights=s.ct.values,minlength=M); return num,den
def ev_ci(num,den):
    ev=num.sum()/den.sum(); b=num[BOOT].sum(1)/den[BOOT].sum(1)
    return ev,b.std(),2*min((b>0).mean(),(b<0).mean()),den.sum()

print('=== BINARY-OWN-MOVE classifier (|Δmid| over last ~1min), core band 240-900 ===')
print('quiet=|Δmid|<=1c (drift analog), jump=|Δmid|>=4c (surprise analog)')
for lbl,sb in [('CORE_full',core),('CORE_postAug10',core[core.close_ts>=DECAY])]:
    v=sb['dmid1'].values
    for nm,mask in [('quiet<=1c',v<=1),('mid 1-4c',(v>1)&(v<4)),('jump>=4c',v>=4)]:
        m=mask&np.isfinite(v)
        num,den=fw(sb,m); ev,se,p,nct=ev_ci(num,den)
        print(f'{lbl:16s} {nm:10s} ev {ev:7.3f}  se {se:5.3f}  p {p:.3f}  n_ct {nct:,.0f}')

# ---- signed surprise: does direction of BTC z60 relative to the longshot matter? ----
# r60>0 = BTC rose. For a YES longshot, BTC rising pushes it toward winning (up-move).
# Define signed move in the longshot's favor: fav = r60 if ls=='yes' else -r60.
print('\n=== SIGNED surprise (BTC z60 in longshot-favor direction), core band ===')
core['favz']=np.where(core.ls_side=='yes',core.z60,-core.z60)
for lbl,sb in [('CORE_full',core),('CORE_postAug10',core[core.close_ts>=DECAY])]:
    z=sb['favz'].values
    for nm,mask in [('surge TOWARD ls (favz>2)',z>2),('drift(|z|<0.5)',np.abs(z)<0.5),
                    ('surge AWAY (favz<-2)',z<-2)]:
        num,den=fw(sb,mask); ev,se,p,nct=ev_ci(num,den)
        print(f'{lbl:16s} {nm:26s} ev {ev:7.3f}  se {se:5.3f}  p {p:.3f}  n_ct {nct:,.0f}')

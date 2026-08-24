"""Part 2: direct drift-surprise CONTRAST (paired market bootstrap), continuous
|z| curve, split-half stability, multiplicity (BH) over the pre-registered grid,
and economic sizing of any surviving subsample."""
import numpy as np, pandas as pd, sys
SC='/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad'
RNG=np.random.default_rng(20260824); B=4000
SURP=2.0; DRIFT=0.5
DECAY=pd.Timestamp('2026-08-10',tz='UTC').timestamp()
df=pd.read_parquet(f'{SC}/merged.parquet')
df=df[(df['stale_s']<=30)&df['z60'].notna()&df['z120'].notna()&df['z300'].notna()].copy()
tickers=df['ticker'].unique(); tix={t:i for i,t in enumerate(tickers)}; M=len(tickers)
df['mi']=df['ticker'].map(tix).values
BOOT=RNG.integers(0,M,size=(B,M))

def fw(sub,mask):
    s=sub[mask]
    num=np.bincount(s['mi'].values,weights=(s.ct*s.pnl).values,minlength=M)
    den=np.bincount(s['mi'].values,weights=s.ct.values,minlength=M)
    return num,den
def ev_ci(num,den):
    ev=num.sum()/den.sum(); bn=num[BOOT].sum(1); bd=den[BOOT].sum(1); ok=bd>0
    b=bn[ok]/bd[ok]; return ev,b.std(),2*min((b>0).mean(),(b<0).mean())

# ---------- 1. drift - surprise contrast (paired), per window x block ----------
print('=== CONTRAST drift - surprise (paired market bootstrap) ===')
def contrast(sub,w):
    z=sub[f'z{w}'].abs().values
    nd,dd=fw(sub,z<DRIFT); ns,ds=fw(sub,z>SURP)
    evd=nd.sum()/dd.sum(); evs=ns.sum()/ds.sum()
    bd=nd[BOOT].sum(1)/dd[BOOT].sum(1); bs=ns[BOOT].sum(1)/ds[BOOT].sum(1)
    diff=bd-bs; d=evd-evs
    return dict(w=w,drift=evd,surp=evs,diff=d,se=diff.std(),p=2*min((diff>0).mean(),(diff<0).mean()),
                lo=np.percentile(diff,2.5),hi=np.percentile(diff,97.5))
blocks={'CORE_full':df[(df.tte>=240)&(df.tte<=900)],
        'CORE_preAug10':df[(df.tte>=240)&(df.tte<=900)&(df.close_ts<DECAY)],
        'CORE_postAug10':df[(df.tte>=240)&(df.tte<=900)&(df.close_ts>=DECAY)]}
crows=[]
for bn_,sb in blocks.items():
    for w in (60,120,300):
        r=contrast(sb,w); r['block']=bn_; crows.append(r)
cdf=pd.DataFrame(crows)[['block','w','drift','surp','diff','se','lo','hi','p']]
pd.set_option('display.width',200,'display.float_format',lambda x:f'{x:8.3f}')
print(cdf.to_string(index=False))

# ---------- 2. continuous |z60| curve, core band, full & post ----------
print('\n=== CONTINUOUS |z60| curve (fill-wtd maker c/ct, market-clustered) ===')
edges=[0,.25,.5,.75,1,1.5,2,3,99]
def curve(sub,w):
    z=sub[f'z{w}'].abs().values; out=[]
    for a,b in zip(edges[:-1],edges[1:]):
        m=(z>=a)&(z<b); 
        if m.sum()==0: continue
        num,den=fw(sub,m); ev,se,p=ev_ci(num,den)
        out.append((f'[{a},{b})',ev,se,p,den.sum(),int((den>0).sum())))
    return pd.DataFrame(out,columns=['|z|bin','ev','se','p','n_ct','n_mkt'])
for lbl,sb in [('CORE_full',blocks['CORE_full']),('CORE_postAug10',blocks['CORE_postAug10'])]:
    print(f'--- {lbl} (w=60) ---'); print(curve(sb,60).to_string(index=False))

# ---------- 3. split-half stability of contrast (median close_ts) ----------
print('\n=== SPLIT-HALF stability of drift-surprise contrast (w=60, core band) ===')
core=blocks['CORE_full']; med=core['close_ts'].median()
for half,mm in [('H1',core.close_ts<med),('H2',core.close_ts>=med)]:
    r=contrast(core[mm],60); print(f"{half}: drift {r['drift']:.2f} surp {r['surp']:.2f} diff {r['diff']:.2f} (se {r['se']:.2f}, p {r['p']:.3f})")

# ---------- 4. multiplicity: BH across the pre-registered grid ----------
# grid = the Part-1 CSV cells (surprise & drift regimes only; mid is the excluded middle)
res=pd.read_csv('reports/kc_surprise_drift.csv')
grid=res[res.regime.isin(['surprise','drift'])].copy()
p=grid['p_boot'].clip(lower=1e-4).values; n=len(p); order=np.argsort(p)
bh=np.empty(n); 
for rank,idx in enumerate(order,1): bh[idx]=p[idx]*n/rank
# enforce monotone
bh_sorted=bh[order]; bh_sorted=np.minimum.accumulate(bh_sorted[::-1])[::-1]
bh[order]=bh_sorted
grid['q_bh']=bh
print(f'\n=== MULTIPLICITY: {n} pre-registered surprise/drift cells, BH-FDR 0.10 ===')
sig=grid[grid.q_bh<=0.10].sort_values('q_bh')
print(f'{len(sig)} cells survive BH q<=0.10:')
print(sig[['block','window','regime','ev','p_boot','q_bh','n_ct','vol_share']].to_string(index=False))

# ---------- 5. economics of the surviving drift subsample (post-Aug10) ----------
print('\n=== ECONOMICS: drift-regime subsample size ===')
for lbl,sb in blocks.items():
    tot=sb.ct.sum()
    z=sb['z60'].abs().values; d=sb[z<DRIFT]
    days=(sb.close_ts.max()-sb.close_ts.min())/86400
    print(f'{lbl}: drift(w60) contracts {d.ct.sum():,.0f} = {d.ct.sum()/tot:5.1%} of band; span {days:.0f}d; '
          f'{d.ct.sum()/days:,.0f} ct/day')

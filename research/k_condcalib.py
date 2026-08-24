"""k-condcalib: conditional calibration of KXBTC15M binaries.

Uses candle-MID at fixed time-to-expiry (tau) as the quoted probability, NOT
last trade (last-trade selection is biased). Outcome = official settlement.
One observation per market per tau -> markets ARE the cluster unit, so a fixed-
tau per-cell mean has independent obs (SE = std/sqrt(n)); no extra clustering
needed. Consecutive 15-min markets are non-overlapping windows.

Pre-registered regime dimensions (fixed before looking at any t-stat):
  (a) rv_1h  : preceding-hour realized vol, quintiles Q1..Q5
  (b) session: us / asia / other / weekend  (+ hour-of-day 4h blocks)
  (c) volume : quintiles Q1..Q5
  (d) moneyness = the price-band axis of the calibration curve itself
  (e) trend  : preceding-hour signed return, quintiles (down..up)
  (f) macro  : not separately identifiable in this corpus -> noted, not tested

Price bands (calibration-curve x-axis, cents):
  0-5,5-10,10-20,20-30,30-40,40-50,50-60,60-70,70-80,80-90,90-95,95-100
Signed mispricing per cell = mean(outcome - mid_prob)*100 cents
  (>0 YES underpriced: buy-YES edge; <0 YES overpriced: sell-YES/buy-NO edge).
Multiplicity: Benjamini-Hochberg FDR across the whole pre-registered cell grid.
"""
import numpy as np, pandas as pd
from scipy import stats

BANDS = [0,5,10,20,30,40,50,60,70,80,90,95,100]
BAND_LABELS = [f'{BANDS[i]}-{BANDS[i+1]}' for i in range(len(BANDS)-1)]
MINCELL = 50

def band_of(mid_cents):
    return pd.cut(mid_cents, bins=BANDS, right=False, labels=BAND_LABELS, include_lowest=True)

def cell_stat(df, mid_col):
    """mean signed mispricing (cents) for a set of markets at one tau."""
    p = df[mid_col].to_numpy()/100.0
    o = df.outcome.to_numpy().astype(float)
    d = (o - p)*100.0  # cents
    n = len(d)
    mean = d.mean()
    se = d.std(ddof=1)/np.sqrt(n) if n>1 else np.nan
    t = mean/se if se and se>0 else np.nan
    return n, mean, se, t, p.mean()*100, o.mean()*100

def brier(df, mid_col):
    p = df[mid_col].to_numpy()/100.0
    o = df.outcome.to_numpy().astype(float)
    return np.mean((p-o)**2)

def calib_curve(df, mid_col, tag):
    rows=[]
    df=df.copy()
    df['band']=band_of(df[mid_col])
    for lab in BAND_LABELS:
        sub=df[df.band==lab]
        if len(sub)==0:
            continue
        n,mean,se,t,pm,wr=cell_stat(sub,mid_col)
        rows.append(dict(tag=tag,band=lab,n=n,mean_mid=pm,winrate=wr,
                         gap_cents=mean,se=se,t=t))
    return pd.DataFrame(rows)

def bh_fdr(pvals, q=0.10):
    p=np.asarray(pvals); order=np.argsort(p); m=len(p)
    thresh=q*(np.arange(1,m+1))/m
    passed=p[order]<=thresh
    if not passed.any():
        return np.zeros(m,bool)
    kmax=np.max(np.where(passed))
    cut=p[order][kmax]
    return p<=cut

def qbucket(s, q=5, labels=None):
    try:
        return pd.qcut(s, q, labels=labels, duplicates='drop')
    except Exception:
        return pd.Series(index=s.index, dtype='object')

def main():
    df=pd.read_parquet('reports/k_condcalib_features.parquet')
    df=df[df.mid_10.notna() & df.mid_5.notna() & df.mid_2.notna()].copy()
    df=df[df.rv_1h.notna() & df.trend_1h_bps.notna()].copy()
    print('N markets used:', len(df))

    # regime buckets
    df['rv_q']   = qbucket(df.rv_1h, 5, labels=['rv_Q1','rv_Q2','rv_Q3','rv_Q4','rv_Q5'])
    # TOTAL volume = LOOK-AHEAD (includes post-tau=10 trading); trailing = clean
    df['tvol_q'] = qbucket(df.volume, 5, labels=['TOTvol_Q1','TOTvol_Q2','TOTvol_Q3','TOTvol_Q4','TOTvol_Q5'])
    df['vol_q']  = qbucket(df.trail_vol_10, 5, labels=['vol_Q1','vol_Q2','vol_Q3','vol_Q4','vol_Q5'])
    df['trend_q']= qbucket(df.trend_1h_bps.abs(), 5, labels=['amv_Q1','amv_Q2','amv_Q3','amv_Q4','amv_Q5'])
    df['sgntr_q']= qbucket(df.trend_1h_bps, 5, labels=['tr_Q1','tr_Q2','tr_Q3','tr_Q4','tr_Q5'])
    df['hblock'] = (df.hour_utc//4).map({0:'utc00-04',1:'utc04-08',2:'utc08-12',
                                          3:'utc12-16',4:'utc16-20',5:'utc20-24'})

    # ---------- 1. OVERALL calibration at each tau ----------
    print('\n===== OVERALL calibration (candle mid) =====')
    overall=[]
    for tau in (10,5,2):
        mc=f'mid_{tau}'
        cc=calib_curve(df,mc,f'ALL_tau{tau}')
        cc['tau']=tau
        overall.append(cc)
        print(f'\n-- tau={tau}  Brier={brier(df,mc):.4f}  n={len(df)}')
        print(cc[['band','n','mean_mid','winrate','gap_cents','t']].to_string(index=False))
    overall=pd.concat(overall,ignore_index=True)

    # ---------- 2. per-regime aggregate directional tilt (tau=10) ----------
    print('\n===== per-regime aggregate residual (tau=10) =====')
    agg=[]
    dims={'rv':'rv_q','trailvol':'vol_q','TOTvol_LOOKAHEAD':'tvol_q',
          'absmove':'trend_q','signmove':'sgntr_q','session':'session','hblock':'hblock'}
    for dname,col in dims.items():
        for g,sub in df.groupby(col, observed=True):
            if len(sub)<MINCELL: continue
            n,mean,se,t,pm,wr=cell_stat(sub,'mid_10')
            agg.append(dict(dim=dname,group=str(g),n=n,mean_mid=pm,winrate=wr,
                            gap_cents=mean,se=se,t=t,brier=brier(sub,'mid_10')))
    agg=pd.DataFrame(agg)
    print(agg.to_string(index=False))

    # ---------- 3. full (regime-subgroup x band) grid, tau=10 ----------
    grid=[]
    for dname,col in dims.items():
        for g,sub in df.groupby(col, observed=True):
            cc=calib_curve(sub,'mid_10',f'{dname}:{g}')
            cc['dim']=dname; cc['group']=str(g)
            grid.append(cc)
    grid=pd.concat(grid,ignore_index=True)
    grid=grid[grid.n>=MINCELL].copy()
    grid['p']=2*stats.norm.sf(np.abs(grid.t))
    grid['bh_sig']=bh_fdr(grid.p.values, q=0.10)
    grid=grid.sort_values('p')
    print('\n===== full regime x band grid: cells passing BH-FDR q=0.10 =====')
    print(f'total cells tested: {len(grid)}')
    sig=grid[grid.bh_sig]
    if len(sig):
        print(sig[['dim','group','band','n','mean_mid','winrate','gap_cents','t','p']].to_string(index=False))
    else:
        print('NONE survive FDR.')
    print('\n-- top 15 by |t| regardless of FDR --')
    print(grid.reindex(grid.t.abs().sort_values(ascending=False).index)
          [['dim','group','band','n','mean_mid','winrate','gap_cents','t','p','bh_sig']]
          .head(15).to_string(index=False))

    # save
    overall.to_csv('reports/k_condcalib_overall.csv',index=False)
    agg.to_csv('reports/k_condcalib_regime_agg.csv',index=False)
    grid.to_csv('reports/k_condcalib_grid.csv',index=False)
    print('\nwrote reports/k_condcalib_overall.csv, _regime_agg.csv, _grid.csv')

    # ---------- 4. split-half stability for FDR survivors ----------
    df=df.sort_values('close_ts')
    cut=df.close_ts.median()
    h1=df[df.close_ts<=cut]; h2=df[df.close_ts>cut]
    if len(sig):
        print('\n===== split-half check for FDR survivors =====')
        for _,r in sig.iterrows():
            for hname,h in (('H1',h1),('H2',h2)):
                s=h[(h[dims[r.dim]].astype(str)==r.group)]
                s=s[band_of(s.mid_10)==r.band]
                if len(s)>=20:
                    n,mean,se,t,pm,wr=cell_stat(s,'mid_10')
                    print(f'{r.dim}:{r.group} {r.band} {hname}: n={n} gap={mean:.2f}c t={t:.2f}')
                else:
                    print(f'{r.dim}:{r.group} {r.band} {hname}: n={len(s)} (too few)')

if __name__=='__main__':
    main()

"""k-termstruct: cross-series term-structure consistency of Kalshi BTC binaries.
KXBTC15M (15-min up/down) vs KXBTCD (hourly ladder), both settling on the same
CF Benchmarks BRTI 60s average. Research/simulation only, read-only inputs.
"""
import numpy as np, pandas as pd
from scipy.stats import norm

CORP='/home/user/quant/data/kalshi_corpus'
AVG=60.0            # BRTI settlement averaging window (s)
TWAP_EFF=AVG*2/3    # variance-eff time reduction for a terminal 60s average

def fit_ladder_curves(min_two_sided=5):
    """Probit-linear fit of each (event,minute) hourly curve.
    P(S>K)=Phi(lnF/v - v/2 - (1/v)lnK)  => z=Phi^{-1}(p) linear in lnK.
    slope b=-1/v (v=sd of ln S_T, i.e. sigma*sqrt(tte_eff)); F from intercept."""
    s=pd.read_parquet(f'{CORP}/ladder_snapshots.parquet',
        columns=['event_id','close_ts','minute_ts','tte_s','strike','mid_c',
                 'two_sided','curve_n_two_sided','edge_pinned_lo','edge_pinned_hi',
                 'stale_s','expiration_value'])
    s=s[s.two_sided & (s.tte_s>=120) & (s.tte_s<=3600)].copy()
    s=s[s.curve_n_two_sided>=min_two_sided]
    p=np.clip(s.mid_c.values/100.0,1e-4,1-1e-4)
    s['z']=norm.ppf(p); s['lnK']=np.log(s.strike.values)
    out=[]
    for (ev,mt),g in s.groupby(['event_id','minute_ts'],sort=False):
        if len(g)<min_two_sided: continue
        x=g.lnK.values; y=g.z.values
        b,a=np.polyfit(x,y,1)
        if b>=-1e-9: continue
        v=-1.0/b
        yhat=a+b*x; ss=np.sum((y-yhat)**2); tot=np.sum((y-y.mean())**2)
        r2=1-ss/tot if tot>0 else np.nan
        lnF=v*a+0.5*v*v
        cts=g.close_ts.iloc[0]; tte=cts-mt
        tte_eff=max(tte-TWAP_EFF,1.0)
        out.append((ev,cts,mt,tte,g.shape[0],r2,v,np.exp(lnF),
                    v/np.sqrt(tte_eff), g.expiration_value.iloc[0],
                    int(g.stale_s.median())))
    cols=['event_id','close_ts','minute_ts','tte_s','n_fit','r2','v_H','F_H',
          'sigma_H','settle_H','stale_med']
    return pd.DataFrame(out,columns=cols)

if __name__=='__main__':
    import sys
    df=fit_ladder_curves()
    df.to_parquet('/home/user/quant/reports/k_ts_hourly_fit.parquet')
    print("hourly fits:",len(df),"events",df.event_id.nunique())
    print(df.r2.describe())
    print("median n_fit",df.n_fit.median(),"median sigma_H (per sqrt-s)",df.sigma_H.median())

def build_matched(min_two_sided=5, r2_min=0.95, price_band=0.06):
    """Match each hourly-ladder minute to the concurrent live 15m market and
    extract 15m implied vol in the SAME official-BRTI measure (F_H is the
    ladder-implied official forward; K_15m is an official BRTI strike -> the
    moneyness carries no exchange basis)."""
    H=fit_ladder_curves(min_two_sided=min_two_sided)
    H=H[(H.r2>=r2_min)]
    c=pd.read_parquet(f'{CORP}/candles.parquet',
        columns=['ticker','end_period_ts','min_to_close','yes_bid_close','yes_ask_close','volume'])
    c=c[(c.min_to_close>=1)&(c.min_to_close<=14)].copy()
    c['yes_mid']=(c.yes_bid_close+c.yes_ask_close)/200.0
    c['spread15_c']=(c.yes_ask_close-c.yes_bid_close)
    m=pd.read_parquet(f'{CORP}/markets.parquet',columns=['ticker','open_ts','close_ts','strike','expiration_value','result'])
    c=c.merge(m,on='ticker',how='left',suffixes=('','_mkt'))
    c=c.rename(columns={'end_period_ts':'minute_ts','close_ts':'close15_ts',
                        'strike':'K15','expiration_value':'settle15','volume':'vol15'})
    d=H.merge(c[['minute_ts','ticker','yes_mid','spread15_c','K15','close15_ts',
                 'settle15','result','min_to_close','vol15']],on='minute_ts',how='inner')
    d['tte15']=d.close15_ts-d.minute_ts
    d=d[(d.tte15>=120)&(d.tte15<=900)]
    d['m']=np.log(d.F_H/d.K15)                       # official-measure moneyness
    p=np.clip(d.yes_mid.values,1e-4,1-1e-4)
    d['z15']=norm.ppf(p)
    d['v15']=d.m/d.z15                                # sd of ln S over [t,close15]
    d['tte15_eff']=np.maximum(d.tte15-TWAP_EFF,1.0)
    d['sigma15']=d.v15/np.sqrt(d.tte15_eff)          # per sqrt-second
    d['sign_agree']=(np.sign(d.m)==np.sign(d.z15))|(d.m.abs()<1e-6)
    d['tradeable15']=(d.yes_mid.sub(0.5).abs()>=price_band)
    return d

if __name__=='__main__' and len(__import__('sys').argv)>1 and __import__('sys').argv[1]=='matched':
    d=build_matched()
    d.to_parquet('/home/user/quant/reports/k_ts_matched.parquet')
    print("matched rows",len(d),"hourly events",d.event_id.nunique(),"15m mkts",d.ticker.nunique())
    print("sign_agree (all):",d.sign_agree.mean())
    dd=d[d.tradeable15 & d.sign_agree & (d.v15>0)]
    print("clean 15m-IV rows:",len(dd))
    print("sigma15 median",dd.sigma15.median(),"sigma_H median",dd.sigma_H.median())
    print("ratio sigma15/sigma_H:",(dd.sigma15/dd.sigma_H).describe(percentiles=[.1,.25,.5,.75,.9]))

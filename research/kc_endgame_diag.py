"""
kc_endgame_diag — decisive diagnostics for the endgame-taker DEAD case.
1. Split-half robustness of the one mildly-positive cell (tau=120 longshot).
2. The 'proxy-confident but quote-uncertain' frequency test: if the market is
   efficient, cases where the proxy KNOWS (|move|>k*sigma, ~100% accurate) yet the
   quote is still uncertain should be rare; when they exist, do we win?
3. Direct comparison: model Brier vs quote Brier at each tau (is the proxy model
   EVER a better forecaster than the raw quote?). This is the root question.
"""
import numpy as np, pandas as pd
from scipy.stats import norm
SCR='/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad'
CORP='data/kalshi_corpus'
d=pd.read_parquet(f'{SCR}/kc_proxy.parquet')
c=pd.read_parquet(f'{CORP}/candles.parquet',columns=['ticker','min_to_close','yes_bid_close','yes_ask_close'])
qmap={60:1,120:2,180:3}
for tau in (60,120,180):
    cc=c[c.min_to_close==qmap[tau]][['ticker','yes_bid_close','yes_ask_close']].copy()
    cc.columns=['ticker',f'bid{tau}',f'ask{tau}']
    d=d.merge(cc,on='ticker',how='left')
d=d.sort_values('T').reset_index(drop=True)
mid=d['T'].quantile(0.5); d['half']=np.where(d['T']<=mid,1,2)
oy=d.official_yes.astype(float)

# sigma fit per half (walk-forward)
def sig(h,tau):
    s=d[d.half==h].dropna(subset=[f'move{tau}'])
    return (s[f'move{tau}']-s.official_move_bps).std()

print('=== 3. Forecaster quality: model Brier vs quote-mid Brier (OOS, walk-forward) ===')
for tau in (180,120,60):
    parts=[]
    for tr,evh in [(1,2),(2,1)]:
        s=sig(tr,tau)
        e=d[d.half==evh].dropna(subset=[f'move{tau}',f'bid{tau}',f'ask{tau}']).copy()
        e['pm']=norm.cdf(e[f'move{tau}']/s)
        e['qmid']=(e[f'bid{tau}']+e[f'ask{tau}'])/200.0
        parts.append(e)
    e=pd.concat(parts); y=e.official_yes.astype(float)
    bm=((e.pm-y)**2).mean(); bq=((e.qmid-y)**2).mean()
    # only ATM-ish where it matters
    atm=e[(e.qmid>0.15)&(e.qmid<0.85)]; ya=atm.official_yes.astype(float)
    bma=((atm.pm-ya)**2).mean(); bqa=((atm.qmid-ya)**2).mean()
    print(f'tau={tau}: n={len(e)} model_Brier={bm:.4f} quote_Brier={bq:.4f} '
          f'diff={bm-bq:+.4f} | ATM(0.15-0.85) n={len(atm)} model={bma:.4f} quote={bqa:.4f} diff={bma-bqa:+.4f}')

print('\n=== 2. Proxy-confident (|move|>3*sigma ~100% acc) but quote uncertain (0.1<qmid<0.9) ===')
for tau in (180,120,60):
    s=sig(1,tau)  # use full-ish sigma scale
    e=d.dropna(subset=[f'move{tau}',f'bid{tau}',f'ask{tau}']).copy()
    e['qmid']=(e[f'bid{tau}']+e[f'ask{tau}'])/200.0
    conf=e[(e[f'move{tau}'].abs()>3*s)&(e.qmid>0.10)&(e.qmid<0.90)]
    if len(conf):
        # proxy says yes if move>0; did it win? and was quote on the other side?
        proxy_yes=conf[f'move{tau}']>0
        acc=(proxy_yes==(conf.official_yes)).mean()
        # trade: follow proxy, pay the crossing side
        print(f'tau={tau}: n_confident_uncertainquote={len(conf)} ({len(conf)/len(e)*100:.2f}%) '
              f'proxy_sign_acc={acc:.3f} median_qmid={conf.qmid.median():.2f}')
    else:
        print(f'tau={tau}: none')

print('\n=== 1. Split-half of tau=120 longshot, margin=1 (the only mildly + cell) ===')
tau=120; margin=1
for tr,evh,lbl in [(1,2,'fitH1/evalH2'),(2,1,'fitH2/evalH1')]:
    s=sig(tr,tau)
    e=d[d.half==evh].dropna(subset=[f'move{tau}',f'bid{tau}',f'ask{tau}']).copy()
    e['pm']=norm.cdf(e[f'move{tau}']/s)
    nets=[]
    for r in e.itertuples(index=False):
        rr=r._asdict(); pm=rr['pm']; a=rr[f'ask{tau}']; b=rr[f'bid{tau}']; y=1.0 if rr['official_yes'] else 0.0
        fy=7*(a/100)*(1-a/100); ey=100*pm-a-fy
        pno=(100-b)/100; fn=7*pno*(1-pno); en=100*(1-pm)-(100-b)-fn
        if ey>=en and ey>margin and 11<=a<=17: nets.append(100*y-a-fy)
        elif en>ey and en>margin and 11<=(100-b)<=17: nets.append(100*(1-y)-(100-b)-fn)
    nets=np.array(nets)
    if len(nets)>1:
        t=nets.mean()/(nets.std()/np.sqrt(len(nets)))
        print(f'{lbl}: n={len(nets)} net_c={nets.mean():+.3f} t={t:+.2f}')

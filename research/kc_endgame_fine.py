"""
kc_endgame_fine — inside-the-window check using the 5-10s fine books (Aug23-24).
No 1s proxy exists for this span (Bybit archive ends Aug23 00:00), so instead of the
proxy model we test the STRONGEST quote-only version of the window trade: does the
book's own mid inside the final window leave tradeable stale-alpha for a TAKER?
If even the market's own late mid can't beat the taker fee, the window is untradeable
for a proxy-armed taker a fortiori (the proxy is a worse forecaster than the quote,
per kc_endgame_diag test 3).

Trade: at tau seconds to close, cross to the side the current mid favors (mid>0.5 buy
YES at ask; mid<0.5 buy NO at 100-bid), pay taker fee, hold to settlement.
Also: does mid at T-tau predict better than it's priced (taker following the *later*
book's direction — an oracle-lite upper bound)?
"""
import gzip,json,glob,numpy as np,pandas as pd
CORP='data/kalshi_corpus'
files=sorted(glob.glob('data/kalshi-fine/2026-08-2*/book_*.jsonl.gz'))
rows=[]
for f in files:
    try:
        with gzip.open(f,'rt') as fh:
            lines=fh.readlines()
    except EOFError:
        with gzip.open(f,'rt') as fh:
            lines=[]
            try:
                for ln in fh: lines.append(ln)
            except EOFError: pass
    for line in lines:
            try: r=json.loads(line)
            except: continue
            if r.get('kind')!='ob' or r.get('role')!='active': continue
            d=r['d']['orderbook_fp']; tk=r['ticker']; t=r['t']/1000.0
            ybids=d.get('yes_dollars') or []; nbids=d.get('no_dollars') or []
            if not ybids or not nbids: continue
            yb=max(float(p) for p,s in ybids)          # best yes bid (dollars)
            nb=max(float(p) for p,s in nbids)          # best no bid
            ya=1.0-nb                                   # yes ask
            if ya<=yb: continue                          # crossed/degenerate
            rows.append((tk,t,yb,ya))
q=pd.DataFrame(rows,columns=['ticker','t','yb','ya'])
q['mid']=(q.yb+q.ya)/2
# outcomes + real close time from markets.parquet
mk=pd.read_parquet(f'{CORP}/markets.parquet',columns=['ticker','result','close_time'])
mk['oy']=(mk.result=='yes').astype(float)
mk['T']=mk.close_time.astype('int64')//10**6
q=q.merge(mk[['ticker','oy','result','T']],on='ticker',how='left')
q['tau']=q['T']-q['t']
q=q[q.result.isin(['yes','no'])]
print('fine snapshots with outcome:',len(q),'markets:',q.ticker.nunique(),
      'tau range',q.tau.min().round(1),q.tau.max().round(1))

def taker_pnl(sub):
    """sub: one snapshot per market at ~target tau. Follow current mid, cross, hold."""
    nets=[]
    for r in sub.itertuples(index=False):
        if r.mid>0.5:  # buy yes at ask
            a=r.ya*100; fee=7*(a/100)*(1-a/100); nets.append(100*r.oy - a - fee)
        elif r.mid<0.5: # buy no at 100-bid
            p=(1-r.yb)*100; fee=7*(p/100)*(1-p/100); nets.append(100*(1-r.oy) - p - fee)
    return np.array(nets)

for tau0 in (150,90,45,20,10):
    # nearest snapshot to tau0 within +-8s per market
    sub=(q[(q.tau>=tau0-8)&(q.tau<=tau0+8)]
         .assign(dd=lambda x:(x.tau-tau0).abs())
         .sort_values('dd').groupby('ticker').first().reset_index())
    if len(sub)<10:
        print(f'tau~{tau0}: n={len(sub)} too few'); continue
    nets=taker_pnl(sub);
    t=nets.mean()/(nets.std()/np.sqrt(len(nets))) if nets.std()>0 else np.nan
    # spread & how often mid is decisive
    print(f'tau~{tau0}s: n={len(sub)} taker net_c={nets.mean():+.2f} t={t:+.2f} '
          f'med_spread_c={((sub.ya-sub.yb)*100).median():.1f} med|mid-.5|={(sub.mid-0.5).abs().median():.2f} '
          f'mid_dir_acc={(((sub.mid>0.5)==(sub.oy==1))|((sub.mid<0.5)==(sub.oy==0))).mean():.3f}')

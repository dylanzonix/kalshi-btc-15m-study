"""
kc_endgame_pnl — honest P&L for the endgame taker (candle-quote resolution, tau>=60s).

Uses kc_proxy.parquet (built by kc_endgame.py). Merges real quotes from candles at
min_to_close 1/2/3 (T-60/120/180). Walk-forward sigma calibration. Pre-registered
policy grid. Realized-outcome P&L. Market-clustered t. BH correction.
"""
import numpy as np, pandas as pd
from scipy.stats import norm
SCR='/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad'
CORP='data/kalshi_corpus'

d=pd.read_parquet(f'{SCR}/kc_proxy.parquet')
c=pd.read_parquet(f'{CORP}/candles.parquet',
    columns=['ticker','min_to_close','yes_bid_close','yes_ask_close','volume'])
# quotes at each tau
qmap={60:1,120:2,180:3}
def merge_quote(tau):
    cc=c[c.min_to_close==qmap[tau]][['ticker','yes_bid_close','yes_ask_close']].copy()
    cc.columns=['ticker',f'bid{tau}',f'ask{tau}']
    return cc
for tau in (60,120,180):
    d=d.merge(merge_quote(tau),on='ticker',how='left')

d=d.sort_values('T').reset_index(drop=True)
# chronological split
mid=d.T.median() if False else d['T'].quantile(0.5)
d['half']=np.where(d['T']<=mid,1,2)

def fit_sigma(sub,tau):
    """sigma of (official_move - proxy_move); unbiased martingale so mean~0."""
    x=sub[f'move{tau}']-sub['official_move_bps']
    return x.std()

def pnl_side(row,tau,margin):
    """Return (fired, side, exec_price_c, payoff_c_net, gross_c) for the fired trade,
    choosing the higher-edge side. Uses P_model already on row as pm{tau}."""
    pm=row[f'pm{tau}']            # model P(yes)
    a=row[f'ask{tau}']; b=row[f'bid{tau}']
    if not np.isfinite(pm) or not np.isfinite(a) or not np.isfinite(b): return None
    oy=1.0 if row['official_yes'] else 0.0
    # YES buy at ask a
    fee_y=7.0*(a/100.0)*(1-a/100.0)
    edge_y=100*pm - a - fee_y
    # NO buy at (100-b): pays if not yes
    pno=(100-b)/100.0
    fee_n=7.0*pno*(1-pno)
    edge_n=100*(1-pm) - (100-b) - fee_n
    if edge_y>=edge_n and edge_y>margin:
        gross=100*oy - a
        net=gross - fee_y
        return (True,'Y',a,net,gross)
    if edge_n>edge_y and edge_n>margin:
        gross=100*(1-oy) - (100-b)
        net=gross - fee_n
        return (True,'N',100-b,net,gross)
    return None

# walk-forward: fit sigma on half1, eval half2 (headline); also reverse for coverage
def assign_pm(train_half,eval_half):
    ev=d[d.half==eval_half].copy()
    tr=d[d.half==train_half]
    for tau in (60,120,180):
        s=fit_sigma(tr.dropna(subset=[f'move{tau}']),tau)
        ev[f'pm{tau}']=norm.cdf(ev[f'move{tau}']/s)
        ev[f'sig{tau}']=s
    return ev

ev2=assign_pm(1,2)  # fit H1, eval H2 (primary OOS)
ev1=assign_pm(2,1)  # fit H2, eval H1
oos=pd.concat([ev1,ev2])

BANDS={'longshot':(11,17),'lowtail':(3,25),'mid':(25,45),'atm':(45,55),'all':(1,99)}
MARGINS=[0,1,2,3,5]
TAUS=[60,120,180]

def clustered_t(g):
    # g: dataframe of trades with columns ticker, net. cluster mean per ticker, t across.
    per=g.groupby('ticker')['net'].mean()
    n=len(per); m=per.mean(); sd=per.std()
    t=m/(sd/np.sqrt(n)) if n>1 and sd>0 else np.nan
    return m,t,n

def run(ev,label):
    rows=[]
    for tau in TAUS:
        for margin in MARGINS:
            recs=[]
            for r in ev.itertuples(index=False):
                rr=r._asdict()
                res=pnl_side(rr,tau,margin)
                if res is None: continue
                fired,side,pexec,net,gross=res
                recs.append((rr['ticker'],tau,margin,side,pexec,net,gross,
                             1.0 if rr['official_yes'] else 0.0))
            if not recs:
                continue
            t=pd.DataFrame(recs,columns=['ticker','tau','margin','side','pexec','net','gross','oy'])
            for bname,(lo,hi) in BANDS.items():
                sel=t[(t.pexec>=lo)&(t.pexec<=hi)]
                if len(sel)==0: continue
                m,tt,nm=clustered_t(sel)
                gm=sel.gross.mean()
                rows.append({'label':label,'tau':tau,'margin':margin,'band':bname,
                             'n_trades':len(sel),'n_mkts':nm,'exec_med':sel.pexec.median(),
                             'gross_c':gm,'net_c':m,'t_clus':tt,
                             'winrate':( (sel.side=='Y')==(sel.oy==1) ).mean()})
    return pd.DataFrame(rows)

res=run(oos,'OOS')
# BH correction on two-sided p from t (only cells with n_mkts>=30)
from scipy.stats import t as tdist
r=res[res.n_mkts>=30].copy()
r['p']=2*(1-tdist.cdf(r.t_clus.abs(),r.n_mkts-1))
r=r.sort_values('p')
m=len(r); r['bh_thresh']=(np.arange(1,m+1)/m)*0.05
r['bh_sig']=r['p']<=r['bh_thresh']
res.to_csv('reports/kc_endgame.csv',index=False)
print('=== OOS policy grid (all cells, n_mkts>=30 shown, sorted by net_c) ===')
show=res[res.n_mkts>=30].sort_values('net_c',ascending=False)
pd.set_option('display.width',200,'display.max_rows',200)
print(show.to_string(index=False))
print()
print('=== BH: any cell significant at FDR 5%? ===')
print(r[r.bh_sig].to_string(index=False) if r.bh_sig.any() else 'NONE survive BH')
print()
print('cells tested (n_mkts>=30):',m,' best net_c:',res[res.n_mkts>=30].net_c.max(),
      ' worst:',res[res.n_mkts>=30].net_c.min())
print('sigma fits H1->', {tau:round(fit_sigma(d[d.half==1].dropna(subset=[f"move{tau}"]),tau),3) for tau in TAUS})

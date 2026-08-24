import numpy as np, pandas as pd
from scipy.stats import norm
SCRATCH="/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad"
o=pd.read_parquet(f"{SCRATCH}/congeal_obs.parquet")
book=pd.read_parquet(f"{SCRATCH}/book_last300.parquet")

FRESH=4
# per ticker: b-> ask_last(taker=yes), bid_last(taker=no)
ad={}; bd={}
for tk,g in book.groupby("ticker",sort=False):
    a=g.ask_last.values; b=g.bid_last.values; bb=g.b.values
    ad[tk]=dict(zip(bb[np.isfinite(a)], a[np.isfinite(a)]))
    bd[tk]=dict(zip(bb[np.isfinite(b)], b[np.isfinite(b)]))
def fresh(d,tk,s):
    dd=d.get(tk)
    if dd is None:return np.nan
    for age in range(1,FRESH+1):
        v=dd.get(s+age)
        if v is not None:return v
    return np.nan

kc=0.80
o["z_congel"]=(o.ES-o.Kp)/o.SD
o["congel_P"]=norm.cdf(o.z_congel.values/kc)
dmax=o.day.max();dmin=o.day.min();dmid=(dmin+dmax)/2
o["train"]=o.day<=dmid

def fee_c(pc):  # per-contract taker fee in cents, price pc in cents
    P=pc/100.0; return 7.0*P*(1-P)

# pre-registered grid
SGRID=[50,45,40,35,30,25,20,15,10,5]
THR=[0.03,0.05,0.08,0.12]
MB=[("all",0,100),("longshot",0,20),("mid",20,80),("fav",80,100)]  # moneyness by market_ask price band

rows=[]
o["fresh_ask"]=[fresh(ad,tk,s) for tk,s in zip(o.ticker,o.s)]
o["fresh_bid"]=[fresh(bd,tk,s) for tk,s in zip(o.ticker,o.s)]

d0=o[o.s.isin(SGRID)&o.good_strike&np.isfinite(o.z_congel)].copy()
res=[]
for thr in THR:
    for name,lo,hi in MB:
        for half,dh in [("train",d0[d0.train]),("test",d0[~d0.train])]:
            d=dh
            # YES taker: buy at fresh_ask when congel_P > ask/100 + thr, ask in band
            yb=d[(d.fresh_ask.notna())&(d.congel_P> d.fresh_ask/100.0+thr)&
                 (d.fresh_ask>=lo)&(d.fresh_ask<hi)]
            # NO taker: buy NO at (100-fresh_bid) when (1-congel_P) > (100-bid)/100 + thr; band on NO price
            nb=d[(d.fresh_bid.notna())&((1-d.congel_P)> (100-d.fresh_bid)/100.0+thr)&
                 ((100-d.fresh_bid)>=lo)&((100-d.fresh_bid)<hi)]
            # payoff cents per contract, net of taker fee
            gy=100*yb.y - yb.fresh_ask
            ny=gy - fee_c(yb.fresh_ask)
            gn=100*(1-nb.y) - (100-nb.fresh_bid)
            nn=gn - fee_c(100-nb.fresh_bid)
            allnet=pd.concat([ny,nn]); allmkt=pd.concat([yb.ticker,nb.ticker])
            n=len(allnet)
            if n==0:
                res.append((thr,name,half,0,np.nan,np.nan,np.nan));continue
            net=allnet.mean(); gross=pd.concat([gy,gn]).mean()
            # market-clustered t on net per-contract, cluster=market(ticker)
            tmp=pd.DataFrame({"net":allnet.values,"tk":allmkt.values})
            cm=tmp.groupby("tk").net.mean()
            tstat=cm.mean()/(cm.std(ddof=1)/np.sqrt(len(cm))) if len(cm)>1 else np.nan
            res.append((thr,name,half,n,gross,net,tstat))
R=pd.DataFrame(res,columns=["thr","band","half","n","gross_c","net_c","t"])
pd.set_option("display.width",200)
print("=== Congealing taker grid: net cents/contract (taker fee 7*P(1-P)), walk-forward ===")
for name,_,_ in MB:
    print(f"\n--- moneyness band: {name} ---")
    sub=R[R.band==name].pivot_table(index="thr",columns="half",values=["n","gross_c","net_c","t"])
    print(sub.to_string())
R.to_csv("reports/k_congeal.csv",index=False)
print("\nsaved reports/k_congeal.csv")

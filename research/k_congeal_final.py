import numpy as np, pandas as pd
from scipy.stats import norm
SCRATCH="/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad"
o=pd.read_parquet(f"{SCRATCH}/congeal_obs.parquet")
book=pd.read_parquet(f"{SCRATCH}/book_last300.parquet")
ad={}; bd={}
for tk,g in book.groupby("ticker",sort=False):
    a=g.ask_last.values; b=g.bid_last.values; bb=g.b.values
    ad[tk]=dict(zip(bb[np.isfinite(a)], a[np.isfinite(a)]))
    bd[tk]=dict(zip(bb[np.isfinite(b)], b[np.isfinite(b)]))
def fresh(d,tk,s,offs):
    dd=d.get(tk)
    if dd is None:return np.nan
    for off in offs:
        v=dd.get(s+off)
        if v is not None:return v
    return np.nan
def fee_c(pc):P=pc/100.0;return 7.0*P*(1-P)
def clus_t(net,tk):
    cm=pd.DataFrame({"n":net,"t":tk}).groupby("t").n.mean()
    return (cm.mean()/(cm.std(ddof=1)/np.sqrt(len(cm)))) if len(cm)>1 else np.nan

kc=0.80
o["z_congel"]=(o.ES-o.Kp)/o.SD
o["congel_P"]=norm.cdf(o.z_congel.values/kc)
dmax=o.day.max();dmin=o.day.min();dmid=(dmin+dmax)/2
o["train"]=o.day<=dmid
SGRID=[50,45,40,35,30,25,20,15,10,5]
o=o[o.s.isin(SGRID)&o.good_strike&np.isfinite(o.z_congel)].copy()
OFFS=[-1,-2,-3,-4]  # honest: first print STRICTLY after decision
o["fa"]=[fresh(ad,tk,s,OFFS) for tk,s in zip(o.ticker,o.s)]
o["fb"]=[fresh(bd,tk,s,OFFS) for tk,s in zip(o.ticker,o.s)]

THR=[0.03,0.05,0.08,0.12]
MB=[("all",0,100),("longshot",0,20),("mid",20,80),("fav",80,100)]
res=[]
for thr in THR:
  for name,lo,hi in MB:
    for half,dh in [("train",o[o.train]),("test",o[~o.train])]:
        yb=dh[(dh.fa.notna())&(dh.congel_P>dh.fa/100.0+thr)&(dh.fa>=lo)&(dh.fa<hi)]
        nb=dh[(dh.fb.notna())&((1-dh.congel_P)>(100-dh.fb)/100.0+thr)&((100-dh.fb)>=lo)&((100-dh.fb)<hi)]
        ny=100*yb.y-yb.fa-fee_c(yb.fa)
        nn=100*(1-nb.y)-(100-nb.fb)-fee_c(100-nb.fb)
        net=pd.concat([ny,nn]).values; tks=pd.concat([yb.ticker,nb.ticker]).values
        gross=pd.concat([100*yb.y-yb.fa,100*(1-nb.y)-(100-nb.fb)]).mean() if len(net) else np.nan
        res.append((thr,name,half,len(net),gross,net.mean() if len(net) else np.nan,
                    clus_t(net,tks) if len(net) else np.nan))
R=pd.DataFrame(res,columns=["thr","band","half","n","gross_c","net_c","t"])
pd.set_option("display.width",220)
print("=== HONEST taker grid (strictly-after fill), net c/ct, walk-forward ===")
for name,_,_ in MB:
    print(f"\n--- band {name} ---")
    print(R[R.band==name].pivot_table(index="thr",columns="half",values=["n","net_c","t"]).to_string())
R.to_csv("reports/k_congeal.csv",index=False)

# ---------- honest MAKER check ----------
# Rest on the side congel favors, at the best quote observed at/just BEFORE decision
# (strictly-before info: offsets +1..+3). Fill only if a taker prints THROUGH the
# rested price strictly AFTER decision (offsets -1..-6). Mark to settlement, fee=0.
print("\n=== HONEST maker check (rest at pre-decision quote, fill on later cross, fee 0) ===")
o["ask_pre"]=[fresh(ad,tk,s,[1,2,3]) for tk,s in zip(o.ticker,o.s)]
o["bid_pre"]=[fresh(bd,tk,s,[1,2,3]) for tk,s in zip(o.ticker,o.s)]
# collect prints strictly after decision for cross detection
def cross_after(d,tk,s):  # returns list of (price) prints in offs -1..-8
    dd=d.get(tk)
    if dd is None:return []
    return [dd[s+off] for off in range(-1,-9,-1) if (s+off) in dd]
rows=[]
for _,r in o.iterrows():
    if not np.isfinite(r.congel_P):continue
    # favor YES: rest a YES buy (bid) at bid_pre; fill if later NO-taker prints at<=bid_pre (someone sells YES to us)
    if r.congel_P>0.5 and np.isfinite(r.bid_pre):
        laterbids=[p for p in cross_after(bd,r.ticker,r.s)]  # taker=no prints (YES sold) prices
        filled=any(p<=r.bid_pre for p in laterbids)
        if filled:
            net=100*r.y - r.bid_pre  # bought YES at bid_pre, fee 0 maker
            rows.append((r.train,r.ticker,net))
    elif r.congel_P<0.5 and np.isfinite(r.ask_pre):
        laterasks=[p for p in cross_after(ad,r.ticker,r.s)]  # taker=yes prints (YES bought) prices
        filled=any(p>=r.ask_pre for p in laterasks)
        if filled:
            net=100*(1-r.y) - (100-r.ask_pre)  # bought NO at (100-ask_pre)
            rows.append((r.train,r.ticker,net))
M=pd.DataFrame(rows,columns=["train","ticker","net"])
for half,dh in [("train",M[M.train]),("test",M[~M.train])]:
    if len(dh)==0:continue
    print(f" {half}: n_fills={len(dh)} net={dh.net.mean():+.2f}c/ct  clus_t={clus_t(dh.net.values,dh.ticker.values):+.2f}")
print("\nsaved reports/k_congeal.csv")

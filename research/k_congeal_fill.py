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
def fresh_offsets(d,tk,s,offsets):
    dd=d.get(tk)
    if dd is None:return np.nan
    for off in offsets:
        v=dd.get(s+off)
        if v is not None:return v
    return np.nan
# PRE (look-ahead): prints before decision, b>s  -> offsets +1..+4
# POST (honest):    prints at/after decision, b<=s -> offsets 0,-1,-2,-3
OFF={"pre":[1,2,3,4],"post":[0,-1,-2,-3]}

kc=0.80
o["z_congel"]=(o.ES-o.Kp)/o.SD
o["congel_P"]=norm.cdf(o.z_congel.values/kc)
dmax=o.day.max();dmin=o.day.min();dmid=(dmin+dmax)/2
o["train"]=o.day<=dmid
def fee_c(pc):P=pc/100.0;return 7.0*P*(1-P)

SGRID=[50,45,40,35,30,25,20,15,10,5]
o=o[o.s.isin(SGRID)&o.good_strike&np.isfinite(o.z_congel)].copy()

def run(mode,thr):
    o["fa"]=[fresh_offsets(ad,tk,s,OFF[mode]) for tk,s in zip(o.ticker,o.s)]
    o["fb"]=[fresh_offsets(bd,tk,s,OFF[mode]) for tk,s in zip(o.ticker,o.s)]
    out={}
    for half,dh in [("train",o[o.train]),("test",o[~o.train])]:
        yb=dh[(dh.fa.notna())&(dh.congel_P>dh.fa/100.0+thr)]
        nb=dh[(dh.fb.notna())&((1-dh.congel_P)>(100-dh.fb)/100.0+thr)]
        ny=100*yb.y-yb.fa-fee_c(yb.fa)
        nn=100*(1-nb.y)-(100-nb.fb)-fee_c(100-nb.fb)
        net=pd.concat([ny,nn]); tks=pd.concat([yb.ticker,nb.ticker])
        if len(net)==0:out[half]=(0,np.nan,np.nan);continue
        cm=pd.DataFrame({"n":net.values,"t":tks.values}).groupby("t").n.mean()
        tstat=cm.mean()/(cm.std(ddof=1)/np.sqrt(len(cm))) if len(cm)>1 else np.nan
        out[half]=(len(net),net.mean(),tstat)
    return out

print("=== PRE (stale ask, fill look-ahead) vs POST (at/after decision, honest) ===")
print(f"{'thr':>5} {'mode':>5} | {'n_tr':>5} {'net_tr':>7} {'t_tr':>6} | {'n_te':>5} {'net_te':>7} {'t_te':>6}")
for thr in [0.03,0.05,0.08,0.12]:
    for mode in ["pre","post"]:
        r=run(mode,thr)
        tr=r["train"];te=r["test"]
        print(f"{thr:>5.2f} {mode:>5} | {tr[0]:>5} {tr[1]:>7.2f} {tr[2]:>6.2f} | {te[0]:>5} {te[1]:>7.2f} {te[2]:>6.2f}")

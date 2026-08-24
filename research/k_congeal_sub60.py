import numpy as np, pandas as pd
from scipy.stats import norm
SCRATCH="/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad"
o=pd.read_parquet(f"{SCRATCH}/congeal_obs.parquet")
book=pd.read_parquet(f"{SCRATCH}/book_last300.parquet")   # ticker,b,ask_last,bid_last,last_px,vol

# fresh market-implied price: most recent trade bucket in (s, s+FRESH] with finite last_px
FRESH=4
# build per-ticker dict of b->(last_px,ask_last,bid_last)
bk={}
for tk,g in book.groupby("ticker",sort=False):
    bk[tk]=dict(zip(g.b.values, zip(g.last_px.values,g.ask_last.values,g.bid_last.values)))

def fresh_px(tk,s):
    d=bk.get(tk)
    if d is None: return (np.nan,np.nan,np.nan,np.nan)  # last, ask, bid, age
    for age in range(1,FRESH+1):
        v=d.get(s+age)
        if v is not None and np.isfinite(v[0]):
            return (v[0],v[1],v[2],age)
    return (np.nan,np.nan,np.nan,np.nan)

# k from minute-boundary fit (0.80, established in k_congeal_real); reuse to avoid re-tuning
kc=0.80
o["z_congel"]=(o.ES-o.Kp)/o.SD
o["congel_P"]=norm.cdf(o.z_congel.values/kc)

# split
dmax=o.day.max();dmin=o.day.min();dmid=(dmin+dmax)/2
o["train"]=o.day<=dmid
def brier(p,y):return np.mean((p-y)**2)

subs=[50,45,40,35,30,25,20,15,10,5]
rows=[]
for s in subs:
    d=o[(o.s==s)&o.good_strike&np.isfinite(o.z_congel)].copy()
    fr=[fresh_px(tk,s) for tk in d.ticker.values]
    d["m_last"],d["m_ask"],d["m_bid"],d["age"]=zip(*fr)
    d=d[d.m_last.notna()].copy()
    d["market_P"]=d.m_last/100.0
    rows.append(d)
S=pd.concat(rows,ignore_index=True)

print("=== s<60 FRESH-trade market proxy: Brier congel vs market (TEST half) ===")
print(f"{'s':>4} {'n':>5} {'cov%':>5} {'market':>8} {'congel':>8} {'mkt-cong':>9}")
te=S[~S.train]
for s in subs:
    d=te[te.s==s]
    cov=len(d)/max((~o[(o.s==s)].train).sum(),1)*100
    if len(d)<50:continue
    bm=brier(d.market_P.values,d.y.values);bc=brier(d.congel_P.values,d.y.values)
    print(f"{s:>4} {len(d):>5} {cov:>5.0f} {bm:>8.4f} {bc:>8.4f} {bm-bc:>+9.4f}")
d=te
print(f"POOLED test n={len(d)}: market {brier(d.market_P.values,d.y.values):.4f} congel {brier(d.congel_P.values,d.y.values):.4f}")

# signed: when congel disagrees with fresh market, who's right? realized (y-market_P)
print("\n=== signed: mean(y - market_P) by edge sign (TEST); edge=congel_P-market_P ===")
print(f"{'s':>4} {'n+':>5} {'real+':>8} {'n-':>5} {'real-':>8}")
for s in subs:
    d=te[te.s==s];
    if len(d)<50:continue
    e=d.congel_P-d.market_P
    p=d[e>0.03];n=d[e<-0.03]
    rp=(p.y-p.market_P).mean() if len(p) else np.nan
    rn=(n.y-n.market_P).mean() if len(n) else np.nan
    print(f"{s:>4} {len(p):>5} {rp:>+8.4f} {len(n):>5} {rn:>+8.4f}")
S.to_parquet(f"{SCRATCH}/congeal_sub60.parquet")

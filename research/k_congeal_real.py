import numpy as np, pandas as pd
from scipy.stats import norm
SCRATCH = "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad"
o = pd.read_parquet(f"{SCRATCH}/congeal_obs.parquet")

# real candle quotes at minute boundaries s=60..300 (min_to_close=1..5)
c = pd.read_parquet("data/kalshi_corpus/candles.parquet",
    columns=["ticker","min_to_close","yes_bid_close","yes_ask_close","price_close"])
c = c[c.min_to_close.isin([1,2,3,4,5])].copy()
c["s"] = (c.min_to_close*60).astype(int)
c = c.rename(columns={"yes_bid_close":"q_bid","yes_ask_close":"q_ask","price_close":"q_last"})
o = o.merge(c[["ticker","s","q_bid","q_ask","q_last"]], on=["ticker","s"], how="left")

o = o[o.s.isin([60,120,180,240,300])].copy()
o["q_mid"] = (o.q_bid+o.q_ask)/2.0
o["market_P"] = o.q_mid/100.0
o["z_congel"] = (o.ES - o.Kp)/o.SD
o = o[np.isfinite(o.z_congel) & o.market_P.notna() & o.good_strike].copy()

dmax=o.day.max();dmin=o.day.min();dmid=(dmin+dmax)/2
o["train"]=o.day<=dmid
def brier(p,y):return np.mean((p-y)**2)
# fit k_congel on TRAIN only
tr=o[o.train]
best=None
for k in np.arange(0.4,1.61,0.05):
    b=brier(norm.cdf(tr.z_congel.values/k),tr.y.values)
    if best is None or b<best[1]:best=(k,b)
kc=best[0]
o["congel_P"]=norm.cdf(o.z_congel.values/kc)
print(f"k_congel(train)={kc:.2f}   train n={len(tr)} test n={len(o)-len(tr)}")

print("\n=== REAL-QUOTE Brier by s (TEST half) ===")
print(f"{'s':>4} {'n':>6} {'market':>8} {'congel':>8} {'mkt-cong':>9}")
te=o[~o.train]
for s in [300,240,180,120,60]:
    d=te[te.s==s]
    bm=brier(d.market_P.values,d.y.values);bc=brier(d.congel_P.values,d.y.values)
    print(f"{s:>4} {len(d):>6} {bm:>8.4f} {bc:>8.4f} {bm-bc:>+9.4f}")
d=te
print(f"POOLED test n={len(d)}: market {brier(d.market_P.values,d.y.values):.4f} congel {brier(d.congel_P.values,d.y.values):.4f}")

# signed edge with REAL executable quotes: buy YES at q_ask if congel_P-ask_prob>thr, etc.
print("\n=== Signed edge vs REAL quotes (TEST): realized (y - fill_price), net of 0 fee (gross) ===")
print(f"{'s':>4} {'thr':>5} {'nYES':>5} {'grossYES/ct(c)':>14} {'nNO':>5} {'grossNO/ct(c)':>13}")
for s in [300,240,180,120,60]:
    d=te[te.s==s]
    for thr in [0.03,0.05,0.10]:
        # buy YES at ask when congel_P > ask/100 + thr
        yb = d[d.congel_P > d.q_ask/100.0 + thr]
        # payoff cents = 100*y - q_ask
        gy = (100*yb.y - yb.q_ask).mean() if len(yb) else np.nan
        # buy NO at (100-q_bid) when (1-congel_P) > (100-q_bid)/100 + thr
        nb = d[(1-d.congel_P) > (100-d.q_bid)/100.0 + thr]
        gn = (100*(1-nb.y) - (100-nb.q_bid)).mean() if len(nb) else np.nan
        print(f"{s:>4} {thr:>5.2f} {len(yb):>5} {gy:>14.2f} {len(nb):>5} {gn:>13.2f}")
o.to_parquet(f"{SCRATCH}/congeal_real.parquet")

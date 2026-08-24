import duckdb, numpy as np
con=duckdb.connect()
m=con.execute('''SELECT strike, result FROM 'data/kalshi_corpus/markets.parquet'
   WHERE result IN ('yes','no') AND strike IS NOT NULL''').df()
yes=(m.result=='yes').values.astype(float); strike=m.strike.values
def uprate_within(phase, q=1000, thr=10):
    r=np.mod(strike-phase,q); dd=np.minimum(r,q-r); mask=dd<thr
    return yes[mask].mean(), mask.sum()
# true round thousand (phase 0)
tru,ntru=uprate_within(0.0)
base=yes.mean()
print(f'TRUE round-$1000 within$10: uprate={tru:.4f} n={ntru} dev_from_base={(tru-base)*100:.2f}pp')
# placebo: random phases in (0,1000)
rng=np.random.default_rng(1)
devs=[]; ns=[]
for _ in range(2000):
    ph=rng.uniform(0,1000)
    u,n=uprate_within(ph)
    if n>=50: devs.append(u-base); ns.append(n)
devs=np.array(devs)
print(f'placebo phases: mean n={np.mean(ns):.0f}, dev std={devs.std()*100:.2f}pp')
z=((tru-base)-devs.mean())/devs.std()
pct=(devs<=(tru-base)).mean()
print(f'true dev z vs placebo={z:.2f}, percentile among placebos={pct*100:.1f}%')
print(f'=> two-sided empirical p ~ {2*min(pct,1-pct):.3f}')

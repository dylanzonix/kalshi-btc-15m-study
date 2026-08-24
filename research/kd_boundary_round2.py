import duckdb, numpy as np, pandas as pd
from scipy import stats
con=duckdb.connect()
m=con.execute('''SELECT ticker, strike, result, close_ts FROM 'data/kalshi_corpus/markets.parquet'
   WHERE result IN ('yes','no') AND strike IS NOT NULL''').df()
m['yes']=(m.result=='yes').astype(int)
def d(x,q): r=np.mod(x,q); return np.minimum(r,q-r)
m['d1000']=d(m.strike,1000); m['round1000']=(m.d1000<10).astype(int)
# (a) is the round1000 dip priced? early-market mid quote
cand=con.execute('''SELECT ticker, yes_bid_close, yes_ask_close, min_to_close
   FROM 'data/kalshi_corpus/candles.parquet' WHERE min_to_close=13''').df()
cand['mid']=(cand.yes_bid_close+cand.yes_ask_close)/2.0
mm=m.merge(cand[['ticker','mid']],on='ticker',how='inner')
print('early(min13) mid vs realized by round1000:')
for v,g in mm.groupby('round1000'):
    print(f'  round1000={v} n={len(g)} early_mid={g.mid.mean():.2f}c realized_up={g.yes.mean()*100:.2f}%  edge(real-mid)={g.yes.mean()*100-g.mid.mean():.2f}c')
# (b) higher-power BTC test: for EVERY 15-min window, does starting within $X of round1000 predict lower up-rate?
# use btc_1s: build 15-min windows aligned to Kalshi close grid (:00:15:30:45)
b=con.execute('''SELECT ts_sec, close_ff FROM 'data/kalshi_corpus/btc_1s.parquet' WHERE close_ff IS NOT NULL''').df() \
  if False else None
# simpler: use the settled chain itself (strike -> expiration_value is the realized move). 
# up = expiration_value>=strike is exactly m.yes. That's what we have (n=6527). Already done.
# Add magnitude: does BTC move DOWN more when starting just above a round thousand vs just below?
ev=con.execute('''SELECT strike, expiration_value FROM 'data/kalshi_corpus/markets.parquet'
   WHERE expiration_value IS NOT NULL AND strike IS NOT NULL''').df()
ev['ret_bps']=1e4*(ev.expiration_value-ev.strike)/ev.strike
ev['pos_in_1000']=np.mod(ev.strike,1000)  # 0..1000
# resistance: starting just BELOW round (900-1000) should struggle up; just above (0-100) supported?
for lo,hi,lab in [(0,50,'just above round [0-50)'),(950,1000,'just below round [950-1000)'),(400,600,'mid [400-600)')]:
    s=ev[(ev.pos_in_1000>=lo)&(ev.pos_in_1000<hi)]
    print(f'{lab}: n={len(s)} up-rate={(s.ret_bps>=0).mean()*100:.2f}% mean_ret={s.ret_bps.mean():.3f}bps')
# regression: up ~ f(pos_in_1000) any structure? bin into deciles
ev['dec']=(ev.pos_in_1000//100).astype(int)
print('up-rate by $100 decile of position within $1000:')
gg=ev.assign(up=(ev.ret_bps>=0).astype(int)).groupby('dec').agg(n=('up','size'),up=('up','mean'),ret=('ret_bps','mean'))
print(gg.to_string())

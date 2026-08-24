import duckdb, numpy as np, pandas as pd
con=duckdb.connect(); con.execute('PRAGMA threads=4')
# taker-buy prints at whole-cent LONGSHOT prices (<=10c on the side bought), realized net P&L
# YES longshot: taker bought yes, yes_price whole and <=10 ; win if result=yes, payoff (100-price), else -price
# NO  longshot: taker bought no,  no_price  whole and <=10 ; win if result=no,  payoff (100-noprice), else -noprice
q='''
WITH m AS (SELECT ticker, result, date_trunc('week',close_time) wk,
   (close_time < TIMESTAMP '2026-07-20') AS firsthalf FROM 'data/kalshi_corpus/markets.parquet'
   WHERE result IN ('yes','no'))
SELECT
 CASE WHEN t.taker_side='yes' THEN t.yes_price_cents ELSE t.no_price_cents END AS px,
 t.taker_side, m.result, m.firsthalf, t.count,
 abs(round(CASE WHEN t.taker_side='yes' THEN t.yes_price_cents ELSE t.no_price_cents END)
     - (CASE WHEN t.taker_side='yes' THEN t.yes_price_cents ELSE t.no_price_cents END))<0.001 AS iswhole
FROM 'data/kalshi_corpus/trades.parquet' t JOIN m USING(ticker)
WHERE (CASE WHEN t.taker_side='yes' THEN t.yes_price_cents ELSE t.no_price_cents END) <= 10.0
  AND (CASE WHEN t.taker_side='yes' THEN t.yes_price_cents ELSE t.no_price_cents END) >= 0.5
'''
d=con.execute(q).df()
# won = taker's side matches result
d=d.rename(columns={'count':'ct'})
d['won']=((d.taker_side==d.result)).astype(float)
d['payoff']=np.where(d.won==1, 100-d.px, -d.px)      # cents per contract, gross
# taker fee ceil(0.07*C*p*(1-p)) cents on C contracts; per-contract approx for large C = 0.07*p(1-p) *100? 
# fee formula uses P in [0,1]: fee_cents = ceil(0.07*C*P*(1-P)) with P=px/100. per-ct (large C): 0.07*(px/100)*(1-px/100)*100 = 0.07*px*(1-px/100)
d['fee_ct']=0.07*d.px*(1-d.px/100.0)                 # cents per contract (large-order limit, generous)
d['net']=d.payoff - d.fee_ct
def wm(x,w): return np.average(x,weights=w)
print('ALL whole-cent longshot taker buys (both sides, drift-neutral by construction):')
for name,sub in [('whole',d[d.iswhole]),('deci',d[~d.iswhole])]:
    print(f'  {name}: nct={sub.ct.sum()/1e6:.0f}M gross={wm(sub.payoff,sub.ct):.3f}c net={wm(sub.net,sub.ct):.3f}c')
print('\nWHOLE-cent by half:')
for h,sub in d[d.iswhole].groupby('firsthalf'):
    print(f'  firsthalf={h}: nct={sub.ct.sum()/1e6:.0f}M gross={wm(sub.payoff,sub.ct):.3f}c net={wm(sub.net,sub.ct):.3f}c')
# by side to check drift neutrality
print('\nWHOLE-cent by side:')
for s,sub in d[d.iswhole].groupby('taker_side'):
    print(f'  taker={s}: nct={sub.ct.sum()/1e6:.0f}M gross={wm(sub.payoff,sub.ct):.3f}c net={wm(sub.net,sub.ct):.3f}c')
# whole-vs-deci EXCESS net, and per whole-cent price
print('\nnet by px (whole only):')
for px,sub in d[d.iswhole].groupby(d[d.iswhole].px.round()):
    print(f'  {px:.0f}c: nct={sub.ct.sum()/1e6:.1f}M gross={wm(sub.payoff,sub.ct):.3f} net={wm(sub.net,sub.ct):.3f}')

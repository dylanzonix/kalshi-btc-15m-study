import duckdb, numpy as np, pandas as pd
con=duckdb.connect(); con.execute('PRAGMA threads=4')
# spread by mid from candles (quotes), using yes_bid_close/yes_ask_close, both sides valid
q='''
SELECT round((yes_bid_close+yes_ask_close)/2.0, 1) AS mid,
  count(*) n,
  avg(yes_ask_close - yes_bid_close) AS mean_spread,
  median(yes_ask_close - yes_bid_close) AS med_spread,
  quantile_cont(yes_ask_close-yes_bid_close,0.9) AS p90_spread
FROM 'data/kalshi_corpus/candles.parquet'
WHERE yes_bid_close IS NOT NULL AND yes_ask_close IS NOT NULL
  AND yes_ask_close>yes_bid_close AND yes_ask_close<=100 AND yes_bid_close>=0
GROUP BY 1 ORDER BY 1
'''
s=con.execute(q).df()
pd.set_option('display.max_rows',60);pd.set_option('display.width',200)
print('=== spread near 10c ===')
print(s[(s.mid>=6)&(s.mid<=14)].to_string())
print('=== spread near 90c ===')
print(s[(s.mid>=86)&(s.mid<=94)].to_string())
# fraction of quotes with sub-cent spread by zone
q2='''
SELECT CASE WHEN (yes_bid_close+yes_ask_close)/2.0<10 THEN 'low_taper'
            WHEN (yes_bid_close+yes_ask_close)/2.0>90 THEN 'high_taper'
            ELSE 'mid' END AS zone,
  count(*) n,
  avg(CASE WHEN (yes_ask_close-yes_bid_close)<0.99 THEN 1.0 ELSE 0 END) AS frac_subcent,
  avg(yes_ask_close-yes_bid_close) AS mean_spread,
  median(yes_ask_close-yes_bid_close) AS med_spread
FROM 'data/kalshi_corpus/candles.parquet'
WHERE yes_bid_close IS NOT NULL AND yes_ask_close IS NOT NULL AND yes_ask_close>yes_bid_close
GROUP BY 1
'''
print('=== spread by zone ===')
print(con.execute(q2).df().to_string())

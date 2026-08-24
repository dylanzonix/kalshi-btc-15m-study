import duckdb, numpy as np, pandas as pd
con=duckdb.connect()
m=con.execute('''SELECT ticker, strike, expiration_value, result, volume, open_interest,
  close_time, open_time, close_ts, open_ts, last_price_cents, status
  FROM 'data/kalshi_corpus/markets.parquet' ''').df()
print('total markets', len(m), 'status counts:'); print(m.status.value_counts())
# zero-volume / no-trade markets
z=m[m.volume==0]
print('\nzero-volume markets:', len(z))
print(z[['ticker','close_time','strike','expiration_value','result','open_interest']].to_string())
# do they still settle correctly?
zz=z.dropna(subset=['strike','expiration_value'])
if len(zz): print('  zero-vol rule holds:', ((zz.expiration_value>=zz.strike).astype(int)==(zz.result=='yes').astype(int)).mean())
# trading window != 900s (early close / extended)
m['dur']=m.close_ts-m.open_ts
print('\nwindow duration != 900s:', (m.dur!=900).sum(), ' values:', sorted(m.dur.dropna().unique())[:10], '...', sorted(m.dur.dropna().unique())[-5:])
# gaps in the 15-min close grid -> maintenance windows. Build expected grid.
mm=m.dropna(subset=['close_ts']).sort_values('close_ts')
ct=mm.close_ts.values
gaps=np.diff(ct)
biggaps=np.where(gaps>900)[0]
print('\ngaps in 15-min chain (>900s):', len(biggaps))
gg=pd.DataFrame({'after':pd.to_datetime(ct[biggaps],unit='s',utc=True),
                 'before':pd.to_datetime(ct[biggaps+1],unit='s',utc=True),
                 'gap_min':gaps[biggaps]/60})
pd.set_option('display.width',200); pd.set_option('display.max_rows',100)
print(gg.to_string())
# any market whose OPEN follows a gap (spanning the maintenance) - did it settle vs a stale strike?

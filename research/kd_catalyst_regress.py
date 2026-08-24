"""kd-catalyst: full-life trend + volume regressions on the FLB band maker edge.
Combines pre-June per-market (from kd_catalyst.py) with live parquet. READ-ONLY."""
import duckdb, numpy as np, pandas as pd, json

con = duckdb.connect()
live = con.execute("""
WITH t AS (
  SELECT tr.ticker,
    CASE WHEN tr.taker_side='yes' THEN tr.yes_price_cents ELSE tr.no_price_cents END AS sp,
    CASE WHEN tr.taker_side='yes' THEN (m.result='yes') ELSE (m.result='no') END AS won,
    tr.count c, tr.sec_to_close, m.close_time, m.volume
  FROM read_parquet('data/kalshi_corpus/trades.parquet') tr
  JOIN read_parquet('data/kalshi_corpus/markets.parquet') m USING(ticker)
  WHERE m.result IN ('yes','no') AND m.close_time >= TIMESTAMP '2026-06-16 00:00:00+00'
)
SELECT ticker, close_time, any_value(volume) vol,
  sum(c) bc, sum(c*(sp-100*CAST(won AS INT))) bpnl
FROM t WHERE sp BETWEEN 11 AND 17 AND sec_to_close BETWEEN 240 AND 900
GROUP BY ticker, close_time
""").df()

h = pd.read_csv('reports/kd_catalyst_permkt_hist.csv')
h['close_time'] = pd.to_datetime(h['close_time'], utc=True)
h = h.rename(columns={'band_contracts': 'bc', 'band_pnl_c': 'bpnl'})
vol = {}
for l in open('data/kalshi_corpus/hist/hist_markets.jsonl'):
    m = json.loads(l)
    try:
        vol[m['ticker']] = float(m.get('volume_fp') or 0)
    except Exception:
        pass
h['vol'] = h['ticker'].map(vol).fillna(0)
df = pd.concat([h[['ticker', 'close_time', 'vol', 'bc', 'bpnl']],
                live[['ticker', 'close_time', 'vol', 'bc', 'bpnl']]], ignore_index=True)
df = df[df['bc'] > 0].copy()
df['close_time'] = pd.to_datetime(df['close_time'], utc=True)
df['cpc'] = df['bpnl'] / df['bc']
df['day'] = (df['close_time'] - pd.Timestamp('2025-12-10', tz='UTC')).dt.total_seconds() / 86400
df['t0'] = df['day'] - df['day'].mean()
print('markets w/ band trades:', len(df), df.close_time.min(), '->', df.close_time.max())


def wls(d, xcol, label):
    d = d.dropna(subset=[xcol, 'cpc']).copy()
    w = d['bc'].values.astype(float)
    y = d['cpc'].values.astype(float)
    x = d[xcol].values.astype(float)
    x = x - np.average(x, weights=w)
    X = np.column_stack([np.ones_like(x), x])
    sw = np.sqrt(w)
    beta = np.linalg.lstsq(X * sw[:, None], y * sw, rcond=None)[0]
    resid = y - X @ beta
    XtWX = (X * w[:, None]).T @ X
    bread = np.linalg.inv(XtWX)
    G = X * (w * resid)[:, None]
    cov = bread @ (G.T @ G) @ bread          # market = cluster (one obs each) -> robust
    se = np.sqrt(np.diag(cov))
    print(f'{label:38s} slope={beta[1]:+.5f} (t={beta[1]/se[1]:+.2f})  '
          f'wmean_cpc={np.average(y, weights=w):+.3f}c  n={len(d)}')


print('\n--- TREND vs time (c/day) ---')
wls(df, 't0', 'FULL LIFE Dec10-Aug24')
wls(df[df.close_time >= pd.Timestamp('2026-02-01',tz='UTC')], 't0', 'Feb01+ (mature 1c book)')
wls(df[df.close_time >= pd.Timestamp('2026-03-01',tz='UTC')], 't0', 'Mar01+')
wls(df[df.close_time >= pd.Timestamp('2026-06-15',tz='UTC')], 't0', 'Jun15+ (DECAY-VERIFIED window)')
wls(df[(df.close_time >= pd.Timestamp('2026-02-01',tz='UTC')) & (df.close_time < pd.Timestamp('2026-08-01',tz='UTC'))], 't0', 'Feb01-Jul31 (excl Aug crash)')

print('\n--- vs log(volume) ---')
df['lv'] = np.log(df['vol'].clip(lower=1))
wls(df[df.close_time >= pd.Timestamp('2026-02-01',tz='UTC')], 'lv', 'Feb01+ cpc~log(vol)')
wls(df, 'lv', 'FULL cpc~log(vol)')

# monthly summary
df['month'] = df['close_time'].dt.strftime('%Y-%m')
print('\n--- monthly (contract-weighted) ---')
g = df.groupby('month').apply(lambda d: pd.Series({
    'mkts': len(d), 'bc': d.bc.sum(),
    'cpc': np.average(d.cpc, weights=d.bc),
    'meanvol': d.vol.mean()}), include_groups=False)
for m, r in g.iterrows():
    print(f'{m}  mkts={int(r.mkts):4d}  bc={r.bc:13.0f}  cpc={r.cpc:+.3f}c  meanvol={r.meanvol:11.0f}')
df.to_parquet('/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad/kd_fulllife.parquet')

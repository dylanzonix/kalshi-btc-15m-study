"""kd-catalyst: emit unified full-life weekly FLB curve (hist<Jun16 + live>=Jun16). READ-ONLY."""
import duckdb, pandas as pd, numpy as np, json
from datetime import datetime, timedelta
con = duckdb.connect()
live = con.execute("""
WITH t AS (SELECT tr.ticker,
  CASE WHEN tr.taker_side='yes' THEN tr.yes_price_cents ELSE tr.no_price_cents END sp,
  CASE WHEN tr.taker_side='yes' THEN (m.result='yes') ELSE (m.result='no') END won,
  tr.count c, tr.sec_to_close, m.close_time, m.volume
  FROM read_parquet('data/kalshi_corpus/trades.parquet') tr
  JOIN read_parquet('data/kalshi_corpus/markets.parquet') m USING(ticker)
  WHERE m.result IN ('yes','no') AND m.close_time>=TIMESTAMP '2026-06-16 00:00:00+00')
SELECT ticker, close_time, any_value(volume) vol, sum(c) bc,
  sum(c*(sp-100*CAST(won AS INT))) bpnl, sum(c*CAST(won AS INT)) wonc
FROM t WHERE sp BETWEEN 11 AND 17 AND sec_to_close BETWEEN 240 AND 900
GROUP BY ticker, close_time""").df()
live['close_time'] = pd.to_datetime(live['close_time'], utc=True)

# hist per-market band already has pnl; recompute won not available -> reload from tapes summary
h = pd.read_csv('reports/kd_catalyst_permkt_hist.csv')
h['close_time'] = pd.to_datetime(h['close_time'], utc=True)
h = h.rename(columns={'band_contracts': 'bc', 'band_pnl_c': 'bpnl'})
vol = {}
for l in open('data/kalshi_corpus/hist/hist_markets.jsonl'):
    m = json.loads(l)
    try: vol[m['ticker']] = float(m.get('volume_fp') or 0)
    except Exception: pass
h['vol'] = h['ticker'].map(vol).fillna(0)
h['wonc'] = np.nan
df = pd.concat([h[['ticker', 'close_time', 'vol', 'bc', 'bpnl', 'wonc']],
                live[['ticker', 'close_time', 'vol', 'bc', 'bpnl', 'wonc']]], ignore_index=True)
df = df[df.bc > 0].copy()
df['wk'] = (df.close_time - pd.to_timedelta(df.close_time.dt.weekday, 'D')).dt.strftime('%Y-%m-%d')
g = df.groupby('wk').apply(lambda d: pd.Series({
    'band_markets': len(d), 'band_contracts': d.bc.sum(),
    'maker_cpc': (d.bpnl.sum() / d.bc.sum()),
    'mean_vol_per_market': d.vol.mean()}), include_groups=False).reset_index()
g.to_csv('reports/kd_catalyst_weekly_full.csv', index=False,
         float_format='%.4f')
print(g.to_string(index=False))

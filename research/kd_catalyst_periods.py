"""kd-catalyst: period comparison + clustered significance + weekly percentile
context for the FLB band edge over the full life. READ-ONLY."""
import numpy as np, pandas as pd
df = pd.read_parquet('/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad/kd_fulllife.parquet')
df['close_time'] = pd.to_datetime(df['close_time'], utc=True)


def stat(d):
    w = d['bc'].values.astype(float); y = d['cpc'].values.astype(float)
    m = np.average(y, weights=w)
    # market-clustered (one obs each) robust SE of weighted mean
    r = y - m
    se = np.sqrt(np.sum((w * r) ** 2)) / np.sum(w)
    return m, m / se, len(d), w.sum()


def show(d, label):
    m, t, n, bc = stat(d)
    print(f'{label:34s} cpc={m:+.3f}c  t={t:+.2f}  mkts={n:5d}  contracts={bc:13.0f}')


T = lambda s: pd.Timestamp(s, tz='UTC')
print('=== period means (contract-weighted, market-clustered t) ===')
show(df[(df.close_time >= T('2026-02-01')) & (df.close_time < T('2026-06-01'))], 'Feb-May baseline')
show(df[(df.close_time >= T('2026-06-01')) & (df.close_time < T('2026-08-01'))], 'Jun-Jul peak')
show(df[df.close_time >= T('2026-08-01')], 'August (all)')
show(df[df.close_time >= T('2026-08-10')], 'last ~2 weeks (Aug10+)')
show(df[df.close_time >= T('2026-08-17')], 'last week (Aug17+)')

# weekly series full life, percentile of recent
df['wk'] = df['close_time'].dt.to_period('W-SUN').apply(lambda p: p.start_time).dt.tz_localize('UTC')
wk = df.groupby('wk').apply(lambda d: pd.Series({
    'cpc': np.average(d.cpc, weights=d.bc), 'bc': d.bc.sum(), 'n': len(d)}),
    include_groups=False).reset_index()
# restrict to reliable weeks (>1M band contracts)
rel = wk[wk.bc > 1e6].sort_values('wk')
print(f'\n=== reliable weekly cpc (band contracts>1M), n={len(rel)} weeks ===')
vals = rel.cpc.values
for _, r in rel.iterrows():
    star = ' <-- recent' if r.wk >= T('2026-08-01') else ''
    print(f'{str(r.wk.date())}  cpc={r.cpc:+.3f}c  bc={r.bc:12.0f}{star}')
last2 = rel[rel.wk >= T('2026-08-10')].cpc.values
print(f'\nrecent 2 weeks mean={last2.mean():+.3f}c; '
      f'fraction of reliable weeks below that = {(vals < last2.mean()).mean():.0%}')
print(f'count of negative reliable weeks: {(vals<0).sum()} of {len(vals)}')
print(f'reliable weekly cpc: mean={vals.mean():+.3f} std={vals.std():.3f} '
      f'min={vals.min():+.3f} max={vals.max():+.3f}')

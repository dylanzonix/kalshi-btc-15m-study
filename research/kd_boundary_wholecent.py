import duckdb, numpy as np, pandas as pd
con=duckdb.connect(); con.execute('PRAGMA threads=4')
# per (market, 0.1c price bin) aggregation in the two taper zones, with market win + week
q='''
WITH m AS (
  SELECT ticker, CASE WHEN result='yes' THEN 1.0 ELSE 0.0 END AS win,
         date_trunc('week', close_time) AS wk, close_ts
  FROM 'data/kalshi_corpus/markets.parquet' WHERE result IN ('yes','no')
)
SELECT t.ticker, m.win, m.wk,
  round(t.yes_price_cents,1) AS px,
  sum(t.count) AS ct,
  sum(CASE WHEN t.taker_side='yes' THEN t.count ELSE 0 END) AS ct_takeryes,
  count(*) AS npr
FROM 'data/kalshi_corpus/trades.parquet' t JOIN m USING(ticker)
WHERE t.yes_price_cents < 10.0 OR t.yes_price_cents > 90.0
GROUP BY 1,2,3,4
'''
df=con.execute(q).df()
df['iswhole']=(np.abs(df.px-np.round(df.px))<0.001).astype(int)
df['zone']=np.where(df.px<10,'low','high')
df.to_parquet('/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad/mkt_pxbin.parquet')
print('rows',len(df),'markets',df.ticker.nunique())

def cluster_ols(sub, ycol='win', wcol='ct'):
    # design: intercept, px, px^2, px^3, iswhole ; weighted; cluster by ticker
    sub=sub.copy()
    X=np.column_stack([np.ones(len(sub)), sub.px, sub.px**2, sub.px**3, sub.iswhole.values])
    w=sub[wcol].values.astype(float); w=w/w.mean()
    y=sub[ycol].values.astype(float)
    W=np.diag(w) if False else None
    XtW=X.T*w
    XtWX=XtW@X
    XtWX_inv=np.linalg.inv(XtWX)
    beta=XtWX_inv@(XtW@y)
    resid=y-X@beta
    # cluster-robust
    codes=pd.factorize(sub.ticker.values)[0]
    meat=np.zeros((X.shape[1],X.shape[1]))
    Xw=X*w[:,None]*resid[:,None]
    dfc=pd.DataFrame(Xw); dfc['g']=codes
    g=dfc.groupby('g').sum().values
    meat=g.T@g
    V=XtWX_inv@meat@XtWX_inv
    se=np.sqrt(np.diag(V))
    return beta,se

for z in ['low','high']:
    sub=df[df.zone==z]
    b,se=cluster_ols(sub)
    print(f'--- {z} taper: iswhole coef (excess win prob) = {b[4]:.5f} +/- {se[4]:.5f}  t={b[4]/se[4]:.2f}  (win prob points)')
    print(f'    => excess edge in cents/ct for a buyer of the drifting side: {b[4]*100:.3f}c')

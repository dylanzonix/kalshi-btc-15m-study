import pandas as pd, numpy as np
df=pd.read_parquet('/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad/mkt_pxbin.parquet')
# aggregate to price bin: winrate (ct-weighted across markets), with market-clustered SE via bootstrap
# neighbor-difference design per whole cent
def winrate_at(px):
    s=df[np.abs(df.px-px)<0.001]
    return np.average(s.win, weights=s.ct), s.ct.sum(), s.ticker.nunique()

rows=[]
for k in list(range(1,10))+list(range(91,100)):
    w,ct,nm=winrate_at(k)
    wl,_,_=winrate_at(k-0.1); wh,_,_=winrate_at(k+0.1) if k<99.95 else (np.nan,0,0)
    nb=np.nanmean([wl,wh])
    rows.append((k, w*100, nb*100, (w-nb)*100, ct/1e6))
r=pd.DataFrame(rows,columns=['whole_px','winrate_c','neighbor_c','excess_c','ct_M'])
pd.set_option('display.width',200)
print(r.to_string())
print()
print('low-taper (1-9) mean excess_c (simple):', r[r.whole_px<10].excess_c.mean().round(3))
print('high-taper (91-99) mean excess_c:', r[r.whole_px>90].excess_c.mean().round(3))
# for high taper, longshot is NO side: NO underpricing = -excess (yes overpriced). print both
print('high-taper mean YES excess (neg=YES overpriced):', r[r.whole_px>90].excess_c.mean().round(3))

# market-clustered t for the pooled neighbor-diff: build per-market contribution
# unit: (market, whole k). For each market that traded at k AND at a neighbor, contribution
sub=df.copy()
sub['iswhole']=(np.abs(sub.px-np.round(sub.px))<0.001)
sub['isnbr']=(np.abs(sub.px-np.round(sub.px))-0.1).abs()<0.001  # px = k +/-0.1
# per market: ct-weighted win is just win (constant). Diff design across markets is what matters.
# Do a block bootstrap over markets on the pooled excess (low taper)
def boot(zonemask, side_sign, nboot=400):
    d=df[zonemask].copy()
    d['grp']=np.where(np.abs(d.px-np.round(d.px))<0.001,'whole',np.where((np.abs(np.abs(d.px-np.round(d.px))-0.1)<0.001),'nbr','other'))
    d=d[d.grp!='other']
    tickers=d.ticker.unique()
    ests=[]
    # observed
    def est(dd):
        ww=dd[dd.grp=='whole']; nn=dd[dd.grp=='nbr']
        return (np.average(ww.win,weights=ww.ct)-np.average(nn.win,weights=nn.ct))*100*side_sign
    obs=est(d)
    rng=np.random.default_rng(0)
    tk=pd.Series(np.arange(len(tickers)),index=tickers)
    d['tid']=tk[d.ticker].values
    groups=[g for _,g in d.groupby('tid')]
    import numpy as _np
    for _ in range(nboot):
        idx=rng.integers(0,len(groups),len(groups))
        dd=pd.concat([groups[i] for i in idx])
        ests.append(est(dd))
    ests=np.array(ests)
    return obs, ests.std()
o,s=boot(df.px<10, +1); print(f'LOW taper whole-vs-neighbor excess (YES-longshot underpricing): {o:.3f}c  boot_se={s:.3f}  t={o/s:.2f}')
o,s=boot(df.px>90, +1); print(f'HIGH taper whole-vs-neighbor YES excess: {o:.3f}c  boot_se={s:.3f}  t={o/s:.2f}')

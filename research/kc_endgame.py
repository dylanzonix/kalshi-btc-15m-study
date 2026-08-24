"""
kc_endgame — the endgame taker using the accumulating settlement average.

Angle: BE the informed final-minutes taker that the maker study measured earning
+8.4c/ct against the 11-17c longshot ladder. Build the averaging-aware terminal
model (E[settle], residual sigma) from ONLY info available at each decision second,
convert to P(settle>strike), compare to the real quoted bid/ask, and take the
quoted side when the model edge clears the taker fee + margin.

Honesty: no look-ahead (proxy tape used only up to T-tau); realized outcomes drive
P&L (model only drives the decision); takers pay ceil(0.07*C*P*(1-P)); gross AND net;
market-clustered t-stats; walk-forward sigma calibration (fit half 1, eval half 2);
pre-registered grid, all cells reported, BH correction; label-noise floor acknowledged.

Data:
  data/kalshi_corpus/btc_1s.parquet  — Bybit 1s BRTI proxy (close_ff, stale_s)
  data/kalshi_corpus/basis.parquet   — official_move_bps, official_yes (ground truth)
  data/kalshi_corpus/candles.parquet — 1-min quotes (yes_bid_close/yes_ask_close, cents)
"""
import numpy as np, pandas as pd
from scipy.stats import norm
import sys

CORP='data/kalshi_corpus'

def load():
    b=pd.read_parquet(f'{CORP}/basis.parquet',
        columns=['ticker','close_time','official_move_bps','official_yes','volume',
                 'bybit_perp__avg60_ff__move_bps'])
    b['T']=(b.close_time.astype('int64')//10**6).astype(int)  # unix sec of close (ts is us)
    b=b.dropna(subset=['official_move_bps']).reset_index(drop=True)
    s=pd.read_parquet(f'{CORP}/btc_1s.parquet',columns=['sec','close_ff','stale_s'])
    s=s.set_index('sec')
    return b,s

def build_proxy(b,s):
    """For each market compute strike-window avg and the proxy price at tau=60/120/180
    (0 window-seconds seen => est settle = current price). Also full-window avg60 for
    validation. Uses close_ff gated by stale_s<=300 at the used seconds."""
    px=s['close_ff']; stale=s['stale_s']
    smin,smax=px.index.min(),px.index.max()
    def win_avg(lo,hi):
        # mean of close_ff over [lo,hi); require the last sec not too stale
        idx=np.arange(lo,hi)
        if lo<smin or hi-1>smax: return np.nan,999
        vals=px.reindex(idx).values
        st=stale.reindex(idx).values
        if np.isnan(vals).any(): return np.nan,999
        return np.nanmean(vals), np.nanmax(st)
    def price_at(t):
        if t<smin or t>smax: return np.nan,999
        return px.get(t,np.nan), stale.get(t,999)
    rows=[]
    for r in b.itertuples():
        T=r.T
        # strike window = previous settle window = [T-960, T-900)
        sw,sw_st=win_avg(T-960,T-900)
        # settle window (full) for validation = [T-60, T)
        se,se_st=win_avg(T-60,T)
        rec={'ticker':r.ticker,'T':T,'official_move_bps':r.official_move_bps,
             'official_yes':r.official_yes,'volume':r.volume,'sw':sw,'sw_st':sw_st}
        rec['full_move_bps']= 1e4*np.log(se/sw) if (se>0 and sw>0) else np.nan
        for tau in (60,120,180):
            p,st=price_at(T-tau)
            rec[f'px{tau}']=p; rec[f'st{tau}']=st
            rec[f'move{tau}']= 1e4*np.log(p/sw) if (p>0 and sw>0 and sw_st<=300 and st<=300) else np.nan
        rows.append(rec)
    return pd.DataFrame(rows)

if __name__=='__main__':
    b,s=load()
    d=build_proxy(b,s)
    # validation: my full-window move vs precomputed bybit avg60 move and official
    m=d.merge(b[['ticker','bybit_perp__avg60_ff__move_bps']],on='ticker')
    v=m.dropna(subset=['full_move_bps','bybit_perp__avg60_ff__move_bps'])
    print('n validate', len(v))
    print('corr(my full_move, precomputed avg60 move)',
          np.corrcoef(v.full_move_bps,v.bybit_perp__avg60_ff__move_bps)[0,1])
    print('median abs diff bps', (v.full_move_bps-v.bybit_perp__avg60_ff__move_bps).abs().median())
    # accuracy of sign at each tau vs official (this reproduces k-basis section 9)
    for tau in (180,120,60):
        dd=d.dropna(subset=[f'move{tau}'])
        acc=( (dd[f'move{tau}']>0)==(dd.official_move_bps>0) ).mean()
        errstd=(dd[f'move{tau}']-dd.official_move_bps).std()
        print(f'tau={tau}: n={len(dd)} sign-acc={acc:.4f} err_std={errstd:.3f}bps')
    d.to_parquet('/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad/kc_proxy.parquet')
    print('saved proxy frame')

"""kd-mmmodel: reverse-engineer the KXBTC15M DLP pricing model from its quotes.
Owned by study kd-mmmodel. Read-only over the corpus. No orders."""
import pandas as pd, numpy as np
from scipy.stats import norm
import sys

CORP='data/kalshi_corpus/'

def build_panel():
    # candles: market x minute quotes
    c=pd.read_parquet(CORP+'candles.parquet',
        columns=['ticker','end_period_ts','yes_bid_close','yes_ask_close',
                 'yes_bid_open','yes_ask_open','min_to_close','volume','price_close'])
    # market meta: strike, close_ts, official result/move, level basis
    b=pd.read_parquet(CORP+'basis.parquet',
        columns=['ticker','close_time','open_time','official_strike','official_settle',
                 'official_move_bps','official_yes','volume',
                 'bybit_perp__avg60_ff__basis_bps','bybit_perp__avg60_ff__strike'])
    b['close_ts']=(b['close_time'].astype('int64')//10**6)
    b['open_ts']=(b['open_time'].astype('int64')//10**6)
    b=b.rename(columns={'official_strike':'K','official_settle':'settle',
                        'official_move_bps':'move_bps','official_yes':'yes',
                        'bybit_perp__avg60_ff__basis_bps':'lvl_basis_bps',
                        'volume':'mkt_volume'})
    m=c.merge(b[['ticker','close_ts','open_ts','K','settle','move_bps','yes',
                 'lvl_basis_bps','mkt_volume']],on='ticker',how='inner')
    m['tau']=m['close_ts']-m['end_period_ts']   # seconds to close
    # mid quote -> implied prob
    m['mid']=(m['yes_bid_close']+m['yes_ask_close'])/2.0
    m['spread']=(m['yes_ask_close']-m['yes_bid_close'])
    m['p']=m['mid']/100.0
    # BTC spot at bucket end (Bybit close_ff), de-biased to BRTI using per-market level basis
    s=pd.read_parquet(CORP+'btc_1s.parquet',columns=['sec','close_ff','stale_s'])
    s=s.set_index('sec')
    m['spot_bybit']=s['close_ff'].reindex(m['end_period_ts']).values
    m['spot_stale']=s['stale_s'].reindex(m['end_period_ts']).values
    # de-bias: BRTI ~ bybit / exp(basis). basis_bps is 1e4*ln(bybit_settle/official). use per-market.
    m['spot']=m['spot_bybit']*np.exp(-m['lvl_basis_bps'].fillna(4.2)/1e4)
    return m

def add_realized_vol(m):
    """attach trailing realized vol (per sqrt-second) computed on btc_1s log returns,
    over several trailing windows ending at each bucket end. Causal."""
    s=pd.read_parquet(CORP+'btc_1s.parquet',columns=['sec','close_ff'])
    lp=np.log(s['close_ff'].values)
    r=np.diff(lp, prepend=lp[0])          # 1s log return, r[i] = ln(c[i]/c[i-1])
    r2=r*r
    sec0=int(s['sec'].iloc[0])
    csum=np.concatenate([[0.0],np.cumsum(r2)])  # csum[k]=sum r2[0:k]
    N=len(r2)
    def rv(end_sec, win):
        # variance per second over (end-win, end], i.e. r indices (end-win-sec0+1 .. end-sec0)
        j=end_sec-sec0        # index of return at second end_sec
        i=j-win
        if i<0 or j>=N or j<0: return np.nan
        ss=csum[j+1]-csum[i+1]
        return ss/win          # mean r2 per second = sigma^2 per second
    for w,name in [(300,'rv5m'),(900,'rv15m'),(3600,'rv60m'),(14400,'rv4h'),(43200,'rv12h')]:
        m[name]=np.sqrt([rv(int(e),w) for e in m['end_period_ts'].values])
    return m

if __name__=='__main__':
    m=build_panel()
    m=add_realized_vol(m)
    out='reports/kd_mmmodel_panel.parquet'
    m.to_parquet(out)
    print('panel rows',len(m),'->',out)
    print(m[['tau','mid','spread','p','spot','K','rv5m','rv60m','spot_stale']].describe())

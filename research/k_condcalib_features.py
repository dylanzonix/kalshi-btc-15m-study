"""k-condcalib: build per-market feature + calibration table.

One row per settled KXBTC15M market. Columns:
 - identity, result, outcome (0/1), volume, open/close ts
 - mid_10, mid_5, mid_2 : candle-mid YES prob at min_to_close = 10,5,2
 - ask_10, bid_10 (cents) etc for tradeable tests
 - rv_1h : realized vol of preceding-hour 1-min log returns (fraction)
 - trend_1h_bps : signed log return over preceding hour (bps)
 - hour_utc, dow, session, weekend
No look-ahead: all BTC features use data strictly before open_time.
"""
import numpy as np, pandas as pd

CORP = 'data/kalshi_corpus'
SEC0 = 1781481600  # btc_1s first sec

def main():
    m = pd.read_parquet(f'{CORP}/markets.parquet')
    # keep only api_full, finalized, with candles+trades, valid result & strike & volume>0
    m = m[(m.source=='api_full') & (m.result.isin(['yes','no'])) & (m.has_candles) & (m.volume>0)].copy()
    m = m[m.strike.notna() & m.expiration_value.notna()].copy()
    m['outcome'] = (m.result=='yes').astype(int)
    print('markets after filter:', len(m))

    # ---- candle mids at fixed tau ----
    c = pd.read_parquet(f'{CORP}/candles.parquet',
                        columns=['ticker','min_to_close','yes_bid_close','yes_ask_close','price_close','volume'])
    for tau in (10,5,2):
        ct = c[c.min_to_close==tau][['ticker','yes_bid_close','yes_ask_close']].copy()
        ct = ct.rename(columns={'yes_bid_close':f'bid_{tau}','yes_ask_close':f'ask_{tau}'})
        ct[f'mid_{tau}'] = (ct[f'bid_{tau}']+ct[f'ask_{tau}'])/2.0
        ct[f'spread_{tau}'] = ct[f'ask_{tau}'] - ct[f'bid_{tau}']
        m = m.merge(ct, on='ticker', how='left')
    # trailing cumulative volume KNOWN at the tau=10 decision (buckets 14..10 = first 5 min)
    tv = (c[c.min_to_close>=10].groupby('ticker')['volume'].sum()
          .rename('trail_vol_10').reset_index())
    m = m.merge(tv, on='ticker', how='left')
    tv5 = (c[c.min_to_close>=5].groupby('ticker')['volume'].sum()
           .rename('trail_vol_5').reset_index())
    m = m.merge(tv5, on='ticker', how='left')

    # ---- BTC 1s preceding-hour features ----
    b = pd.read_parquet(f'{CORP}/btc_1s.parquet', columns=['sec','close_ff','stale_s'])
    n = len(b)
    assert b.sec.iloc[0]==SEC0 and (b.sec.iloc[-1]-SEC0)==n-1, 'btc_1s not contiguous'
    close = b.close_ff.to_numpy()
    stale = b.stale_s.to_numpy()

    rv=[]; trend=[]; cover=[]
    for ot in m.open_ts.to_numpy():
        i = int(ot - SEC0)
        if i-3600 < 0 or i >= n:
            rv.append(np.nan); trend.append(np.nan); cover.append(0); continue
        # minute grid samples at ot-3600 .. ot step 60 (61 pts -> 60 returns)
        idx = np.arange(i-3600, i+1, 60)
        px = close[idx]
        st = stale[idx]
        # gate: require freshness at each sampled point
        good = (st <= 300).mean()
        if px.min() <= 0 or np.isnan(px).any():
            rv.append(np.nan); trend.append(np.nan); cover.append(good); continue
        lr = np.diff(np.log(px))
        rv.append(lr.std())
        trend.append(1e4*(np.log(px[-1])-np.log(px[0])))
        cover.append(good)
    m['rv_1h'] = rv
    m['trend_1h_bps'] = trend
    m['btc_cover'] = cover

    # ---- time features (UTC from close_time) ----
    ct = m.close_time.dt
    m['hour_utc'] = ct.hour
    m['dow'] = ct.dayofweek  # 0=Mon
    m['weekend'] = m.dow.isin([5,6])
    # US equity session ~13:30-20:00 UTC weekdays
    def sess(r):
        if r.weekend: return 'weekend'
        h=r.hour_utc
        if 13<=h<20: return 'us'
        if 0<=h<8: return 'asia'
        return 'other'
    m['session'] = m.apply(sess, axis=1)

    out = m[['ticker','open_ts','close_ts','close_time','outcome','result','volume',
             'trail_vol_10','trail_vol_5','strike','expiration_value','last_price_cents',
             'bid_10','ask_10','mid_10','spread_10','bid_5','ask_5','mid_5','spread_5',
             'bid_2','ask_2','mid_2','spread_2',
             'rv_1h','trend_1h_bps','btc_cover','hour_utc','dow','weekend','session']].copy()
    out.to_parquet('reports/k_condcalib_features.parquet')
    print('wrote reports/k_condcalib_features.parquet', out.shape)
    print('mid_10 non-null', out.mid_10.notna().mean(), 'rv_1h non-null', out.rv_1h.notna().mean())
    print(out[['mid_10','rv_1h','trend_1h_bps']].describe())

if __name__=='__main__':
    main()

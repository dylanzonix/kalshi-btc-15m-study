"""kd-mmmodel step 5: tradeability + decay of the one surviving cell (10-25c YES overpriced).
Sell YES as a TAKER by hitting the yes_bid; net of quadratic taker fee. Also test the
symmetric NO-longshot band and the time trend."""
import pandas as pd, numpy as np
pd.set_option('display.width',200)

pan=pd.read_parquet('reports/kd_mmmodel_panel.parquet')
def fee_cents(p):  # taker fee per contract, quadratic: ceil(0.07*100*p*(1-p)) cents /100 -> in cents = ceil(7*p*(1-p))
    return np.ceil(7.0*p*(1-p))   # cents per contract

for DEC in (10,5,3):
    d=pan[pan.min_to_close==DEC].copy()
    d=d[(d.spot_stale<=120)&d.spot.notna()].copy()
    d['yes']=d.yes.astype(float)
    d['day']=pd.to_datetime(d.close_ts,unit='s').dt.date
    d['week']=pd.to_datetime(d.close_ts,unit='s').dt.to_period('W').astype(str)
    bid=d.yes_bid_close; ask=d.yes_ask_close
    # SELL-YES taker on the 10-25c band: sell at bid, in the YES longshot band
    band=(d.yes_bid_close>=10)&(d.yes_ask_close<=25)
    s=d[band].copy()
    if len(s)>50:
        sell_px=s.yes_bid_close/100.0                 # receive this
        gross=(sell_px - s.yes)*100                    # cents per contract, sell YES
        fee=fee_cents(sell_px)
        net=gross-fee
        # cluster by day
        g=s.groupby('day').apply(lambda x:((x.yes_bid_close/100.0-x.yes)*100-fee_cents(x.yes_bid_close/100.0)).mean(),include_groups=False)
        print(f'\n--- DEC={DEC} SELL-YES taker, band bid>=10 & ask<=25 (n={len(s)}, mkts) ---')
        print(f'  gross sell edge {gross.mean():+.2f}c  fee {fee.mean():.2f}c  NET {net.mean():+.2f}c/ct  '
              f'clustered t={net.mean()/(g.std()/np.sqrt(len(g))):.2f}')
        # weekly net
        wk=s.assign(net=net).groupby('week').agg(n=('net','size'),net=('net','mean'))
        print(wk.to_string())

# Also: is the MID calibration edge decaying? weekly (yes - mid) in the 10-25c mid band
print('\n=== weekly MID calibration (yes - mid)c in 10-25c mid band, DEC=10 ===')
d=pan[pan.min_to_close==10].copy(); d=d[(d.spot_stale<=120)].copy()
d['yes']=d.yes.astype(float); d['mid']=(d.yes_bid_close+d.yes_ask_close)/2
d['week']=pd.to_datetime(d.close_ts,unit='s').dt.to_period('W').astype(str)
b=d[(d.mid>=10)&(d.mid<=25)]
wk=b.assign(err=(b.yes-b.mid/100)*100).groupby('week').agg(n=('err','size'),err_c=('err','mean'))
print(wk.to_string())
# linear trend in weekly err
import numpy as np
x=np.arange(len(wk)); y=wk.err_c.values
sl,ic=np.polyfit(x,y,1)
print(f'weekly trend slope={sl:+.3f} c/week (err = overpricing if negative for a YES-longshot; edge to SELLER)')

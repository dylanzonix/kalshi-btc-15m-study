"""kd-volaudit book capacity: parse data/kalshi-fine books into per-snapshot depth
metrics; measure the impact curve (size to move the touch N cents) and book
resiliency (refill after a sweep). Read-only."""
import sys, os, gzip, json, glob
import numpy as np, pandas as pd

FINE = 'data/kalshi-fine'

def parse_book(d):
    """d = orderbook_fp dict with no_dollars/yes_dollars = [[price_str,size_str],...].
    Returns (yes_bid_c, yes_ask_c, yes_levels, no_levels) where levels are
    lists of (price_cents, size) sorted best-first for taking that side.
    yes_dollars = resting YES bids; no_dollars = resting NO bids (=YES asks at 100-p)."""
    yb = [(float(p)*100.0, float(s)) for p,s in d.get('yes_dollars',[]) if float(s)>0]
    nb = [(float(p)*100.0, float(s)) for p,s in d.get('no_dollars',[]) if float(s)>0]
    if not yb or not nb:
        return None
    best_yes_bid = max(p for p,_ in yb)
    best_no_bid = max(p for p,_ in nb)
    yes_ask = 100.0 - best_no_bid
    return best_yes_bid, yes_ask, yb, nb

def depth_within(levels, ref, cents, side):
    """cumulative size within `cents` of ref. side='yesbid': yes bids at price>=ref-cents.
       side='nobid': no bids at price>= (their ref)-cents."""
    tot=0.0
    for p,s in levels:
        if p >= ref - cents - 1e-9:
            tot+=s
    return tot

def load():
    rows=[]
    for f in sorted(glob.glob(f'{FINE}/2026-08-*/book_*.jsonl.gz')):
        buf=[]
        try:
            with gzip.open(f,'rt') as fh:
                for line in fh:
                    buf.append(line)
        except EOFError:
            pass  # live file being appended; take complete lines only
        for line in buf:
                try: o=json.loads(line)
                except: continue
                if o.get('kind')!='ob': continue
                pb=parse_book(o['d']['orderbook_fp'])
                if pb is None: continue
                yb_px, ya_px, yb, nb = pb
                mid=(yb_px+ya_px)/2
                # YES-buy capacity = consume NO bids from best inward (top = highest no price)
                best_no=max(p for p,_ in nb)
                best_yes=max(p for p,_ in yb)
                r={'ticker':o['ticker'],'t':o['t'],'yes_bid':yb_px,'yes_ask':ya_px,'mid':mid,
                   'spread':ya_px-yb_px}
                for cc in (0,1,2,5,10):
                    # buy-yes: NO bids within cc of best_no
                    r[f'buy_{cc}c']=sum(s for p,s in nb if p>=best_no-cc-1e-9)
                    # sell-yes: YES bids within cc of best_yes
                    r[f'sell_{cc}c']=sum(s for p,s in yb if p>=best_yes-cc-1e-9)
                rows.append(r)
    df=pd.DataFrame(rows)
    df.to_parquet('/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad/books.parquet')
    print('snapshots',len(df),'tickers',df.ticker.nunique())
    return df

def analyze():
    p='/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad/books.parquet'
    df=pd.read_parquet(p) if os.path.exists(p) else load()
    print("=== spread distribution (cents) ===")
    print(df.spread.describe([.5,.9,.99]).to_string())
    print("\n=== IMPACT CURVE: contracts available within N cents of touch (per snapshot) ===")
    print("How much YES you can BUY before moving the ask N cents:")
    for cc in (0,1,2,5,10):
        s=df[f'buy_{cc}c']
        print(f"  within {cc}c: median {s.median():.0f}  mean {s.mean():.0f}  p10 {s.quantile(.1):.0f}  p90 {s.quantile(.9):.0f}")
    print("How much YES you can SELL before moving the bid N cents:")
    for cc in (0,1,2,5,10):
        s=df[f'sell_{cc}c']
        print(f"  within {cc}c: median {s.median():.0f}  mean {s.mean():.0f}  p10 {s.quantile(.1):.0f}  p90 {s.quantile(.9):.0f}")
    # touch depth (0c) = at best price only
    print("\n=== two-sided touch depth (min of the two sides at best) ===")
    df['touch_min']=df[['buy_0c','sell_0c']].min(axis=1)
    print(df['touch_min'].describe([.1,.5,.9]).to_string())

def resiliency():
    """Book resiliency: within one ticker, consecutive snapshots ~6s apart.
    After touch depth drops sharply (a sweep), how fast does it recover?"""
    p='/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad/books.parquet'
    df=pd.read_parquet(p)
    df=df.sort_values(['ticker','t'])
    out=[]
    for tk,g in df.groupby('ticker'):
        g=g.reset_index(drop=True)
        buy=g['buy_0c'].values; mid=g['mid'].values; t=g['t'].values
        for i in range(1,len(g)-1):
            drop=buy[i-1]-buy[i]
            if buy[i-1]>0 and drop/max(buy[i-1],1) > 0.5 and buy[i-1]>500:
                # sweep detected at i; recovery = next snapshot depth vs pre
                rec1 = buy[i+1]/buy[i-1]
                dmid = abs(mid[i+1]-mid[i-1])
                out.append({'drop_frac':drop/buy[i-1],'recover_1step':rec1,
                            'dt_ms':t[i+1]-t[i-1],'dmid_after':dmid})
    o=pd.DataFrame(out)
    print(f"=== resiliency: {len(o)} touch-depth sweeps (>50% drop, pre-depth>500) ===")
    if len(o):
        print(f"median recovery after 1 step (~{o.dt_ms.median()/1000:.0f}s): {o.recover_1step.median()*100:.0f}% of pre-sweep depth")
        print(f"fraction fully recovered (>=100%) within 1 step: {(o.recover_1step>=1).mean()*100:.0f}%")
        print(f"median |mid move| across the sweep: {o.dmid_after.median():.2f}c  mean {o.dmid_after.mean():.2f}c")
        print(f"fraction of sweeps with zero net mid move: {(o.dmid_after<0.01).mean()*100:.0f}%")

if __name__=='__main__':
    globals()[sys.argv[1]]()

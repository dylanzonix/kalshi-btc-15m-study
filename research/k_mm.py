#!/usr/bin/env python3
"""k-mm study: symmetric two-sided market-making on KXBTC15M.

Honest fill model:
 - quote for minute m (min_to_close) placed at START of minute m, using the
   candle close of minute m+1 (no look-ahead).
 - our_ask = ask0 + k ticks ; our_bid = bid0 - k ticks   (k>=0 steps OUT/wider)
 - fills from that minute's trade prints (per-cent histogram):
     ask (sell YES at A): at-level yes-buys at A -> queue_share*vol ; yes-buys > A -> full (cross-through)
     bid (buy  YES at B): at-level no-buys  at B -> queue_share*vol ; no-buys  < B -> full (cross-through)
 - size Q/side/minute cap; optional net-inventory limit L.
 - maker fee 0 (verified elsewhere). mark to settlement.
P&L decomposition (identity, see findings):
   spread_pnl  = sum dq*(mid0 - price)     [edge vs contemporaneous mid at fill]
   adverse_pnl = sum dq*(settle - mid0)    [inventory carried into the move]
   total_pnl   = spread_pnl + adverse_pnl  = cash + pos*settle
"""
import sys, numpy as np, pandas as pd

CORP='data/kalshi_corpus'
AGG='/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad/agg.parquet'

def load():
    mk=pd.read_parquet(f'{CORP}/markets.parquet',columns=['ticker','result','close_ts','volume'])
    mk=mk[mk.result.isin(['yes','no'])].copy()
    mk['settle']=(mk.result=='yes').astype(float)*100.0
    mk['day']=pd.to_datetime(mk.close_ts,unit='s').dt.date.astype(str)
    ca=pd.read_parquet(f'{CORP}/candles.parquet',columns=['ticker','min_to_close','yes_bid_close','yes_ask_close'])
    ca=ca[(ca.min_to_close>=0)&(ca.min_to_close<=14)]
    ag=pd.read_parquet(AGG)
    ag=ag[(ag.pc>=0)&(ag.pc<=100)]
    return mk,ca,ag

def build_hist(ag,tick_index):
    # arrays[ key, 101 ] for yes and no; key = tidx*15 + m
    nk=len(tick_index)*15
    yes=np.zeros((nk,101)); no=np.zeros((nk,101))
    tidx=ag.ticker.map(tick_index)
    keep=tidx.notna()&(ag.m>=0)&(ag.m<=14)
    ag=ag[keep]; tidx=tidx[keep].astype(int).values
    key=tidx*15+ag.m.values.astype(int)
    pc=ag.pc.values.astype(int); vol=ag.vol.values.astype(float)
    ym=ag.taker_side.values=='yes'
    np.add.at(yes,(key[ym],pc[ym]),vol[ym])
    np.add.at(no ,(key[~ym],pc[~ym]),vol[~ym])
    return yes,no

def run(qs,k,m_stop,Q,L,mk,quotes,yes,no,tick_index):
    # quotes: dict ticker-> array[15] of (bid0,ask0) indexed by min_to_close
    rows=[]
    for t,tidx in tick_index.items():
        q=quotes.get(t)
        if q is None: continue
        settle=mk_settle[t]
        cash=0.0; pos=0.0; spread=0.0; contr=0.0; nfill=0; maxabs=0.0
        base=tidx*15
        for m in range(13,m_stop-1,-1):   # quote minute m using candle m+1
            bq=q[m+1]
            if bq is None: continue
            bid0,ask0=bq
            if not(np.isfinite(bid0) and np.isfinite(ask0)): continue
            mid0=(bid0+ask0)/2.0
            A=int(round(ask0))+k; B=int(round(bid0))-k
            if A>100 or B<0 or A<=B:
                pass
            kk=base+m
            ya=yes[kk]; nn=no[kk]
            # ask fill (sell YES at A)
            fa=0.0
            if 0<=A<=100:
                at=ya[A]; cross=ya[A+1:].sum() if A<100 else 0.0
                fa=qs*at+cross
                capsell=max(0.0,L+pos); fa=min(fa,Q,capsell)
            # bid fill (buy YES at B)
            fb=0.0
            if 0<=B<=100:
                at=nn[B]; cross=nn[:B].sum() if B>0 else 0.0
                fb=qs*at+cross
                capbuy=max(0.0,L-pos); fb=min(fb,Q,capbuy)
            if fa>0:
                cash+=fa*A; pos-=fa; spread+=(-fa)*(mid0-A); contr+=fa; nfill+=1
            if fb>0:
                cash-=fb*B; pos+=fb; spread+=(fb)*(mid0-B); contr+=fb; nfill+=1
            maxabs=max(maxabs,abs(pos))
        total=cash+pos*settle
        adverse=total-spread
        rows.append((t,total,spread,adverse,contr,pos,maxabs,mk_day[t]))
    df=pd.DataFrame(rows,columns=['ticker','total','spread','adverse','contr','endpos','maxinv','day'])
    return df

def summ(df,label):
    n=len(df); tot=df.total.sum(); ct=df.contr.sum()
    perm=df.total.mean(); sd=df.total.std()
    t=perm/(sd/np.sqrt(n)) if sd>0 else float('nan')
    evct=tot/ct if ct>0 else float('nan')
    daily=df.groupby('day').total.sum()
    worst_m=df.total.min(); worst_d=daily.min()
    sp=df.spread.sum()/ct if ct>0 else float('nan')
    ad=df.adverse.sum()/ct if ct>0 else float('nan')
    print(f'{label:36s} n={n} $/mkt={perm:8.2f} t={t:6.2f} EV/ct={evct:7.4f}c  spr/ct={sp:6.4f} adv/ct={ad:7.4f}  ct/mkt={ct/n:8.0f} worstM=${worst_m:9.0f} worstD=${worst_d:9.0f}')
    return dict(label=label,n=n,perm=perm,t=t,evct=evct,sp=sp,ad=ad,ctm=ct/n,worstM=worst_m,worstD=worst_d)

if __name__=='__main__':
    mk,ca,ag=load()
    tickers=sorted(set(mk.ticker)&set(ca.ticker)&set(ag.ticker))
    tick_index={t:i for i,t in enumerate(tickers)}
    global mk_settle,mk_day
    mk_settle=dict(zip(mk.ticker,mk.settle)); mk_day=dict(zip(mk.ticker,mk.day))
    # quotes
    quotes={}
    for t,g in ca[ca.ticker.isin(tick_index)].groupby('ticker'):
        arr=[None]*16
        for _,r in g.iterrows():
            m=int(r.min_to_close)
            if 0<=m<=15: arr[m]=(r.yes_bid_close,r.yes_ask_close)
        quotes[t]=arr
    print('markets in sim:',len(tick_index))
    yes,no=build_hist(ag,tick_index)
    mode=sys.argv[1] if len(sys.argv)>1 else 'grid'
    INF=1e18
    res=[]
    if mode=='grid':
        for k in (0,1,2):
            for qs in (0.01,0.05,0.13,0.30):
                for ms in (4,0):
                    df=run(qs,k,ms,1000,INF,mk,quotes,yes,no,tick_index)
                    res.append(summ(df,f'k={k} qs={qs:.2f} mstop={ms} L=inf'))
        pd.DataFrame(res).to_csv('reports/k_mm.csv',index=False)
    elif mode=='inv':
        for L in (1000,3000,10000,INF):
            df=run(0.13,0,4,1000,L,mk,quotes,yes,no,tick_index)
            summ(df,f'L={L:.0f} k=0 qs=0.13 mstop=4')
    elif mode=='ceiling':
        # theoretical ceiling: at-level fills ONLY (never run over) -> monkey-patch cross to 0
        yes2=yes.copy(); no2=no.copy()
        # zero cross: handled by flag; reuse run but pass no-cross via wrapper
        def run_nc(qs,k,ms):
            rows=[]
            for t,tidx in tick_index.items():
                q=quotes.get(t)
                if q is None: continue
                settle=mk_settle[t]; cash=0;pos=0;spread=0;contr=0
                base=tidx*15
                for m in range(13,ms-1,-1):
                    bq=q[m+1]
                    if bq is None: continue
                    bid0,ask0=bq
                    if not(np.isfinite(bid0)and np.isfinite(ask0)): continue
                    mid0=(bid0+ask0)/2; A=int(round(ask0))+k; B=int(round(bid0))-k
                    kk=base+m; ya=yes[kk]; nn=no[kk]
                    fa=min(qs*ya[A],1000) if 0<=A<=100 else 0
                    fb=min(qs*nn[B],1000) if 0<=B<=100 else 0
                    if fa>0: cash+=fa*A;pos-=fa;spread+=(-fa)*(mid0-A);contr+=fa
                    if fb>0: cash-=fb*B;pos+=fb;spread+=(fb)*(mid0-B);contr+=fb
                total=cash+pos*settle
                rows.append((t,total,spread,total-spread,contr,pos,0,mk_day[t]))
            return pd.DataFrame(rows,columns=['ticker','total','spread','adverse','contr','endpos','maxinv','day'])
        for qs in (0.13,0.30,1.0):
            df=run_nc(qs,0,4); summ(df,f'CEILING no-cross qs={qs:.2f} k=0 mstop=4')
    elif mode=='half':
        # split-half on best cell
        df=run(0.13,0,4,1000,INF,mk,quotes,yes,no,tick_index)
        df=df.sort_values('day')
        days=sorted(df.day.unique()); mid=days[len(days)//2]
        summ(df[df.day<mid],'H1 k=0 qs=0.13 mstop=4')
        summ(df[df.day>=mid],'H2 k=0 qs=0.13 mstop=4')

#!/usr/bin/env python3
"""
k-lifecycle: KXBTC15M market lifecycle study.
Opening quality, convergence, death microstructure, liquidity profile,
and a walk-forward window-restricted policy test.

Read-only over data/kalshi_corpus/. Writes reports/k_lifecycle.csv only.
Owner study: k-lifecycle. Uses .venv/bin/python.
"""
import sys, numpy as np, pandas as pd
from scipy.stats import norm

CORP="data/kalshi_corpus"
TRAIN_END=pd.Timestamp("2026-07-20",tz="UTC")   # walk-forward split (matches prior studies)

def load():
    m=pd.read_parquet(f"{CORP}/markets.parquet")
    m=m[m.source=="api_full"].copy()
    m["y"]=(m.result=="yes").astype(int)
    m=m.sort_values("close_ts").reset_index(drop=True)
    b=pd.read_parquet(f"{CORP}/btc_1s.parquet",columns=["sec","close_ff","stale_s"]).set_index("sec")
    return m,b

def spot_at(b,ts):
    return b.close_ff.reindex(ts).values, b.stale_s.reindex(ts).values

def clustered_t(x, groups):
    """mean of x with cluster-robust SE; here each obs is its own market so
    plain t, but keep signature for grouped policy pnl."""
    x=np.asarray(x,float); x=x[~np.isnan(x)]
    if len(x)<2: return np.nan,np.nan,len(x)
    return x.mean(), x.mean()/(x.std(ddof=1)/np.sqrt(len(x))), len(x)

def brier(p,y): return np.mean((p-y)**2)

# ---------------------------------------------------------------- PART A
def part_A_profile(m,cand,rows):
    """Liquidity + efficiency profile across the lifecycle (candles)."""
    c=cand.copy()
    c["spread"]=c.yes_ask_close-c.yes_bid_close
    c["mid"]=(c.yes_ask_close+c.yes_bid_close)/2
    c=c.merge(m[["ticker","y"]],on="ticker",how="inner")
    c=c[c.min_to_close>=0]
    out=[]
    for t,g in c.groupby("min_to_close"):
        gg=g.dropna(subset=["mid"])
        out.append(dict(part="A_profile",min_to_close=int(t),n=len(g),
            spread_mean=g.spread.mean(),spread_med=g.spread.median(),
            frac_spread_le1=(g.spread<=1).mean(),
            vol_mean=g.volume.mean(),oi_mean=g.open_interest.mean(),
            absmid_dev=(g["mid"]-50).abs().mean(),
            brier_mid=brier(gg.mid.values/100,gg.y.values) if len(gg) else np.nan,
            n_cal=len(gg)))
    df=pd.DataFrame(out).sort_values("min_to_close",ascending=False)
    print("\n=== PART A: lifecycle profile (min_to_close 14=open ... 0=last min) ===")
    print(df[["min_to_close","n","spread_mean","spread_med","frac_spread_le1","vol_mean","oi_mean","absmid_dev","brier_mid"]].to_string(index=False,float_format=lambda x:f"{x:.3f}"))
    rows.append(df)
    return df

# ---------------------------------------------------------------- PART B
def part_B_opening(m,b,cand,rows):
    """Opening mispricing: staleness vs spot, momentum leak, calibration."""
    d=m[m.has_candles].copy()
    d["spot_open"],d["spot_open_stale"]=spot_at(b,d.open_ts.values)
    d=d.dropna(subset=["spot_open","strike"])
    d=d[d.spot_open_stale<=5]
    # trailing basis correction: median (binance_spot - BRTI_strike)/strike over
    # previous 96 markets, strictly causal. At open, previous settlement = this
    # strike, so basis at strike-time is estimable from prior settled markets.
    d["raw_bps"]=(d.spot_open-d.strike)/d.strike*1e4
    d=d.sort_values("close_ts").reset_index(drop=True)
    d["basis_bps"]=d.raw_bps.shift(1).rolling(96,min_periods=30).median()
    d["mny_bps"]=d.raw_bps-d.basis_bps           # basis-corrected moneyness at open
    # opening quote
    c14=cand[cand.min_to_close==14].set_index("ticker")
    d=d.join(c14[["yes_bid_close","yes_ask_close","price_open"]],on="ticker")
    d["mid_o"]=(d.yes_bid_close+d.yes_ask_close)/2
    d["spread_o"]=d.yes_ask_close-d.yes_bid_close
    d=d.dropna(subset=["mny_bps","mid_o"])
    print(f"\n=== PART B: opening study (n={len(d)}) ===")

    # B1 calibration of the opening mid
    print("\n[B1] opening-mid calibration (min_to_close=14):")
    bins=[0,20,35,45,48,52,55,65,80,100]
    d["mb"]=pd.cut(d.mid_o,bins,include_lowest=True)
    cal=d.groupby("mb",observed=True).agg(n=("y","size"),mid=("mid_o","mean"),win=("y","mean"))
    cal["gap"]=cal.win*100-cal.mid
    print(cal.to_string(float_format=lambda x:f"{x:.2f}"))

    # B2 staleness: incremental predictive power of spot-move beyond the quote
    from numpy.linalg import lstsq
    dd=d.dropna(subset=["mny_bps","mid_o","y"]).copy()
    X0=np.column_stack([np.ones(len(dd)),dd.mid_o.values])
    X1=np.column_stack([np.ones(len(dd)),dd.mid_o.values,dd.mny_bps.values])
    for lab,X in [("mid only",X0),("mid+mny",X1)]:
        beta,_,_,_=lstsq(X,dd.y.values,rcond=None)
        pred=X@beta; ss=1-((dd.y.values-pred)**2).sum()/((dd.y.values-dd.y.mean())**2).sum()
        print(f"[B2] LPM {lab:9s} R2={ss:.4f} coefs={np.round(beta,4)}")
    # t-stat on the mny coef via bootstrap-free OLS SE
    resid=dd.y.values-X1@np.linalg.lstsq(X1,dd.y.values,rcond=None)[0]
    XtXi=np.linalg.inv(X1.T@X1); s2=(resid**2).sum()/(len(dd)-3)
    se=np.sqrt(np.diag(XtXi)*s2)
    beta=np.linalg.lstsq(X1,dd.y.values,rcond=None)[0]
    print(f"[B2] mny coef t-stat (does spot-move add info beyond quote?): {beta[2]/se[2]:.2f} (coef {beta[2]:.5f}/bp)")

    # B3 momentum: previous market's move -> this result, and is it in the quote?
    m2=m.sort_values("close_ts").reset_index(drop=True).copy()
    m2["prev_move_bps"]=((m2.expiration_value-m2.strike)/m2.strike*1e4).shift(1)
    m2["prev_y"]=m2.y.shift(1)
    mm=m2.merge(d[["ticker","mid_o","mny_bps"]],on="ticker",how="inner").dropna(subset=["prev_move_bps"])
    print(f"\n[B3] momentum (n={len(mm)}): corr(prev_move,result)={np.corrcoef(mm.prev_move_bps,mm.y)[0,1]:.3f}"
          f"  corr(prev_move,opening_mid)={np.corrcoef(mm.prev_move_bps,mm.mid_o)[0,1]:.3f}")
    for lab,q in [("prev DOWN big",mm.prev_move_bps<mm.prev_move_bps.quantile(.2)),
                  ("prev flat",(mm.prev_move_bps.abs()<mm.prev_move_bps.abs().quantile(.4))),
                  ("prev UP big",mm.prev_move_bps>mm.prev_move_bps.quantile(.8))]:
        s=mm[q]; print(f"     {lab:14s} n={len(s):5d} win={s.y.mean():.3f} opening_mid={s.mid_o.mean():.2f}")

    rows.append(cal.reset_index().assign(part="B_open_cal"))
    return d

# ---------------------------------------------------------------- PART C
def part_C_death(m,cand,rows):
    """Death microstructure from candles (t=1,0) + trades summary passed in."""
    c=cand.copy()
    c["spread"]=c.yes_ask_close-c.yes_bid_close
    c["mid"]=(c.yes_ask_close+c.yes_bid_close)/2
    print("\n=== PART C: death (candle spread by min_to_close, last minutes) ===")
    sub=c[c.min_to_close.isin([5,3,2,1,0])]
    g=sub.groupby("min_to_close").agg(n=("spread","size"),spread_mean=("spread","mean"),
        spread_med=("spread","median"),frac_wide=("spread",lambda x:(x>1).mean()),
        vol=("volume","mean"),absdev=("mid",lambda x:(x-50).abs().mean()))
    print(g.to_string(float_format=lambda x:f"{x:.3f}"))
    rows.append(g.reset_index().assign(part="C_death"))

# ---------------------------------------------------------------- PART D
def part_D_policy(m,b,cand,rows):
    """Walk-forward opening-window taker policy: buy the side the basis-corrected
    spot-move favors when the opening quote hasn't priced it. Report gross+net."""
    d=m[m.has_candles].copy()
    d["spot_open"],d["st"]=spot_at(b,d.open_ts.values)
    d=d.dropna(subset=["spot_open","strike"]); d=d[d.st<=5]
    d["raw_bps"]=(d.spot_open-d.strike)/d.strike*1e4
    d=d.sort_values("close_ts").reset_index(drop=True)
    d["basis_bps"]=d.raw_bps.shift(1).rolling(96,min_periods=30).median()
    d["mny_bps"]=d.raw_bps-d.basis_bps
    c14=cand[cand.min_to_close==14].set_index("ticker")
    d=d.join(c14[["yes_bid_close","yes_ask_close"]],on="ticker")
    d=d.dropna(subset=["mny_bps","yes_bid_close","yes_ask_close"])
    d["is_test"]=d.close_time>=TRAIN_END
    def fee(p): return np.ceil(0.07*p/100*(1-p/100)*100)/100  # cents/ct, ceiled at 1 ct min effect; per-ct
    print("\n=== PART D: opening taker policy, walk-forward ===")
    out=[]
    for thr in [3,5,8,12,20]:
        # buy YES if spot moved up beyond thr bps AND quote cheap; buy NO if down
        buyyes=d.mny_bps>=thr; buyno=d.mny_bps<=-thr
        rec=[]
        for side,mask in [("Y",buyyes),("N",buyno)]:
            s=d[mask].copy()
            if not len(s): continue
            if side=="Y":
                px=s.yes_ask_close.values; win=s.y.values
            else:
                px=100-s.yes_bid_close.values; win=1-s.y.values
            f=fee(px)
            gross=win*100-px           # cents/contract
            net=gross-f
            s["gross"]=gross; s["net"]=net
            rec.append(s)
        if not rec: continue
        allp=pd.concat(rec)
        for lab,seg in [("train",allp[~allp.is_test]),("test",allp[allp.is_test])]:
            if len(seg)<5: continue
            gm,gt,n=clustered_t(seg.gross.values,None)
            nm,nt,_=clustered_t(seg.net.values,None)
            hit=(seg.gross>0).mean()
            out.append(dict(part="D_policy",thr=thr,seg=lab,n=n,hit=hit,
                gross_c=gm,net_c=nm,t_net=nt))
    df=pd.DataFrame(out)
    print(df.to_string(index=False,float_format=lambda x:f"{x:.3f}"))
    rows.append(df)

def part_E_tail(m,b,cand,rows):
    """Under-reaction of the opening quote to the size of the pre-open spot move."""
    d=m[m.has_candles].copy()
    d["spot_open"],d["st"]=spot_at(b,d.open_ts.values)
    d=d.dropna(subset=["spot_open","strike"]); d=d[d.st<=5]
    d["raw_bps"]=(d.spot_open-d.strike)/d.strike*1e4
    d=d.sort_values("close_ts").reset_index(drop=True)
    d["basis"]=d.raw_bps.shift(1).rolling(96,min_periods=30).median()
    d["mny"]=d.raw_bps-d.basis
    c14=cand[cand.min_to_close==14].set_index("ticker")
    d=d.join(c14[["yes_bid_close","yes_ask_close"]],on="ticker").dropna(subset=["yes_bid_close","yes_ask_close","mny"])
    d["mid_o"]=(d.yes_bid_close+d.yes_ask_close)/2
    d["dir"]=np.sign(d.mny)
    d["win_move"]=np.where(d.dir>=0,d.y,1-d.y)*100
    d["mid_move"]=np.where(d.dir>=0,d.mid_o,100-d.mid_o)
    d["absmny"]=d.mny.abs()
    d["ab"]=pd.cut(d.absmny,[0,1,2,3,5,8,100])
    out=[]
    for lab,g in d.groupby("ab",observed=True):
        x=g.win_move.values-g.mid_move.values
        t=x.mean()/(x.std(ddof=1)/np.sqrt(len(g))) if len(g)>1 else np.nan
        out.append(dict(part="E_tail",absmny_bin=str(lab),n=len(g),
            win_move=g.win_move.mean(),mid_move=g.mid_move.mean(),gap=x.mean(),t=t))
    df=pd.DataFrame(out)
    print("\n=== PART E: opening quote under-reaction to pre-open move size ===")
    print(df.to_string(index=False,float_format=lambda x:f"{x:.2f}"))
    rows.append(df)

def main():
    m,b=load()
    cand=pd.read_parquet(f"{CORP}/candles.parquet")
    rows=[]
    part_A_profile(m,cand,rows)
    part_B_opening(m,b,cand,rows)
    part_C_death(m,cand,rows)
    part_D_policy(m,b,cand,rows)
    part_E_tail(m,b,cand,rows)
    pd.concat([r.assign(_p=i) for i,r in enumerate(rows)],ignore_index=True)\
      .to_csv("reports/k_lifecycle.csv",index=False)
    print("\nwrote reports/k_lifecycle.csv")

if __name__=="__main__":
    main()

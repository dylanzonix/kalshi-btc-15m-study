"""
k-orderflow part D: does a TAPE-based toxicity overlay beat the FLB maker ladder's
fixed T-4 cutoff?

Reimplements the FLB fill model (findings/kalshi-flb-maker.md Result 3, and the
shadow_ladder unit-tested rules): rest a sell of side s at level p (cents),
levels 11-17c both sides, S contracts/level.
  - activation: first print with taker buying s at price <= p-1 (a real sell at p
    would then rest, not cross)
  - normal fill: later prints of side s in bucket [p, p+1) consume queue ahead
    (D contracts) first, remainder fills us up to S
  - cross-through: any print of side s at price >= p+1 fills our whole remaining S
    in full at p (concede every cancel race)
  - baseline cancel at tau_stop minutes to close
  - P&L/contract (maker fee 0) = p - 100*win(s); positive if side s loses
Overlay: additionally cancel side s early when a TOXICITY trigger fires on that
side (large single print, or cumulative side volume). The triggering print still
fills us (can't cancel before it); only later fills are avoided. Pre-registered
trigger grid; the WHOLE grid is reported.

Honesty: D = FLB median displayed depth (1700), pro-rata queue (opt/pess bracket
it per FLB); relative overlay effect is the target, absolute $ inherits FLB
caveats. Fills = observed prints (our size doesn't move the tape). Sample of
markets drawn by a fixed seed (unbiased, no outcome selection).
"""
import duckdb, numpy as np, sys

CORP="data/kalshi_corpus"
LEVELS=list(range(11,18))          # 11..17c
D=1700.0                           # FLB median displayed depth (queue ahead at activation)
S=1000.0                           # contracts per level
TAU_STOP=4                         # baseline cancel, minutes to close
SEED=12345
NSAMPLE=int(sys.argv[1]) if len(sys.argv)>1 else 2500

# pre-registered overlay grid: cancel side s after a single side-s print >= BIGT
BIGT_GRID=[800.0,2000.0,5000.0]
# and cumulative side-s contracts since activation >= CUMT
CUMT_GRID=[20000.0,50000.0,100000.0]
# CONTROL: fixed earlier time cutoffs (cancel at T-k min). If the toxicity overlay
# only matches this frontier, it carries no information beyond "rest for less time".
TAUSTOP_GRID=[5,6,7,8,10]

def sim_market(pr, result):
    """pr: structured prints for ONE market, sorted by time (sec_to_close desc).
    columns: side ('yes'/'no'), q (side price cents), c (count), s2c (sec_to_close).
    returns dict of pnl for baseline and each overlay variant, plus filled contracts."""
    win={'yes': result=='yes', 'no': result=='no'}
    out={'base':0.0,'base_ct':0.0}
    for bg in BIGT_GRID: out[f'big{int(bg)}']=0.0; out[f'big{int(bg)}_ct']=0.0
    for cg in CUMT_GRID: out[f'cum{int(cg)}']=0.0; out[f'cum{int(cg)}_ct']=0.0
    for k in TAUSTOP_GRID: out[f'stop{k}']=0.0; out[f'stop{k}_ct']=0.0

    for side in ('yes','no'):
        m = pr['side']==side
        if not m.any(): continue
        q=pr['q'][m]; c=pr['c'][m]; s2c=pr['s2c'][m]
        wl = win[side]  # side s wins?
        # precompute per-side trigger times (sec_to_close) once (side-level, not level-level)
        # large-print trigger: first print with c>=BIGT
        big_ttime={}
        for bg in BIGT_GRID:
            idx=np.where(c>=bg)[0]
            big_ttime[bg]= s2c[idx[0]] if len(idx) else -1.0
        cum_ttime={}
        cc=np.cumsum(c)
        for cg in CUMT_GRID:
            idx=np.where(cc>=cg)[0]
            cum_ttime[cg]= s2c[idx[0]] if len(idx) else -1.0

        for p in LEVELS:
            stop_s=TAU_STOP*60
            # activation index: first print with q<=p-1
            act=np.where(q<=p-1)[0]
            if not len(act): continue
            a=act[0]
            # simulate fills from a onward until stop time; compute per-variant fills
            # variant = a cancel time (sec_to_close) at which we stop (>= that s2c means before cancel)
            # baseline cancel time = stop_s. overlay cancel = max(stop_s, trigger_time) in s2c terms
            # (trigger fires when s2c <= trigger_ttime; but the triggering print itself fills us)
            def run(cancel_after_time):
                # cancel_after_time in sec_to_close: we stop taking fills once s2c < cancel_after_time,
                # BUT a print exactly at the trigger (s2c==trigger) still fills. So keep prints with
                # s2c >= cancel_after_time. baseline: keep s2c>=stop_s.
                ahead=D; filled=0.0; rem=S
                for i in range(a, len(q)):
                    if s2c[i] < cancel_after_time: break
                    if rem<=0: break
                    qi=q[i]; ci=c[i]
                    if qi>=p+1:            # cross-through: fill remainder in full
                        filled+=rem; rem=0.0; break
                    if qi>=p and qi<p+1:   # bucket print: consume queue then us
                        if ahead>=ci: ahead-=ci
                        else:
                            take=min(rem, ci-ahead); filled+=take; rem-=take; ahead=0.0
                    # prints below p (qi<p): market trading below our ask, no fill, queue unaffected
                return filled
            edge = (p - (100.0 if wl else 0.0))   # maker P&L per filled contract
            # baseline
            fb=run(stop_s); out['base']+=fb*edge; out['base_ct']+=fb
            # overlay big: cancel time = max(stop_s, trigger_ttime) ; if trigger never fires -> stop_s
            for bg in BIGT_GRID:
                tt=big_ttime[bg]; ct=max(stop_s, tt) if tt>=0 else stop_s
                f=run(ct); out[f'big{int(bg)}']+=f*edge; out[f'big{int(bg)}_ct']+=f
            for cg in CUMT_GRID:
                tt=cum_ttime[cg]; ct=max(stop_s, tt) if tt>=0 else stop_s
                f=run(ct); out[f'cum{int(cg)}']+=f*edge; out[f'cum{int(cg)}_ct']+=f
            # CONTROL: fixed earlier time cutoffs
            for k in TAUSTOP_GRID:
                f=run(k*60); out[f'stop{k}']+=f*edge; out[f'stop{k}_ct']+=f
    return out

def main():
    con=duckdb.connect(); con.execute("PRAGMA threads=8")
    # sample markets (fixed seed, unbiased)
    tks=con.execute(f"""
      select ticker, result, close_ts from '{CORP}/markets.parquet'
      where source='api_full' and has_trades and volume>0
      order by close_ts, ticker
    """).df()
    rng=np.random.default_rng(SEED)
    if NSAMPLE<len(tks):
        idx=rng.choice(len(tks), NSAMPLE, replace=False); tks=tks.iloc[np.sort(idx)]
    tks=tks.sort_values('close_ts').reset_index(drop=True)   # chronological
    tickset=set(tks.ticker); res=dict(zip(tks.ticker,tks.result))
    chron=list(tks.ticker)   # chronological order for split-half
    print(f"simulating {len(tickset)} markets (seed {SEED}) ...", file=sys.stderr)

    # pull relevant prints: side-s buys with side price <= 30c (covers activation q<=p-1,
    # bucket [p,p+1), and cross-through q>=p+1 up to a full sweep to 30c)
    con.execute("create temp table samp(ticker varchar)")
    con.executemany("insert into samp values (?)", [(t,) for t in tickset])
    cur=con.execute(f"""
      select t.ticker,
             t.sec_to_close as s2c,
             t.taker_side as side,
             case when t.taker_side='yes' then t.yes_price_cents else t.no_price_cents end as q,
             t.count as c
      from '{CORP}/trades.parquet' t
      join samp using(ticker)
      where (t.taker_side='yes' and t.yes_price_cents<=30)
         or (t.taker_side='no'  and t.no_price_cents<=30)
      order by t.ticker, t.sec_to_close desc
    """)
    import pandas as pd
    df=cur.df()
    print(f"pulled {len(df):,} relevant prints", file=sys.stderr)

    variants=(['base']+[f'big{int(b)}' for b in BIGT_GRID]+[f'cum{int(c)}' for c in CUMT_GRID]
              +[f'stop{k}' for k in TAUSTOP_GRID])
    byt={}   # ticker -> out dict
    for tk, g in df.groupby('ticker', sort=False):
        pr={'side':g['side'].values,'q':g['q'].values.astype(float),
            'c':g['c'].values.astype(float),'s2c':g['s2c'].values.astype(float)}
        byt[tk]=sim_market(pr, res[tk])
    # reassemble in CHRONOLOGICAL order; markets with no relevant prints -> zeros
    zero={v:0.0 for v in variants}; zero.update({v+'_ct':0.0 for v in variants})
    perm={v:[] for v in variants}; permct={v:[] for v in variants}
    for tk in chron:
        o=byt.get(tk, zero)
        for v in variants:
            perm[v].append(o[v]); permct[v].append(o[v+'_ct'])

    n=len(perm['base'])
    print(f"\nmarkets simulated: {n}   (S={S:.0f}/level, D={D:.0f}, levels 11-17c both sides, cancel T-{TAU_STOP})")
    print("="*92)
    print(f"{'variant':>12} | {'$/mkt':>9} {'t':>6} | {'ct/mkt':>9} | {'EV c/ct':>8} | vs base $/mkt")
    print("="*92)
    base=np.array(perm['base'])/100.0   # cents->dollars ($1/contract, edge in cents => /100)
    base_ct=np.array(permct['base'])
    def stats(arr):
        a=np.array(arr)/100.0
        t=a.mean()/(a.std(ddof=1)/np.sqrt(len(a))) if a.std()>0 else np.nan
        return a.mean(),t
    bm,bt=stats(perm['base'])
    base_tot_pnl=np.array(perm['base']).sum(); base_tot_ct=np.array(permct['base']).sum()
    print(f"{'variant':>12} | {'$/mkt':>9} {'t':>6} | {'ct/mkt':>9} | {'EVkept':>7} | {'EVremoved':>9} | vs base")
    print("-"*92)
    for v in variants:
        m,t=stats(perm[v])
        ct=np.array(permct[v]).mean()
        tot_pnl=np.array(perm[v]).sum(); tot_ct=np.array(permct[v]).sum()
        ev=(tot_pnl/tot_ct) if tot_ct>0 else np.nan
        rem_ct=base_tot_ct-tot_ct
        ev_rem=((base_tot_pnl-tot_pnl)/rem_ct) if rem_ct>1e-9 else np.nan
        dvb=m-bm
        tag=" <==BASE" if v=='base' else (" [ctrl]" if v.startswith('stop') else "")
        print(f"{v:>12} | {m:>9.2f} {t:>6.2f} | {ct:>9.0f} | {ev:>7.2f} | {ev_rem:>9.2f} | {dvb:>+7.2f}{tag}")
    print("  EVkept = c/ct on fills the variant KEEPS; EVremoved = c/ct on fills it dropped vs base.")
    print("  Overlay is INFORMATIVE only if EVremoved << EVkept AND it beats the stopK frontier at matched ct/mkt.")
    # CSV dump
    import csv
    with open("reports/k_orderflow_overlay.csv","w",newline="") as fh:
        w=csv.writer(fh); w.writerow(["variant","kind","usd_per_mkt","t","ct_per_mkt","ev_kept_c","ev_removed_c","d_vs_base_usd"])
        for v in variants:
            m,t=stats(perm[v]); ct=np.array(permct[v]).mean()
            tot_pnl=np.array(perm[v]).sum(); tot_ct=np.array(permct[v]).sum()
            ev=(tot_pnl/tot_ct) if tot_ct>0 else float('nan')
            rem_ct=base_tot_ct-tot_ct; ev_rem=((base_tot_pnl-tot_pnl)/rem_ct) if rem_ct>1e-9 else float('nan')
            kind="baseline" if v=='base' else ("time_control" if v.startswith('stop') else "tape_overlay")
            w.writerow([v,kind,f"{m:.3f}",f"{t:.3f}",f"{ct:.0f}",f"{ev:.4f}",f"{ev_rem:.4f}",f"{m-bm:.3f}"])
    print("wrote reports/k_orderflow_overlay.csv")

    # split-half paired improvement (overlay - base) per market
    print("\nsplit-half paired improvement (overlay $/mkt - base $/mkt), t on the DIFFERENCE:")
    order=np.argsort([1]*n)  # already ~ticker order; do time split via a fresh pull
    for v in variants[1:]:
        d=(np.array(perm[v])-np.array(perm['base']))/100.0
        h=len(d)//2
        def tt(x): return x.mean()/(x.std(ddof=1)/np.sqrt(len(x))) if x.std()>0 else np.nan
        print(f"  {v:>10}: full Δ={d.mean():+.2f}/mkt t={tt(d):+.2f} | H1 Δ={d[:h].mean():+.2f} t={tt(d[:h]):+.2f} | H2 Δ={d[h:].mean():+.2f} t={tt(d[h:]):+.2f}")

if __name__=="__main__":
    main()

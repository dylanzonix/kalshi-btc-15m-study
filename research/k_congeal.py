"""
k-congeal — terminal-minute congealing-average mispricing test for KXBTC15M.

Settlement = simple mean of 60 one-second BRTI prints over [close-60, close).
As expiry approaches, prints already inside the window are LOCKED, so the
settlement value part-realizes. This collapses terminal variance in a precise,
computable way. We build the exact averaging-aware ("congealing") probability
using ONLY past prints, compare it to the market's implied price at second
resolution, and test whether the market misprices the congealing average.

Proxy: Bybit 1s close (btc_1s.parquet). Basis handled by ratio construction:
K is proxied by the Bybit avg60 over the strike window so the level basis
cancels (k-basis.md: differenced basis sigma_d=0.74bps, ~2% label noise near
ATM, zero away from it).

No look-ahead: partial average uses prints with sec<=decision instant; market
price uses trades with sec_to_close>s (strictly before decision); trailing vol
uses only past 1s returns.
"""
import sys, numpy as np, pandas as pd

SCRATCH = "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad"
CORP = "data/kalshi_corpus"

# ---------- load btc_1s into second-indexed arrays ----------
def load_btc():
    b = pd.read_parquet(f"{CORP}/btc_1s.parquet",
                        columns=["sec","close","close_ff","stale_s"])
    sec0 = int(b.sec.iloc[0])
    close_ff = b.close_ff.values.astype(np.float64)
    close_real = b.close.values.astype(np.float64)  # NaN when idle
    stale = b.stale_s.values.astype(np.float64)
    logc = np.log(close_ff)
    return sec0, close_ff, close_real, stale, logc

# ---------- trailing per-second variance series (past-only) ----------
def vol_series(logc, step=15, win=900):
    n = len(logc)
    r = np.full(n, np.nan)
    r[step:] = logc[step:] - logc[:-step]        # step-second log returns
    g = r*r
    # trailing mean of g over `win` seconds -> per-second variance = mean/step
    csum = np.nancumsum(np.where(np.isnan(g),0.0,g))
    cnt  = np.cumsum(~np.isnan(g))
    var = np.full(n, np.nan)
    idx = np.arange(n)
    lo = idx - win
    s_hi = csum
    s_lo = np.where(lo>=0, csum[np.clip(lo,0,n-1)], 0.0)
    c_hi = cnt
    c_lo = np.where(lo>=0, cnt[np.clip(lo,0,n-1)], 0)
    num = s_hi - s_lo
    den = c_hi - c_lo
    with np.errstate(invalid="ignore",divide="ignore"):
        var = (num/np.maximum(den,1))/step
    var[den<30] = np.nan     # need enough samples
    return var  # per-second variance of log-price (before k multiplier)

# ---------- precompute averaging var-factor & locked-count per s ----------
def precompute_factors(smax=311):
    # window seconds i=0..59 have horizon h_i = s-60+i relative to decision t=close-s
    vf = np.zeros(smax); Lc = np.zeros(smax, dtype=int)
    for s in range(smax):
        h = s - 60 + np.arange(60)
        fut = h[h>=1]
        L = int(np.sum(h<=0))
        Lc[s] = min(max(L,0),60)
        if len(fut)==0:
            vf[s]=0.0
        else:
            # Var[sum future prints]/sigma^2 = sum_{j,k} min(h_j,h_k)
            hj = fut[:,None]; hk = fut[None,:]
            vf[s] = np.minimum(hj,hk).sum()
    return vf, Lc  # SD[S] = (sigma/60)*sqrt(vf[s])

# ---------- window average helper (vectorized over markets) ----------
def win_avg(close_ff, sec0, starts, ends):
    # mean of close_ff over integer secs [start, end] inclusive, per element
    logn = len(close_ff)
    csum = np.concatenate([[0.0], np.cumsum(close_ff)])
    a = starts - sec0
    b = ends - sec0 + 1
    a = np.clip(a,0,logn); b = np.clip(b,0,logn)
    tot = csum[b]-csum[a]
    cnt = np.maximum(b-a,1)
    return tot/cnt

def main():
    from scipy.stats import norm
    sec0, close_ff, close_real, stale, logc = load_btc()
    logn = len(close_ff)
    varps = vol_series(logc)
    vf, Lc = precompute_factors()

    m = pd.read_parquet(f"{CORP}/markets.parquet",
                        columns=["ticker","close_ts","strike","expiration_value",
                                 "result","volume","source"])
    m = m[m.source=="api_full"].copy()
    m["y"] = (m.result=="yes").astype(int)
    # need bybit coverage: close_ts-960 .. close within series
    m = m[(m.close_ts-960 >= sec0) & (m.close_ts <= sec0+logn-1)].copy()

    book = pd.read_parquet(f"{SCRATCH}/book_last300.parquet")

    close_ts = m.close_ts.values.astype(np.int64)
    K_off = m.strike.values.astype(np.float64)
    y = m.y.values
    nm = len(m)
    day = ((close_ts - sec0)//86400)

    # K proxy = bybit avg60 over strike window [open-60, open) = [close-960, close-900)
    Kp = win_avg(close_ff, sec0, close_ts-960, close_ts-901)

    # gate: strike window & recent data non-stale
    def stale_at(secs):
        i = np.clip(secs-sec0,0,logn-1)
        return stale[i]
    good_strike = stale_at(close_ts-901) <= 120

    DECS = [300,270,240,210,180,150,120,90,75,60,50,45,40,35,30,25,20,15,10,5]
    rows=[]
    bk = book.set_index(["ticker","b"])
    # build fast lookup: for each ticker, arrays of b, ask,bid,last for forward-fill
    book_sorted = book.sort_values(["ticker","b"], ascending=[True,False]) # b descending=toward expiry
    grp = {t:(g.b.values, g.ask_last.values, g.bid_last.values, g.last_px.values)
           for t,g in book_sorted.groupby("ticker", sort=False)}
    tickers = m.ticker.values

    for s in DECS:
        t = close_ts - s
        it = np.clip(t-sec0,0,logn-1)
        spot = close_ff[it]
        st = stale[it]
        sig2 = varps[it]           # per-second variance (log)
        # locked average of window seconds [close-60, close-s]
        L = Lc[s]
        if L>0:
            Aavg = win_avg(close_ff, sec0, close_ts-60, close_ts-s)
        else:
            Aavg = np.full(nm, np.nan)
        r = 60 - L
        # E[S] = (L*Aavg + r*spot)/60 ; congel center
        ES = np.where(L>0, (L*np.where(np.isnan(Aavg),spot,Aavg) + r*spot)/60.0, spot)
        # SD in price units: sigma_price_persec = spot*sqrt(sig2); SD[S]=(sig_p/60)*sqrt(vf[s])
        sig_p = spot*np.sqrt(sig2)
        SD = (sig_p/60.0)*np.sqrt(vf[s]) if vf[s]>0 else np.zeros(nm)
        SD = np.where(SD<1e-9, 1e-9, SD)
        # store; K applied later with k multiplier at analysis time
        # market price at decision: forward-fill last book from b>s
        ask=np.full(nm,np.nan); bid=np.full(nm,np.nan); lastp=np.full(nm,np.nan)
        for j,tk in enumerate(tickers):
            gg = grp.get(tk)
            if gg is None: continue
            bs, aa, bb, lp = gg
            mask = bs> s   # strictly before decision (b is sec_to_close bucket)
            if not mask.any(): continue
            # bs sorted descending; first index with bs>s and finite value
            # ask
            av = aa[mask]; bv=bb[mask]; lv=lp[mask]
            fa = av[np.isfinite(av)]
            fb = bv[np.isfinite(bv)]
            fl = lv[np.isfinite(lv)]
            if fa.size: ask[j]=fa[0]
            if fb.size: bid[j]=fb[0]
            if fl.size: lastp[j]=fl[0]
        rows.append(pd.DataFrame(dict(
            ticker=tickers, s=s, day=day, y=y, Kp=Kp, K_off=K_off,
            spot=spot, ES=ES, SD=SD, sig_p=sig_p, Aavg=Aavg, L=L,
            stale_t=st, good_strike=good_strike,
            ask=ask, bid=bid, lastp=lastp)))
    out = pd.concat(rows, ignore_index=True)
    out.to_parquet(f"{SCRATCH}/congeal_obs.parquet")
    print("obs", out.shape, "markets", out.ticker.nunique())
    print(out.head().to_string())

if __name__=="__main__":
    main()

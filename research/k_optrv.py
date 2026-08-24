#!/usr/bin/env python3
"""
k-optrv: options-implied relative value of Kalshi BTC binaries vs crypto options.

Feasibility study (thin joint history ~1 day). Builds options-implied risk-neutral
P(S_T > K) from the Deribit BTC smile (Breeden-Litzenberger on interpolated IV),
rescales to the Kalshi horizon (sqrt-time from nearest daily expiry), converts to
P(S > strike), and compares against Kalshi KXBTCD hourly-ladder quoted bid/ask.

Honesty: no look-ahead (options snapshot at time <= kalshi snapshot minute),
gross AND net of fee, event-clustered stats, split-half, full grid reported.

Usage: python k_optrv.py build   -> writes joined parquet to scratch
       python k_optrv.py analyze -> prints tables
"""
import sys, os, json, gzip, glob, math
from datetime import datetime, timezone
import numpy as np
import pandas as pd
from scipy.stats import norm

REC = "/home/user/quant/data/recorder2"
SCRATCH = "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad"
YEAR_SEC = 365.0 * 24 * 3600

# ---------- BS helpers ----------
def bs_call(F, K, sigma, tau):
    # undiscounted (r=0, Deribit forward pricing); price in underlying-index units
    if tau <= 0 or sigma <= 0:
        return max(F - K, 0.0)
    v = sigma * math.sqrt(tau)
    d1 = (math.log(F / K) + 0.5 * v * v) / v
    d2 = d1 - v
    return F * norm.cdf(d1) - K * norm.cdf(d2)

def parse_expiry(expcode):
    # e.g. 24AUG26 -> datetime 08:00 UTC
    mon = {'JAN':1,'FEB':2,'MAR':3,'APR':4,'MAY':5,'JUN':6,'JUL':7,'AUG':8,'SEP':9,'OCT':10,'NOV':11,'DEC':12}
    import re
    m = re.match(r'(\d+)([A-Z]{3})(\d{2})', expcode)
    d = int(m.group(1)); mo = mon[m.group(2)]; y = 2000 + int(m.group(3))
    return datetime(y, mo, d, 8, 0, 0, tzinfo=timezone.utc)

# ---------- Deribit smile per snapshot ----------
def iter_gz_lines(f):
    try:
        with gzip.open(f, 'rt') as fh:
            for line in fh:
                yield line
    except EOFError:
        return  # in-progress file: yield what we could read
    except OSError:
        return

def build_deribit_snapshots(files, min_gap_s=55):
    """Return dict: snapshot_epoch_ms -> {expcode: {'F':fwd,'tau_exp':dt,'strikes':np.array,'ivs':np.array,'index':idx}}"""
    out = {}
    last_kept = 0
    for f in files:
        if True:
            for line in iter_gz_lines(f):
                try:
                    d = json.loads(line)
                except Exception:
                    continue
                t = d['t']
                if t - last_kept < min_gap_s * 1000:
                    continue
                res = d.get('d', {}).get('result')
                if not res:
                    continue
                last_kept = t
                byexp = {}
                for o in res:
                    nm = o['instrument_name']
                    p = nm.split('-')
                    if len(p) != 4:
                        continue
                    expc = p[1]
                    try:
                        K = float(p[2])
                    except Exception:
                        continue
                    iv = o.get('mark_iv')
                    if iv is None or iv <= 0:
                        continue
                    up = o.get('underlying_price')
                    idx = o.get('estimated_delivery_price')
                    e = byexp.setdefault(expc, {'F': up, 'index': idx, 'K': {}})
                    # average call/put mark_iv at same strike
                    e['K'].setdefault(K, []).append(iv / 100.0)
                snap = {}
                for expc, e in byexp.items():
                    Ks = sorted(e['K'].keys())
                    if len(Ks) < 6:
                        continue
                    ivs = np.array([np.mean(e['K'][k]) for k in Ks])
                    snap[expc] = {
                        'F': e['F'], 'index': e['index'],
                        'tau_exp': parse_expiry(expc),
                        'strikes': np.array(Ks), 'ivs': ivs,
                    }
                if snap:
                    out[t] = snap
    return out

def implied_cdf_prob(snap, t_ms, T_K_dt, K_query):
    """P(S_{T_K} > K_query) via sqrt-time-scaled Deribit smile + Breeden-Litzenberger.
    Uses nearest expiry with T_D > t. Returns (prob, expcode_used, tau_ratio)."""
    t_dt = datetime.fromtimestamp(t_ms / 1000, tz=timezone.utc)
    tau_K = (T_K_dt - t_dt).total_seconds() / YEAR_SEC
    if tau_K <= 0:
        return None
    # choose front expiry strictly after valuation time
    cands = [(e, s) for e, s in snap.items() if s['tau_exp'] > t_dt]
    if not cands:
        return None
    cands.sort(key=lambda x: x[1]['tau_exp'])
    expc, s = cands[0]
    tau_D = (s['tau_exp'] - t_dt).total_seconds() / YEAR_SEC
    F = s['index']  # current index as forward for short K-horizon (carry ~0 intraday)
    Ks = s['strikes']; ivs = s['ivs']
    # interpolate IV in log-moneyness, flat extrapolation
    lm = np.log(Ks / F)
    lmq = math.log(K_query / F)
    sig = float(np.interp(lmq, lm, ivs))
    # Breeden-Litzenberger digital via finite diff of BS call w/ local smile IV, tau=tau_K
    h = max(K_query * 0.001, 1.0)
    def iv_at(k):
        return float(np.interp(math.log(k / F), lm, ivs))
    Cp = bs_call(F, K_query + h, iv_at(K_query + h), tau_K)
    Cm = bs_call(F, K_query - h, iv_at(K_query - h), tau_K)
    prob = -(Cp - Cm) / (2 * h)  # = P(S_TK > K)
    prob = min(max(prob, 0.0), 1.0)
    return prob, expc, tau_D / tau_K, sig

# ---------- Kalshi ladder parsing ----------
def parse_kalshi_hourly(files):
    """Return DataFrame rows: t_ms, minute, event, strike, close_time, yes_bid, yes_ask.
    yes_bid = best yes bid; yes_ask = 1 - best no bid. Keep last ob per (minute,ticker)."""
    close_by_event = {}
    # first pass: markets records -> close_time & floor_strike per ticker
    strike_by_ticker = {}
    for f in files:
        for line in iter_gz_lines(f):
                try:
                    d = json.loads(line)
                except Exception:
                    continue
                if d.get('kind') == 'markets':
                    for m in d['d']:
                        tk = m.get('ticker') or m.get('event_ticker')
                        ev = m['event_ticker']
                        close_by_event[ev] = m['close_time']
                        if 'floor_strike' in m and m.get('ticker'):
                            strike_by_ticker[m['ticker']] = m['floor_strike']
    rows = {}
    for f in files:
        for line in iter_gz_lines(f):
                try:
                    d = json.loads(line)
                except Exception:
                    continue
                if d.get('kind') != 'ob':
                    continue
                tk = d['ticker']
                ob = d['d'].get('orderbook_fp', {})
                yes = ob.get('yes_dollars') or []
                no = ob.get('no_dollars') or []
                yb = max((float(x[0]) for x in yes), default=None)
                nb = max((float(x[0]) for x in no), default=None)
                if yb is None and nb is None:
                    continue
                t = d['t']
                minute = t // 60000
                ev = '-'.join(tk.split('-')[:2])
                # strike from ticker suffix T#####
                suf = tk.split('-')[-1]
                if suf.startswith('T'):
                    try:
                        K = float(suf[1:])
                    except Exception:
                        continue
                else:
                    continue
                key = (minute, tk)
                rows[key] = {
                    't_ms': t, 'minute': minute, 'event': ev, 'ticker': tk,
                    'strike': K, 'close_time': close_by_event.get(ev),
                    'yes_bid': yb, 'no_bid': nb,
                    'yes_ask': (1 - nb) if nb is not None else None,
                }
    df = pd.DataFrame(list(rows.values()))
    return df

def kalshi_taker_fee(P):
    # ceil(0.07 * C * P*(1-P)) cents, C=1 contract; in cents
    return math.ceil(0.07 * 1 * P * (1 - P) * 100) / 100.0  # returns cents? see note

def main_build():
    dopt = sorted(glob.glob(f"{REC}/*/deribit_options_*.jsonl.gz"))
    khr = sorted(glob.glob(f"{REC}/*/kalshi_hourly_*.jsonl.gz"))
    print(f"deribit files={len(dopt)} kalshi_hourly files={len(khr)}", file=sys.stderr)
    print("parsing kalshi...", file=sys.stderr)
    kdf = parse_kalshi_hourly(khr)
    kdf['close_dt'] = pd.to_datetime(kdf['close_time'], utc=True)
    print(f"kalshi ob rows (minute-dedup): {len(kdf)}", file=sys.stderr)
    print("parsing deribit smiles...", file=sys.stderr)
    dsnaps = build_deribit_snapshots(dopt, min_gap_s=55)
    snap_ts = np.array(sorted(dsnaps.keys()))
    print(f"deribit snapshots: {len(snap_ts)}", file=sys.stderr)
    # for each kalshi row, find deribit snap with t <= kalshi t (no lookahead), within 120s
    out = []
    for r in kdf.itertuples(index=False):
        # nearest deribit snap at or before r.t_ms
        idx = np.searchsorted(snap_ts, r.t_ms, side='right') - 1
        if idx < 0:
            continue
        dt_ms = snap_ts[idx]
        if r.t_ms - dt_ms > 120000:  # stale > 2min
            continue
        snap = dsnaps[dt_ms]
        res = implied_cdf_prob(snap, dt_ms, r.close_dt.to_pydatetime(), r.strike)
        if res is None:
            continue
        prob, expc, tau_ratio, sig = res
        # front expiry index for basis
        idxprice = next(iter(snap.values()))['index']
        out.append({
            't_ms': r.t_ms, 'minute': r.minute, 'event': r.event, 'ticker': r.ticker,
            'strike': r.strike, 'close_dt': r.close_dt,
            'yes_bid': r.yes_bid, 'yes_ask': r.yes_ask,
            'p_opt': prob, 'exp_used': expc, 'tau_ratio': tau_ratio, 'smile_iv': sig,
            'deribit_index': idxprice,
            'tte_min': (r.close_dt.value/1e6 - r.t_ms)/60000.0,
        })
    odf = pd.DataFrame(out)
    path = f"{SCRATCH}/k_optrv_joined.parquet"
    odf.to_parquet(path)
    print(f"wrote {path}  rows={len(odf)}", file=sys.stderr)
    print(odf.head())
    return odf

if __name__ == '__main__':
    cmd = sys.argv[1] if len(sys.argv) > 1 else 'build'
    if cmd == 'build':
        main_build()

# migration-events study: stage 2 (delist cross-venue table) + stage 3 (hedged econ).
# Concatenation of the two scratchpad analysis scripts; runs both stages sequentially.
# Inputs: scratchpad mig/ caches built by research/migration_fetch.py + migration_events.py.
import json
import os

import pandas as pd

M = '/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad/mig'
dl = pd.read_csv(f'{M}/binance_delists.csv', parse_dates=['first', 'last'])
spot = pd.read_csv(f'{M}/spot_last.csv').set_index('symbol')['spot_last_month']


def norm(sym):
    s = sym.replace('USDT', '')
    for p in ('1000000', '100000', '10000', '1000', '1M'):
        if s.startswith(p) and len(s) > len(p):
            return s[len(p):]
    return s


rows = []
for _, r in dl.iterrows():
    coin = norm(r['symbol'])
    end = r['last']
    rec = dict(symbol=r['symbol'], coin=coin, binance_end=end.date(),
               b_cum7=r['cum7d_pct'], b_cum14=r['cum14d_pct'], b_cum30=r['cum30d_pct'],
               spot_last=spot.get(r['symbol'], 'none'))
    p = f'{M}/mexc_full/{coin}.json'
    if os.path.exists(p):
        d = json.load(open(p))
        h = d.get('hist') or []
        if h:
            df = pd.DataFrame(h)
            df['t'] = pd.to_datetime(df['settleTime'], unit='ms')
            df = df.sort_values('t')
            rec['mexc_survives_d'] = (df['t'].max() - end).days
            for dd in (7, 14, 30):
                w = df[(df['t'] > end - pd.Timedelta(days=dd)) & (df['t'] <= end)]
                rec[f'm_cum{dd}'] = round(100 * w['fundingRate'].sum(), 2) if len(w) > 2 else None
    q = f'{M}/hl/{coin}.json'
    if os.path.exists(q):
        d = json.load(open(q))
        h = d.get('hist') or []
        if h:
            df = pd.DataFrame(h)
            df['t'] = pd.to_datetime(df['time'], unit='ms')
            df['fr'] = pd.to_numeric(df['fundingRate'])
            rec['hl_survives_d'] = (df['t'].max() - end).days
            for dd in (7, 14):
                w = df[(df['t'] > end - pd.Timedelta(days=dd)) & (df['t'] <= end)]
                rec[f'hl_cum{dd}'] = round(100 * w['fr'].sum(), 2) if len(w) > 2 else None
    rows.append(rec)

x = pd.DataFrame(rows)
x['spread14'] = x['b_cum14'] - x['m_cum14']
x.to_csv(f'{M}/delist_xvenue.csv', index=False)
pd.set_option('display.width', 250)
hot = x[x['b_cum14'].abs() >= 3].copy()
print(hot.sort_values('b_cum14').to_string(index=False))
print('\nAll 86: b_cum14 stats:', x['b_cum14'].describe().round(2).to_dict())
print('MEXC leg present:', x['m_cum14'].notna().sum(), '/', len(x))
print('MEXC survives >7d after binance end:', (x['mexc_survives_d'] > 7).sum())
print('HL leg present:', x['hl_cum14'].notna().sum() if 'hl_cum14' in x else 0)
print('\nspread14 (B minus MEXC) where both exist, |b_cum14|>=3:')
print(hot['spread14'].describe().round(2).to_dict())
"""Hedged-structure economics per delist event.
Structure: opposite-perp + spot hedge, entered at announcement (or T-3d),
held to settlement. P&L = funding collected + premium convergence - costs.
Premium from Binance premiumIndexKlines (perp vs cross-venue spot index).
"""
import glob
import io
import zipfile

import pandas as pd

M = '/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad/mig'
BN = '/home/user/quant/data/raw/monthly/fundingRate'

KL_COLS = ['open_time', 'open', 'high', 'low', 'close', 'volume', 'close_time',
           'quote_volume', 'count', 'tb_vol', 'tb_qvol', 'ignore']

ANNOUNCE = {  # known announcement dates (UTC), else T-3d
    'OMUSDT': '2026-02-13', 'NFPUSDT': '2026-06-26', '42USDT': '2026-01-28',
}
COSTS = 0.0034  # 2x7bp perp taker + 2x10bp spot


def read_zips(pattern, hourly=False):
    dfs = []
    for f in sorted(glob.glob(pattern)):
        z = zipfile.ZipFile(f)
        raw = z.read(z.namelist()[0])
        head = raw[:200].decode(errors='ignore')
        df = pd.read_csv(io.BytesIO(raw), header=0 if head.startswith('open_time') else None)
        df.columns = KL_COLS[:len(df.columns)]
        dfs.append(df)
    if not dfs:
        return None
    df = pd.concat(dfs)
    df['t'] = pd.to_datetime(df['open_time'], unit='ms')
    for c in ('open', 'close', 'high', 'low'):
        df[c] = pd.to_numeric(df[c], errors='coerce')
    return df.sort_values('t')


def load_funding(sym):
    dfs = []
    for f in sorted(glob.glob(f'{BN}/{sym}/*.zip')):
        z = zipfile.ZipFile(f)
        df = pd.read_csv(io.BytesIO(z.read(z.namelist()[0])))
        if 'calc_time' not in df.columns:
            df.columns = ['calc_time', 'funding_interval_hours', 'last_funding_rate']
        dfs.append(df)
    df = pd.concat(dfs)
    df['t'] = pd.to_datetime(df['calc_time'], unit='ms')
    df['rate'] = pd.to_numeric(df['last_funding_rate'], errors='coerce')
    return df.dropna(subset=['rate']).sort_values('t')


dl = pd.read_csv(f'{M}/binance_delists.csv', parse_dates=['last'])
keep = ['OMUSDT', 'NFPUSDT', 'ZKJUSDT', 'COSUSDT', 'PUFFERUSDT', 'TRUUSDT', 'SXPUSDT',
        'MBOXUSDT', 'AERGOUSDT', 'RVVUSDT', 'YALAUSDT', 'A2ZUSDT', 'SKATEUSDT',
        'CHESSUSDT', 'DAMUSDT', 'HIPPOUSDT', 'NEIROETHUSDT', '42USDT', '1000WHYUSDT',
        'OMNIUSDT', 'HIGHUSDT', 'DUSDT', 'IRUSDT']
rows = []
for _, r in dl[dl.symbol.isin(keep)].iterrows():
    sym = r['symbol']
    end = r['last']
    ann = pd.Timestamp(ANNOUNCE.get(sym)) if sym in ANNOUNCE else end - pd.Timedelta(days=3)
    entry = ann + pd.Timedelta(hours=12)  # enter within hours of announcement
    fu = load_funding(sym)
    w = fu[(fu['t'] > entry) & (fu['t'] <= end)]
    cumf = w['rate'].sum()
    side = 'short_perp_long_spot' if cumf > 0 else 'long_perp_short_spot'
    pik = read_zips(f'{M}/pik/premiumIndexKlines_{sym}-1h-*.zip', hourly=True)
    prem_entry = prem_exit = prem_worst = None
    if pik is not None:
        pe = pik[pik['t'] <= entry]
        px = pik[(pik['t'] > entry) & (pik['t'] <= end)]
        if len(pe) and len(px):
            prem_entry = pe.iloc[-1]['close']
            prem_exit = px.iloc[-1]['close']
            # worst adverse premium move for the chosen side
            if cumf > 0:   # short perp: adverse = premium rising above entry
                prem_worst = (px['close'].max() - prem_entry)
            else:          # long perp: adverse = premium falling below entry
                prem_worst = (px['close'].min() - prem_entry)
    fund_pnl = abs(cumf)
    conv_pnl = None
    if prem_entry is not None:
        conv_pnl = (prem_entry - prem_exit) if cumf > 0 else (prem_exit - prem_entry)
    total = None
    if conv_pnl is not None:
        total = fund_pnl + conv_pnl - COSTS
    rows.append(dict(
        symbol=sym, end=end.date(), announce=str(ann.date()),
        ann_known=sym in ANNOUNCE, side=side,
        window_d=(end - entry).days,
        cum_funding_pct=round(100 * cumf, 2),
        prem_entry_pct=None if prem_entry is None else round(100 * prem_entry, 2),
        prem_exit_pct=None if prem_exit is None else round(100 * prem_exit, 2),
        conv_pnl_pct=None if conv_pnl is None else round(100 * conv_pnl, 2),
        worst_adverse_prem_pct=None if prem_worst is None else round(100 * prem_worst, 2),
        net_pnl_pct=None if total is None else round(100 * total, 2),
        spot_hedge='binance' if str(pd.read_csv(f"{M}/spot_last.csv").set_index('symbol')['spot_last_month'].get(sym, 'none')) >= end.strftime('%Y-%m') else 'offshore_or_none',
    ))
x = pd.DataFrame(rows).sort_values('net_pnl_pct', ascending=False)
pd.set_option('display.width', 250)
print(x.to_string(index=False))
x.to_csv(f'{M}/event_econ.csv', index=False)

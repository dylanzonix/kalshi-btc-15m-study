"""Multi-coin generalization of the KXBTC15M maker-side FLB study
(findings/kalshi-flb-maker.md) to KXETH15M / KXSOL15M / KXXRP15M / KXDOGE15M.

Same pipeline as research/kalshi_flb.py (that file is wave-6 property; the
tape download / fill model / policy sim logic is reproduced here verbatim in
spirit, single-threaded and paced >=0.30s/request because the kalshi-fine
recorder daemon shares this IP).

Sampling is ALIGNED to the BTC study's sampled 15-min windows (same close
times) so cross-series P&L in the same window can be summed directly for the
correlation/tail analysis. Where an aligned window has no settled alt market,
it is skipped; top-up windows keep n>=300 per series.

Subcommands:
  markets  - settled-market listings per series -> scratch/mc_<sym>_markets.jsonl
  sample   - print the aligned sample sizes/volumes
  tapes    - download full trade tapes for sampled markets (resumable)
  candles  - 1-min candlesticks for sampled markets (quotes for the
             quote-conditioned win rates)
  depth    - snapshot live orderbooks of the active market per series
             (loop; run during the tape download to accumulate obs)
  analyze  - fill-weighted vs quote-conditioned tables + policy sim + the
             cross-series common-window tail -> reports/flb_multicoin.csv
"""
import glob
import json
import os
import sys
import time
import urllib.request

SCRATCH = "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad"
BASE = "https://api.elections.kalshi.com/trade-api/v2"
UA = {"User-Agent": "research-recon/0.1"}
SERIES = ["KXETH15M", "KXSOL15M", "KXXRP15M", "KXDOGE15M"]
ALL5 = ["KXBTC15M"] + SERIES
BTC_MARKETS_F = os.path.join(SCRATCH, "kxbtc15m_markets.jsonl")
BTC_TAPE_DIR = os.path.join(SCRATCH, "tapes")
_last = [0.0]


def get(url, timeout=25, tries=6):
    # polite pacing: >=0.30s between requests, extra backoff on 429
    for a in range(tries):
        dt = time.time() - _last[0]
        if dt < 0.30:
            time.sleep(0.30 - dt)
        _last[0] = time.time()
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(3.0 + 3 * a)
                continue
            if a == tries - 1:
                raise
            time.sleep(1.0 + a)
        except Exception:
            if a == tries - 1:
                raise
            time.sleep(1.0 + a)


def mfile(sym):
    return os.path.join(SCRATCH, f"mc_{sym.lower()}_markets.jsonl")


def dl_markets():
    for sym in SERIES:
        out, cursor, n = [], "", 0
        while True:
            url = f"{BASE}/markets?series_ticker={sym}&status=settled&limit=1000"
            if cursor:
                url += f"&cursor={cursor}"
            d = get(url)
            ms = d.get("markets", [])
            out.extend(ms)
            n += len(ms)
            cursor = d.get("cursor")
            if not cursor or not ms:
                break
        out.sort(key=lambda m: m["close_time"])
        with open(mfile(sym), "w") as f:
            for m in out:
                f.write(json.dumps(m) + "\n")
        print(f"{sym}: {n} settled markets, "
              f"{out[0]['close_time']} .. {out[-1]['close_time']}", flush=True)


def load_markets(sym):
    fp = BTC_MARKETS_F if sym == "KXBTC15M" else mfile(sym)
    ms = [json.loads(l) for l in open(fp)]
    ms.sort(key=lambda m: m["close_time"])
    return ms


def btc_sample_closetimes():
    """Close times of the BTC study's actually-downloaded tape sample."""
    done = set(x.strip() for x in open(os.path.join(BTC_TAPE_DIR, "done.txt")))
    ms = load_markets("KXBTC15M")
    return sorted(m["close_time"] for m in ms if m["ticker"] in done)


def make_sample(sym):
    """Aligned: every 2nd BTC-sample close time (~476 windows), intersected
    with this series' settled markets; topped up with an independent stride
    over the remaining settled markets if <320."""
    cts = set(btc_sample_closetimes()[::2])
    ms = [m for m in load_markets(sym) if m["result"] in ("yes", "no")]
    sel = [m for m in ms if m["close_time"] in cts]
    if len(sel) < 320:
        rest = [m for m in ms if m["close_time"] not in cts]
        need = 320 - len(sel)
        stride = max(1, len(rest) // max(1, need))
        sel += rest[::stride][:need]
    sel.sort(key=lambda m: m["close_time"])
    return sel


def fetch_tape(tk):
    rows, cursor = [], ""
    while True:
        url = f"{BASE}/markets/trades?ticker={tk}&limit=1000"
        if cursor:
            url += f"&cursor={cursor}"
        d = get(url)
        ts = d.get("trades", [])
        for t in ts:
            yp = int(round(float(t["yes_price_dollars"]) * 1000))
            rows.append((t["created_time"], yp, float(t["count_fp"]),
                         1 if t["taker_side"] == "yes" else 0))
        cursor = d.get("cursor")
        if not cursor or not ts:
            break
    return rows


def tape_dir(sym):
    d = os.path.join(SCRATCH, f"mc_tapes_{sym.lower()}")
    os.makedirs(d, exist_ok=True)
    return d


def dl_tapes():
    import pandas as pd
    for sym in SERIES:
        td = tape_dir(sym)
        donef = os.path.join(td, "done.txt")
        done = set(x.strip() for x in open(donef)) if os.path.exists(donef) else set()
        sel = [m for m in make_sample(sym) if m["ticker"] not in done]
        print(f"{sym}: {len(sel)} markets to fetch (done={len(done)})", flush=True)
        buf, buf_tk = [], []
        part = max([int(os.path.basename(f)[5:9]) for f in
                    glob.glob(os.path.join(td, "part_*.parquet"))], default=-1) + 1

        def flush():
            nonlocal part
            if not buf:
                return
            df = pd.DataFrame(buf, columns=["ticker", "created_time", "yp_dc",
                                            "count", "taker_yes"])
            df.to_parquet(os.path.join(td, f"part_{part:04d}.parquet"), index=False)
            with open(donef, "a") as f:
                for tk in buf_tk:
                    f.write(tk + "\n")
            part += 1
            buf.clear()
            buf_tk.clear()

        t0, ndone = time.time(), 0
        for m in sel:
            rows = fetch_tape(m["ticker"])
            buf.extend((m["ticker"],) + r for r in rows)
            buf_tk.append(m["ticker"])
            if len(buf_tk) >= 40:
                flush()
            ndone += 1
            if ndone % 25 == 0:
                el = time.time() - t0
                print(f"  {sym} {ndone}/{len(sel)} {el:.0f}s "
                      f"eta {el/ndone*(len(sel)-ndone):.0f}s", flush=True)
        flush()
        print(f"{sym} tapes DONE", flush=True)


def dl_candles():
    """1-min candles (yes_bid/yes_ask close) for each sampled market."""
    import pandas as pd
    from datetime import datetime, timezone
    for sym in SERIES:
        out_f = os.path.join(SCRATCH, f"mc_{sym.lower()}_candles.parquet")
        done_f = os.path.join(SCRATCH, f"mc_{sym.lower()}_candles_done.txt")
        done = set(x.strip() for x in open(done_f)) if os.path.exists(done_f) else set()
        rows = []
        sel = [m for m in make_sample(sym) if m["ticker"] not in done]
        print(f"{sym}: candles for {len(sel)} markets (done={len(done)})", flush=True)
        for i, m in enumerate(sel):
            tk = m["ticker"]
            ets = int(datetime.fromisoformat(
                m["close_time"].replace("Z", "+00:00")).timestamp())
            sts = ets - 16 * 60
            d = get(f"{BASE}/series/{sym}/markets/{tk}/candlesticks"
                    f"?start_ts={sts}&end_ts={ets}&period_interval=1")
            for c in d.get("candlesticks", []):
                yb = c.get("yes_bid", {}) or {}
                ya = c.get("yes_ask", {}) or {}
                rows.append((tk, c["end_period_ts"],
                             yb.get("close_dollars"), ya.get("close_dollars")))
            with open(done_f, "a") as f:
                f.write(tk + "\n")
            if (i + 1) % 50 == 0:
                print(f"  {sym} candles {i+1}/{len(sel)}", flush=True)
        if rows:
            new = pd.DataFrame(rows, columns=["ticker", "end_ts", "yes_bid",
                                              "yes_ask"])
            if os.path.exists(out_f):
                new = pd.concat([pd.read_parquet(out_f), new], ignore_index=True)
            new.to_parquet(out_f, index=False)
        print(f"{sym} candles DONE", flush=True)


def depth_loop(minutes=60):
    """Snapshot the active (soonest-close, open) market's orderbook for each
    series every ~75s; append levels to scratch/mc_depth.csv."""
    import csv
    out_f = os.path.join(SCRATCH, "mc_depth.csv")
    new = not os.path.exists(out_f)
    f = open(out_f, "a", newline="")
    w = csv.writer(f)
    if new:
        w.writerow(["snap_ts", "series", "ticker", "side", "p_c", "sz"])
    t_end = time.time() + minutes * 60
    while time.time() < t_end:
        for sym in ALL5:
            try:
                d = get(f"{BASE}/markets?series_ticker={sym}&status=open&limit=10")
                ms = sorted(d.get("markets", []), key=lambda m: m["close_time"])
                if not ms:
                    continue
                tk = ms[0]["ticker"]
                ob = get(f"{BASE}/markets/{tk}/orderbook")["orderbook_fp"]
                now = int(time.time())
                for side in ("yes", "no"):
                    for lv in (ob.get(f"{side}_dollars") or []):
                        # levels are BIDS for that side (price in dollars);
                        # a bid for NO at c is an ASK for YES at 1-c and
                        # vice versa. Store price in cents (float, deci-cent
                        # resolution preserved).
                        p_c, qty = float(lv[0]) * 100, float(lv[1])
                        w.writerow([now, sym, tk, side, round(p_c, 1), qty])
                f.flush()
            except Exception as e:
                print(f"depth err {sym}: {e}", flush=True)
        time.sleep(45)
    f.close()


# ---------------- analysis (mirrors kalshi_flb.py) ----------------

def load_tape_df(sym):
    import pandas as pd
    td = BTC_TAPE_DIR if sym == "KXBTC15M" else tape_dir(sym)
    parts = sorted(glob.glob(os.path.join(td, "part_*.parquet")))
    df = pd.concat([pd.read_parquet(p) for p in parts], ignore_index=True)
    mk = pd.DataFrame(load_markets(sym))
    mk = mk[mk.result.isin(["yes", "no"])]
    epoch = pd.Timestamp(0, tz="UTC")
    mk["close_ts"] = (pd.to_datetime(mk.close_time, utc=True) - epoch) \
        .dt.total_seconds()
    df = df.merge(mk[["ticker", "close_ts", "result"]], on="ticker", how="inner")
    df["t"] = (pd.to_datetime(df.created_time, format="mixed", utc=True)
               - epoch).dt.total_seconds()
    df["tau"] = (df.close_ts - df.t) / 60.0
    df["yes_won"] = (df.result == "yes").astype(int)
    return df


def depth_by_level(sym):
    """Median displayed contracts resting at each cent level 3-20c on the
    ASK side of each outcome. Kalshi book lists BIDS per side; an ask on side
    s at p is a bid on the other side at 100-p."""
    import pandas as pd
    fp = os.path.join(SCRATCH, "mc_depth.csv")
    if not os.path.exists(fp):
        return {}
    d = pd.read_csv(fp)
    d = d[d.series == sym]
    if not len(d):
        return {}
    # ask level on side s at integer cent p <=> bid on the OTHER side at
    # 100-p (1c ticks in the 80-97c zone; exact match). Pool both outcomes.
    d["ask_p"] = (100.0 - d.p_c).round(1)
    d = d[d.ask_p.isin([float(x) for x in range(3, 21)])]
    g = d.groupby(["snap_ts", "ticker", "side", "ask_p"]).sz.sum().reset_index()
    # missing level in a snapshot = 0 resting: reindex over all snapshots
    snaps = g.groupby(["snap_ts", "ticker", "side"]).size().reset_index()[
        ["snap_ts", "ticker", "side"]]
    out = {}
    for p in range(3, 21):
        sub = g[g.ask_p == float(p)].merge(snaps, how="right",
                                           on=["snap_ts", "ticker", "side"])
        out[p] = float(sub.sz.fillna(0.0).median())
    return out


def sim_one(sym, S_LIST, TAU_STOPS, dpth, default_D):
    import numpy as np
    import pandas as pd
    df = load_tape_df(sym)
    df = df[df.tau > 0].copy()
    LEVELS = list(range(3, 21))
    out = []
    for tk, g in df.groupby("ticker"):
        g = g.sort_values("t")
        yes_won = g.yes_won.iloc[0]
        tau = g.tau.values
        yp = g.yp_dc.values
        cnt = g["count"].values
        tky = g.taker_yes.values == 1
        idx = np.arange(len(g))
        for s, win in (("yes", yes_won), ("no", 1 - yes_won)):
            q_all = yp if s == "yes" else 1000 - yp
            bought = tky if s == "yes" else ~tky
            for p in LEVELS:
                below = q_all < 10 * (p - 1)
                if not below.any():
                    continue
                i0 = below.argmax()
                m = (idx > i0) & bought & (q_all >= 10 * p) & (q_all <= 10 * p + 9)
                above = (idx > i0) & (q_all >= 10 * (p + 1))
                if not m.any() and not above.any():
                    continue
                D = dpth.get(p, default_D)
                for tau_stop in TAU_STOPS:
                    mm = m & (tau > tau_stop)
                    tot = cnt[mm].sum()
                    crossed = bool((above & (tau > tau_stop)).any())
                    if tot <= 0 and not crossed:
                        continue
                    for S in S_LIST:
                        if crossed:
                            fills = {"opt": S, "prorata": S, "pess": S}
                        else:
                            fills = {
                                "opt": min(S, tot),
                                "prorata": min(S, tot * S / (S + D)),
                                "pess": min(S, max(0.0, tot - D)),
                            }
                        for var, fq in fills.items():
                            if fq <= 0:
                                continue
                            out.append((tk, s, p, tau_stop, S, var, fq,
                                        fq * (p - 100 * win), win))
    sim = pd.DataFrame(out, columns=["ticker", "side", "p", "tau_stop", "S",
                                     "var", "filled", "pnl_c", "win"])
    return sim, df


BANDS = ([0, 2, 4.5, 9.5, 15.01], ["0-2m", "2-4m", "5-9m", "10-15m"])


def market_vol(sym):
    import pandas as pd
    ms = [m for m in load_markets(sym) if m["result"] in ("yes", "no")]
    t = pd.DataFrame([(m["ticker"], m["close_time"],
                       float(m.get("volume_fp") or m.get("volume") or 0))
                      for m in ms], columns=["ticker", "close_time", "vol"])
    return t


def quote_cond(sym):
    """Quote-conditioned win rates from 1-min candles: one obs per
    market x side x cent-level x band where the side's ask closed at that
    level. Returns df rows."""
    import numpy as np
    import pandas as pd
    fp = os.path.join(SCRATCH, f"mc_{sym.lower()}_candles.parquet")
    if not os.path.exists(fp):
        return pd.DataFrame()
    c = pd.read_parquet(fp).dropna(subset=["yes_bid", "yes_ask"])
    mk = market_vol(sym)
    res = {m["ticker"]: m["result"] for m in load_markets(sym)}
    epoch = pd.Timestamp(0, tz="UTC")
    mk["close_ts"] = (pd.to_datetime(mk.close_time, utc=True)
                      - epoch).dt.total_seconds()
    c = c.merge(mk[["ticker", "close_ts"]], on="ticker", how="inner")
    c["tau"] = (c.close_ts - c.end_ts) / 60.0
    c = c[(c.tau >= 0) & (c.tau <= 15)]
    c["yes_won"] = c.ticker.map(res).eq("yes").astype(int)
    # candle prices are dollars (strings sometimes)
    ya = c.yes_ask.astype(float)
    yb = c.yes_bid.astype(float)
    ya = np.where(ya > 1.5, ya, ya * 100)   # cents either way
    yb = np.where(yb > 1.5, yb, yb * 100)
    rows = []
    for side in ("yes", "no"):
        ask = ya if side == "yes" else 100 - yb   # ask on NO = 100 - yes_bid
        w = c.yes_won if side == "yes" else 1 - c.yes_won
        sub = pd.DataFrame({"ticker": c.ticker, "tau": c.tau,
                            "p_c": np.round(ask).astype(int), "win": w})
        sub = sub[(sub.p_c >= 3) & (sub.p_c <= 20)]
        sub["band"] = pd.cut(sub.tau, BANDS[0], labels=BANDS[1])
        sub = sub.drop_duplicates(["ticker", "p_c", "band"])
        sub["side"] = side
        rows.append(sub)
    return pd.concat(rows, ignore_index=True)


def analyze():
    import numpy as np
    import pandas as pd
    pd.set_option("display.width", 240)
    out_rows = []

    depth = {sym: depth_by_level(sym) for sym in ALL5}
    # BTC: use the FLB study's recorder2-based depth instead of today's snaps
    dl = os.path.join(SCRATCH, "depth_levels.csv")
    if os.path.exists(dl):
        dd = pd.read_csv(dl)
        depth["KXBTC15M"] = dd.groupby("p_c").sz.median().to_dict()
    for sym in ALL5:
        for p, v in sorted(depth[sym].items()):
            out_rows.append(dict(section="depth", series=sym, p=p, value=v))
        d1117 = [depth[sym].get(p) for p in range(11, 18)
                 if depth[sym].get(p) is not None]
        print(f"{sym} depth 11-17c median-of-medians "
              f"{np.median(d1117) if d1117 else float('nan'):.0f}")

    per_mkt_ladder = {}     # sym -> Series close_time -> pnl (tau4 prorata S250)
    for sym in ALL5:
        mkvol = market_vol(sym)
        d1117 = [depth[sym].get(p) for p in range(11, 18)
                 if depth[sym].get(p) is not None]
        D_med = float(np.median(d1117)) if d1117 else 1750.0

        # ---------- tape stats + fill-weighted EV ----------
        df = load_tape_df(sym)
        df = df[df.tau > 0]
        nmkt = df.ticker.nunique()
        sampvol = mkvol[mkvol.ticker.isin(df.ticker.unique())]
        print(f"\n===== {sym}: {len(df)} trades, {nmkt} markets, median "
              f"sampled mkt volume {sampvol.vol.median():,.0f} cts =====")
        tapesum = df.groupby("ticker")["count"].sum()
        ratio = (tapesum / mkvol.set_index("ticker").vol).dropna()
        out_rows.append(dict(section="sample", series=sym, n_mkts=nmkt,
                             n_trades=len(df),
                             med_vol=sampvol.vol.median(),
                             mean_vol=sampvol.vol.mean(),
                             tape_vol_ratio_med=ratio.median(),
                             tape_vol_ratio_min=ratio.min(),
                             tape_vol_ratio_max=ratio.max()))
        print(f"  tape/volume ratio: med={ratio.median():.4f} "
              f"[{ratio.min():.4f},{ratio.max():.4f}]")
        d2 = df.copy()
        d2["q_dc"] = np.where(d2.taker_yes == 1, d2.yp_dc, 1000 - d2.yp_dc)
        d2["win"] = np.where(d2.taker_yes == 1, d2.yes_won, 1 - d2.yes_won)
        ls = d2[(d2.q_dc >= 25) & (d2.q_dc <= 205)].copy()
        ls["p_c"] = (ls.q_dc / 10).round().astype(int)
        ls["band"] = pd.cut(ls.tau, BANDS[0], labels=BANDS[1])
        qc = quote_cond(sym) if sym != "KXBTC15M" else pd.DataFrame()
        sub17 = ls[(ls.p_c >= 11) & (ls.p_c <= 17)]
        for band, sb in sub17.groupby("band", observed=True):
            w = sb["count"].sum()
            if w <= 0:
                continue
            ev = np.average(sb.q_dc / 10 - 100 * sb.win, weights=sb["count"])
            wf = np.average(sb.win, weights=sb["count"])
            qm = np.average(sb.q_dc / 10, weights=sb["count"])
            pm = sb.groupby("ticker").apply(
                lambda g: (g["count"] * (g.q_dc / 10 - 100 * g.win)).sum()
                / g["count"].sum(), include_groups=False)
            t = pm.mean() / (pm.std() / np.sqrt(len(pm))) \
                if len(pm) > 2 and pm.std() > 0 else np.nan
            wq = np.nan
            if len(qc):
                qs = qc[(qc.band == band) & (qc.p_c >= 11) & (qc.p_c <= 17)]
                wq = qs.win.mean() if len(qs) else np.nan
            out_rows.append(dict(section="fill_vs_quote", series=sym,
                                 band=str(band), contracts=w, q_mean=qm,
                                 win_quoted=wq, win_filled=wf, ev_maker_c=ev,
                                 t_clus=t, n_mkts=sb.ticker.nunique()))
            print(f"  {band}: cts={w:,.0f} q={qm:.1f} win_q={wq:.3f} "
                  f"win_f={wf:.3f} ev={ev:+.2f}c t={t:.2f}")
        # pooled harvest window 11-17c tau 4-15
        hw = sub17[sub17.tau > 4]
        if len(hw):
            w = hw["count"].sum()
            ev = np.average(hw.q_dc / 10 - 100 * hw.win, weights=hw["count"])
            pm = hw.groupby("ticker").apply(
                lambda g: (g["count"] * (g.q_dc / 10 - 100 * g.win)).sum()
                / g["count"].sum(), include_groups=False)
            t = pm.mean() / (pm.std() / np.sqrt(len(pm)))
            out_rows.append(dict(section="pooled_4_15", series=sym,
                                 contracts=w, ev_maker_c=ev, t_clus=t,
                                 n_mkts=len(pm)))
            print(f"  pooled 11-17c tau4-15: {ev:+.2f}c/ct on {w:,.0f} cts "
                  f"t_clus={t:.2f} n={len(pm)}")

        # ---------- policy sim ----------
        if sym == "KXBTC15M":
            sim = pd.read_parquet(os.path.join(SCRATCH, "sim_fills.parquet"))
            all_tk = pd.Series([m["ticker"] for m in load_markets(sym)
                                if m["result"] in ("yes", "no")])
            done = set(x.strip() for x in
                       open(os.path.join(BTC_TAPE_DIR, "done.txt")))
            uni = [t for t in all_tk if t in done]
        else:
            sim, dfull = sim_one(sym, [25, 50, 100, 250, 1000], [0, 2, 4, 6],
                                 depth[sym], D_med)
            sim.to_parquet(os.path.join(
                SCRATCH, f"mc_sim_{sym.lower()}.parquet"), index=False)
            uni = dfull.ticker.unique()

        lad = sim[(sim.p >= 11) & (sim.p <= 17)]
        for (tau_stop, S, var), sb in lad.groupby(["tau_stop", "S", "var"]):
            per = sb.groupby("ticker").pnl_c.sum().reindex(uni).fillna(0.0)
            t = per.mean() / (per.std() / np.sqrt(len(per))) \
                if per.std() > 0 else np.nan
            out_rows.append(dict(
                section="policy_sim", series=sym, tau_stop=tau_stop, S=S,
                var=var, mkts=len(per), contracts=sb.filled.sum(),
                ev_per_ct=sb.pnl_c.sum() / sb.filled.sum(),
                pnl_per_mkt_usd=per.mean() / 100, t_mkt=t,
                usd_per_month=per.mean() / 100 * 96 * 30,
                worst_mkt_usd=per.min() / 100))
            if tau_stop == 4 and S == 250 and var == "prorata":
                ct_map = market_vol(sym).set_index("ticker").close_time
                s2 = per.copy()
                s2.index = s2.index.map(ct_map)
                per_mkt_ladder[sym] = s2 / 100.0    # USD
        ps = [r for r in out_rows if r.get("section") == "policy_sim"
              and r["series"] == sym and r["var"] == "prorata"
              and r["tau_stop"] == 4]
        for r in ps:
            print(f"  sim tau4 prorata S={r['S']}: ev={r['ev_per_ct']:+.2f}c "
                  f"${r['pnl_per_mkt_usd']:+.1f}/mkt t={r['t_mkt']:.2f} "
                  f"${r['usd_per_month']:+,.0f}/mo")

    # ---------- cross-series common-window tail ----------
    pw = pd.DataFrame(per_mkt_ladder)
    common = pw.dropna()
    print(f"\ncommon windows (all 5 series): {len(common)}")
    combined = common.sum(axis=1)
    corr = common.corr()
    print(corr.round(3).to_string())
    worst = combined.sort_values().head(10)
    print("worst combined windows (S=250, tau4, prorata, USD):")
    print(worst.to_string())
    for ct, v in worst.items():
        out_rows.append(dict(section="worst_common_window", close_time=ct,
                             combined_usd=v,
                             **{s: common.loc[ct, s] for s in common.columns}))
    for a in corr.columns:
        for b in corr.columns:
            if a < b:
                out_rows.append(dict(section="pnl_corr", series=a, series2=b,
                                     value=corr.loc[a, b]))
    out_rows.append(dict(section="combined_stats",
                         n_common=len(common),
                         mean_usd=combined.mean(), std_usd=combined.std(),
                         worst_usd=combined.min(),
                         p_loss_gt_250=float((combined < -250).mean())))
    res = pd.DataFrame(out_rows)
    res.to_csv("reports/flb_multicoin.csv", index=False)
    print("\nwrote reports/flb_multicoin.csv", len(res), "rows")
    return res


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "markets":
        dl_markets()
    elif cmd == "sample":
        for sym in SERIES:
            s = make_sample(sym)
            import statistics
            vols = [m.get("volume", 0) for m in s]
            print(sym, len(s), "median vol", statistics.median(vols),
                  s[0]["close_time"], s[-1]["close_time"])
    elif cmd == "tapes":
        dl_tapes()
    elif cmd == "candles":
        dl_candles()
    elif cmd == "depth":
        depth_loop(int(sys.argv[2]) if len(sys.argv) > 2 else 60)
    elif cmd == "analyze":
        analyze()
    else:
        print(__doc__)

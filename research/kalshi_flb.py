"""Kalshi KXBTC15M maker-side favorite-longshot harvest (hypothesis 18).

Follow-up to research/kalshi_backtest.py (taker side DEAD) and the Polymarket
up/down study (taker FLB DEAD, maker untested). This study:
  1. Quantifies longshot overpricing: realized win rate vs quoted price at
     3-20c by time-to-expiry band (candle cache from wave 2, all-market results).
  2. Verifies the maker fee (0 on KXBTC15M: API series fee_type "quadratic",
     vs the explicit "quadratic_with_maker_fees" type on exactly 2 other series).
  3. Models maker fills honestly from the FULL TRADE TAPE (/markets/trades):
     a resting ask at p fills when a taker buys that side at p, after the
     side has demonstrably traded below p (order would actually rest); and
     if the side's price ever CROSSES ABOVE p while the order rests, the
     full size fills regardless of queue position (the remainder becomes
     marketable) - this is the adverse path and modeling it is what kills
     the naive version of this strategy.
     Queue cases (non-crossing fills only): optimistic (front of queue),
     pro-rata vs displayed depth D from live orderbook snapshots in
     data/recorder2, pessimistic (last in queue behind D).
  4. Adverse selection: fill-weighted win rate vs quote-conditioned win rate.

Subcommands:
  tapes    - stratified sample >=800 markets w/ tape (June 17+), download full
             trade tapes -> scratch/tapes/part_*.parquet (resumable)
  depth    - displayed-depth-at-level distribution from recorder2 ob snapshots
  analyze  - build tables, backtest maker policy -> reports/kalshi_flb.csv

Tape retention note: /markets/trades returns ZERO trades for markets that
closed before 2026-06-17T00:00Z (first 96 of 6,457 markets); verified by
binary search + spot checks. Everything later has a full tape.
"""
import json
import os
import sys
import time
import threading
import urllib.request

SCRATCH = "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad"
BASE = "https://api.elections.kalshi.com/trade-api/v2"
UA = {"User-Agent": "research-recon/0.1"}
MARKETS_F = os.path.join(SCRATCH, "kxbtc15m_markets.jsonl")   # wave-2 cache
CANDLES_F = os.path.join(SCRATCH, "kxbtc15m_candles.jsonl")   # wave-2 cache
TAPE_DIR = os.path.join(SCRATCH, "tapes")
DONE_F = os.path.join(TAPE_DIR, "done.txt")

_tls = threading.local()


def get(url, timeout=25, tries=5):
    for a in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(2.0 + 2 * a)
                continue
            if a == tries - 1:
                raise
            time.sleep(1.0 + a)
        except Exception:
            if a == tries - 1:
                raise
            time.sleep(1.0 + a)


def load_markets():
    ms = [json.loads(l) for l in open(MARKETS_F)]
    ms.sort(key=lambda m: m["close_time"])
    return ms


def sample_tickers():
    """Stratified sample: markets with tape retention (close >= Jun 17) AND
    wave-2 candles, every 4th by close time, topped up to >=820 with a fixed
    stride offset. No outcome/volume-based selection."""
    ms = load_markets()
    cand = set()
    with open(CANDLES_F) as f:
        for line in f:
            # ticker is the first key; avoid full 25MB json parse per line
            i = line.index('"ticker": "') + len('"ticker": "')
            cand.add(line[i:line.index('"', i)])
    elig = [m for m in ms if m["close_time"] >= "2026-06-17T00:15:00Z"
            and m["ticker"] in cand and m["result"] in ("yes", "no")]
    sel = elig[::4]
    extra = [m for k, m in enumerate(elig) if k % 4 == 2 and k % 20 == 2]
    sel = sel + extra
    seen, out = set(), []
    for m in sel:
        if m["ticker"] not in seen:
            seen.add(m["ticker"])
            out.append(m)
    out.sort(key=lambda m: m["close_time"])
    return out


def fetch_tape(tk):
    rows, cursor = [], ""
    while True:
        url = f"{BASE}/markets/trades?ticker={tk}&limit=1000"
        if cursor:
            url += f"&cursor={cursor}"
        d = get(url)
        ts = d.get("trades", [])
        for t in ts:
            # price in deci-cents (int), count in contracts (float), side
            yp = int(round(float(t["yes_price_dollars"]) * 1000))
            rows.append((t["created_time"], yp, float(t["count_fp"]),
                         1 if t["taker_side"] == "yes" else 0))
        cursor = d.get("cursor")
        if not cursor or not ts:
            break
    return rows


def dl_tapes():
    import concurrent.futures as cf
    import pandas as pd
    os.makedirs(TAPE_DIR, exist_ok=True)
    done = set()
    if os.path.exists(DONE_F):
        done = set(x.strip() for x in open(DONE_F))
    sel = [m for m in sample_tickers() if m["ticker"] not in done]
    print(f"sample={len(sel)} remaining (done={len(done)})", flush=True)
    lock = threading.Lock()
    buf, buf_tickers, part = [], [], [0]
    # find next part number
    existing = [f for f in os.listdir(TAPE_DIR) if f.startswith("part_")]
    part[0] = max([int(f[5:9]) for f in existing], default=-1) + 1

    def flush():
        if not buf:
            return
        df = pd.DataFrame(buf, columns=["ticker", "created_time", "yp_dc",
                                        "count", "taker_yes"])
        p = os.path.join(TAPE_DIR, f"part_{part[0]:04d}.parquet")
        df.to_parquet(p, index=False)
        with open(DONE_F, "a") as f:
            for tk in buf_tickers:
                f.write(tk + "\n")
        print(f"flushed {p} rows={len(df)} markets={len(buf_tickers)}",
              flush=True)
        part[0] += 1
        buf.clear()
        buf_tickers.clear()

    def work(m):
        tk = m["ticker"]
        rows = fetch_tape(tk)
        with lock:
            for r in rows:
                buf.append((tk,) + r)
            buf_tickers.append(tk)
            if len(buf_tickers) >= 40:
                flush()
        return tk, len(rows)

    t0 = time.time()
    ndone = 0
    with cf.ThreadPoolExecutor(max_workers=8) as ex:
        for tk, n in ex.map(work, sel):
            ndone += 1
            if ndone % 20 == 0:
                el = time.time() - t0
                print(f"{ndone}/{len(sel)} markets, {el:.0f}s, "
                      f"eta {el / ndone * (len(sel) - ndone):.0f}s", flush=True)
    with lock:
        flush()
    print("DONE tapes", flush=True)


def load_tape_df():
    import pandas as pd
    import glob
    parts = sorted(glob.glob(os.path.join(TAPE_DIR, "part_*.parquet")))
    df = pd.concat([pd.read_parquet(p) for p in parts], ignore_index=True)
    mk = pd.DataFrame(load_markets())
    mk = mk[mk.result.isin(["yes", "no"])]
    epoch = pd.Timestamp(0, tz="UTC")
    mk["close_ts"] = (pd.to_datetime(mk.close_time, utc=True) - epoch) \
        .dt.total_seconds()
    df = df.merge(mk[["ticker", "close_ts", "result"]], on="ticker", how="inner")
    df["t"] = (pd.to_datetime(df.created_time, format="mixed", utc=True)
               - epoch).dt.total_seconds()
    df["tau"] = (df.close_ts - df.t) / 60.0  # minutes to expiry
    df["yes_won"] = (df.result == "yes").astype(int)
    return df


def analyze():
    import pandas as pd
    import numpy as np
    pd.set_option("display.width", 200)
    df = load_tape_df()
    nmkt = df.ticker.nunique()
    print(f"tape: {len(df)} trades, {nmkt} markets")
    df = df[df.tau > 0]

    # long format: taker bought side s at price q_dc (deci-cents)
    df["side"] = np.where(df.taker_yes == 1, "yes", "no")
    df["q_dc"] = np.where(df.taker_yes == 1, df.yp_dc, 1000 - df.yp_dc)
    df["win"] = np.where(df.side == "yes", df.yes_won, 1 - df.yes_won)

    ls = df[(df.q_dc >= 25) & (df.q_dc <= 205)].copy()  # longshot lifts
    ls["p_c"] = (ls.q_dc / 10).round().astype(int)
    ls["band"] = pd.cut(ls.tau, [0, 2, 4.5, 9.5, 15.01],
                        labels=["0-2m", "2-4m", "5-9m", "10-15m"])

    # ---- Q3: fill-weighted win rate (maker sells into these lifts) ----
    def wavg(g):
        w = g["count"].sum()
        return pd.Series({
            "contracts": w,
            "n_trades": len(g),
            "n_mkts": g.ticker.nunique(),
            "win_fw": np.average(g.win, weights=g["count"]),
            "q_mean": np.average(g.q_dc / 10, weights=g["count"]),
        })
    fw = ls.groupby(["band", "p_c"], observed=True) \
           .apply(wavg, include_groups=False).reset_index()
    fw["ev_maker_c"] = fw.q_mean - 100 * fw.win_fw
    # market-clustered t: per-market maker P&L per contract
    def clus_t(sub):
        pm = sub.groupby("ticker").apply(
            lambda g: pd.Series({
                "pnl": (g["count"] * (g.q_dc / 10 - 100 * g.win)).sum(),
                "ct": g["count"].sum()}), include_groups=False)
        x = pm.pnl / pm.ct
        return pd.Series({"t_clus": x.mean() / (x.std() / np.sqrt(len(x)))
                          if len(x) > 2 and x.std() > 0 else np.nan,
                          "n_mkts": len(x)})
    print("\n=== fill-weighted maker EV by price x band (tape) ===")
    print(fw.to_string(index=False))
    fw.to_csv(os.path.join(SCRATCH, "fw_ev.csv"), index=False)

    # pooled 11-20c by band, clustered t
    print("\n=== pooled 11-20c maker EV by band (market-clustered) ===")
    for band, sub in ls[(ls.p_c >= 11) & (ls.p_c <= 20)].groupby("band",
                                                                 observed=True):
        w = sub["count"].sum()
        ev = np.average(sub.q_dc / 10 - 100 * sub.win, weights=sub["count"])
        ct = clus_t(sub)
        print(f"{band}: contracts={w:.0f} ev={ev:+.2f}c/ct "
              f"t_clus={ct.t_clus:.2f} mkts={ct.n_mkts:.0f}")

    return df, ls


def simulate():
    """Maker policy: for each market and side, rest an ask selling side s at
    price p (cents). Order is placed ("activated") only after the market
    demonstrably trades s below p-1c (so a sell-limit at p actually RESTS
    instead of crossing). Fills: subsequent tape prints where a taker BUYS s
    within the cent bucket [p, p+0.9] (our exact-p ask has price priority over
    the rest of the bucket), until tau < tau_stop or cap S reached.
    Fill variants:
      opt      first-in-queue: filled = min(S, bucket prints)
      prorata  share vs displayed depth D: filled = min(S, prints*S/(S+D))
      pess     last-in-queue: filled = min(S, max(0, prints - D))
    D = median displayed depth per cent level from data/recorder2 orderbook
    snapshots (7 markets, ~3h — stated in findings). Maker fee = 0 (verified).
    P&L cents/contract = p - 100*win(s)."""
    import pandas as pd
    import numpy as np
    df = load_tape_df()
    df = df[df.tau > 0].copy()
    df["side"] = np.where(df.taker_yes == 1, "yes", "no")

    # depth per cent level (median across recorder2 snapshots), fallback 1750
    dpth = {}
    dl = os.path.join(SCRATCH, "depth_levels.csv")
    if os.path.exists(dl):
        dd = pd.read_csv(dl)
        dpth = dd.groupby("p_c").sz.median().to_dict()

    S_LIST = [250, 1000, 2500]
    TAU_STOPS = [0, 2, 4, 6]
    LEVELS = list(range(3, 21))
    out = []
    ladder = {}   # (tau_stop, S, var) -> per-market pnl for p in 11..17
    mgroups = df.groupby("ticker")
    for tk, g in mgroups:
        g = g.sort_values("t")
        yes_won = g.yes_won.iloc[0]
        t_arr = g.t.values
        tau = g.tau.values
        yp = g.yp_dc.values
        cnt = g["count"].values
        tky = g.taker_yes.values == 1
        for s, win in (("yes", yes_won), ("no", 1 - yes_won)):
            q_all = yp if s == "yes" else 1000 - yp     # side-s price of EVERY print
            bought = tky if s == "yes" else ~tky
            for p in LEVELS:
                below = q_all < 10 * (p - 1)
                if not below.any():
                    continue
                i0 = below.argmax()          # activation index
                m = (np.arange(len(g)) > i0) & bought & \
                    (q_all >= 10 * p) & (q_all <= 10 * p + 9)
                if not m.any():
                    continue
                D = dpth.get(p, 1750.0)
                # crossing: price of side s trades ABOVE our level after
                # activation -> the unfilled remainder of a resting sell-limit
                # at p becomes marketable and executes in full (at >= p; we
                # book it AT p, conservative). Queue position is irrelevant
                # on a cross-through.
                above = (np.arange(len(g)) > i0) & (q_all >= 10 * (p + 1))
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
                        for var, f in fills.items():
                            if f <= 0:
                                continue
                            pnl = f * (p - 100 * win)
                            out.append((tk, s, p, tau_stop, S, var, f, pnl,
                                        win))
                            if 11 <= p <= 17:
                                k = (tau_stop, S, var)
                                ladder.setdefault(k, {}).setdefault(tk, 0.0)
                                ladder[k][tk] += pnl
    sim = pd.DataFrame(out, columns=["ticker", "side", "p", "tau_stop", "S",
                                     "var", "filled", "pnl_c", "win"])
    sim.to_parquet(os.path.join(SCRATCH, "sim_fills.parquet"), index=False)
    n_mkt = df.ticker.nunique()
    print(f"simulated {n_mkt} markets")

    def agg(sub, n_sampled):
        per_mkt = sub.groupby("ticker").pnl_c.sum()
        full = per_mkt.reindex(df.ticker.unique()).fillna(0.0)
        t = full.mean() / (full.std() / np.sqrt(len(full))) \
            if full.std() > 0 else np.nan
        return dict(
            mkts_filled=len(per_mkt), contracts=sub.filled.sum(),
            ev_per_ct=sub.pnl_c.sum() / sub.filled.sum(),
            pnl_per_mkt_c=full.mean(), t_mkt=t,
            usd_per_month=full.mean() / 100 * 96 * 30)

    rows = []
    for (p, tau_stop, S, var), sub in sim.groupby(["p", "tau_stop", "S",
                                                   "var"]):
        r = agg(sub, n_mkt)
        rows.append(dict(policy=f"level_{p}", p=p, tau_stop=tau_stop, S=S,
                         var=var, **r))
    for (tau_stop, S, var), d2 in ladder.items():
        sub = sim[(sim.p >= 11) & (sim.p <= 17) & (sim.tau_stop == tau_stop)
                  & (sim.S == S) & (sim["var"] == var)]
        r = agg(sub, n_mkt)
        rows.append(dict(policy="ladder_11_17", p=-1, tau_stop=tau_stop, S=S,
                         var=var, **r))
    res = pd.DataFrame(rows)
    res.to_csv("reports/kalshi_flb.csv", index=False)
    pd.set_option("display.width", 220)
    print(res[(res.S == 1000)].sort_values(["policy", "tau_stop", "var"])
          .to_string(index=False))
    return res


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "tapes":
        dl_tapes()
    elif cmd == "sample":
        s = sample_tickers()
        print(len(s), s[0]["close_time"], s[-1]["close_time"])
    elif cmd == "analyze":
        analyze()
    elif cmd == "sim":
        simulate()
    else:
        print(__doc__)

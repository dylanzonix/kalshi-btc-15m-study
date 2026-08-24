"""High-resolution (native ~5s cadence) scan of identity (a) over the ~26h window
where recorder2 logs BOTH KXBTCD hourly books and KXBTC15M books from one
synchronized process. Gives, at native resolution:
  - true crossing frequency (vs the minute-resolution corpus scan)
  - real top-of-book depth on both legs -> capturable size
  - leg risk: how the second leg's quote moves 1s/5s after a violation appears.
"""
import gzip, json, glob, math
import numpy as np
import pandas as pd

CORP = "data/kalshi_corpus"


def fee_ct(p_cents):
    p = p_cents / 100.0
    return 7.0 * p * (1.0 - p)


def tob_from_book(d):
    """return (yes_bid_c, yes_bid_sz, yes_ask_c, yes_ask_sz) or None."""
    ob = d.get("orderbook_fp") or {}
    yes = ob.get("yes_dollars") or []
    no = ob.get("no_dollars") or []
    yb = yba = None
    if yes:
        # best yes bid = highest yes price
        p, s = max(yes, key=lambda x: float(x[0]))
        yb = (float(p) * 100.0, float(s))
    if no:
        q, s = max(no, key=lambda x: float(x[0]))       # best no bid
        yba = ((1.0 - float(q)) * 100.0, float(s))      # -> yes ask
    if yb is None or yba is None:
        return None
    return yb[0], yb[1], yba[0], yba[1]


def m15_event(ticker):
    # KXBTC15M-26AUG240100-00 -> KXBTCD-26AUG2401
    core = ticker.split("-")[1]        # 26AUG240100
    return "KXBTCD-" + core[:7] + core[7:9]


def load_km():
    m = pd.read_parquet(f"{CORP}/markets.parquet",
                        columns=["ticker", "ticker_suffix", "strike", "close_ts"])
    m = m[m["ticker_suffix"] == "00"].dropna(subset=["strike"])
    return dict(zip(m["ticker"], m["strike"])), dict(zip(m["ticker"], m["close_ts"]))


def stream_tob(patterns, want_prefix):
    rows = []
    for fn in sorted(sum([glob.glob(p) for p in patterns], [])):
        try:
            with gzip.open(fn) as f:
                for line in f:
                    try:
                        o = json.loads(line)
                    except Exception:
                        continue
                    if o.get("kind") != "ob":
                        continue
                    tk = o.get("ticker", "")
                    if not tk.startswith(want_prefix):
                        continue
                    t = tob_from_book(o.get("d") or {})
                    if t is None:
                        continue
                    rows.append((tk, o["t"], *t))
        except EOFError:
            pass
    return pd.DataFrame(rows, columns=["ticker", "t_ms", "yb", "yb_sz",
                                       "ya", "ya_sz"])


def main():
    km, kclose = load_km()
    print("loading 15m books (fine recorder, ~5.8s) ...")
    m15 = stream_tob(["data/kalshi-fine/2026-08-2*/book_*.jsonl.gz"],
                     "KXBTC15M-")
    # keep only top-of-hour markets we have strikes for
    m15 = m15[m15["ticker"].str.endswith("-00") & m15["ticker"].isin(km)]
    print(f"  15m TOB rows (top-of-hour): {len(m15)}  markets={m15['ticker'].nunique()}")
    print("loading hourly ladder books ...")
    lad = stream_tob(["data/recorder2/2026-08-2*/kalshi_hourly_*.jsonl.gz"],
                     "KXBTCD-")
    # parse strike + event from ladder ticker  KXBTCD-26AUG2320-T70899.99
    parts = lad["ticker"].str.split("-", expand=True)
    lad["event"] = parts[0] + "-" + parts[1]
    lad["strike"] = parts[2].str.lstrip("T").astype(float)
    print(f"  ladder TOB rows: {len(lad)}  events={lad['event'].nunique()}")

    lad = lad.sort_values("t_ms")
    m15 = m15.sort_values("t_ms")

    viol = []
    # per 15m top-of-hour market, walk its snapshots, align nearest ladder snap
    for tk, g in m15.groupby("ticker"):
        K_M = km[tk]
        close_ts = kclose[tk] * 1000
        ev = m15_event(tk)
        le = lad[lad["event"] == ev]
        if le.empty:
            continue
        g = g[(close_ts - g["t_ms"] <= 15 * 60 * 1000) &
              (close_ts - g["t_ms"] >= 0)]
        for _, r in g.iterrows():
            t = r["t_ms"]
            tte = (close_ts - t) / 1000.0
            # carry forward: latest ladder quote per strike at or before t
            # (no future leakage); recorder2 emits on change so this is the
            # true resting quote. cap staleness at 180s.
            near = le[(le["t_ms"] <= t) & (le["t_ms"] >= t - 180000)]
            if near.empty:
                continue
            near = near.sort_values("t_ms").groupby("strike").last().reset_index()
            near["stale_s"] = (t - near["t_ms"]) / 1000.0
            hi = near[near["strike"] >= K_M]
            lo = near[near["strike"] < K_M]
            a_M, b_M = r["ya"], r["yb"]
            # (L) sell ladder(K_hi) yes / buy M yes : gross = b_Dhi - a_M
            if not hi.empty:
                kh = hi.loc[hi["strike"].idxmin()]
                gross = kh["yb"] - a_M
                if gross > 0:
                    fee = fee_ct(a_M) + fee_ct(100 - kh["yb"])
                    viol.append(dict(ticker=tk, event=ev, t_ms=t, tte=tte,
                                     kind="L", K_M=K_M, K_lad=kh["strike"],
                                     m15_px=a_M, lad_px=kh["yb"],
                                     m15_sz=r["ya_sz"], lad_sz=kh["yb_sz"], stale_s=kh["stale_s"],
                                     gross=gross, fee=fee, net=gross - fee))
            # (U) sell M yes / buy ladder(K_lo) yes : gross = b_M - a_Dlo
            if not lo.empty:
                kl = lo.loc[lo["strike"].idxmax()]
                gross = b_M - kl["ya"]
                if gross > 0:
                    fee = fee_ct(b_M) + fee_ct(kl["ya"])
                    viol.append(dict(ticker=tk, event=ev, t_ms=t, tte=tte,
                                     kind="U", K_M=K_M, K_lad=kl["strike"],
                                     m15_px=b_M, lad_px=kl["ya"],
                                     m15_sz=r["yb_sz"], lad_sz=kl["ya_sz"], stale_s=kl["stale_s"],
                                     gross=gross, fee=fee, net=gross - fee))
    V = pd.DataFrame(viol)
    V.to_parquet("reports/kc_arb_a_hires.parquet")
    m15.to_parquet("reports/kc_arb_m15_tob.parquet")
    lad.to_parquet("reports/kc_arb_lad_tob.parquet")

    n_snaps = len(m15)
    print(f"\n=== hires identity(a) scan, ~26h window ===")
    print(f"15m top-of-hour snapshots in overlap window: {n_snaps}")
    print(f"gross crossings: {len(V)}   net+ after 2 fees: {(V['net']>0).sum() if len(V) else 0}")
    if len(V):
        net = V[V["net"] > 0]
        print(f"net+ by kind: L={((V['kind']=='L')&(V['net']>0)).sum()} "
              f"U={((V['kind']=='U')&(V['net']>0)).sum()}")
        print(f"net_c: mean={net['net'].mean():.3f} median={net['net'].median():.3f} "
              f"max={net['net'].max():.3f}")
        print(f"capturable size min(leg) contracts: "
              f"median={net[['m15_sz','lad_sz']].min(axis=1).median():.0f} "
              f"mean={net[['m15_sz','lad_sz']].min(axis=1).mean():.0f}")
        print(f"binding leg is ladder (lad_sz<m15_sz): "
              f"{(net['lad_sz']<net['m15_sz']).mean()*100:.0f}%")
        # per-opportunity $ = net_c/100 * min_size
        net = net.copy()
        net["cap_ct"] = net[["m15_sz", "lad_sz"]].min(axis=1)
        net["usd"] = net["net"] / 100.0 * net["cap_ct"]
        print(f"per-opp $ (taker both legs, min-depth): "
              f"sum={net['usd'].sum():.0f} median={net['usd'].median():.2f} "
              f"mean={net['usd'].mean():.2f} max={net['usd'].max():.0f}")
        hrs = (m15["t_ms"].max() - m15["t_ms"].min()) / 3.6e6
        print(f"window hours={hrs:.1f} -> net+ /day={(V['net']>0).sum()/hrs*24:.1f} "
              f"$/day={net['usd'].sum()/hrs*24:.0f} -> $/month~{net['usd'].sum()/hrs*24*30:.0f}")


if __name__ == "__main__":
    main()

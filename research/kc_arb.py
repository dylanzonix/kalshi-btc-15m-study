"""kc-arb: independent verification + violation scan of the two venue-guaranteed
Kalshi BTC identities.

Identity (a): a KXBTC15M market closing at the top of hour H settles on the SAME
60s-BRTI average as that hour's KXBTCD ladder. With 15m strike K_M (settles yes
iff S>=K_M) and ladder strike K (settles yes iff S>K):
    for K_hi >= K_M:  KXBTCD(K_hi)_yes  <=  M_yes         (M dominates)
    for K_lo <  K_M:  M_yes  <=  KXBTCD(K_lo)_yes         (ladder dominates)
Crossable taker arbs (per matched minute, top-of-book):
    (L) sell KXBTCD(K_hi)_yes / buy M_yes :  gross = b_Dhi - a_M   (>0 = violation)
    (U) sell M_yes / buy KXBTCD(K_lo)_yes :  gross = b_M   - a_Dlo (>0 = violation)
    where K_hi = smallest ladder strike >= K_M, K_lo = largest ladder strike < K_M.

Identity (b): KXBTC bucket [A,B]_yes == KXBTCD(A)_yes - KXBTCD(B)_yes exactly.
(handled in kc_arb_b.py if bucket quote curves are available.)

Fees: taker ceil(0.07*C*P*(1-P)) dollars per leg (P in dollars). Per-contract
marginal rate = 7*P*(1-P) cents used for the magnitude distribution; the exact
ceil is applied at the sized order in the sizing section.
"""
import numpy as np
import pandas as pd

CORP = "data/kalshi_corpus"


def fee_ct(p_cents):
    """marginal taker fee, cents per contract, at yes-price p_cents (symmetric)."""
    p = p_cents / 100.0
    return 7.0 * p * (1.0 - p)


def load():
    m = pd.read_parquet(f"{CORP}/markets.parquet",
                        columns=["ticker", "ticker_suffix", "strike",
                                 "expiration_value", "result", "close_ts"])
    m00 = m[m["ticker_suffix"] == "00"].dropna(subset=["strike"]).copy()

    lm = pd.read_parquet(f"{CORP}/ladders_markets.parquet",
                         columns=["event_id", "series", "close_ts", "event_settle"])
    ev = (lm[lm["series"] == "KXBTCD"].groupby("event_id")
          .agg(close_ts=("close_ts", "first"), settle=("event_settle", "first"))
          .reset_index())

    merged = m00.merge(ev, on="close_ts", how="inner")
    # settlement identity must hold exactly or the whole arb is void
    d = (merged["expiration_value"] - merged["settle"]).abs()
    bad = (d > 1e-6).sum()
    print(f"[identity-a] matched hours={len(merged)}  settlement-diff>1e-6: {bad}")
    assert bad == 0, "settlement identity broken -- ABORT"

    cand = pd.read_parquet(f"{CORP}/candles.parquet",
                           columns=["ticker", "end_period_ts",
                                    "yes_bid_close", "yes_ask_close", "volume"])
    snap = pd.read_parquet(f"{CORP}/ladder_snapshots.parquet",
                           columns=["event_id", "minute_ts", "tte_s", "strike",
                                    "yes_bid_c", "yes_ask_c", "two_sided",
                                    "stale_s", "cum_volume"])
    return merged, cand, snap


def scan(merged, cand, snap):
    cand = cand.set_index("ticker")
    # snapshot: group by event
    snap_g = {ev: g for ev, g in snap.groupby("event_id")}

    rows = []
    for _, r in merged.iterrows():
        tk = r["ticker"]
        K_M = r["strike"]
        ev = r["event_id"]
        if tk not in cand.index or ev not in snap_g:
            continue
        cm = cand.loc[[tk]] if isinstance(cand.loc[tk], pd.Series) else cand.loc[tk]
        cm = cm.reset_index()
        sg = snap_g[ev]
        # only the overlap window: minutes where the 15m market trades (tte<=900)
        for _, cr in cm.iterrows():
            ts = cr["end_period_ts"]
            a_M = cr["yes_ask_close"]
            b_M = cr["yes_bid_close"]
            if not (0 < a_M < 100 and 0 < b_M < 100):
                continue
            sm = sg[sg["minute_ts"] == ts]
            if sm.empty:
                continue
            sm = sm[sm["two_sided"]]
            if sm.empty:
                continue
            tte = ts  # placeholder
            tte_s = int(r["close_ts"] - ts)
            if tte_s < 0 or tte_s > 900:
                continue
            # K_hi = smallest strike >= K_M ; K_lo = largest strike < K_M
            hi = sm[sm["strike"] >= K_M]
            lo = sm[sm["strike"] < K_M]
            # (L) violation
            if not hi.empty:
                khi = hi.loc[hi["strike"].idxmin()]
                gross_L = khi["yes_bid_c"] - a_M
                if gross_L > 0:
                    fee = fee_ct(a_M) + fee_ct(100 - khi["yes_bid_c"])
                    rows.append(dict(ticker=tk, event=ev, ts=ts, tte_s=tte_s,
                                     kind="L", K_M=K_M, K_ladder=khi["strike"],
                                     leg15_px=a_M, ladder_px=khi["yes_bid_c"],
                                     gross_c=gross_L, fee_c=fee,
                                     net_c=gross_L - fee, stale_s=khi["stale_s"],
                                     ladder_cumvol=khi["cum_volume"],
                                     m15_vol=cr["volume"]))
            # (U) violation
            if not lo.empty:
                klo = lo.loc[lo["strike"].idxmax()]
                gross_U = b_M - klo["yes_ask_c"]
                if gross_U > 0:
                    fee = fee_ct(b_M) + fee_ct(klo["yes_ask_c"])
                    rows.append(dict(ticker=tk, event=ev, ts=ts, tte_s=tte_s,
                                     kind="U", K_M=K_M, K_ladder=klo["strike"],
                                     leg15_px=b_M, ladder_px=klo["yes_ask_c"],
                                     gross_c=gross_U, fee_c=fee,
                                     net_c=gross_U - fee, stale_s=klo["stale_s"],
                                     ladder_cumvol=klo["cum_volume"],
                                     m15_vol=cr["volume"]))
    return pd.DataFrame(rows)


if __name__ == "__main__":
    merged, cand, snap = load()
    v = scan(merged, cand, snap)
    v.to_parquet(f"{CORP}/../../reports/kc_arb_a_violations.parquet")
    print(f"\n=== identity (a) violation scan ===")
    print(f"matched-hour x minute cells scanned (approx): "
          f"{len(merged)} hours x ~15 min")
    print(f"total gross violations (crossable, top-of-book): {len(v)}")
    print(f"  of which NET-positive after 2 taker fees: {(v['net_c']>0).sum()}")
    print()
    for kind in ["L", "U"]:
        vk = v[v["kind"] == kind]
        net = vk[vk["net_c"] > 0]
        print(f"[{kind}] gross={len(vk)}  net+={len(net)}  "
              f"net_c mean={net['net_c'].mean():.3f} "
              f"median={net['net_c'].median():.3f} max={net['net_c'].max():.3f}"
              if len(net) else f"[{kind}] gross={len(vk)} net+=0")
    print()
    net = v[v["net_c"] > 0]
    if len(net):
        print("net+ violations by tte bucket:")
        net = net.copy()
        net["tte_min"] = (net["tte_s"] // 60)
        print(net.groupby("tte_min").size())
        print("\nnet_c distribution (net+ only):")
        print(net["net_c"].describe())
        print("\nstale_s of ladder leg (net+):")
        print(net["stale_s"].describe())

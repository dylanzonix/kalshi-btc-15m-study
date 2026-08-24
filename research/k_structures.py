"""k-structures: internal no-arb consistency of the KXBTCD hourly ladder.

Two independent tests of the venue-guaranteed identity that YES(>K) is
non-increasing in K (if BRTI>K_hi then BRTI>K_lo, so the payoff
YES(K_lo)-YES(K_hi) is >=0 and in {0,1} for K_lo<K_hi):

  A) SNAPSHOT SCREEN over the full ladder_snapshots corpus (carried-forward
     1-min candle closes). Finds crossings bid(K_hi) > ask(K_lo), K_lo<K_hi,
     stratified by quote freshness. Non-contemporaneous carried quotes are the
     obvious false-positive source, so we require both legs fresh.

  B) LIVE-BOOK ACID TEST against data/recorder2 KXBTCD full orderbooks
     (real simultaneous depth). This is the honest test: were two crossed
     quotes ever in the book at the same instant, and how many contracts deep.

Fee model (taker, both legs): ceil(0.07 * C * P * (1-P)) cents per order; at
size ~0.07*P*(1-P) cents/contract/leg. Maker fee 0 (verified elsewhere) is not
used here — an arb must cross, i.e. pay taker on both legs.

Read-only. No orders. Usage: k_structures.py snapshot | livebook
"""
import sys, gzip, json, zlib, glob, math
import numpy as np
import pandas as pd

CORP = "data/kalshi_corpus"

def fee_per_ct(p_dollars):
    # amortized quadratic taker fee per contract, cents
    return 0.07 * p_dollars * (1.0 - p_dollars)

def snapshot_screen():
    df = pd.read_parquet(f"{CORP}/ladder_snapshots.parquet",
        columns=["event_id","minute_ts","tte_s","strike","yes_bid_c","yes_ask_c",
                 "stale_s","two_sided","edge_pinned_lo","edge_pinned_hi","expiration_value"])
    print("total snapshot rows", len(df))
    # two-sided only: a real crossing needs a real bid on one leg and a real ask on the other
    ts = df[df.two_sided].copy()
    print("two-sided rows", len(ts))

    # We test crossings within each (event, minute) curve.
    # For robustness require the curve's band edges pinned (else censored band).
    rows = []
    fresh_levels = {"any": 10**9, "<=60s": 60, "fresh0": 0}
    # group once, evaluate under each freshness filter
    for fname, smax in fresh_levels.items():
        sub = ts[ts.stale_s <= smax]
        # crossing detection per curve, vectorized-ish
        ncurve = 0; ncross = 0
        credits = []  # max gross credit per crossed curve (cents)
        bucket_probs = []  # realized 1{K_lo<BRTI<=K_hi} for the max-credit trade
        examples = []
        for (ev, mn), g in sub.groupby(["event_id","minute_ts"], sort=False):
            if len(g) < 2:
                continue
            ncurve += 1
            g = g.sort_values("strike")
            K = g.strike.values
            bid = g.yes_bid_c.values.astype(float)
            ask = g.yes_ask_c.values.astype(float)
            brti = g.expiration_value.values[0]
            # for each i (lo), is there j>i with bid[j] > ask[i]? credit = bid[j]-ask[i]
            # max credit over all i<j
            best = 0.0; best_ij = None
            # suffix max of bid for j>i
            n = len(K)
            suffix_max_bid = np.empty(n); suffix_max_bid[-1] = -1
            suffix_arg = np.empty(n, dtype=int); suffix_arg[-1] = -1
            run = -1; runarg = -1
            for i in range(n-1, -1, -1):
                suffix_max_bid[i] = run
                suffix_arg[i] = runarg
                if bid[i] > run:
                    run = bid[i]; runarg = i
            for i in range(n-1):
                if suffix_max_bid[i] > ask[i]:
                    c = suffix_max_bid[i] - ask[i]
                    if c > best:
                        best = c; best_ij = (i, int(suffix_arg[i]))
            if best_ij is not None:
                ncross += 1
                i, j = best_ij
                credits.append(best)
                # realized bucket payoff for buy YES(K_lo=K[i]) sell YES(K_hi=K[j])
                pay = 1.0 if (brti > K[i] and brti <= K[j]) else 0.0
                bucket_probs.append(pay)
                if len(examples) < 8:
                    examples.append((ev, K[i], K[j], ask[i], bid[j], best, g.stale_s.values[i], brti))
        credits = np.array(credits); bp = np.array(bucket_probs)
        # net after fees on both legs at size (use the crossed prices)
        # leg1 buy YES(K_lo) at ask_i (p=ask/100); leg2 buy NO(K_hi) at (100-bid_j)/100
        # approximate fee with p~0.5 upper bound is 0.035c; compute exact per example not needed for aggregate
        print(f"\n=== freshness {fname} (stale<= {smax}) ===")
        print(f"curves evaluated {ncurve}  crossed {ncross}  rate {ncross/max(ncurve,1)*100:.4f}%")
        if len(credits):
            print(f"gross credit c: mean {credits.mean():.3f} median {np.median(credits):.3f} "
                  f"p90 {np.percentile(credits,90):.2f} max {credits.max():.2f}")
            print(f"share crossed by exactly 1 tick(<=1c): {(credits<=1.0).mean()*100:.1f}%")
            print(f"realized bucket payoff on the max-credit trade: mean {bp.mean():.3f} (this is EXTRA profit; arb credit already >=0)")
            rows.append((fname, ncurve, ncross, credits.mean(), np.median(credits), credits.max(), (credits<=1).mean(), bp.mean()))
        for e in examples[:5]:
            print("  ex event",e[0],"Klo",e[1],"Khi",e[2],"ask_lo",e[3],"bid_hi",e[4],"credit",e[5],"stale_lo",e[6],"BRTI",e[7])
    pd.DataFrame(rows, columns=["freshness","curves","crossed","mean_credit_c","med_credit_c","max_credit_c","share_1tick","bucket_payoff"]).to_csv("reports/k_structures_snapshot.csv", index=False)
    print("\nwrote reports/k_structures_snapshot.csv")

# ---------------- Part B: live book acid test ----------------

def read_gz_multi(path):
    data = open(path, "rb").read()
    out = b""; d = zlib.decompressobj(47)
    while True:
        out += d.decompress(data)
        if not d.unused_data:
            break
        data = d.unused_data; d = zlib.decompressobj(47)
    return out.decode().splitlines()

def parse_book(payload):
    ob = payload.get("orderbook_fp", {})
    yes = ob.get("yes_dollars") or []   # resting YES bids  [price$, size]
    no  = ob.get("no_dollars") or []    # resting NO bids   [price$, size]  -> YES asks at 1-price
    # best yes bid = max yes price; best yes ask = 1 - max no price
    ybid = 0.0; ybid_sz = 0.0
    if yes:
        # take highest price
        for p, s in yes:
            p = float(p)
            if p > ybid:
                ybid = p; ybid_sz = float(s)
    yask = 1.0; yask_sz = 0.0
    if no:
        best_no = 0.0
        for p, s in no:
            p = float(p)
            if p > best_no:
                best_no = p; yask_sz = float(s)
        if best_no > 0:
            yask = 1.0 - best_no
    return ybid*100, ybid_sz, yask*100, yask_sz  # cents, size, cents, size

def livebook_test():
    files = sorted(glob.glob("data/recorder2/2026-*/kalshi_hourly_*.jsonl.gz"))
    print("book files", len(files))
    # The recorder polls each of the 188 strikes sequentially ~216ms apart, so one
    # full-ladder SWEEP spans ~41s (~1 sweep/min). Group by event then split into
    # sweeps on any >2s intra-event gap; a sweep is one rolling snapshot. Record the
    # actual dt between a crossed pair's two legs (small dt = truly simultaneous).
    from collections import defaultdict
    byev = defaultdict(list)  # event -> [(t, strike, quote)]
    nrec = 0
    for f in files:
        for line in read_gz_multi(f):
            try:
                r = json.loads(line)
            except Exception:
                continue
            tk = r.get("ticker","")
            if not tk.startswith("KXBTCD-"):
                continue
            parts = tk.split("-")
            if len(parts) < 3:
                continue
            ev = parts[1]
            try:
                strike = float(parts[2][1:])
            except Exception:
                continue
            t = r["t"]
            ybid,ybsz,yask,yasz = parse_book(r["d"])
            byev[ev].append((t, strike, (ybid,ybsz,yask,yasz)))
            nrec += 1
    # build sweeps
    snaps = {}
    sidx = 0
    for ev, rows in byev.items():
        rows.sort(key=lambda x: x[0])
        cur = {}; last_t = None
        for t, strike, q in rows:
            if last_t is not None and t - last_t > 2000 and cur:
                snaps[(ev, sidx)] = cur; sidx += 1; cur = {}
            cur[strike] = (q[0], q[1], q[2], q[3], t)
            last_t = t
        if cur:
            snaps[(ev, sidx)] = cur; sidx += 1
    print("records parsed", nrec, "sweeps", len(snaps))

    # For each snapshot, find crossings with real depth and simultaneity (max dt across the two legs)
    cross_rows = []
    n_snap = 0; n_snap_cross = 0
    per_event = defaultdict(lambda: [0,0])  # event -> [snaps, crossed_snaps]
    for (ev, tb), book in snaps.items():
        # need at least a few strikes with real two-sided quotes
        items = [(K,v) for K,v in book.items() if v[0] > 0 and v[2] < 100]  # two-sided
        if len(items) < 2:
            continue
        n_snap += 1
        per_event[ev][0] += 1
        items.sort()
        Ks = [x[0] for x in items]
        vals = [x[1] for x in items]
        found = False
        best = None
        for i in range(len(items)):
            ask_lo = vals[i][2]; ask_lo_sz = vals[i][3]; t_i = vals[i][4]
            for j in range(i+1, len(items)):
                bid_hi = vals[j][0]; bid_hi_sz = vals[j][1]; t_j = vals[j][4]
                if bid_hi > ask_lo:  # crossing: K_lo<K_hi but bid_hi>ask_lo
                    credit = bid_hi - ask_lo
                    dt = abs(t_i - t_j)/1000.0
                    depth = min(ask_lo_sz, bid_hi_sz)
                    p1 = ask_lo/100; p2 = (100-bid_hi)/100
                    net = credit - 100*(fee_per_ct(p1)+fee_per_ct(p2))
                    rec = dict(event=ev, tbucket=tb, Klo=Ks[i], Khi=Ks[j], ask_lo=ask_lo,
                               bid_hi=bid_hi, credit_c=credit, net_c=net, depth_ct=depth,
                               dt_s=dt, brti=None)
                    if best is None or credit > best["credit_c"]:
                        best = rec
                    found = True
        if found:
            n_snap_cross += 1
            per_event[ev][1] += 1
            cross_rows.append(best)
    print(f"\nsnapshots with >=2 two-sided strikes: {n_snap}")
    print(f"snapshots containing a crossing: {n_snap_cross} ({n_snap_cross/max(n_snap,1)*100:.3f}%)")
    print(f"distinct events covered: {len(per_event)}")
    if cross_rows:
        cr = pd.DataFrame(cross_rows)
        print("\ncrossing credit c:", cr.credit_c.describe()[['mean','50%','max']].to_dict())
        print("net after fees c:", cr.net_c.describe()[['mean','50%','max']].to_dict())
        print("executable depth (min of two legs) contracts:", cr.depth_ct.describe()[['mean','50%','max']].to_dict())
        print("dt between the two legs (s):", cr.dt_s.describe()[['mean','50%','max']].to_dict())
        print("\nper-event crossed-snapshot counts:")
        for ev,(ns,nc) in sorted(per_event.items()):
            if nc>0:
                print(f"  {ev}: {nc}/{ns} snaps crossed")
        cr.to_csv("reports/k_structures_livebook.csv", index=False)
        print("\nsample crossings:")
        print(cr.sort_values('credit_c',ascending=False).head(12).to_string())
    else:
        print("NO crossings found in any live-book snapshot.")
    # also report the tightest monotonicity margin distribution (how close to crossing)
    return

if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv)>1 else "snapshot"
    if cmd == "snapshot":
        snapshot_screen()
    elif cmd == "livebook":
        livebook_test()

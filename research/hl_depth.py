"""hl_depth — hypothesis 14: executability reality-check of the HL carry pockets.

Part A (this file): order-book depth + slippage for the 10 pocket coins
(8 spot-hedgeable: BTC ETH HYPE ZEC SOL XMR FARTCOIN PUMP; 2 perp-only: LIT NEAR).

Perp books: recorded snapshots from data/recorder/2026-08-23/l2book_*.jsonl.gz
(20 levels/side, full precision, ~7s cadence since 05:32 UTC) plus live
aggregated (nSigFigs) fetches to see past the 20-level truncation.
Spot books: live l2Book calls (spot pairs are "@<index>" from spotMeta),
both full precision and aggregated.

Usage:
  hl_depth.py collect   # live snapshot collection -> scratchpad raw jsonl (~7 min)
  hl_depth.py analyze   # recorder + raw jsonl -> reports/hl_depth.csv
  hl_depth.py peg       # HL spot candles vs Kraken USD candles -> peg stats (stdout + csv)
"""
import gzip, io, json, math, os, statistics, sys, time, urllib.request, zlib

ROOT = "/home/user/quant"
SCRATCH = "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad"
RAW_LIVE = os.path.join(SCRATCH, "hl_depth_live_raw.jsonl")
REC_DIR = os.path.join(ROOT, "data/recorder/2026-08-23")
OUT_CSV = os.path.join(ROOT, "reports/hl_depth.csv")
PEG_CSV = os.path.join(ROOT, "reports/hl_depth_peg.csv")

COINS = ["BTC", "ETH", "HYPE", "ZEC", "SOL", "LIT", "NEAR", "XMR", "FARTCOIN", "PUMP"]
SPOT_PAIR = {  # coin -> (spot pair id, base token name)
    "BTC": ("@142", "UBTC"), "ETH": ("@151", "UETH"), "HYPE": ("@107", "HYPE"),
    "ZEC": ("@272", "UZEC"), "SOL": ("@156", "USOL"), "XMR": ("@260", "XMR1"),
    "FARTCOIN": ("@162", "UFART"), "PUMP": ("@188", "UPUMP"),
}
# wave-1 sizes (reports/hl_carry_scan.csv): hedged size = min(perp deployable, 1% spot day ntl);
# LIT/NEAR have no spot -> perp deployable.
TARGET_USD = {
    "BTC": 350448, "ETH": 208040, "HYPE": 1206256, "ZEC": 126665, "SOL": 180272,
    "XMR": 45689, "FARTCOIN": 24093, "PUMP": 85500, "LIT": 201717, "NEAR": 168181,
}

_last_req = [0.0]
def info(payload, spacing=1.3):
    wait = _last_req[0] + spacing - time.time()
    if wait > 0:
        time.sleep(wait)
    for attempt in range(4):
        _last_req[0] = time.time()
        try:
            req = urllib.request.Request("https://api.hyperliquid.xyz/info",
                                         data=json.dumps(payload).encode(),
                                         headers={"Content-Type": "application/json"})
            return json.loads(urllib.request.urlopen(req, timeout=20).read())
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < 3:
                time.sleep(4.0 * (attempt + 1))
                continue
            raise
        except Exception:
            if attempt < 3:
                time.sleep(2.0)
                continue
            raise
    raise RuntimeError("unreachable")

def choose_nsigfigs(mid):
    """Largest nSigFigs (finest buckets) whose 20-level span still covers >=60bps."""
    for n in (5, 4, 3, 2):
        bucket = 10 ** (math.floor(math.log10(mid)) - (n - 1))
        if 20 * bucket / mid * 1e4 >= 60:
            return n
    return 2

# ---------- collection ----------
def collect(rounds=12):
    os.makedirs(SCRATCH, exist_ok=True)
    # bootstrap: one fine snapshot per spot pair + per perp to compute mids/nSigFigs
    nsig = {}
    with open(RAW_LIVE, "a") as f:
        for coin in COINS:
            for kind, name in [("perp", coin)] + ([("spot", SPOT_PAIR[coin][0])] if coin in SPOT_PAIR else []):
                d = info({"type": "l2Book", "coin": name})
                f.write(json.dumps({"t": int(time.time() * 1000), "kind": kind, "coin": coin,
                                    "agg": None, "d": d}) + "\n")
                bb = float(d["levels"][0][0]["px"]); ba = float(d["levels"][1][0]["px"])
                nsig[(kind, coin)] = choose_nsigfigs((bb + ba) / 2)
        f.flush()
        for r in range(rounds):
            for coin in COINS:
                reqs = [("perp", coin, nsig[("perp", coin)])]
                if coin in SPOT_PAIR:
                    pair = SPOT_PAIR[coin][0]
                    reqs += [("spot", pair, None), ("spot", pair, nsig[("spot", coin)])]
                for kind, name, n in reqs:
                    payload = {"type": "l2Book", "coin": name}
                    if n is not None:
                        payload["nSigFigs"] = n
                    d = info(payload)
                    f.write(json.dumps({"t": int(time.time() * 1000), "kind": kind,
                                        "coin": coin, "agg": n, "d": d}) + "\n")
            f.flush()
            print(f"round {r+1}/{rounds} done", flush=True)

# ---------- recorder reading ----------
def read_recorder():
    out = {c: [] for c in COINS}
    for fn in sorted(os.listdir(REC_DIR)):
        if not fn.startswith("l2book_"):
            continue
        raw = open(os.path.join(REC_DIR, fn), "rb").read()
        # live-hour files lack gzip trailer; loop decompressobj over members
        data = b""
        while raw:
            o = zlib.decompressobj(16 + zlib.MAX_WBITS)
            try:
                data += o.decompress(raw)
                data += o.flush()
            except zlib.error:
                break
            raw = o.unused_data
        for line in data.split(b"\n"):
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            c = rec["d"].get("coin")
            if c in out:
                out[c].append(rec["d"]["levels"])
    return out

# ---------- book math ----------
def book_metrics(levels, bands=(10, 25, 50)):
    bids = [(float(l["px"]), float(l["sz"])) for l in levels[0]]
    asks = [(float(l["px"]), float(l["sz"])) for l in levels[1]]
    if not bids or not asks:
        return None
    mid = (bids[0][0] + asks[0][0]) / 2
    m = {"mid": mid, "spread_bps": (asks[0][0] - bids[0][0]) / mid * 1e4}
    for b in bands:
        lo, hi = mid * (1 - b / 1e4), mid * (1 + b / 1e4)
        m[f"bid{b}"] = sum(p * s for p, s in bids if p >= lo)
        m[f"ask{b}"] = sum(p * s for p, s in asks if p <= hi)
        # truncated: deepest level still inside band -> real depth >= reported
        m[f"bid{b}_trunc"] = bids[-1][0] >= lo
        m[f"ask{b}_trunc"] = asks[-1][0] <= hi
    return m

def walk(levels_side, mid, notional, is_buy):
    """VWAP slippage (bps) filling `notional` USD; returns (slip_bps, fill_frac)."""
    remaining, cost, qty = notional, 0.0, 0.0
    for l in levels_side:
        p, s = float(l["px"]), float(l["sz"])
        take_usd = min(remaining, p * s)
        cost += take_usd
        qty += take_usd / p
        remaining -= take_usd
        if remaining <= 1e-9:
            break
    filled = notional - remaining
    if qty == 0:
        return None, 0.0
    vwap = cost / qty
    slip = (vwap - mid) / mid * 1e4 if is_buy else (mid - vwap) / mid * 1e4
    return slip, filled / notional

def notional_at_slip(levels_side, mid, cap_bps, is_buy):
    """Max notional fillable with VWAP slip <= cap_bps (book-edge limited)."""
    cost, qty, best = 0.0, 0.0, 0.0
    for l in levels_side:
        p, s = float(l["px"]), float(l["sz"])
        # try taking the whole level; if VWAP slips past cap, binary-search inside level
        for frac in (1.0,):
            c2, q2 = cost + p * s, qty + s
            vwap = c2 / q2
            slip = (vwap - mid) / mid * 1e4 if is_buy else (mid - vwap) / mid * 1e4
            if slip <= cap_bps:
                cost, qty = c2, q2
                best = cost
            else:
                # partial take of this level up to cap
                lo, hi = 0.0, s
                for _ in range(40):
                    t = (lo + hi) / 2
                    c2, q2 = cost + p * t, qty + t
                    vwap = c2 / q2 if q2 else mid
                    slip = (vwap - mid) / mid * 1e4 if is_buy else (mid - vwap) / mid * 1e4
                    if slip <= cap_bps:
                        lo = t
                    else:
                        hi = t
                return cost + p * lo
        # level price itself beyond cap ends accumulation naturally via partial return
    return best

# ---------- analysis ----------
def med(vals):
    vals = [v for v in vals if v is not None]
    return statistics.median(vals) if vals else None

def analyze():
    rec = read_recorder()
    live = {"perp_fine": {}, "perp_agg": {}, "spot_fine": {}, "spot_agg": {}}
    if os.path.exists(RAW_LIVE):
        for line in open(RAW_LIVE):
            r = json.loads(line)
            key = f"{r['kind']}_{'agg' if r['agg'] else 'fine'}"
            live[key].setdefault(r["coin"], []).append(r["d"]["levels"])

    rows = []
    for coin in COINS:
        target = TARGET_USD[coin]
        legs = [("perp", rec.get(coin, []), live["perp_agg"].get(coin, []))]
        if coin in SPOT_PAIR:
            legs.append(("spot", live["spot_fine"].get(coin, []), live["spot_agg"].get(coin, [])))
        for leg, fine_books, agg_books in legs:
            fine = [book_metrics(b) for b in fine_books]
            fine = [m for m in fine if m]
            agg = [book_metrics(b) for b in agg_books]
            agg = [m for m in agg if m]
            if not fine and not agg:
                continue
            mid = med([m["mid"] for m in (fine or agg)])
            # depth bands: use aggregated books when the fine book is truncated inside the band
            row = {
                "coin": coin, "leg": leg,
                "token": SPOT_PAIR[coin][1] if (leg == "spot" and coin in SPOT_PAIR) else coin,
                "n_fine_snaps": len(fine), "n_agg_snaps": len(agg),
                "mid": mid, "spread_bps": med([m["spread_bps"] for m in fine]) if fine else None,
                "target_usd": target,
            }
            # Both sources are lower bounds on true band depth: the fine book is truncated
            # at 20 levels; the aggregated book rounds prices away from mid into buckets
            # that can push inside-band orders out (never in). Use max(fine, agg) and
            # enforce monotonicity across bands; flag lower-bound when both sources
            # were truncated inside the band in >=50% of snapshots.
            prev = {"bid": 0.0, "ask": 0.0}
            for b in (10, 25, 50):
                for side in ("bid", "ask"):
                    fv = med([m[f"{side}{b}"] for m in fine]) if fine else None
                    ftr = (sum(m[f"{side}{b}_trunc"] for m in fine) / len(fine)) if fine else 1.0
                    av = med([m[f"{side}{b}"] for m in agg]) if agg else None
                    atr = (sum(m[f"{side}{b}_trunc"] for m in agg) / len(agg)) if agg else 1.0
                    cands = [v for v in (fv, av) if v is not None]
                    use = max(cands + [prev[side]]) if cands else None
                    trunc = (ftr >= 0.5) and (atr >= 0.5)
                    if use is not None:
                        prev[side] = use
                    row[f"{side}_{b}bps_usd"] = None if use is None else round(use)
                    row[f"{side}_{b}bps_lowerbound"] = trunc
            # slippage: entry direction (short perp -> sell into bids; long spot -> buy asks)
            is_buy = (leg == "spot")
            side_idx = 1 if is_buy else 0
            for label, frac in (("full", 1.0), ("half", 0.5), ("quarter", 0.25)):
                notional = target * frac
                slips, fills = [], []
                aslips, afills = [], []
                for books, S, F in ((fine_books, slips, fills), (agg_books, aslips, afills)):
                    for lv in books:
                        m = book_metrics(lv)
                        if not m:
                            continue
                        s, f_ = walk(lv[side_idx], m["mid"], notional, is_buy)
                        S.append(s); F.append(f_)
                # fine book preferred; if median fill<100% use aggregated (deeper span)
                if fills and med(fills) >= 0.999:
                    row[f"slip_{label}_bps"] = round(med(slips), 2)
                    row[f"fill_{label}"] = round(med(fills), 4)
                elif afills:
                    row[f"slip_{label}_bps"] = round(med(aslips), 2) if aslips and med(afills) > 0 else None
                    row[f"fill_{label}"] = round(med(afills), 4)
                else:
                    row[f"slip_{label}_bps"] = round(med(slips), 2) if slips else None
                    row[f"fill_{label}"] = round(med(fills), 4) if fills else None
            # max clip at <=10bps VWAP slip (entry direction), fine books
            clips = []
            for lv in fine_books or agg_books:
                m = book_metrics(lv)
                if m:
                    clips.append(notional_at_slip(lv[side_idx], m["mid"], 10, is_buy))
            row["clip_10bps_usd"] = round(med(clips)) if clips else None
            rows.append(row)

    cols = list(rows[0].keys())
    for r in rows:
        for k in r:
            if k not in cols:
                cols.append(k)
    with open(OUT_CSV, "w") as f:
        f.write(",".join(cols) + "\n")
        for r in rows:
            f.write(",".join("" if r.get(c) is None else str(r.get(c)) for c in cols) + "\n")
    print(f"wrote {OUT_CSV} ({len(rows)} rows)")

# ---------- peg ----------
KRAKEN_PAIR = {"XMR": "XXMRZUSD", "BTC": "XXBTZUSD", "ETH": "XETHZUSD",
               "SOL": "SOLUSD", "ZEC": "XZECZUSD", "FARTCOIN": "FARTCOINUSD",
               "PUMP": "PUMPUSD"}

def kraken_ohlc(pair, interval):
    url = f"https://api.kraken.com/0/public/OHLC?pair={pair}&interval={interval}"
    d = json.loads(urllib.request.urlopen(url, timeout=20).read())
    key = [k for k in d["result"] if k != "last"][0]
    return {int(r[0]): float(r[4]) for r in d["result"][key]}  # t_open_s -> close

def peg():
    rows = []
    now = int(time.time() * 1000)
    for coin, (pair, token) in SPOT_PAIR.items():
        if coin == "HYPE":
            ref_name = "HL perp (basis, native token)"
            perp = info({"type": "candleSnapshot", "req": {"coin": "HYPE", "interval": "1h",
                                                           "startTime": now - 45 * 86400000}})
            ref = {int(c["t"] // 1000): float(c["c"]) for c in perp}
        elif coin in KRAKEN_PAIR:
            ref_name = f"Kraken {KRAKEN_PAIR[coin]}"
            ref = kraken_ohlc(KRAKEN_PAIR[coin], 60)
        else:
            continue
        spot = info({"type": "candleSnapshot", "req": {"coin": pair, "interval": "1h",
                                                       "startTime": now - 45 * 86400000}})
        sp = {int(c["t"] // 1000): float(c["c"]) for c in spot}
        common = sorted(set(sp) & set(ref))
        devs = [(sp[t] / ref[t] - 1) * 1e4 for t in common]
        if not devs:
            print(f"{token}: no overlap with {ref_name}")
            continue
        devs_s = sorted(devs)
        n = len(devs)
        row = {"token": token, "ref": ref_name, "n_hours": n,
               "med_dev_bps": round(statistics.median(devs), 1),
               "p5_bps": round(devs_s[int(0.05 * n)], 1),
               "p95_bps": round(devs_s[min(n - 1, int(0.95 * n))], 1),
               "max_abs_bps": round(max(abs(d) for d in devs), 1)}
        rows.append(row)
        print(row)
    with open(PEG_CSV, "w") as f:
        cols = list(rows[0].keys())
        f.write(",".join(cols) + "\n")
        for r in rows:
            f.write(",".join(str(r[c]) for c in cols) + "\n")
    print(f"wrote {PEG_CSV}")

if __name__ == "__main__":
    {"collect": collect, "analyze": analyze, "peg": peg}[sys.argv[1]]()

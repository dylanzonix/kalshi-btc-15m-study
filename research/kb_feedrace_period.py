#!/usr/bin/env python
"""Split-half validation of the 1-second quote heartbeat: run the surrogate test
independently on each market, and on the first vs second half of each market's life.
Also reports the phase profile per subsample so the peak location can be compared."""
import collections
import glob
import json
import random
import statistics
import sys

OUT = "/home/user/quant/data/kb_feedrace"
wsf = sorted(glob.glob(OUT + "/ws_*.jsonl"))[-1]
delta = collections.defaultdict(list)
trade = collections.defaultdict(list)
for line in open(wsf):
    try:
        r = json.loads(line)
    except Exception:
        continue
    if "m" not in r:
        continue
    m = r["m"]
    msg = m.get("msg", {})
    ts = msg.get("ts_ms")
    if not ts:
        continue
    if m.get("type") == "orderbook_delta":
        delta[msg["market_ticker"]].append(ts)
    elif m.get("type") == "trade":
        trade[msg["market_ticker"]].append(ts)

random.seed(11)
B, P = 20, 1000


def stat(seq):
    c = [0] * B
    for x in seq:
        c[int((x % P) * B // P)] += 1
    e = len(seq) / B
    return max(c) / e, c.index(max(c))


def test(seq, nsur=200):
    seq = sorted(seq)
    if len(seq) < 2000:
        return None
    gaps = [b - a for a, b in zip(seq, seq[1:])]
    obs, argmax = stat(seq)
    sur = []
    for _ in range(nsur):
        g = gaps[:]
        random.shuffle(g)
        t = seq[0] + random.random() * P
        s = [t]
        for x in g:
            t += x
            s.append(t)
        sur.append(stat(s)[0])
    sur.sort()
    p = sum(1 for x in sur if x >= obs) / len(sur)
    return dict(n=len(seq), obs=obs, bin=argmax, null_med=sur[len(sur) // 2],
                null_p95=sur[int(.95 * len(sur))], p=p)


print("=== split-half: 1 s periodicity of orderbook_delta, per market and per half ===")
print("  peak bin is 50 ms wide; bin 0 = 0-50 ms past the wall-clock second\n")
rows = []
for tk in sorted(delta):
    seq = sorted(delta[tk])
    halves = [("full", seq), ("h1", seq[:len(seq) // 2]), ("h2", seq[len(seq) // 2:])]
    for lab, s in halves:
        r = test(s)
        if not r:
            continue
        rows.append((tk, lab, r))
        print("  %-26s %-5s n=%-7d peak/mean=%.3f @bin%-2d  null med=%.3f p95=%.3f  p=%.3f"
              % (tk[-12:], lab, r["n"], r["obs"], r["bin"], r["null_med"], r["null_p95"], r["p"]))
print("\n=== same test on the trade tape (control: should be null) ===")
for tk in sorted(trade):
    r = test(trade[tk])
    if r:
        print("  %-26s trade n=%-7d peak/mean=%.3f @bin%-2d  null med=%.3f p95=%.3f  p=%.3f"
              % (tk[-12:], r["n"], r["obs"], r["bin"], r["null_med"], r["null_p95"], r["p"]))

print("\n=== phase profile per market (density vs uniform, 50 ms bins) ===")
for tk in sorted(delta):
    seq = delta[tk]
    c = [0] * B
    for x in seq:
        c[int((x % P) * B // P)] += 1
    e = len(seq) / B
    print("  %s n=%d" % (tk, len(seq)))
    print("    " + " ".join("%.2f" % (v / e) for v in c))

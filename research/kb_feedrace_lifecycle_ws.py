#!/usr/bin/env python
"""Listen to the paramless market_lifecycle_v2 firehose (read-only) and log every
KXBTC15M/KXBTCD lifecycle event with local receipt time.  Zero REST load."""
import json
import sys
import threading
import time

sys.path.insert(0, "/home/user/quant/research")
import kb_feedrace as k                                          # noqa: E402

mins = float(sys.argv[1]) if len(sys.argv) > 1 else 45
f = open(k.OUT + "/lifecycle_ws.jsonl", "a")
stop = threading.Event()
n = [0, 0]


def on(t, raw):
    try:
        m = json.loads(raw)
    except Exception:
        return
    n[0] += 1
    msg = m.get("msg", {})
    tk = msg.get("market_ticker", "")
    if m.get("type") == "market_lifecycle_v2":
        n[1] += 1
        f.write(json.dumps({"t": t, "m": m}) + "\n")
        f.flush()
        if tk.startswith(("KXBTC15M", "KXBTCD")):
            print("%.3f %s" % (t, json.dumps(m)[:400]), flush=True)


th = threading.Thread(target=k.ws_connect,
                      args=(["market_lifecycle_v2"], None, on, stop, print), daemon=True)
th.start()
t_end = time.time() + mins * 60
while time.time() < t_end:
    time.sleep(20)
stop.set()
print("total msgs", n)

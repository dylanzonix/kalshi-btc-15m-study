#!/usr/bin/env python
"""Infrastructure watchdog — keeps the night's data daemons alive unattended.

Every CYCLE (120s): for each known daemon whose findings doc + data dir exist,
check (a) process alive per PID file, (b) heartbeat log mtime fresher than a
per-daemon staleness threshold (sized to each daemon's cadence: 60s heartbeats
get 5 min, the 10-min paper tracker gets 25 min). On failure: kill any stalled
remnant and restart via the daemon's documented start command, logging the
reason to data/watchdog/watchdog.log. Max 3 restarts per daemon per rolling
hour, then ALERT and stand down until the window clears. Every 300s a
disk-usage + file-count snapshot per data dir goes to data/watchdog/usage.csv.
Rotates nothing — recorders own their files.

Run:  cd /home/user/quant && nohup .venv/bin/python research/watchdog.py \
          >> data/watchdog/watchdog.out 2>&1 &
Stop: kill $(cat /home/user/quant/data/watchdog/watchdog.pid)
Test hooks: WATCHDOG_CONFIG=<json file> (daemon list), WATCHDOG_DIR,
WATCHDOG_CYCLE_SEC, WATCHDOG_SNAP_SEC.
"""
import json, os, signal, subprocess, sys, time

Q = "/home/user/quant"
BASE = os.environ.get("WATCHDOG_DIR", Q + "/data/watchdog")
CYCLE = int(os.environ.get("WATCHDOG_CYCLE_SEC", "120"))
SNAP_EVERY = int(os.environ.get("WATCHDOG_SNAP_SEC", "300"))
MAX_RESTARTS_PER_HR = 3

DAEMONS = [  # name, data dir, heartbeat log, pid file, findings doc, start cmd, stale_sec
    dict(name="recorder", dir=Q + "/data/recorder", log=Q + "/data/recorder/recorder.log",
         pid=Q + "/data/recorder/recorder.pid", findings=Q + "/findings/recorder.md",
         start="cd /home/user/quant && setsid nohup .venv/bin/python research/recorder.py"
               " >> data/recorder/recorder.out 2>&1 < /dev/null &", stale=300),
    dict(name="recorder2", dir=Q + "/data/recorder2", log=Q + "/data/recorder2/recorder2.log",
         pid=Q + "/data/recorder2/recorder2.pid", findings=Q + "/findings/snapshot-recorder.md",
         start="cd /home/user/quant && nohup .venv/bin/python research/snapshot_recorder.py"
               " >> data/recorder2/recorder2.out 2>&1 &", stale=300),
    dict(name="paper", dir=Q + "/data/paper", log=Q + "/data/paper/paper.log",
         pid=Q + "/data/paper/paper.pid", findings=Q + "/findings/paper-tracker.md",
         start="cd /home/user/quant && nohup .venv/bin/python research/paper_tracker.py"
               " >> data/paper/paper.out 2>&1 &", stale=1500),   # 10-min cycles
    dict(name="pegmon", dir=Q + "/data/pegmon", log=Q + "/data/pegmon/pegmon.log",
         pid=Q + "/data/pegmon/pegmon.pid", findings=Q + "/findings/unit-por.md",
         start="cd /home/user/quant && nohup .venv/bin/python research/peg_monitor.py"
               " >/dev/null 2>&1 &", stale=900),                  # 5-min cycles
]
if os.environ.get("WATCHDOG_CONFIG"):
    DAEMONS = json.load(open(os.environ["WATCHDOG_CONFIG"]))

def log(msg):
    line = "%s %s" % (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), msg)
    with open(BASE + "/watchdog.log", "a") as f:
        f.write(line + "\n")
    print(line, flush=True)

def pid_alive(pidfile):
    try:
        pid = int(open(pidfile).read().strip())
    except (OSError, ValueError):
        return None
    try:
        os.kill(pid, 0)
        return pid
    except OSError:
        return None

def kill_pid(pid):
    try:
        os.kill(pid, signal.SIGTERM)
        for _ in range(16):
            time.sleep(0.5)
            os.kill(pid, 0)
        os.kill(pid, signal.SIGKILL)
    except OSError:
        pass  # gone

def dir_stats(path):
    n, b = 0, 0
    for root, _dirs, files in os.walk(path):
        for fn in files:
            try:
                b += os.stat(os.path.join(root, fn)).st_size
                n += 1
            except OSError:
                pass
    return n, b

def check(d, restarts, alerted):
    name = d["name"]
    if not (os.path.exists(d["findings"]) and os.path.isdir(d["dir"])):
        return "WAITING"  # not documented/launched yet; adopt when it appears
    pid = pid_alive(d["pid"])
    age = time.time() - os.stat(d["log"]).st_mtime if os.path.exists(d["log"]) else 1e9
    if pid and age <= d["stale"]:
        alerted.discard(name)
        return "OK pid=%d hb_age=%ds" % (pid, age)
    reason = ("dead (no live pid)" if not pid
              else "stalled (pid=%d alive, heartbeat %.0fs old > %ds)" % (pid, age, d["stale"]))
    now = time.time()
    restarts[name] = [t for t in restarts.get(name, []) if now - t < 3600]
    if len(restarts[name]) >= MAX_RESTARTS_PER_HR:
        if name not in alerted:
            log("ALERT %s: %s but %d restarts in last hour — standing down" %
                (name, reason, len(restarts[name])))
            alerted.add(name)
        return "ALERTED"
    if pid:
        kill_pid(pid)
    log("RESTART %s: %s -> %s" % (name, reason, d["start"]))
    subprocess.Popen(d["start"], shell=True, start_new_session=True,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    restarts[name].append(now)
    return "RESTARTED"

def main():
    os.makedirs(BASE, exist_ok=True)
    mypid = BASE + "/watchdog.pid"
    other = pid_alive(mypid)
    if other and other != os.getpid():
        print("watchdog already running (pid %d)" % other); sys.exit(1)
    open(mypid, "w").write(str(os.getpid()))
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: (log("STOP pid=%d" % os.getpid()),
                                       os.path.exists(mypid) and os.remove(mypid),
                                       sys.exit(0)))
    log("START pid=%d cycle=%ds daemons=%s" % (os.getpid(), CYCLE,
        ",".join(x["name"] for x in DAEMONS)))
    restarts, alerted, last_snap = {}, set(), 0.0
    while True:
        states = []
        for d in DAEMONS:
            try:
                states.append("%s=%s" % (d["name"], check(d, restarts, alerted)))
            except Exception as e:
                states.append("%s=ERROR(%s)" % (d["name"], e))
        log("CYCLE " + " | ".join(states))
        if time.time() - last_snap >= SNAP_EVERY:
            last_snap = time.time()
            new = not os.path.exists(BASE + "/usage.csv")
            with open(BASE + "/usage.csv", "a") as f:
                if new:
                    f.write("ts_utc,dir,files,bytes\n")
                for d in DAEMONS:
                    if os.path.isdir(d["dir"]):
                        n, b = dir_stats(d["dir"])
                        f.write("%s,%s,%d,%d\n" % (time.strftime(
                            "%Y-%m-%dT%H:%M:%SZ", time.gmtime()), d["dir"], n, b))
        time.sleep(CYCLE)

if __name__ == "__main__":
    main()

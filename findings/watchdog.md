# watchdog — infrastructure supervisor for the night's data daemons

**Study type:** infrastructure (no hypothesis — keeps the four data-capture
daemons alive unattended so every other study's history keeps accruing).

## What it does (code: research/watchdog.py, ~150 lines, stdlib only)

Every 120s, for each known daemon, checks (a) process alive per its PID file
(`os.kill(pid,0)`), (b) heartbeat freshness = mtime of the daemon's log file
(every daemon writes a heartbeat line each cycle, so log mtime == last
heartbeat). On failure it SIGTERMs any stalled remnant (SIGKILL after 8s),
restarts via the daemon's own documented start command, and logs
`RESTART <name>: <reason>` to `data/watchdog/watchdog.log`. Cap: **3 restarts
per daemon per rolling hour**, then one `ALERT` line and it stands down on
that daemon until restarts age out of the window (other daemons unaffected).
Every 300s it appends a per-data-dir disk snapshot (file count + bytes) to
`data/watchdog/usage.csv` — early warning for runaway growth. It rotates and
deletes NOTHING — recorders own their files.

### Supervised daemons (start commands taken from each daemon's findings doc)

| daemon | pid file | heartbeat log | cadence | stale threshold |
|---|---|---|---|---|
| recorder (HL) | data/recorder/recorder.pid | recorder.log | 60s | 300s |
| recorder2 (options/Kalshi/PM) | data/recorder2/recorder2.pid | recorder2.log | 60s | 300s |
| paper (HL basket tracker) | data/paper/paper.pid | paper.log | 600s | 1500s |
| pegmon (Unit peg monitor) | data/pegmon/pegmon.pid | pegmon.log | 300s | 900s |

Deviation from the task's flat "5 minutes": a flat 300s threshold would
restart the healthy paper tracker every cycle (its heartbeat is 10-minutely;
observed healthy hb_age=304s on the first live check). Thresholds are sized
at ~2.5-3x each daemon's cadence instead. A daemon whose findings doc or data
dir does not exist yet reports `WAITING` and is adopted automatically once
both appear (config also honors `WATCHDOG_CONFIG` env for new daemons).

Restart semantics are safe per each daemon's own docs: recorder/recorder2
resume appending (gzip multi-member files read fine), paper_tracker reloads
state.json and never re-enters positions, pegmon is stateless.

## Verification (all on a THROWAWAY dummy daemon in scratchpad — real
recorders never touched; watchdog pointed at it via WATCHDOG_CONFIG /
WATCHDOG_DIR / 5s cycle)

1. **Healthy:** 3 cycles `dummy=OK pid=... hb_age=0-1s`.
2. **Dead-process test:** `kill -9` dummy → next cycle
   `RESTART dummy: dead (no live pid)` → new pid, OK again. PASS.
3. **Simulated stall:** `kill -STOP` dummy (pid alive, heartbeat frozen) →
   `RESTART dummy: stalled (pid=462811 alive, heartbeat 9s old > 8s)` —
   watchdog SIGTERM→SIGKILLed the stopped process and restarted it. PASS.
4. **Restart cap:** start command swapped for `true` (restart never
   succeeds), daemon killed → exactly 3 RESTART lines, then
   `ALERT dummy: ... 3 restarts in last hour — standing down`, then silent
   `ALERTED` cycles. PASS.
5. **Clean shutdown:** SIGTERM → `STOP pid=...`, pid file removed. PASS.
6. **Live:** launched detached (setsid+nohup, pid file
   data/watchdog/watchdog.pid) at 2026-08-23T07:11:30Z; first cycles show all
   four real daemons OK (recorder hb 28s, recorder2 25s, paper 304s, pegmon
   138s) and usage.csv accruing snapshots for all four data dirs. >=2 real
   cycles verified before this doc was finalized.

## Operations

```bash
# start
cd /home/user/quant && mkdir -p data/watchdog && setsid nohup \
  .venv/bin/python research/watchdog.py >> data/watchdog/watchdog.out 2>&1 < /dev/null &
# health
tail -f /home/user/quant/data/watchdog/watchdog.log   # CYCLE/RESTART/ALERT lines
# stop (does NOT stop the supervised daemons)
kill $(cat /home/user/quant/data/watchdog/watchdog.pid)
```

A second launch refuses to start if the pid file points at a live process.

## Caveats (honesty)

- The watchdog is itself unsupervised (who watches the watchdog) and nothing
  survives a reboot — no cron/systemd on this box was assumed; a single
  `@reboot` cron entry starting the watchdog (which then revives the rest)
  is the natural next step.
- Log-mtime freshness conflates "heartbeat" with "any log write"; all four
  daemons only write their log on heartbeat/events, so in practice mtime ==
  heartbeat. A daemon spinning while still logging would evade detection.
- ALERT lines only live in watchdog.log; nothing pages a human (same gap as
  pegmon's alerts — one tail-based hook could watch both).
- Restart uses the documented commands verbatim; if a daemon's own study
  changes its launch procedure, its findings doc and this config must move
  together.

VERDICT: DONE — watchdog live (pid file data/watchdog/watchdog.pid), supervising all four data daemons at 120s cadence with per-daemon staleness thresholds; dead-process, stall, restart-cap/ALERT, and clean-stop behaviors each verified on a throwaway dummy daemon, and 5-min disk/file-count snapshots accruing to data/watchdog/usage.csv.

## Follow-ups

- `@reboot` cron entry for the watchdog → full-stack reboot persistence.
- Page-on-ALERT hook (also covering pegmon ALERT lines).
- Weekly glance at usage.csv growth slopes vs the recorders' projected
  ~2.5 + ~7 GB/month; alert if slope doubles.

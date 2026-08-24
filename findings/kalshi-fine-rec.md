# kalshi-fine-rec — fine-grained KXBTC15M book recorder + live shadow-queue simulator

**Study type:** infrastructure + forward measurement — THE deployment gate of
`findings/kalshi-flb-maker.md` (its two weakest inputs were (1) displayed depth
from only 3h of books and (2) an assumed pro-rata queue share; this study
measures both, market by market, from 2026-08-23 forward).
**Code:** `research/kalshi_fine_recorder.py` (daemon) +
`research/shadow_ladder.py` (simulator library, unit-tested).
**Data:** `data/kalshi-fine/` (owned by this study).
No orders are ever sent — every order is virtual; research/simulation only.

## Part 1 — recorder

Records, via the public Kalshi API (api.elections.kalshi.com, direct, no
proxy):

| stream | cadence | content |
|---|---|---|
| `book` | **5s** while >4 min to close (the 11-17c ladder's active window), **10s** in the last 4 min | full `/markets/{t}/orderbook` of the ACTIVE KXBTC15M market (earliest close_time), tag `role=active`; plus the NEXT market's book every 30s (`role=next`) |
| `trades` | every cycle | new prints from `/markets/trades` (min_ts + trade_id dedupe, ≤3 pages×1000/cycle), stored chronologically |
| `mkts` | 60s | the open-market listing (strikes, close times, top-of-book) |

- Files: gzip JSONL per stream per hour, `data/kalshi-fine/YYYY-MM-DD/
  <stream>_YYYYMMDD_HH.jsonl.gz`, record format `{"t": ms, tags, "d": payload}`
  (same convention as recorder2). Sync-flushed per record; **files contain
  multiple gzip members after a restart** — read with a `zlib.decompressobj(47)`
  loop over `unused_data`, not a single decompressobj call.
- Rotation at each 15-min boundary. Observed quirk: at the boundary the listing
  takes ~20-35s to flip the next market to `status=active`; the daemon retries
  each cycle and started the first market at tte=866s.
- Heartbeat every 60s to `data/kalshi-fine/kalshi_fine.log` (records/min per
  stream, shadow state, pending settlements, 429s/spacing, disk). PID file
  `kalshi_fine.pid`; SIGTERM/SIGINT exit cleanly (verified); a second launch
  refuses if the pid is live.
- Pacing: adaptive Pacer copied from the recorder2 pattern
  (findings/snapshot-recorder.md), floor **0.30s**, 429 ⇒ ×1.3 backoff (cap
  1.5s). Adds ~0.4-0.6 req/s to this IP's Kalshi budget.
  **Coexistence with recorder2 verified:** recorder2's cumulative kalshi_429
  stayed flat (146 before and after launch, spacing at its 0.20s floor,
  kalshi_hourly still ~190 recs/min, errors_cum unchanged); this daemon itself
  has 429=0 at 0.30s spacing.
- Disk: ~0.05 MB/min in the first hour (≈3 MB/h, ~2 GB/mo) — trades dominate
  (~1,000-1,900 prints/min on the active market). 1.4 TB free.

## Part 2 — shadow-queue simulator (research/shadow_ladder.py)

Virtual maker ladder per the FLB study's policy, with a **measured** queue
position instead of the study's pro-rata stand-in:

- Levels: asks at **11-17c, both sides**, sizes **S=250 and S=1000** simulated
  in parallel (queue position is size-independent and shared).
- **Activation** (study rule): level (side s, p) activates on the first
  observed print of side s strictly below p−1c — a real sell-limit at p would
  rest, not cross. Only while >4 min to close.
- **Queue:** at activation, `ahead0` := displayed depth at our price from the
  latest book snapshot (sellers of s at p = opposite side's displayed bids at
  100−p, aggregated per whole cent). Every later snapshot tightens
  `ahead := min(ahead, displayed)` (displayed depth is an upper bound on
  ahead — credits cancels in front). Prints where a taker buys s in our cent
  bucket [p, p+0.9c] consume `ahead` first, remainder fills us.
- **Cross-through** (the study's adverse rule, conceding every cancel race):
  ANY print of side s at ≥ p+1c fills the whole remainder at p.
- **Cancel at T-4min** (study tau_stop=4); marks to settlement:
  P&L = fills × (p − 100·win(s)) cents, maker fee 0 (verified in the study).
- Only markets observed from ≥14 min to close are shadowed (clean full-window
  sample); everything is still recorded regardless. A market in flight when
  the daemon dies is abandoned and never counted (logged `STOP-ABANDON`).
- Settlement: after close the market is polled (~30s) until `result` ∈
  {yes,no}; pending list survives restarts (`state.json`, atomic writes).
  Each settled market appends one record to **`data/kalshi-fine/
  shadow_pnl.jsonl`** (per-level detail: ahead0, bucket prints, normal vs
  cross fills per S, plus per-S pnl_c / fills / fill_wins) and rebuilds the
  **`data/kalshi-fine/SHADOW_STATUS.md`** scoreboard: markets shadowed,
  contracts filled (and share from cross-throughs), **fill-conditioned win
  rate vs the study's 10.4%**, net P&L at S=250 and S=1000.

Unit tests (run at build time, all pass): multi-level activation cascade,
queue decrement + book tightening, price-priority bucket fills, cross-through
fill-in-full, post-cancel inertness, no activation inside T-4, settlement
P&L both outcomes, void ⇒ zero P&L.

### What this measures that the study assumed
1. Real displayed-depth distribution per market-minute at 11-17c (study: one
   3-hour median, D≈1,700). First live book already shows NO-side ladder depth
   1,865-3,608/level — i.e. the study's D may be ~1.3-2x too small at times,
   which shrinks $/month proportionally (EV/ct unchanged).
2. Real queue share: `ahead0` + tape decrements + book tightening vs the
   assumed S/(S+D) pro-rata.
3. Frequency and size of cross-through catastrophes market-by-market.

## Verification (live, 2026-08-23)

- 40s foreground shakedown, then detached launch 08:04:53Z (pid 513950;
  restarted cleanly at 08:45 for a cosmetic fix — current pid in
  `data/kalshi-fine/kalshi_fine.pid`).
- Streams: book 12-13 recs/min at 5s cadence, trades 900-1,900 prints/min
  ingested, mkts 1/min; api_errs only the 3 expected boundary retries; 0 429s.
- Rotation across the 08:15:00Z boundary verified live: `SKIP-PARTIAL` on the
  mid-window market at launch, 3 retry cycles while the listing flipped, then
  `SHADOW-START KXBTC15M-26AUG230430-30 close=08:30Z tte=866s` — >5 min of
  healthy heartbeats on both sides of the rotation.
- Gzip streams decode-checked mid-write (multi-member read); book depths
  cross-checked against the raw yes/no bid arrays.
- **Full shadow pipeline verified on the first two markets:**
  - `KXBTC15M-26AUG230430-30`: no side ever printed <16c → zero activations
    (policy correctly stayed out), CANCEL-T4 at tte=239s, ROTATE at 08:30:00,
    SETTLED (result=yes) 42s after close, record appended, scoreboard rebuilt.
  - `KXBTC15M-26AUG230445-45`: NO-side ladder activated; per-level detail
    shows every mechanic working: no@13c ahead0=1,012 consumed by 2,027
    bucket contracts → 1,000 normal fill; no@15c 217 normal + 783
    cross-through; no@16c pure cross-through (zero bucket prints — book
    lifted straight through); no@14c ahead tightened 2,827→1,447 by book
    deltas but the queue never reached us → 0 fill (exactly the queue-share
    reality the study could not observe). Result=yes (sold NO lost) →
    **+$152.50 at S=250, +$610 at S=1000** on 1,000/4,000 filled contracts,
    fill-conditioned win rate 0% so far (n=2 markets — pure anecdote).
- **Restart resilience verified live:** daemon stopped in the dead window at
  the 08:45:00 rotation (graceful STOP), relaunched 14s later (new pid
  552970); the new process settled the previous market from `state.json` and
  started shadowing the next market at tte=884s — zero markets lost.
- recorder2 after 40 min of co-running: 429 rate ~0.5/min (vs ~1.0/min
  pre-launch baseline), errors_cum +1, all streams at full rate.
- Measured depth, first hours: ahead0 at activated 11-17c levels was
  1,012-3,874 contracts — frequently 1.3-2.3x the study's 1,700 median
  (its flagged weakest input). The forward distribution is now accruing.

## Watchdog registration — PARTIAL (permission-blocked)

Both adoption artifacts exist (this findings doc + `data/kalshi-fine/`), and a
**merged 5-daemon config is staged at `data/kalshi-fine/watchdog_config.json`**
(the 4 existing entries verbatim + `kalshi_fine`, stale=300s vs the 60s
heartbeat). But the running watchdog loads its daemon list once at start, and
this session's permission system **blocked both restarting the main watchdog
and launching a solo watchdog instance** (WATCHDOG_CONFIG env hook). So the
daemon is currently UNSUPERVISED. To complete adoption, the operator runs:

```bash
kill $(cat /home/user/quant/data/watchdog/watchdog.pid)   # graceful; supervised daemons unaffected
cd /home/user/quant && WATCHDOG_CONFIG=/home/user/quant/data/kalshi-fine/watchdog_config.json \
  setsid nohup .venv/bin/python research/watchdog.py >> data/watchdog/watchdog.out 2>&1 < /dev/null &
tail -f data/watchdog/watchdog.log   # expect kalshi_fine=OK (WAITING if findings/data dir were missing)
```

## Ops

```bash
# start (detached)
cd /home/user/quant && setsid nohup .venv/bin/python research/kalshi_fine_recorder.py \
    >> data/kalshi-fine/kalshi_fine.out 2>&1 < /dev/null &
# health
tail -f /home/user/quant/data/kalshi-fine/kalshi_fine.log
cat /home/user/quant/data/kalshi-fine/SHADOW_STATUS.md
# stop (graceful; in-flight shadow market is abandoned + logged, never counted)
kill $(cat /home/user/quant/data/kalshi-fine/kalshi_fine.pid)
```

## Honesty / caveats

1. **Book cadence bounds queue precision.** ahead0 comes from a snapshot ≤5s
   old; cancels in front are only credited at snapshot granularity, and
   invisible cancels behind-then-ahead reshuffles don't exist on Kalshi
   (price-time), so `ahead` is an upper bound between snapshots —
   fills are understated, which is the conservative direction. Cross-throughs
   (fill-in-full) are unaffected.
2. **Cent aggregation:** Kalshi books/prints carry deci-cent prices; depth and
   prints are bucketed per whole cent exactly as in the FLB study (our exact-p
   ask is assumed to have priority over the rest of its bucket for fills, but
   sub-cent orders at p±0.x are counted into `ahead` — mildly conservative).
   Raw deci-cent books are recorded, so this can be refined offline later.
3. **Tape gap risk:** >3,000 new prints between polls would drop the middle
   (never seen: ~100-200/5s typical, burst headroom ~15x). Dropped prints
   understate fills (conservative).
4. If the daemon dies mid-market that market is dropped entirely (no
   selection bias — crashes are outcome-independent), and until watchdog
   adoption completes (see above) an overnight crash stops accrual.
5. The activation rule sees only prints observed after SHADOW-START (~866s to
   close), not the market's full pre-window history — same information a real
   bot deploying at rotation would have.
6. Shadow fills assume our size never changes taker behavior or other makers'
   quoting (same assumption as the study).
7. First-night sample will be tiny (n≈90/day); the scoreboard's win-rate
   comparison vs 10.4% needs ≥2-3 weeks (study: 54M contracts over 9.5 weeks)
   before it can confirm or kill the edge. Do not read day-one P&L as signal.

## VERDICT: DONE — fine recorder + live shadow-queue simulator running as one daemon (pid file data/kalshi-fine/kalshi_fine.pid) with 5s/10s adaptive book cadence, full tape ingestion, and a unit-tested measured-queue ladder (11-17c both sides, S=250/1000, cancel T-4, cross-through concession, mark-to-settlement) appending per-market results to shadow_pnl.jsonl + SHADOW_STATUS.md; verified >5 min across the 08:15Z rotation with recorder2 unharmed (429s flat); watchdog adoption artifacts staged but the supervisor restart itself was permission-blocked — one documented operator command completes it.

## Follow-ups
1. After ~1 week: re-run the FLB policy sim with per-market-minute measured D
   (from `book`) instead of the 3h median; compare measured queue share vs the
   assumed 13% (S=250) — this closes deployment gate #1.
2. Nightly: compare shadow fill-conditioned win rate + EV/ct vs the study's
   +2.4-2.6c (S=250/1000); 2-3 weeks of markets ≈ 1,800-2,700 events.
3. Add a cancel-on-spot overlay to the shadow sim (Binance 1s spot vs strike)
   to test recovering part of the −8.4c endgame band.
4. Merge `watchdog_config.json` into the main watchdog at its next restart
   (command above) — until then the daemon is unsupervised.
5. Watch `/series/fee_changes?series_ticker=KXBTC15M` weekly — a maker-fee
   introduction kills the whole edge.

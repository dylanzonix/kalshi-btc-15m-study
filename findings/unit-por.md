# Unit protocol DIY proof-of-reserves + custodian stress monitor (hypothesis 17)

## Hypothesis
The HL basket's long legs (UBTC UETH USOL UFART UPUMP UZEC) are Unit
lock-and-mint claims with no published PoR (depth audit). Can an outsider
verify backing from public data alone — and if not fully, can custodian
stress at least be detected early?

## Part 1 — DIY proof-of-reserves (code: research/unit_por.py; reports/unit_por.csv)

### What IS public (docs.hyperunit.xyz, fetched 2026-08-23)
- **Per-chain treasury addresses** at developers/key-addresses/mainnet:
  BTC `bc1pdwu79dady576y3fupmm82m3g7p2p9f6hgyeqy0tdg7ztxg7xrayqlkl8j9`,
  ETH `0xBEa9f7FD27f4EE20066F18DEF0bc586eC221055A`,
  SOL `9SLPTL41SPsYkgdsMzdfJsxymEANKr5bYoBsQzJyKpKS`,
  ZEC (transparent) `t1KbKkQ7WisJF52sSepMjYokQJbkJCJ1i3C`,
  plus per-chain HyperCore system addresses and the 3 guardian pubkeys
  (unit-node, hl-node, field-node; 2-of-3 MPC/TSS).
- **Deposit addresses are per-user**: `GET /gen/:src/:dst/:asset/:dst_addr`
  derives a deposit address tied to one HL account, integrity checkable
  against the guardian pubkeys. An outsider CANNOT enumerate all user
  deposit addresses — so unswept deposit float is invisible to us and our
  reserve sum is a LOWER bound.
- No PoR page, no third-party audit report anywhere in the docs
  (unchanged from the depth audit).

### Method — the supply side needs care
HL `tokenDetails.totalSupply` is useless for PoR: each Unit token's genesis
mints the FULL max supply (e.g. 21M UBTC) to Unit's system address; tokens
reach users only against native deposits. So
`outstanding = genesis − Σ(balances at Unit's HyperCore system addrs + deployer)`,
queried live via `spotClearinghouseState`. Native reserves summed at the
published treasuries via free explorers (blockstream.info; publicnode ETH
RPC; public Solana RPC — SPL Token AND Token-2022 programs, PUMP is
Token-2022; 3xpl public test token for ZEC — blockchair rate-limited us).

### Results (2026-08-23 ~06:50 UTC, single snapshot)

| token | outstanding | native reserve | coverage | outstanding $ | gap $ |
|---|---:|---:|---:|---:|---:|
| UBTC  | 5,964.07 | 5,963.60 | **99.99%** | 454.4M | −35.7k |
| UETH  | 52,675.6 | 52,653.7 | **99.96%** | 125.9M | −52.4k |
| USOL  | 296,361 | 298,031 | **100.56%** | 27.3M | +154.1k |
| UPUMP | 8.648B | 8.652B | **100.05%** | 43.6M | +22.4k |
| UFART | 96.06M | 96.09M | **100.03%** | 16.6M | +4.3k |
| UZEC  | 82,886.7 | 82,838.4 | **99.94%** | 65.4M | −38.1k |

**All six tokens are ~fully backed at the published treasuries alone** —
$733M of wrapped supply vs $733M visible reserves, every coverage within
[99.94%, 100.56%]. The match to 3-4 significant digits is itself strong
evidence the published addresses really are the reserves (a stale or fake
address would not track outstanding supply this closely — the BTC treasury
has 41k+ txs of sweep/withdraw flow).

Residuals are economically nil and have mundane explanations: the three
small deficits (≤6bps: UBTC −$36k, UETH −$52k, UZEC −$38k) are within
unswept-per-user-deposit float (invisible to us, adds TO reserves),
in-flight operations, and native network fees paid from the treasury; the
overages (USOL +0.56%) are fee income/gas float held in the same wallet.
Snapshot skew: supply and balances fetched seconds apart on moving chains.

### What remains UNVERIFIABLE by an outsider (this prices the residual risk)
1. **Custody quality, not quantity**: reserves sit behind a 2-of-3 MPC among
   Unit / Hyperliquid / Infinite Field. Coverage says nothing about key
   compromise, guardian collusion, or seizure. No third-party audit exists.
2. **Unswept per-user deposit addresses** cannot be enumerated, only implied.
3. **ZEC**: today the treasury is a transparent t-address (auditable); if
   Unit ever swept into the shielded pool, this check goes dark by design.
4. **Point-in-time only**: a borrowed-coins window dressing attack can't be
   excluded by one snapshot — hence the monitor (Part 2) and re-running
   unit_por.py periodically (it is idempotent and takes ~30s).
5. **XMR1 (Wagyu) — no PoR possible ever**: Monero is opaque by design and
   the custodian is a single pseudonymous operator. Monitoring the market
   discount is the ONLY instrument; hence it is in the monitor too.

## Part 2 — peg/custodian-stress monitor (research/peg_monitor.py, daemon)

Running daemon (nohup, pid file data/pegmon/pegmon.pid): every 5 min records
HL spot mid of UBTC UETH USOL UZEC XMR1 vs same asset's Kraken USD mid
(direct API, reachable from this box) to data/pegmon/peg_data.csv, heartbeat
to data/pegmon/pegmon.log; logs level-`ALERT` when a coin trades >50bps
BELOW Kraken for 3 consecutive readings (15 min) — a persistent wrapped-token
discount that arbs refuse to close is the classic redemption-doubt signal
(cf. XMR1's June redemption pause, stETH 2022). Alert logic covered by
`--selftest` (fires only on 3rd consecutive deep reading, resets on
recovery). Verified live: 4 fast cycles (12s interval) + >=3 real 5-min
cycles, deviations +0..+16bps premium — consistent with the depth audit's
30d peg stats, no false alerts.

## Caveats
- One reserve snapshot, one afternoon. Coverage should be re-sampled (the
  script is cheap) before any deployment decision; a cron-style weekly rerun
  appended to reports/unit_por.csv would give a time series.
- 3xpl ZEC balance via their public test token — a courtesy endpoint that
  may vanish; blockchair (keyless) blacklisted our IP on first request.
- Mid-vs-mid peg compare across venues has ±few-bps noise in fast markets;
  the 50bps x 15min threshold is far above it.
- The monitor detects stress, it does not prevent loss: at 50bps discount
  the exit already costs ~0.5% + spreads. It compresses reaction time from
  "whenever we next look" to 15 minutes.

## VERDICT: ALIVE — an outsider CAN verify Unit reserve quantity: all six basket tokens are 99.94-100.56% backed at Unit's published per-chain treasuries ($733M wrapped vs $733M on-chain, gaps ≤$52k ≈ ≤6bps), converting the depth audit's "unaudited custody" from unknown to quantity-verified-but-custody-unaudited; the 5-min peg monitor (>50bps discount x3 readings) is live as the early-warning layer, and XMR1 remains unverifiable by design.

## Follow-ups
1. Weekly unit_por.py rerun (append mode) → coverage time series; alert if
   any coverage < 99% (would catch window dressing or a quiet drain).
2. Verify guardian signatures on a sample generated deposit address against
   the published pubkeys (closes the "are these really Unit's addresses"
   loop cryptographically rather than statistically).
3. Wire pegmon ALERT lines to something that pages (the log is only useful
   if read); a tail-based hook is trivial.
4. Unit tail-risk sizing (depth-audit follow-up #3) can now use a hard
   number: quantity risk ~0, custody/key risk remains → size Unit exposure
   as unsecured-custodian credit, not as unbacked-token risk.

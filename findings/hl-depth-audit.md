# HL pockets executability audit — depth + spot-token backing (hypothesis 14)

## Hypothesis
The 8 spot-hedgeable HL carry pockets (findings/hl_carry_scan.md, ~$172k/yr
hedged) survive contact with (A) real order-book depth at wave-1 position sizes
and (B) scrutiny of what the spot tokens actually are.

## Method
**A. Depth.** Perp books: 596-602 recorded 20-level snapshots/coin from our own
recorder (data/recorder/2026-08-23/l2book_*, ~7s cadence, 05:32-06:50 UTC) plus
12 live aggregated (nSigFigs) snapshots to see past the 20-level truncation.
Spot books: 13 full-precision + 12 aggregated live l2Book snapshots per pair
(spot pairs = "@index" from spotMeta), collected 06:30-06:45 UTC at 1.3s
request spacing (recorder took only 3 extra 429s, absorbed). Both book sources
are lower bounds on band depth (fine = 20-level truncation; aggregated = prices
round away from mid), so band depth = max(fine, agg), monotonic across bands;
no band ended up flagged as still-truncated. Slippage = VWAP walk of the median
book in the strategy's entry direction (short perp -> sell bids; long spot ->
buy asks) at full / half / quarter of the wave-1 hedged size
(min(perp deployable, 1% spot day volume); LIT/NEAR: perp deployable).
Code research/hl_depth.py, output reports/hl_depth.csv (+ hl_depth_peg.csv).

**B. Backing.** spotMeta token identity + issuer docs/news via web, plus peg
history: HL spot 1h closes vs Kraken USD closes (30d, 721 hourly obs/coin) and
XMR1 daily vs Kraken back to its 2025-12-18 listing (249 days).

## A. Depth results (median book, USD)

| coin | leg | spread bps | within 10bps (bid/ask) | within 50bps | target $ | slip full/quarter bps | clip@10bps |
|------|-----|-----:|---------------:|-------------:|--------:|--------------:|-----------:|
| BTC | perp | 0.13 | 22.4M / 15.5M | 70M / 89M | 350k | 0.1 / 0.1 | 3.0M |
| BTC | spot UBTC | 0.13 | 464k / 982k | 2.1M / 2.1M | 350k | 1.6 / 0.6 | 462k |
| ETH | perp | 0.42 | 7.1M / 7.0M | 37M / 28M | 208k | 0.3 / 0.2 | 7.0M |
| ETH | spot UETH | 0.42 | 328k / 368k | 599k / 856k | 208k | 4.4 / 2.3 | 383k |
| HYPE | perp | 0.13 | 306k / 156k | 3.3M / 3.0M | 1.21M | 18.0 / 6.6 | 101k |
| HYPE | spot | 0.13 | 276k / 480k | 1.0M / 2.0M | 1.21M | 17.8 / 1.6 | 480k |
| ZEC | perp | 0.38 | 131k / 256k | 1.4M / 1.4M | 127k | 4.4 / 2.2 | 132k |
| ZEC | spot UZEC | 0.13 | 13k / 16k | 94k / 294k | 127k | 18.9 / 8.6 | 36k |
| SOL | perp | 0.11 | 1.2M / 762k | 11M / 9.7M | 180k | 1.1 / 0.1 | 300k |
| SOL | spot USOL | 1.3 | 69k / 105k | 307k / 331k | 180k | 12.2 / 3.8 | 122k |
| LIT | perp | 3.9 | 8k / 14k | 209k / 243k | 202k | 31.7 / 16.3 | 17k |
| NEAR | perp | 0.55 | 33k / 104k | 359k / 439k | 168k | 19.3 / 7.3 | 57k |
| XMR | perp | 2.1 | 40k / 25k | 125k / 217k | 46k | 6.1 / 3.2 | 48k |
| XMR | spot XMR1 | **20.1** | **0 / 0** | 87k / 51k | 46k | 37.9 / 34.3 | **0** |
| FARTCOIN | perp | 2.3 | 9k / 7k | 187k / 157k | 24k | 10.4 / 6.5 | 19k |
| FARTCOIN | spot UFART | 9.2 | 1.3k / 1.5k | 22k / 19k | 24k | 43.8 / 16.0 | 3k |
| PUMP | perp | 2.1 | 32k / 41k | 205k / 201k | 86k | 12.3 / 6.2 | 63k |
| PUMP | spot UPUMP | 7.7 | 6k / 5k | 47k / 49k | 86k | 55.2 / 15.6 | 11k |

All fills complete inside the visible book (fill=1.0 everywhere). **The spot
leg is the constraint on every pair**: spot books hold 5-50x less than perp
books for the same coin within 10-25bps.

**Round-trip execution cost vs carry** (entry+exit, both legs, measured slip
floored at 2bps + fees 5bps/side perp, 7bps/side spot; net carry = 90d ann - 2%):

| coin | size $ | round-trip bps | net carry %/yr | weeks to break even |
|------|-------:|------:|------:|-----:|
| BTC | 350k | 32 | 5.2 | 3.2 |
| ETH | 208k | 37 | 5.0 | 3.8 |
| HYPE | 1.21M | 96 | 9.4 | 5.3 |
| ZEC | 127k | 71 | 3.3 | 11.1 |
| SOL | 180k | 52 | 1.5 | 18.3 |
| XMR | 46k | 112 | 27.1 | 2.1 |
| FARTCOIN | 24k | 132 | 13.5 | 5.1 |
| PUMP | 86k | 159 | 8.4 | 9.9 |

Depth alone kills nothing: every pocket repays round-trip costs in 2-18 weeks
of carry at FULL wave-1 size. HYPE at $1.2M costs ~1% one-off (5.3 weeks) and
its 10bps clips are ~$100k perp / ~$480k spot — enter in ~10 clips over
minutes-to-hours, easily. SOL (18 wks vs 46% sign consistency) is marginal on
economics, not depth.

## B. What the spot tokens actually are

- **HYPE spot** — the chain's native asset, no bridge. **Trust-minimized.**
  30d spot-vs-perp basis: median +2.2bps, p5/p95 -7/+7bps. Cleanest hedge.
- **UBTC UETH USOL UZEC UFART UPUMP — Unit protocol (hyperunit.xyz)**:
  lock-and-mint claims on native assets held by a 2-of-3 guardian MPC/TSS set
  (Unit, Hyperliquid, Infinite Field). It is THE canonical HL spot infra
  (UBTC/UETH are the top spot markets), but: guardian operators are a small
  permissioned set, **no publicly confirmed third-party audit, no
  user-verifiable proof-of-reserves API found**. 30d hourly peg vs Kraken:
  UBTC median +0.9bps (p5/p95 -1.9/+3.6, max 9.6); UETH +1.9 (-2.2/+5.4);
  USOL +1.4 (-5.4/+8.7); UZEC +2.9 (-19/+35, max 747bps in one fast-move hour);
  UFART (-48/+45); UPUMP (-22/+24). Majors peg tightly; long-tail Unit tokens
  wobble tens of bps hourly (partly candle-timing artifact vs Kraken in fast
  markets). **Custodial-but-reputable**: bridge failure = lose the spot leg
  while short the perp.
- **XMR1 — Wagyu.xyz** ("XMR - Wagyu.xyz" in spotMeta): Monero has no native
  bridge; XMR1 is an IOU minted by a **single pseudonymous operator
  (@PerpetualCow)** who custodies the XMR. Launched Jan 2026, ~$700M cumulative
  flow claimed. **The XMR1->native-XMR redemption path was paused for ~2.5
  weeks (mid-June to 2026-07-07)** with the operator silent from 06-19 to
  07-07, then blamed a DDoS and dismissed concerns as "FUD"; community
  reviewers (xmr.club) advised not to initiate swaps. Monero's opacity makes
  proof-of-reserves impossible by design. Remarkably the peg HELD through the
  incident (daily dev vs Kraken never worse than -180bps over 249 days,
  median +8bps) — but with redemptions paused the peg has no hard floor; it
  held on market-maker goodwill. **Unverifiable.**
- **LIT, NEAR** — no HL spot pair at all; unhedgeable on-venue (unchanged).

## Trust verdict per hedge leg
| leg | verdict |
|---|---|
| HYPE | trust-minimized (native) |
| UBTC UETH USOL UZEC | custodial-but-reputable (Unit 2-of-3 MPC, unaudited) |
| UFART UPUMP | custodial-but-reputable, thin books on top |
| XMR1 | **unverifiable — single pseudonymous custodian, redemption outage history** |
| LIT NEAR | no spot leg exists |

## Caveats (honesty)
- Spot books: n=13 fine + 12 aggregated snapshots over ~15 min, Sunday ~06:30
  UTC — a low-liquidity hour, single session. Medians are indicative, not a
  liquidity climatology; depth is likely better at US/EU hours. Perp medians
  are 600 snapshots but from the same 1.2h window.
- Slippage is a static book walk: no queue dynamics, no impact/refill, taker
  only. Working passive orders over hours would beat these numbers; a fast
  market would be worse.
- Peg stats compare hourly/daily closes across venues — timestamp mismatch in
  fast moves inflates the tails (UZEC 747bps max is one such hour).
- Fee assumptions (5bps perp / 7bps spot per side) are near HL's worst
  published taker tiers; volume discounts and maker fills improve them.
- Unit guardian claims are from issuer docs and secondary research, not
  verified on-chain by us.

## VERDICT: MIXED — depth kills nothing (every pocket repays round-trip execution in 2-18 weeks of carry at full wave-1 size, spot leg always the constraint at 5-50x thinner than the perp), but backing does: XMR1's +27%/yr hedge rests on a single pseudonymous custodian who already paused redemptions for 2.5 weeks in June-July, so the XMR pocket ($12.4k/yr) is uninvestable; the remaining ~$160k/yr (HYPE $114k on a native-asset hedge, BTC/ETH/ZEC/SOL/FARTCOIN/PUMP on unaudited-but-canonical Unit tokens) stands.

## Follow-ups
1. Re-measure spot depth at US afternoon / EU morning hours and across a week
   (recorder v2: add the 8 spot books to the l2book poll — small change to an
   already-running universe list).
2. HYPE walk-forward sim (wave-1 follow-up #1) can now use measured costs:
   96bps round trip at $1.2M, 10bps clips of ~$100-480k.
3. Unit tail-risk sizing: what fraction of a carry book should sit in Unit
   custody at once; check if Unit publishes reserve addresses on source chains
   (BTC/SOL are transparent chains — a DIY proof-of-reserves may be possible
   by summing guardian deposit addresses).
4. XMR1 discount monitor: if the pocket is revisited, first build a live
   XMR1/Kraken peg alarm; any structural discount >2% = custodian stress
   signal. Do not deploy before Wagyu has months of clean redemptions + PoR.

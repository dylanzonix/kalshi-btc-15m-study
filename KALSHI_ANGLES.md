# Kalshi BTC 15-min: the angle ledger

The campaign stops only when this file has no untested rows and no agent can
conceive a new one. Verdicts: ALIVE / DEAD / MIXED / BLOCKED / RUNNING / QUEUED.

## Settled before this campaign
| # | Angle | Verdict | Evidence |
|---|-------|---------|----------|
| P1 | Taker directional (vol model vs quote) | DEAD | mkt beats model, Brier .185; -0.8..-2.7c/ct all margins | findings/kalshi-backtest.md |
| P2 | Buying longshots | DEAD | fairly-to-over priced; buyers lose | findings/kalshi-backtest.md |
| P3 | Maker longshot ladder 11-17c | ALIVE→live test failing | +3.0c/ct backtest; live shadow 20.9% fill-win vs 10.4% modeled, -$73/mkt | findings/kalshi-flb-maker.md, data/kalshi-fine/SHADOW_STATUS.md |
| P4 | Cancel-on-spot-move / latency overlay | DEAD | negative in all 60 cells even at 0 latency | findings/cancel-overlay.md |
| P5 | Alt 15m series (ETH/SOL/XRP/DOGE) | DEAD | books 20-100x thinner; joint tail | findings/flb-multicoin.md |
| P6 | Cross-venue (Polymarket) binary arb | DEAD | non-complementary contracts; fees floor | findings/polymarket-updown.md |

## Wave A — the 12 core angles (RUNNING)
| # | Angle | Verdict |
|---|-------|---------|
| A1 | Terminal-minute settlement mechanics (60s TWAP congealing) | RUNNING |
| A2 | Ladder no-arb violations (monotonicity/vertical/butterfly/yes-no sum) | RUNNING |
| A3 | Term structure: 15m vs hourly consistency | RUNNING |
| A4 | Options-implied RV (Deribit/OKX vs Kalshi) | RUNNING |
| A5 | Maker grid, exhaustive sweep + multiplicity correction | RUNNING |
| A6 | Informed flow / toxicity in the Kalshi tape | RUNNING |
| A7 | Conditional calibration by regime | RUNNING |
| A8 | Stale quotes at seconds scale | RUNNING |
| A9 | Two-sided spread market making | RUNNING |
| A10 | Market lifecycle (open/death dynamics) | RUNNING |
| A11 | BRTI index construction & constituent lead-lag | RUNNING |
| A12 | Structures, combos, ranges, cross-asset | RUNNING |

## Wave B — angle discovery (RUNNING)
| # | Angle | Verdict |
|---|-------|---------|
| B1 | Literature + practitioner + Kalshi-docs sweep (angle generation) | RUNNING |
| B2 | Fee geometry: quadratic fee is 5x cheaper at the wings; re-run dead results there | RUNNING |
| B3 | Feed asymmetry: WS vs REST lead, CDN edge staleness, endpoint lag, cache headers | RUNNING |
| B4 | Counterparty identification, MM withdrawal patterns, DMM obligations | RUNNING |
| B5 | Settlement-window anomaly detection (defensive/integrity framing) | RUNNING |
| B6 | Binary's own microstructure (autocorr, book imbalance, overreaction) controlling for BTC | RUNNING |
| B7 | Cross-sectional joint surface fit, dispersion, cross-asset RV, Kelly portfolio | RUNNING |
| B8 | Honest ML attempt vs the market-mid baseline | RUNNING |

## Wave B — RESULTS (2026-08-24)
| # | Angle | Verdict | Key number |
|---|-------|---------|-----------|
| B1 | Literature sweep | DONE — MAJOR | GWU paper (313,972 disjoint contracts) confirms maker-side sign, but psi decays .048(2024)->.021(2025). Overturned 3 corpus assumptions: /historical/* gives 23,900 mkts over 257d (3.7x); BRTI 1s tape + accumulating 60s avg FREE on our key; LIP-subsidised 15m commodity siblings |
| B2 | Fee geometry (wings) | DEAD | moat falls 4.8x into wings but mispricing falls with it; ratio never >0.64; 0/48 cells survive BH; fee is concave => multi-leg reduction impossible by construction |
| B3 | Feed asymmetry | DEAD | WS leads REST by only 27ms (worth 0c). BUT: /markets summary is ~10s stale behind an app cache (median 1-3c, p90 5-8c off live book) — mandatory practice change: never price off /markets |
| B4 | Counterparty ID | DEAD (but decisive) | ONE disclosed subsidised DLP on crypto 15m (Provider Count 1, contract ends 2026-08-31), never withdraws, 1-tick spread 95.8% of snapshots. Passive edge +0.187c/ct [.115,.259] has HALVED since June; FLB band NEGATIVE for 2 weeks |
| B5 | Settlement-window anomaly | DEAD | window is 16-25% QUIETER than average minute; stake effect is 100% hour-boundary confound; binaries unhedgeable ($788M delta per $1M at T-60) so no hedging flow can exist |
| B6 | Binary own-microstructure | DEAD | OBI predicts next 6s (t=7.30) but half-life <6s and top/bottom deciles have 10-14 contract touches vs 2,700 median — signal lives where there is no size. Also: flagship edge halved at 6.9x sample, decaying -0.053c/week (t=-3.7), -1.51c most recent week |
| B7 | Cross-sectional / joint surface | MIXED | joint RN fit is a WORSE forecaster than raw quotes (Brier .0944 vs .0918); 2 genuine riskless arbs verified at 100.000% on 52,598 obs but cap ~$0.3-2.4k/month; 96 daily markets serially independent |
| B8 | Honest ML | DEAD | 7/8 model families lose OOS; best +0.00019 nats (t=0.56); all 88 P&L cells zero; detection floor 1.45c < 1.75c ATM fee |

## THE HEADLINE: three independent confirmations the flagship is dying
- B6 (6.9x sample): halved, -0.053c/week decay, -1.51c most recent week
- B4 (full 127M-print census): +0.187c/ct overall, halved since June, NEGATIVE 2 weeks
- B1 (GWU, disjoint 313,972 contracts): psi .048 -> .021 year over year
- Live shadow sim (data/kalshi-fine): -$73/market, 20.9% fill-win vs 10.4% modeled
=> The 11-17c maker ladder is not a live edge. Treat P3 as DEAD pending the 3.7x re-test.

## Wave C — queued (seeded from my own brainstorm; extend from wave B's new_angles)
| # | Angle | Note |
|---|-------|------|
| C1 | FLB time-series: is the longshot tilt decaying, stable, or growing? | Determines whether P3 is worth pursuing at all |
| C2 | Round-number strike effects (77,000 vs 76,943) | Behavioral clustering |
| C3 | Same-strike autocorrelation across consecutive 15m markets | Does mispricing persist market-to-market? |
| C4 | Fee-schedule change history as regime breaks (/series fee_changes) | Structural breaks in any backtest |
| C5 | Wash/self-trade detection — is the volume real? | Capacity estimates depend on it |
| C6 | Signal ensemble: combine all individually-dead weak signals | Jointly alive? |
| C7 | Ex-ante regime gating: identify subsets where edge>0 before the fact | "When not to trade" |
| C8 | Options as a HEDGE (not just a pricing reference) to isolate Kalshi edge | Changes risk profile of any position |
| C9 | Adverse-selection decomposition of maker P&L (spread vs selection vs inventory) | Which component is fixable? |
| C10 | Order-size optimization under ceil() in the fee formula | Minor but free |
| C11 | Kalshi order types: any resting/conditional order features that change the game | Read the API docs completely |
| C12 | Weekend/holiday MM absence — pricing quality when the pros are away | Cross-check with B4 |

## Rules
- Nothing enters "settled" without market-clustered t-stats, split-half, and
  fee-adjusted achievable fills.
- Every ALIVE goes to adversarial verification before it counts.
- New angles from any agent's `new_angles` field get appended to Wave C+.

## Direct analysis (done by main session during the 529 outage, 2026-08-24)
| Angle | Verdict | Key number |
|-------|---------|-----------|
| Flagship decay (verified by hand) | DEAD/decaying | +2.03c/ct pre-Aug10 (t=+4.18) -> -0.76c after; -0.064c/day (t=-2.78); vol ruled out (17.1bps profitable era vs 15.4 dead) | findings/DECAY-VERIFIED.md |
| Calibration (is 70c really 70%) | EFFICIENT | near-perfect at all horizons; Brier .186(T10)->.096(T2); sharper near expiry = uncertainty resolving, not skill |
| Binary-price momentum | DEAD | autocorr -0.0006; ride-the-move -0.012c/ct (t=-0.24); slight reversion if anything; 2x fee to trade |
| "Bet 90% every time" / favorite | DEAD (drift trap) | +2.70c up-favorites BUT -2.76c down-favorites = pure BTC +17.3% bull drift, not FLB edge; direction-neutral ~0 minus fee |
| Stop-loss overlay | DEAD (worse) | hold=-0.01c vs stop@85=-1.56c (t=-3.28); stop pays 2x fee + locks in recoverable losses; martingale => no exit rule adds EV |
| 99c+ -> zero reversals | calibrated tail | 6/2295 within 10min (0.26%), 1/2257 within 1min (0.04%); the 1: KXBTC15M-26JUL131645-45, photo finish, proxy 60s-avg $62,171 vs official BRTI $62,144.79 ($27 index gap flipped it) |
| Deep-longshot / near-strike overpricing | DEAD avg, faint lead | 0-1c longshots calibrated (0.6% vs 0.4%); 95-99c AT strike won 94.4% vs 97.3 priced (gap -2.9pp, t~-1.2, NOT sig); settlement noise symmetric = no side to bet; NEEDS real BRTI data to resolve |
| 3.7x historical corpus | BUILT | 18,062 markets to 2025-12-10 pulled (tapes+candles), ~$2 proxy; ready for full-history decay/calibration re-run |
| BRTI settlement recorder | LIVE | exact 1s BRTI+ETH prints capturing now (removes 0.74bps proxy error, 2% near-strike label noise) |

## Wave D RESULTS (2026-08-24) — including a correction to our own finding
| # | Angle | Verdict | Key number |
|---|-------|---------|-----------|
| D1 | DLP expiry catalyst | MIXED — CORRECTS US | Full-life (n=19,354, back to 2025-12-10): NO decay trend (-0.005c/day, t=-0.64). Our "decay" was a window artifact anchored on the Jun-Jul peak. DLP arrived Dec-Feb; edge peaked 5mo LATER => "DLP killed it" falsified. 8/31 is a program-wide rolling date, renewal is base rate, not a cliff |
| D2 | Reverse-engineer the MM model | DEAD (but valuable) | DLP mid = Phi(ln(S/K)/(sigma_eff*sqrt(tau-52s))), sigma_eff=1.07*trailing-15m RV, R2=0.994. TWAP-aware (settles the naive-vs-averaging question). 28 pre-registered blind-spot cells, BH-corrected: only the known FLB band survives, and it flips negative by T-3min |
| D3 | Volume authenticity | DEAD (capacity reality check) | Volume is REAL: tape reconciles to the cent 6,431/6,431, 0 wash signatures, OI-consistent. BUT effective capacity is ~500x below headline: ~1,000-2,750 ct at touch, ~7,238 ct to move ask 1c, ~$3.6k notional per cent. Every prior capacity estimate was optimistic |
| D4 | Boundary effects (tick/strike/ties) | see findings/kd-*.md | |
| D5 | Ensemble/gating | RETRY | blocked by transient classifier error |
| D6 | API surface | see findings/kd-api-surface.md | |

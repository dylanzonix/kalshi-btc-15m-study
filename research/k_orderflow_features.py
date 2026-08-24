"""
k-orderflow study: build per-market order-flow features from the KXBTC15M tape.

Single scan over data/kalshi_corpus/trades.parquet (127M prints), grouped by
ticker, computing trailing taker-imbalance / volume / count / large-print
features at several decision horizons tau (minutes to close). Joined with the
candle mid at tau and the official outcome.

Look-ahead safety: every feature at decision tau uses ONLY trades with
sec_to_close > tau*60 (strictly before the decision instant). The mid at tau
comes from the candle bucket ending at that instant (min_to_close == tau,
*_close fields). Fill prices for any taker action are the ask/bid at tau.

Output: reports/k_orderflow_feat.parquet (one row per market).
"""
import duckdb, sys

CORP = "data/kalshi_corpus"
OUT = "reports/k_orderflow_feat.parquet"

# decision horizons (minutes to close). trailing windows built per tau.
TAUS = [12, 10, 8, 6, 5, 4, 3, 2]
BIG = 800.0   # p99 print size per README; "large print" threshold

def build():
    con = duckdb.connect()
    con.execute("PRAGMA threads=8")

    # ---- per-market flow features, single scan ----
    # signed count: +count if taker bought YES, -count if bought NO
    parts = []
    for t in TAUS:
        s0 = t*60
        # trailing-since-open (all trades strictly before the decision instant)
        parts.append(f"sum(case when sec_to_close > {s0} then sgn else 0 end) as imb_all_{t}")
        parts.append(f"sum(case when sec_to_close > {s0} then count else 0 end) as vol_all_{t}")
        # trailing 3-min window
        parts.append(f"sum(case when sec_to_close > {s0} and sec_to_close <= {s0+180} then sgn else 0 end) as imb_3m_{t}")
        parts.append(f"sum(case when sec_to_close > {s0} and sec_to_close <= {s0+180} then count else 0 end) as vol_3m_{t}")
        parts.append(f"sum(case when sec_to_close > {s0} and sec_to_close <= {s0+180} then 1 else 0 end) as cnt_3m_{t}")
        # trailing 1-min window (arrival intensity / recency)
        parts.append(f"sum(case when sec_to_close > {s0} and sec_to_close <= {s0+60} then sgn else 0 end) as imb_1m_{t}")
        parts.append(f"sum(case when sec_to_close > {s0} and sec_to_close <= {s0+60} then count else 0 end) as vol_1m_{t}")
        # large-print signed imbalance since open
        parts.append(f"sum(case when sec_to_close > {s0} and count >= {BIG} then sgn else 0 end) as bigimb_all_{t}")
        parts.append(f"sum(case when sec_to_close > {s0} and count >= {BIG} then count else 0 end) as bigvol_all_{t}")

    feat_sql = f"""
    create temp table feat as
    select ticker,
           {', '.join(parts)}
    from (
        select ticker, sec_to_close, count,
               case when taker_side='yes' then count else -count end as sgn
        from '{CORP}/trades.parquet'
    )
    group by ticker
    """
    print("scanning tape ...", file=sys.stderr)
    con.execute(feat_sql)
    print("flow features done", file=sys.stderr)

    # ---- candle mid / quotes at each tau ----
    # min_to_close is float; match integer tau
    cand_cols = []
    for t in TAUS:
        cand_cols.append(f"max(case when min_to_close={t} then (yes_bid_close+yes_ask_close)/2.0 end) as mid_{t}")
        cand_cols.append(f"max(case when min_to_close={t} then yes_ask_close end) as ask_{t}")
        cand_cols.append(f"max(case when min_to_close={t} then yes_bid_close end) as bid_{t}")
    con.execute(f"""
    create temp table cand as
    select ticker, {', '.join(cand_cols)}
    from '{CORP}/candles.parquet'
    group by ticker
    """)
    print("candle quotes done", file=sys.stderr)

    # ---- markets outcome ----
    con.execute(f"""
    create temp table mkt as
    select ticker, (result='yes')::int as y, result, volume, close_ts,
           open_interest, strike, expiration_value
    from '{CORP}/markets.parquet'
    where source='api_full' and status='finalized' and has_trades
    """)

    con.execute(f"""
    copy (
      select m.*, f.* exclude(ticker), c.* exclude(ticker)
      from mkt m
      join feat f using(ticker)
      join cand c using(ticker)
      order by close_ts, ticker
    ) to '{OUT}' (format parquet)
    """)
    n = con.execute(f"select count(*) from '{OUT}'").fetchone()[0]
    print(f"wrote {OUT}: {n} markets", file=sys.stderr)

if __name__ == "__main__":
    build()

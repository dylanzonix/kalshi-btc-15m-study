"""kb-ml: aggregate the 127M-print KXBTC15M tape to market x minute.

Owned by study `kb-ml`.  Read-only over data/kalshi_corpus/trades.parquet.
Output: <scratch>/trade_minute.parquet
"""
import sys, os, time
import duckdb

SCRATCH = "/tmp/claude-1000/-home-user-quant/54e10503-a72d-40c1-a406-f79320afa684/scratchpad/kbml"
OUT = os.path.join(SCRATCH, "trade_minute.parquet")
TRADES = "/home/user/quant/data/kalshi_corpus/trades.parquet"

Q = f"""
COPY (
  SELECT
    ticker,
    CAST(floor(sec_to_close/60.0) AS INTEGER) AS m,          -- candle min_to_close
    count(*)                                   AS tr_n,
    sum(count)                                 AS tr_ct,
    sum(CASE WHEN taker_side='yes' THEN count ELSE 0 END) AS tr_ct_yes,
    sum(count*yes_price_cents)/nullif(sum(count),0)        AS tr_vwap_c,
    min(yes_price_cents)                       AS tr_lo_c,
    max(yes_price_cents)                       AS tr_hi_c,
    avg(count)                                 AS tr_sz_mean,
    quantile_cont(count, 0.5)                  AS tr_sz_med,
    quantile_cont(count, 0.9)                  AS tr_sz_p90,
    max(count)                                 AS tr_sz_max,
    sum(CASE WHEN count>=1000 THEN count ELSE 0 END)                          AS tr_ct_big,
    sum(CASE WHEN count>=1000 AND taker_side='yes' THEN count ELSE 0 END)     AS tr_ct_big_yes,
    sum(CASE WHEN taker_book_side='ask' THEN count ELSE 0 END)                AS tr_ct_hitask,
    arg_max(yes_price_cents, ts)               AS tr_last_c,
    arg_min(yes_price_cents, ts)               AS tr_first_c,
    -- second-resolution activity in the last 10s of the bucket
    sum(CASE WHEN sec_to_close - 60.0*floor(sec_to_close/60.0) < 10 THEN count ELSE 0 END) AS tr_ct_tail10
  FROM read_parquet('{TRADES}')
  WHERE sec_to_close >= 0 AND sec_to_close <= 900
  GROUP BY 1,2
) TO '{OUT}' (FORMAT PARQUET, COMPRESSION ZSTD);
"""

if __name__ == "__main__":
    t0 = time.time()
    con = duckdb.connect()
    con.execute("PRAGMA threads=12; PRAGMA memory_limit='32GB';")
    con.execute(f"PRAGMA temp_directory='{SCRATCH}/duckdb_tmp'")
    con.execute(Q)
    n = con.sql(f"select count(*) from read_parquet('{OUT}')").fetchone()[0]
    print(f"wrote {OUT}  rows={n}  in {time.time()-t0:.0f}s")

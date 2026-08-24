"""kd-volaudit: is the KXBTC15M reported volume real?
Own study. Read-only. Uses corpus trades/candles/markets + fine books.
Stages passed as argv[1].
"""
import sys, duckdb, numpy as np, pandas as pd

T = 'data/kalshi_corpus/trades.parquet'
C = 'data/kalshi_corpus/candles.parquet'
M = 'data/kalshi_corpus/markets.parquet'

def con():
    c = duckdb.connect()
    c.execute("PRAGMA threads=8")
    return c

def tid():
    """Decode trade_id structure."""
    c = con()
    r = c.execute(f"SELECT trade_id, ticker, epoch_ms(ts), count, yes_price_cents FROM read_parquet('{T}') USING SAMPLE 30 ROWS").fetchall()
    for x in r:
        print(x[0], x[1], x[2], x[3], x[4])
    print('--- uniqueness of prefixes on 2M sample ---')
    q = c.execute(f"""
    SELECT count(*) n,
      count(DISTINCT trade_id) uid,
      count(DISTINCT split_part(trade_id,'-',1)) s1,
      count(DISTINCT split_part(trade_id,'-',1)||split_part(trade_id,'-',2)) s12,
      count(DISTINCT split_part(trade_id,'-',1)||split_part(trade_id,'-',2)||split_part(trade_id,'-',3)) s123
    FROM read_parquet('{T}') USING SAMPLE 2000000 ROWS
    """).fetchdf()
    print(q.to_string())

def sizes():
    """Trade-size distribution, round-number clustering, integer vs fractional, repeated identical."""
    c = con()
    q = c.execute(f"""
    SELECT
      count(*) n,
      sum(count) vol,
      avg(count) mean, median(count) med,
      quantile_cont(count,0.99) p99, max(count) mx,
      sum(CASE WHEN count = round(count,0) THEN 1 ELSE 0 END)::DOUBLE/count(*) frac_integer,
      sum(CASE WHEN count = round(count,0) THEN count ELSE 0 END)/sum(count) volfrac_integer,
      sum(CASE WHEN count % 10 = 0 AND count=round(count,0) THEN count ELSE 0 END)/sum(count) volfrac_mult10,
      sum(CASE WHEN count % 100 = 0 AND count=round(count,0) THEN count ELSE 0 END)/sum(count) volfrac_mult100,
      sum(CASE WHEN count % 1000 = 0 AND count=round(count,0) THEN count ELSE 0 END)/sum(count) volfrac_mult1000
    FROM read_parquet('{T}')
    """).fetchdf()
    print("=== size distribution (full tape) ===")
    print(q.T.to_string())

    print("\n=== top 25 exact sizes by print-count ===")
    q2 = c.execute(f"""
    SELECT count AS size, count(*) n_prints, sum(count) vol
    FROM read_parquet('{T}')
    GROUP BY count ORDER BY n_prints DESC LIMIT 25
    """).fetchdf()
    q2['pct_prints'] = q2.n_prints/127423354*100
    print(q2.to_string())

    print("\n=== fractional-part histogram (is fractional random or structured?) ===")
    q3 = c.execute(f"""
    SELECT round(count - floor(count),2) AS frac, count(*) n
    FROM read_parquet('{T}')
    GROUP BY frac ORDER BY n DESC LIMIT 20
    """).fetchdf()
    q3['pct'] = q3.n/127423354*100
    print(q3.to_string())

def recon():
    """Volume reconciliation vs reported volume; volume/OI turnover."""
    c = con()
    print("=== tape vs reported volume (cite corpus; re-verify) ===")
    q = c.execute(f"""
    WITH tv AS (SELECT ticker, sum(count) tape_vol, count(*) n_prints FROM read_parquet('{T}') GROUP BY ticker)
    SELECT count(*) n_mkts,
      sum(CASE WHEN abs(tape_vol-volume) < 0.01 THEN 1 ELSE 0 END) exact,
      sum(CASE WHEN abs(tape_vol-volume) >= 0.01 THEN 1 ELSE 0 END) mismatch
    FROM tv JOIN read_parquet('{M}') m USING(ticker)
    WHERE m.has_trades
    """).fetchdf()
    print(q.to_string())

    print("\n=== volume vs open_interest turnover (per market) ===")
    # markets.parquet OI is a single snapshot; use candles peak OI
    q2 = c.execute(f"""
    WITH oi AS (SELECT ticker, max(open_interest) peak_oi, last(open_interest ORDER BY end_period_ts) final_oi
                FROM read_parquet('{C}') GROUP BY ticker)
    SELECT
      median(m.volume) med_vol,
      median(oi.peak_oi) med_peak_oi,
      median(m.volume / nullif(oi.peak_oi,0)) med_vol_over_peakoi,
      quantile_cont(m.volume / nullif(oi.peak_oi,0),0.10) p10,
      quantile_cont(m.volume / nullif(oi.peak_oi,0),0.90) p90,
      median(m.open_interest) med_final_oi_mkt
    FROM read_parquet('{M}') m JOIN oi USING(ticker)
    WHERE m.has_trades AND m.volume>0
    """).fetchdf()
    print(q2.T.to_string())

def dust():
    """The 0.01-contract prints and small dust: what/where are they?"""
    c = con()
    print("=== dust prints (count<=0.1) profile ===")
    q = c.execute(f"""
    SELECT
      sum(CASE WHEN count<=0.1 THEN 1 ELSE 0 END) n_dust,
      sum(CASE WHEN count<=0.1 THEN 1 ELSE 0 END)::DOUBLE/count(*) frac_dust_prints,
      sum(CASE WHEN count<=0.1 THEN count ELSE 0 END)/sum(count) frac_dust_vol,
      avg(CASE WHEN count<=0.1 THEN sec_to_close END) mean_sec_to_close_dust,
      avg(CASE WHEN count>0.1 THEN sec_to_close END) mean_sec_to_close_rest
    FROM read_parquet('{T}')
    """).fetchdf()
    print(q.T.to_string())
    print("\n=== dust prints by taker_book_side & price zone ===")
    q2 = c.execute(f"""
    SELECT
      CASE WHEN yes_price_cents<10 THEN 'yes<10' WHEN yes_price_cents>90 THEN 'yes>90' ELSE 'mid' END z,
      taker_book_side,
      count(*) n
    FROM read_parquet('{T}') WHERE count<=0.1
    GROUP BY 1,2 ORDER BY n DESC
    """).fetchdf()
    print(q2.to_string())
    print("\n=== are dust prints a fixed 0.01 or varied? ===")
    q3 = c.execute(f"""
    SELECT count AS size, count(*) n FROM read_parquet('{T}') WHERE count<=0.1 GROUP BY count ORDER BY n DESC LIMIT 12
    """).fetchdf()
    print(q3.to_string())

def oiconsist():
    """Per-minute |dOI| must be <= volume in that minute; test."""
    c = con()
    q = c.execute(f"""
    WITH cc AS (
      SELECT ticker, min_to_close, volume, open_interest,
             open_interest - lag(open_interest) OVER (PARTITION BY ticker ORDER BY min_to_close DESC) d_oi
      FROM read_parquet('{C}')
    )
    SELECT count(*) n_minutes,
      sum(CASE WHEN abs(d_oi) > volume + 0.01 THEN 1 ELSE 0 END) n_violations,
      sum(CASE WHEN abs(d_oi) > volume + 0.01 THEN 1 ELSE 0 END)::DOUBLE/count(*) frac_violations,
      max(abs(d_oi)-volume) max_excess,
      median(abs(d_oi)/nullif(volume,0)) med_absdoi_over_vol
    FROM cc WHERE d_oi IS NOT NULL AND volume>0
    """).fetchdf()
    print("=== |dOI| <= volume consistency (per market-minute) ===")
    print(q.T.to_string())

def cadence():
    """Inter-arrival regularity within markets (are prints suspiciously periodic?)."""
    c = con()
    # sample 300 markets, compute inter-arrival CV and autocorr of gaps
    q = c.execute(f"""
    WITH s AS (SELECT DISTINCT ticker FROM read_parquet('{M}') WHERE has_trades USING SAMPLE 300 ROWS),
    g AS (
      SELECT t.ticker, epoch_ms(ts) ms,
             epoch_ms(ts) - lag(epoch_ms(ts)) OVER (PARTITION BY t.ticker ORDER BY ts) gap
      FROM read_parquet('{T}') t JOIN s USING(ticker)
    )
    SELECT
      count(*) n_gaps,
      avg(gap) mean_gap_ms, median(gap) med_gap_ms,
      stddev(gap)/avg(gap) cv_gap,
      sum(CASE WHEN gap=0 THEN 1 ELSE 0 END)::DOUBLE/count(*) frac_simultaneous,
      quantile_cont(gap,0.5) p50, quantile_cont(gap,0.9) p90
    FROM g WHERE gap IS NOT NULL
    """).fetchdf()
    print("=== inter-arrival gaps (300-market sample) ===")
    print(q.T.to_string())
    print("\n(CV>>1 = bursty/Poisson-like = NOT robotic-regular; CV~0 = suspicious cadence)")

def aggr():
    """Reconstruct aggressor orders: prints at same ms + taker_side = one marketable order sweep.
    Compares 'print size' (fragmented) to 'clip size' (real trading decision)."""
    c = con()
    q = c.execute(f"""
    WITH g AS (
      SELECT ticker, epoch_ms(ts) ms, taker_side,
             count(*) n_prints, sum(count) clip
      FROM read_parquet('{T}')
      GROUP BY ticker, epoch_ms(ts), taker_side
    )
    SELECT
      count(*) n_clips,
      sum(n_prints) total_prints,
      sum(n_prints)::DOUBLE/count(*) prints_per_clip,
      avg(clip) mean_clip, median(clip) med_clip,
      quantile_cont(clip,0.9) p90_clip, quantile_cont(clip,0.99) p99_clip, max(clip) max_clip,
      avg(n_prints) mean_prints_per_clip, max(n_prints) max_prints_in_one_clip
    FROM g
    """).fetchdf()
    print("=== aggressor-order (clip) reconstruction: same-ms + same taker_side ===")
    print(q.T.to_string())
    print("\n=== clip-size histogram ===")
    q2 = c.execute(f"""
    WITH g AS (SELECT ticker, epoch_ms(ts) ms, taker_side, sum(count) clip
               FROM read_parquet('{T}') GROUP BY ticker, epoch_ms(ts), taker_side)
    SELECT CASE
      WHEN clip<1 THEN '0 <1' WHEN clip<10 THEN '1 1-10' WHEN clip<100 THEN '2 10-100'
      WHEN clip<1000 THEN '3 100-1k' WHEN clip<10000 THEN '4 1k-10k' ELSE '5 >10k' END bucket,
      count(*) n_clips, sum(clip) vol
    FROM g GROUP BY 1 ORDER BY 1
    """).fetchdf()
    q2['pct_vol']=q2.vol/q2.vol.sum()*100
    q2['pct_clips']=q2.n_clips/q2.n_clips.sum()*100
    print(q2.to_string())

def runs():
    """Repeated identical size in consecutive prints within a market (a wash-bot signature)."""
    c = con()
    q = c.execute(f"""
    WITH s AS (SELECT DISTINCT ticker FROM read_parquet('{M}') WHERE has_trades USING SAMPLE 400 ROWS),
    x AS (
      SELECT t.ticker, count, taker_side,
        lag(count) OVER (PARTITION BY t.ticker ORDER BY ts, trade_id) prev_count,
        lag(taker_side) OVER (PARTITION BY t.ticker ORDER BY ts, trade_id) prev_side
      FROM read_parquet('{T}') t JOIN s USING(ticker)
    )
    SELECT
      count(*) n,
      sum(CASE WHEN count=prev_count THEN 1 ELSE 0 END)::DOUBLE/count(*) frac_same_size_as_prev,
      sum(CASE WHEN count=prev_count AND count>=10 THEN 1 ELSE 0 END)::DOUBLE/count(*) frac_same_size_ge10,
      sum(CASE WHEN count=prev_count AND taker_side<>prev_side THEN 1 ELSE 0 END)::DOUBLE/count(*) frac_same_size_opp_side
    FROM x WHERE prev_count IS NOT NULL
    """).fetchdf()
    print("=== consecutive identical-size prints (400-market sample) ===")
    print(q.T.to_string())
    print("(same size + opposite side back-to-back at same price = classic wash pattern)")

if __name__=="__main__":
    globals()[sys.argv[1]]()

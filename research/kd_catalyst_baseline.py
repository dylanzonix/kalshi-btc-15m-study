"""kd-catalyst: pre-event baseline of ATM spread/depth from ladder_snapshots. READ-ONLY."""
import duckdb
con = duckdb.connect()
P = "data/kalshi_corpus/ladder_snapshots.parquet"
print("ladder_snapshots range:",
      con.execute(f"SELECT min(to_timestamp(close_ts)),max(to_timestamp(close_ts)) FROM read_parquet('{P}')").fetchone())
r = con.execute(f"""
SELECT count(*) n,
  avg(CASE WHEN mid_c BETWEEN 40 AND 60 THEN spread_c END) m,
  quantile_cont(CASE WHEN mid_c BETWEEN 40 AND 60 THEN spread_c END,0.5) med,
  quantile_cont(CASE WHEN mid_c BETWEEN 40 AND 60 THEN spread_c END,0.9) p90,
  avg(CASE WHEN mid_c BETWEEN 40 AND 60 THEN CAST(spread_c<=1.0 AS INT) END) le1,
  avg(CASE WHEN mid_c BETWEEN 40 AND 60 THEN CAST(two_sided AS INT) END) ts,
  avg(CASE WHEN mid_c BETWEEN 40 AND 60 THEN curve_n END) cn
FROM read_parquet('{P}')
WHERE close_ts >= epoch(TIMESTAMP '2026-08-21 00:00:00+00')
""").fetchone()
print(f"LAST 3 DAYS ATM (mid 40-60c): snaps(all)={r[0]} spread mean={r[1]:.3f}c med={r[2]:.2f} p90={r[3]:.2f}")
print(f"  frac spread<=1c={r[4]:.3f}  two_sided={r[5]:.3f}  curve_n(levels)={r[6]:.1f}")
for x in con.execute(f"""
SELECT CASE WHEN tte_s<=60 THEN '0-1m' WHEN tte_s<=240 THEN '1-4m' WHEN tte_s<=600 THEN '4-10m' ELSE '10-15m' END band,
  count(*) n, avg(spread_c) sp, avg(CAST(two_sided AS INT)) ts, avg(curve_n) cn
FROM read_parquet('{P}')
WHERE close_ts >= epoch(TIMESTAMP '2026-08-21 00:00:00+00') AND mid_c BETWEEN 40 AND 60
GROUP BY 1 ORDER BY 1""").fetchall():
    print(f"  {x[0]:7s} n={x[1]:6d} spread={x[2]:.3f}c two_sided={x[3]:.3f} curve_n={x[4]:.1f}")

"""
k-orderflow part C: informed-flow / toxicity by trade SIZE and ARRIVAL, price-conditioned.

Per-print aggressor edge (cents/contract) = 100*win(taker_side) - price_paid,
i.e. what the taker made and — with fee 0 — exactly what the resting maker on
the other side LOST. Positive aggressor edge = toxic flow for the maker.

Focus: the maker's adverse scenario in the FLB flagship — a taker BUYING a
longshot side priced 11-17c. Does print SIZE separate informed (toxic) from
uninformed longshot buys, conditioned on price and split by tau band?
If yes, an adaptive "stand down on large prints" rule could beat the fixed T-4.

Market-clustered: per-market contract-weighted edge, then t across markets.
"""
import duckdb, numpy as np

CORP="data/kalshi_corpus"

def main():
    con=duckdb.connect(); con.execute("PRAGMA threads=8")
    # per-print table restricted to longshot-side buys (taker's side price 11-17c),
    # joined to outcome. taker side price = yes_price if taker bought yes else no_price.
    con.execute(f"""
    create temp table lp as
    select t.ticker,
           t.sec_to_close,
           t.count as c,
           case when t.taker_side='yes' then t.yes_price_cents else t.no_price_cents end as px,
           case when (t.taker_side='yes' and m.result='yes')
                  or (t.taker_side='no'  and m.result='no') then 1.0 else 0.0 end as win
    from '{CORP}/trades.parquet' t
    join '{CORP}/markets.parquet' m using(ticker)
    where m.source='api_full' and m.has_trades
      and ((t.taker_side='yes' and t.yes_price_cents between 11 and 17)
        or (t.taker_side='no'  and t.no_price_cents  between 11 and 17))
    """)
    con.execute("""
    create temp table lp2 as
    select *, (100.0*win - px) as edge,
           case when sec_to_close>900 then '>15'
                when sec_to_close>540 then '9-15m'
                when sec_to_close>240 then '4-9m'
                when sec_to_close>120 then '2-4m'
                else '0-2m' end as tauband,
           case when c<10 then '1_<10'
                when c<50 then '2_10-50'
                when c<200 then '3_50-200'
                when c<800 then '4_200-800'
                when c<5000 then '5_800-5k'
                else '6_>5k' end as szbucket
    from lp
    """)
    tot = con.execute("select count(*), sum(c) from lp2").fetchone()
    print(f"longshot-buy prints (taker side 11-17c): n_prints={tot[0]:,}  contracts={tot[1]:,.0f}\n")

    print("="*100)
    print("AGGRESSOR EDGE (cents/ct, contract-weighted) by tau band x size bucket")
    print("  positive = taker profits = maker (fee 0) loses that much = TOXIC. price ~14c so base win~14%.")
    print("="*100)
    q = """
    select tauband, szbucket,
           sum(c) contracts,
           sum(edge*c)/sum(c) as edge_cwt,
           sum(win*c)/sum(c) as winrate,
           avg(px) as avgpx,
           count(distinct ticker) nmkt
    from lp2 group by 1,2 order by 1,2
    """
    df=con.execute(q).df()
    df.to_csv("reports/k_orderflow_toxicity.csv", index=False)
    print("wrote reports/k_orderflow_toxicity.csv\n")
    bands=['>15','9-15m','4-9m','2-4m','0-2m']
    order={b:i for i,b in enumerate(bands)}
    df['bo']=df.tauband.map(order); df=df.sort_values(['bo','szbucket'])
    cur=None
    for _,r in df.iterrows():
        if r.tauband!=cur:
            cur=r.tauband; print(f"\n[tau {r.tauband}]")
        print(f"  {r.szbucket:10s} ct={r.contracts:12,.0f}  edge={r.edge_cwt:+7.2f}c  "
              f"win={r.winrate:.3f}  avgpx={r.avgpx:.1f}  nmkt={r.nmkt}")

    # market-clustered t-stat: per-market contract-weighted edge within (tauband,szbucket)
    print("\n"+"="*100)
    print("MARKET-CLUSTERED t-stats on aggressor edge (per-market cwt edge, t across markets)")
    print("  key cells: is large-print longshot flow reliably toxic (positive edge) in a given band?")
    print("="*100)
    pm = con.execute("""
      select ticker, tauband, szbucket, sum(edge*c)/sum(c) as e, sum(c) c
      from lp2 group by 1,2,3
    """).df()
    for band in bands:
        print(f"\n[tau {band}]")
        for sz in ['1_<10','2_10-50','3_50-200','4_200-800','5_800-5k','6_>5k']:
            g=pm[(pm.tauband==band)&(pm.szbucket==sz)]
            if len(g)<30:
                print(f"  {sz:10s} n<30 ({len(g)})"); continue
            e=g.e.values; t=e.mean()/(e.std(ddof=1)/np.sqrt(len(e)))
            print(f"  {sz:10s} nmkt={len(g):5d}  mean_edge={e.mean():+6.2f}c  t={t:+5.2f}")

if __name__=="__main__":
    main()

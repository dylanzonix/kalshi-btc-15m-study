"""Venue connectivity + public-data recon (hypothesis 9). 2026-08-23, US datacenter IP.

Re-runnable probes for every venue tested in findings/venue-recon.md.
Usage: .venv/bin/python research/venue_recon.py [probe|kalshi_settled|deribit_chain]

  probe           - hit every venue's cheapest public endpoint, print HTTP status
  kalshi_settled  - page through settled KXBTC15M markets (settlement dataset)
  deribit_chain   - snapshot full BTC option chain w/ mark IVs, print implied
                    P(S_T > K) for the nearest daily expiry (Breeden-Litzenberger)
"""
import json
import sys
import time
import urllib.request

UA = {"User-Agent": "research-recon/0.1"}


def get(url, timeout=20):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


PROBES = {
    "kalshi":        "https://api.elections.kalshi.com/trade-api/v2/exchange/status",
    "polymarket_gamma": "https://gamma-api.polymarket.com/markets?limit=1",
    "polymarket_clob":  "https://clob.polymarket.com/ok",
    "deribit":       "https://www.deribit.com/api/v2/public/get_time",
    "kraken":        "https://api.kraken.com/0/public/Time",
    "bybit_live":    "https://api.bybit.com/v5/market/time",          # 403 geo
    "bybit_archive": "https://public.bybit.com/trading/",
    "okx":           "https://www.okx.com/api/v5/public/time",
    "gate":          "https://api.gateio.ws/api/v4/spot/time",
    "mexc":          "https://api.mexc.com/api/v3/time",
    "dydx":          "https://indexer.dydx.trade/v4/height",
}


def probe():
    for name, url in PROBES.items():
        try:
            req = urllib.request.Request(url, headers=UA)
            code = urllib.request.urlopen(req, timeout=12).status
        except Exception as e:
            code = getattr(e, "code", str(e))
        print(f"{name:18s} {code}  {url}")


def kalshi_settled(series="KXBTC15M", max_pages=3):
    """Settled markets = free settlement dataset. `expiration_value` is the
    official CF BRTI 60s-average settlement print; `result` is yes/no.
    Full history reachable by cursor pagination (earliest found: 2026-06-16)."""
    base = "https://api.elections.kalshi.com/trade-api/v2/markets"
    cursor, n = "", 0
    for _ in range(max_pages):
        url = f"{base}?series_ticker={series}&status=settled&limit=100"
        if cursor:
            url += f"&cursor={cursor}"
        d = get(url)
        ms = d.get("markets", [])
        n += len(ms)
        for m in ms[:3]:
            print(m["ticker"], m["result"], m["expiration_value"], m["volume_fp"])
        cursor = d.get("cursor")
        if not cursor:
            break
        time.sleep(0.15)
    print(f"... fetched {n} settled {series} markets")


def deribit_chain():
    """Snapshot BTC chain, build risk-neutral P(S_T > K) for nearest expiry.

    Method (Breeden-Litzenberger digital): P(S_T > K) = -dC/dK evaluated from
    the smile. With C(K) = BS(K, sigma(K)):
        -dC/dK = N(d2) - vega(K) * (d sigma / dK)
    i.e. the binary price is the BS digital N(d2) plus a smile-slope correction.
    Below: interpolate mark_iv across strikes, price calls, finite-difference.
    """
    import math

    d = get("https://www.deribit.com/api/v2/public/get_book_summary_by_currency"
            "?currency=BTC&kind=option")["result"]
    # group by expiry, pick nearest
    from collections import defaultdict
    by_exp = defaultdict(list)
    for x in d:
        if x.get("mark_iv") and x["instrument_name"].endswith("-C"):
            by_exp[x["instrument_name"].split("-")[1]].append(x)
    import datetime as dt
    def exp_ts(s):
        return dt.datetime.strptime(s, "%d%b%y").replace(
            hour=8, tzinfo=dt.timezone.utc).timestamp()  # Deribit expires 08:00 UTC
    exp = min(by_exp, key=lambda s: exp_ts(s))
    chain = sorted(by_exp[exp], key=lambda x: float(x["instrument_name"].split("-")[2]))
    S = next(x["underlying_price"] for x in chain if x.get("underlying_price"))
    T = max(exp_ts(exp) - time.time(), 60) / (365 * 86400)
    Ks = [float(x["instrument_name"].split("-")[2]) for x in chain]
    IVs = [x["mark_iv"] / 100 for x in chain]

    def iv_at(k):  # linear interp on the smile
        if k <= Ks[0]: return IVs[0]
        if k >= Ks[-1]: return IVs[-1]
        for i in range(1, len(Ks)):
            if k <= Ks[i]:
                w = (k - Ks[i-1]) / (Ks[i] - Ks[i-1])
                return IVs[i-1] * (1-w) + IVs[i] * w

    def call(k):
        sig = iv_at(k) * math.sqrt(T)
        d1 = (math.log(S/k)) / sig + sig/2
        N = lambda z: 0.5 * math.erfc(-z / math.sqrt(2))
        return S * N(d1) - k * N(d1 - sig)

    print(f"expiry {exp}  S={S:.0f}  T={T*365:.2f}d  strikes {Ks[0]:.0f}..{Ks[-1]:.0f}")
    for k in Ks:
        h = max(k * 1e-4, 1.0)
        p_above = -(call(k+h) - call(k-h)) / (2*h)   # risk-neutral P(S_T > K)
        print(f"  K={k:>8.0f}  iv={iv_at(k)*100:5.1f}  P(S_T>K)={p_above:.4f}")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "probe"
    {"probe": probe, "kalshi_settled": kalshi_settled,
     "deribit_chain": deribit_chain}[cmd]()

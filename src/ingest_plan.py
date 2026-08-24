"""Build the download task list and run it.

Two tiers:
  1. Universe scan (all USDT perps): monthly funding 2025-09..2026-07,
     daily klines (1d) for volume, one recent metrics day for OI.
  2. Core symbols: 1m klines Sep-2024..Aug-2026 + daily metrics (5-min OI)
     for the liquidation-cascade study.
"""
import sys
from datetime import date, timedelta

from download import fetch_all

CORE = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "DOGEUSDT", "XRPUSDT"]

MONTHS_FUNDING = [f"2025-{m:02d}" for m in range(9, 13)] + [f"2026-{m:02d}" for m in range(1, 8)]
MONTHS_1M = ([f"2024-{m:02d}" for m in range(9, 13)]
             + [f"2025-{m:02d}" for m in range(1, 13)]
             + [f"2026-{m:02d}" for m in range(1, 8)])
AUG_DAYS = [f"2026-08-{d:02d}" for d in range(1, 22)]


def metrics_days(start: date, end: date):
    d, out = start, []
    while d <= end:
        out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def build_tasks(universe: list[str]) -> list[str]:
    t = []
    for s in universe:
        for m in MONTHS_FUNDING:
            t.append(f"data/futures/um/monthly/fundingRate/{s}/{s}-fundingRate-{m}.zip")
        for m in ["2026-06", "2026-07"]:
            t.append(f"data/futures/um/monthly/klines/{s}/1d/{s}-1d-{m}.zip")
        t.append(f"data/futures/um/daily/metrics/{s}/{s}-metrics-2026-08-20.zip")
    for s in CORE:
        for m in MONTHS_1M:
            t.append(f"data/futures/um/monthly/klines/{s}/1m/{s}-1m-{m}.zip")
        for d in AUG_DAYS:
            t.append(f"data/futures/um/daily/klines/{s}/1m/{s}-1m-{d}.zip")
        for d in metrics_days(date(2025, 6, 1), date(2026, 8, 21)):
            t.append(f"data/futures/um/daily/metrics/{s}/{s}-metrics-{d}.zip")
    return t


if __name__ == "__main__":
    universe = [line.strip() for line in open("data_universe.txt")
                if line.strip().endswith("USDT") and line.strip().isascii()]
    universe = universe[1:] if universe and universe[0].isdigit() else universe
    tasks = build_tasks(universe)
    print(f"{len(tasks)} tasks", file=sys.stderr)
    print(fetch_all(tasks))

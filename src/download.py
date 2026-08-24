"""Parallel downloader for data.binance.vision archives.

Usage: build a list of (url, dest) tasks, then fetch_all(tasks).
Skips files that already exist, retries transient failures, records 404s
so we don't re-request them (many symbol/month combos simply don't exist —
symbol listed later, delisted, etc.).
"""
import concurrent.futures as cf
import os
import sys
import urllib.request

BASE = "https://data.binance.vision"
ROOT = os.path.join(os.path.dirname(__file__), "..", "data", "raw")
MISS = os.path.join(os.path.dirname(__file__), "..", "data", "missing.txt")


def _load_missing() -> set[str]:
    try:
        with open(MISS) as f:
            return set(line.strip() for line in f)
    except FileNotFoundError:
        return set()


def fetch_one(path: str) -> str:
    """path is relative like data/futures/um/monthly/klines/BTCUSDT/1m/x.zip"""
    dest = os.path.join(ROOT, path.removeprefix("data/futures/um/"))
    if os.path.exists(dest):
        return "have"
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    url = f"{BASE}/{path}"
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                blob = r.read()
            with open(dest + ".part", "wb") as f:
                f.write(blob)
            os.replace(dest + ".part", dest)
            return "ok"
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return "404"
            if attempt == 2:
                return f"err:{e.code}"
        except Exception as e:
            if attempt == 2:
                return f"err:{type(e).__name__}"
    return "err"


def fetch_all(paths: list[str], workers: int = 24) -> dict[str, int]:
    missing = _load_missing()
    todo = [p for p in paths if p not in missing]
    stats: dict[str, int] = {}
    new_missing = []
    with cf.ThreadPoolExecutor(workers) as ex:
        for path, res in zip(todo, ex.map(fetch_one, todo)):
            stats[res] = stats.get(res, 0) + 1
            if res == "404":
                new_missing.append(path)
            done = sum(stats.values())
            if done % 500 == 0:
                print(f"  {done}/{len(todo)} {stats}", file=sys.stderr)
    if new_missing:
        with open(MISS, "a") as f:
            f.write("\n".join(new_missing) + "\n")
    stats["skipped_known_missing"] = len(paths) - len(todo)
    return stats

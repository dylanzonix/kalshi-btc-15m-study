"""List the Binance USDT-M perp universe from the public data archive (S3 listing).

The live API (fapi.binance.com) is geo-blocked from US IPs, but the historical
archive at data.binance.vision is a plain public S3 bucket — listing the
fundingRate prefix gives every symbol that has ever had a perp.
"""
import re
import urllib.request

S3 = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision"


def list_prefixes(prefix: str) -> list[str]:
    out, marker = [], ""
    while True:
        url = f"{S3}?delimiter=/&prefix={prefix}"
        if marker:
            url += f"&marker={marker}"
        xml = urllib.request.urlopen(url, timeout=30).read().decode()
        out += re.findall(r"<Prefix>([^<]+)</Prefix>", xml)
        if "<IsTruncated>true</IsTruncated>" not in xml:
            break
        marker = out[-1]
    return [p for p in out if p != prefix]


def list_keys(prefix: str) -> list[str]:
    """All object keys under a prefix (no delimiter)."""
    out, marker = [], ""
    while True:
        url = f"{S3}?prefix={prefix}"
        if marker:
            url += f"&marker={marker}"
        xml = urllib.request.urlopen(url, timeout=30).read().decode()
        keys = re.findall(r"<Key>([^<]+)</Key>", xml)
        out += keys
        if "<IsTruncated>true</IsTruncated>" not in xml or not keys:
            break
        marker = keys[-1]
    return out


def usdt_perp_symbols() -> list[str]:
    prefixes = list_prefixes("data/futures/um/monthly/fundingRate/")
    syms = [p.rstrip("/").split("/")[-1] for p in prefixes]
    return sorted(s for s in syms if s.endswith("USDT"))


if __name__ == "__main__":
    syms = usdt_perp_symbols()
    print(len(syms))
    for s in syms:
        print(s)

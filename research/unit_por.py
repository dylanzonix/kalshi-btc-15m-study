#!/usr/bin/env python
"""DIY proof-of-reserves for Unit protocol (hyperunit.xyz) wrapped tokens on Hyperliquid.

Method (all public data, outsider-verifiable):
- Unit publishes per-chain treasury addresses + guardian pubkeys at
  docs.hyperunit.xyz/developers/key-addresses/mainnet (fetched 2026-08-23).
- On HL, each Unit token's genesis mints the full max supply to Unit's system
  address; tokens reach users only when native deposits arrive. So
    outstanding (user-held) = genesis supply - sum(balances at Unit system addrs)
  where system addrs = the per-chain HyperCore treasury + the deployer.
- Native-chain reserves are summed at the published treasury addresses via free
  explorers (blockstream.info for BTC, publicnode ETH RPC, public Solana RPC,
  3xpl public test token for ZEC).
- coverage = native reserves / outstanding wrapped tokens.
LOWER-BOUND caveat: per-user deposit addresses (derived per HL user by the
guardian network, not enumerable by outsiders) may hold unswept funds; any
additional Unit-controlled wallets are invisible to us. So coverage computed
here can UNDERCOUNT reserves, never overcount (assuming published addresses
are really Unit's, which guardian signatures + on-chain flow corroborate).

Output: reports/unit_por.csv
"""
import json
import time
import urllib.request
from datetime import datetime, timezone

HL = "https://api.hyperliquid.xyz/info"

# docs.hyperunit.xyz/developers/key-addresses/mainnet.md (2026-08-23)
TREASURY = {
    "bitcoin":  "bc1pdwu79dady576y3fupmm82m3g7p2p9f6hgyeqy0tdg7ztxg7xrayqlkl8j9",
    "ethereum": "0xBEa9f7FD27f4EE20066F18DEF0bc586eC221055A",
    "solana":   "9SLPTL41SPsYkgdsMzdfJsxymEANKr5bYoBsQzJyKpKS",
    "zcash":    "t1KbKkQ7WisJF52sSepMjYokQJbkJCJ1i3C",
}
# HyperCore-side Unit system addresses (hold un-issued genesis supply)
HYPERCORE_SYS = [
    "0x574bAFCe69d9411f662a433896e74e4F153096FA",  # BTC
    "0x8DAfBe89302656a7Df43c470e9EbCB4c540835c0",  # ETH
    "0xA822a9cEB6D6CB5b565bD10098AbCFA9Cf18D748",  # SOL
    "0x54cd89623888e8010fdEa1C62e86265A9c6dA950",  # ZEC
    "0xE6111266AfdcdF0b1fE8505028cC1f7419d798a7",  # Plasma
    "0x24DE6B77e8bc31c40Aa452926daa6BBaB7a71B0f",  # Monad
    "0x1c498A93b145e7a73d69691e9023F6f308e1CC3F",  # Avalanche
    "0x8d68eFBf06fb8cf932518bcB53705E674C4852DC",  # Base
    "0xf036a5261406a394bd63eb4df49c464634a66155",  # deployer (small fee balances)
]
TOKEN_IDS = {  # docs token-metadata page
    "UBTC":  "0x8f254b963e8468305d409b33aa137c67",
    "UETH":  "0xe1edd30daaf5caac3fe63569e24748da",
    "USOL":  "0x49b67c39f5566535de22b29b0e51e685",
    "UPUMP": "0x544e60f98a36d7b22c0fb5824b84f795",
    "UFART": "0x7650808198966e4285687d3deb556ccc",
    "UZEC":  "0x1c994ad3381d31c86c8c2d74ed89a365",
}
# Canonical SPL mints (verified against treasury token accounts at runtime)
SPL_MINT = {
    "UFART": "9BB6NFEcjBCtnNLFko2FqVQBq8HHM13kCyYcdQbgpump",
    "UPUMP": "pumpCmXqMfrsAkQ5r49WcJnRayYRqmXz6ae8H7H9Dfn",
}


def http(url, data=None, tries=3):
    for i in range(tries):
        try:
            req = urllib.request.Request(
                url,
                data=json.dumps(data).encode() if data is not None else None,
                headers={"Content-Type": "application/json",
                         "User-Agent": "unit-por-research/1.0"})
            with urllib.request.urlopen(req, timeout=25) as r:
                return json.loads(r.read())
        except Exception as e:
            if i == tries - 1:
                raise
            time.sleep(2 * (i + 1))


def hl_info(payload):
    return http(HL, payload)


def main():
    ts = datetime.now(timezone.utc).isoformat(timespec="seconds")

    # --- HL side: genesis supply, mid price, system-held balances ---
    details = {t: hl_info({"type": "tokenDetails", "tokenId": tid})
               for t, tid in TOKEN_IDS.items()}
    sys_bal = {t: {} for t in TOKEN_IDS}
    for addr in HYPERCORE_SYS:
        st = hl_info({"type": "spotClearinghouseState", "user": addr})
        for b in st.get("balances", []):
            if b["coin"] in sys_bal:
                sys_bal[b["coin"]][addr] = float(b["total"])
        time.sleep(0.3)

    outstanding, px = {}, {}
    for t in TOKEN_IDS:
        genesis = float(details[t]["maxSupply"])
        held = sum(sys_bal[t].values())
        outstanding[t] = genesis - held
        px[t] = float(details[t]["midPx"])
        print(f"{t}: genesis {genesis:,.4f}  system-held {held:,.4f}  "
              f"outstanding {outstanding[t]:,.4f}  mid ${px[t]:,.4f}")

    # --- native chain reserves at published treasuries ---
    reserves = {}

    r = http(f"https://blockstream.info/api/address/{TREASURY['bitcoin']}")
    cs = r["chain_stats"]; mp = r["mempool_stats"]
    reserves["UBTC"] = (cs["funded_txo_sum"] - cs["spent_txo_sum"]
                        + mp["funded_txo_sum"] - mp["spent_txo_sum"]) / 1e8

    r = http("https://ethereum-rpc.publicnode.com",
             {"jsonrpc": "2.0", "id": 1, "method": "eth_getBalance",
              "params": [TREASURY["ethereum"], "latest"]})
    reserves["UETH"] = int(r["result"], 16) / 1e18

    r = http("https://api.mainnet-beta.solana.com",
             {"jsonrpc": "2.0", "id": 1, "method": "getBalance",
              "params": [TREASURY["solana"]]})
    reserves["USOL"] = r["result"]["value"] / 1e9

    spl = {}
    for prog in ("TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA",   # SPL Token
                 "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"):  # Token-2022
        r = http("https://api.mainnet-beta.solana.com",
                 {"jsonrpc": "2.0", "id": 1, "method": "getTokenAccountsByOwner",
                  "params": [TREASURY["solana"], {"programId": prog},
                             {"encoding": "jsonParsed"}]})
        for acc in r["result"]["value"]:
            info = acc["account"]["data"]["parsed"]["info"]
            amt = info["tokenAmount"]
            spl[info["mint"]] = spl.get(info["mint"], 0.0) + float(amt["uiAmount"] or 0)
        time.sleep(0.5)
    for t, mint in SPL_MINT.items():
        reserves[t] = spl.get(mint, 0.0)
    print("FART mint bal:", spl.get(SPL_MINT["UFART"]),
          "PUMP mint bal:", spl.get(SPL_MINT["UPUMP"]))

    r = http("https://api.3xpl.com/zcash/address/" + TREASURY["zcash"] +
             "?data=balances&token=3A0_t3st3xplor3rpub11cb3t4efcd21748a5e")
    reserves["UZEC"] = int(r["data"]["balances"]["zcash-main"]["zcash"]["balance"]) / 1e8

    # --- report ---
    rows = []
    print(f"\n{'token':6} {'outstanding':>16} {'reserves':>16} {'coverage':>9} "
          f"{'outstanding $':>14} {'gap $':>12}")
    for t in TOKEN_IDS:
        cov = reserves[t] / outstanding[t] if outstanding[t] else float("nan")
        usd = outstanding[t] * px[t]
        gap = (reserves[t] - outstanding[t]) * px[t]
        rows.append(dict(ts=ts, token=t, genesis=float(details[t]["maxSupply"]),
                         system_held=sum(sys_bal[t].values()),
                         outstanding=outstanding[t], reserve_native=reserves[t],
                         coverage=cov, mid_px=px[t], outstanding_usd=usd,
                         gap_usd=gap,
                         treasury=TREASURY[{"UBTC": "bitcoin", "UETH": "ethereum",
                                            "USOL": "solana", "UFART": "solana",
                                            "UPUMP": "solana", "UZEC": "zcash"}[t]]))
        print(f"{t:6} {outstanding[t]:>16,.4f} {reserves[t]:>16,.4f} "
              f"{cov:>8.2%} {usd:>14,.0f} {gap:>12,.0f}")

    import csv, os
    os.makedirs("/home/user/quant/reports", exist_ok=True)
    out = "/home/user/quant/reports/unit_por.csv"
    with open(out, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print(f"\nwrote {out}")


if __name__ == "__main__":
    main()

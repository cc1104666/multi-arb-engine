"""Read-only connectivity and deployment checks for configured public RPCs.

Only calls eth_chainId, eth_blockNumber, eth_getCode, and Solana getHealth.
Never signs, broadcasts, or submits transactions.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

import yaml

ROOT = Path(__file__).resolve().parents[1]
EXPECTED_CHAIN_IDS = {
    "ethereum": 1,
    "arbitrum": 42161,
    "base": 8453,
    "bnb": 56,
    "optimism": 10,
}
DEFAULT_RPCS = {
    "ethereum": "https://ethereum-rpc.publicnode.com",
    "arbitrum": "https://arb1.arbitrum.io/rpc",
    "base": "https://mainnet.base.org",
    "bnb": "https://bsc.drpc.org",
    "optimism": "https://mainnet.optimism.io",
    "solana": "https://api.mainnet-beta.solana.com",
}


def rpc_post(url: str, payload: dict) -> object:
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "User-Agent": "multi-arb-engine-readonly-check/0.4"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=12) as response:
        body = json.loads(response.read().decode())
    if "error" in body:
        raise RuntimeError(f"JSON-RPC error: {body['error'].get('code')} {body['error'].get('message', '')}")
    return body.get("result")


def evm_call(url: str, method: str, params: list) -> object:
    return rpc_post(url, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params})


def load_local_env() -> None:
    """Load simple KEY=VALUE entries from .env without printing their values."""
    env_file = ROOT / ".env"
    if not env_file.exists():
        return
    for raw_line in env_file.read_text().splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def main() -> int:
    load_local_env()
    env_map = {
        "ethereum": "EVM_ETHEREUM_RPC",
        "arbitrum": "EVM_ARBITRUM_RPC",
        "base": "EVM_BASE_RPC",
        "bnb": "EVM_BNB_RPC",
        "optimism": "EVM_OPTIMISM_RPC",
    }
    rpc_urls = {chain: os.getenv(var, DEFAULT_RPCS[chain]) for chain, var in env_map.items()}
    rpc_urls["solana"] = os.getenv("SOLANA_RPC", DEFAULT_RPCS["solana"])

    dex_cfg = yaml.safe_load((ROOT / "config/dex.yaml").read_text())
    quoter_cfg = yaml.safe_load((ROOT / "config/dex_quoters.yaml").read_text()).get("quoters", {})
    contracts: dict[str, list[tuple[str, str]]] = {chain: [] for chain in EXPECTED_CHAIN_IDS}
    for item in dex_cfg.get("protocols", []):
        chain = item.get("chain")
        if item.get("enabled") and item.get("factory") and chain in contracts:
            contracts[chain].append((f"factory:{item['name']}", item["factory"]))
    for chain, protocols in quoter_cfg.items():
        if chain in contracts:
            for protocol, address in protocols.items():
                contracts[chain].append((f"quoter:{protocol}", address))

    report: dict[str, object] = {"mode": "read-only", "evm": [], "solana": {}}
    failures = 0
    for chain, expected_id in EXPECTED_CHAIN_IDS.items():
        url = rpc_urls[chain]
        item: dict[str, object] = {
            "chain": chain,
            "rpc_host": urlparse(url).hostname,
            "expected_chain_id": expected_id,
            "contracts": [],
        }
        try:
            chain_id = int(str(evm_call(url, "eth_chainId", [])), 16)
            block = int(str(evm_call(url, "eth_blockNumber", [])), 16)
            item.update({"healthy": chain_id == expected_id, "chain_id": chain_id, "latest_block": block})
            if chain_id != expected_id:
                item["error"] = "CHAIN_ID_MISMATCH"
                failures += 1
            for label, address in contracts[chain]:
                code = evm_call(url, "eth_getCode", [address, "latest"])
                has_code = isinstance(code, str) and code not in ("0x", "0x0", "")
                item["contracts"].append({"name": label, "address": address, "has_code": has_code})
                if not has_code:
                    failures += 1
        except Exception as exc:
            item.update({"healthy": False, "error": f"{type(exc).__name__}: {exc}"})
            failures += 1
        report["evm"].append(item)

    try:
        result = rpc_post(rpc_urls["solana"], {"jsonrpc": "2.0", "id": 1, "method": "getHealth", "params": []})
        report["solana"] = {"rpc_host": urlparse(rpc_urls["solana"]).hostname, "healthy": result == "ok", "result": result}
        if result != "ok":
            failures += 1
    except Exception as exc:
        report["solana"] = {"rpc_host": urlparse(rpc_urls["solana"]).hostname, "healthy": False,
                            "error": f"{type(exc).__name__}: {exc}"}
        failures += 1

    print(json.dumps(report, indent=2))
    print(f"\nRead-only RPC checks: {'PASS' if failures == 0 else 'NEEDS ATTENTION'} ({failures} failure(s))")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())

"""Read-only live DEX quote smoke test for Ethereum, Arbitrum and Base.

Uses factory getPair/getPool calls, V2 getReserves, and V3 QuoterV2 eth_call.
No wallet, signing key, approvals, transaction submission, or token transfer is used.
"""
from __future__ import annotations

import asyncio
import json
import os
from decimal import Decimal
from pathlib import Path

from dex.adapters.evm_factory import EVMRPC
from dex.adapters.v3_quoter import UniswapV3QuoterV2
from dex.arbitrage.math import v2_amount_out

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RPCS = {
    "ethereum": "https://ethereum-rpc.publicnode.com",
    "arbitrum": "https://arb1.arbitrum.io/rpc",
    "base": "https://mainnet.base.org",
}
# Canonical WETH -> USDC test pairs; addresses and decimals are chain-specific.
NETWORKS = {
    "ethereum": {
        "weth": "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2",
        "usdc": "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48",
        "v2": [("uniswap_v2", "0x5C69bEe701ef814a2B6a3EDD4B1652CB9cc5aA6f")],
        "v3": [("uniswap_v3", "0x1F98431c8aD98523631AE4a59f267346ea31F984",
               "0x61fFE014bA17989E743c5F6cB21bF9697530B21e", [500, 3000, 10000])],
    },
    "arbitrum": {
        "weth": "0x82aF49447D8a07e3bd95BD0d56f35241523fBab1",
        "usdc": "0xaf88d065e77c8cC2239327C5EDb3A432268e5831",
        "v2": [("uniswap_v2", "0xf1D7CC64Fb4452F05c498126312eBE29f30Fbcf9")],
        "v3": [("uniswap_v3", "0x1F98431c8aD98523631AE4a59f267346ea31F984",
               "0x61fFE014bA17989E743c5F6cB21bF9697530B21e", [500, 3000, 10000])],
    },
    "base": {
        "weth": "0x4200000000000000000000000000000000000006",
        "usdc": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
        "v2": [],
        "v3": [
            ("uniswap_v3", "0x33128a8fC17869897dcE68Ed026d694621f6FDfD",
             "0x3d4e44Eb1374240CE5F1B871ab261CD16335B76a", [500, 3000, 10000]),
            ("pancakeswap_v3", "0x0BFbCF9fa4f9C56B0F40a671Ad40E0805A091865",
             "0xB048Bbc1Ee6b733FFfCFb9e9CeF7375518e25997", [100, 500, 2500, 10000]),
        ],
    },
}
AMOUNT_IN_WETH = Decimal("0.01")
AMOUNT_IN_RAW = 10**16


def load_local_env() -> None:
    env_file = ROOT / ".env"
    if not env_file.exists():
        return
    for raw in env_file.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def word_address(address: str) -> str:
    return address.lower().removeprefix("0x").rjust(64, "0")


def decode_uint_word(result: str, index: int = 0) -> int:
    raw = result.removeprefix("0x")
    start = index * 64
    return int(raw[start:start + 64], 16)


def is_zero_address(result: str) -> bool:
    return int(result, 16) == 0


async def quote_chain(chain: str, cfg: dict) -> dict:
    rpc_url = os.getenv(f"EVM_{chain.upper()}_RPC", DEFAULT_RPCS[chain])
    rpc = EVMRPC(rpc_url, timeout=18)
    out: dict = {
        "chain": chain,
        "rpc_host": rpc_url.split("/")[2],
        "amount_in_weth": str(AMOUNT_IN_WETH),
        "quote_currency": "USDC",
        "quotes": [],
        "errors": [],
    }
    try:
        chain_id = int(await rpc.call("eth_chainId", []), 16)
        block = int(await rpc.call("eth_blockNumber", []), 16)
        expected = {"ethereum": 1, "arbitrum": 42161, "base": 8453}[chain]
        out.update({"chain_id": chain_id, "expected_chain_id": expected, "block_number": block})
        if chain_id != expected:
            raise RuntimeError(f"chain ID mismatch: expected {expected}, got {chain_id}")

        token_in, token_out = cfg["weth"], cfg["usdc"]
        # V2: resolve the pair, read live reserves, and apply the standard 0.30% fee formula.
        for protocol, factory in cfg["v2"]:
            try:
                data = "0xe6a43905" + word_address(token_in) + word_address(token_out)
                pair = await rpc.eth_call(factory, data)
                if is_zero_address(pair):
                    out["quotes"].append({"protocol": protocol, "family": "v2", "status": "POOL_NOT_FOUND"})
                    continue
                pair_address = "0x" + pair[-40:]
                token0_raw = await rpc.eth_call(pair_address, "0x0dfe1681")
                token0 = "0x" + token0_raw[-40:]
                reserves = await rpc.eth_call(pair_address, "0x0902f1ac")
                reserve0, reserve1 = decode_uint_word(reserves, 0), decode_uint_word(reserves, 1)
                if token0.lower() == token_in.lower():
                    reserve_in, reserve_out = reserve0, reserve1
                else:
                    reserve_in, reserve_out = reserve1, reserve0
                amount_out = v2_amount_out(AMOUNT_IN_RAW, reserve_in, reserve_out, Decimal("30"))
                out["quotes"].append({
                    "protocol": protocol,
                    "family": "v2",
                    "status": "QUOTED",
                    "pool": pair_address,
                    "fee_bps": "30",
                    "amount_out_usdc": str(Decimal(amount_out) / Decimal(10**6)),
                    "implied_usdc_per_weth": str(Decimal(amount_out) / Decimal(10**6) / AMOUNT_IN_WETH),
                    "source": "live getReserves + local constant-product calculation",
                })
            except Exception as exc:
                out["errors"].append({
                    "protocol": protocol,
                    "family": "v2",
                    "error": f"{type(exc).__name__}: {str(exc)[:180]}",
                })

        # V3: resolve each fee-tier pool and call its protocol-specific QuoterV2.
        for protocol, factory, quoter_address, fee_tiers in cfg["v3"]:
            quoter = UniswapV3QuoterV2(rpc, quoter_address)
            for fee in fee_tiers:
                try:
                    data = (
                        "0x1698ee82"
                        + word_address(token_in)
                        + word_address(token_out)
                        + hex(fee)[2:].rjust(64, "0")
                    )
                    pool_raw = await rpc.eth_call(factory, data)
                    if is_zero_address(pool_raw):
                        continue
                    pool_address = "0x" + pool_raw[-40:]
                    amount_out = await quoter.quote_exact_input(
                        token_in, token_out, AMOUNT_IN_RAW, fee
                    )
                    out["quotes"].append({
                        "protocol": protocol,
                        "family": "v3",
                        "status": "QUOTED",
                        "pool": pool_address,
                        "fee_ppm": fee,
                        "amount_out_usdc": str(Decimal(amount_out) / Decimal(10**6)),
                        "implied_usdc_per_weth": str(
                            Decimal(amount_out) / Decimal(10**6) / AMOUNT_IN_WETH
                        ),
                        "source": "live QuoterV2 eth_call",
                    })
                except Exception as exc:
                    out["errors"].append({
                        "protocol": protocol,
                        "family": "v3",
                        "fee_ppm": fee,
                        "error": f"{type(exc).__name__}: {str(exc)[:180]}",
                    })
        out["status"] = "QUOTED" if out["quotes"] else "NO_LIVE_QUOTES"
    except Exception as exc:
        out["status"] = "RPC_ERROR"
        out["error"] = f"{type(exc).__name__}: {str(exc)[:180]}"
    finally:
        await rpc.close()
    return out


async def main() -> int:
    load_local_env()
    results = await asyncio.gather(
        *(quote_chain(chain, cfg) for chain, cfg in NETWORKS.items())
    )
    report = {
        "mode": "read_only_live_quote_test",
        "trading_enabled": False,
        "amount_in": "0.01 WETH",
        "results": results,
        "note": (
            "Quotes are indicative single-pool reads; they are not an executable "
            "arbitrage or a net-profit result."
        ),
    }
    print(json.dumps(report, indent=2))
    return 0 if any(item.get("quotes") for item in results) else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

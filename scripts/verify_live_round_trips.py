"""Pinned-block, read-only two-pool round-trip quote verifier.

Tests WETH -> USDC -> WETH and USDC -> WETH -> USDC across distinct V2/V3 pools.
All eth_call requests are pinned to one block per chain. No signing or transactions.
"""
from __future__ import annotations

import asyncio
import json
import os
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlparse

import httpx

from dex.adapters.evm_factory import EVMRPC
from dex.adapters.v3_quoter import UniswapV3QuoterV2
from dex.arbitrage.math import raw_to_human, v2_amount_out
from dex.arbitrage.round_trip import CyclePool, evaluate_two_pool_cycles

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RPCS = {
    "ethereum": "https://ethereum-rpc.publicnode.com",
    "arbitrum": "https://arb1.arbitrum.io/rpc",
    "base": "https://mainnet.base.org",
}
NETWORKS = {
    "ethereum": {
        "chain_id": 1,
        "weth": "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2",
        "usdc": "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48",
        "v2": [("uniswap_v2", "0x5C69bEe701ef814a2B6a3EDD4B1652CB9cc5aA6f")],
        "v3": [("uniswap_v3", "0x1F98431c8aD98523631AE4a59f267346ea31F984",
               "0x61fFE014bA17989E743c5F6cB21bF9697530B21e", [500, 3000, 10000])],
    },
    "arbitrum": {
        "chain_id": 42161,
        "weth": "0x82aF49447D8a07e3bd95BD0d56f35241523fBab1",
        "usdc": "0xaf88d065e77c8cC2239327C5EDb3A432268e5831",
        "v2": [("uniswap_v2", "0xf1D7CC64Fb4452F05c498126312eBE29f30Fbcf9")],
        "v3": [("uniswap_v3", "0x1F98431c8aD98523631AE4a59f267346ea31F984",
               "0x61fFE014bA17989E743c5F6cB21bF9697530B21e", [500, 3000, 10000])],
    },
    "base": {
        "chain_id": 8453,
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
# Approximately comparable notional starting sizes, based on the preceding 0.01 WETH smoke test.
START_WETH_RAW = 10**16
START_USDC_RAW = 15 * 10**6
RETRYABLE_HTTP = {429, 500, 502, 503, 504}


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


async def rpc_call(rpc: EVMRPC, method: str, params: list):
    for attempt in range(4):
        try:
            return await rpc.call(method, params)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code not in RETRYABLE_HTTP or attempt == 3:
                raise
            await asyncio.sleep(0.4 * (2**attempt))
    raise RuntimeError(f"RPC call failed after retries: {method}")


def word_address(address: str) -> str:
    return address.lower().removeprefix("0x").rjust(64, "0")


def decode_uint(result: str, index: int = 0) -> int:
    raw = result.removeprefix("0x")
    start = index * 64
    return int(raw[start:start + 64], 16)


def is_zero_address(result: str) -> bool:
    return int(result, 16) == 0


class PinnedBlockRPC:
    """Adapter matching the QuoterV2 eth_call interface, pinned to one block."""

    def __init__(self, rpc: EVMRPC, block_number: int):
        self.rpc = rpc
        self.block_tag = hex(block_number)

    async def eth_call(self, to: str, data: str) -> str:
        return await rpc_call(self.rpc, "eth_call", [{"to": to, "data": data}, self.block_tag])


async def discover_pools(chain: str, cfg: dict, rpc: EVMRPC, block: int) -> list[CyclePool]:
    weth, usdc = cfg["weth"].lower(), cfg["usdc"].lower()
    token_a, token_b = sorted((weth, usdc))
    block_tag = hex(block)
    pools: list[CyclePool] = []

    for protocol, factory in cfg["v2"]:
        data = "0xe6a43905" + word_address(token_a) + word_address(token_b)
        pair_result = await rpc_call(rpc, "eth_call", [{"to": factory, "data": data}, block_tag])
        if is_zero_address(pair_result):
            continue
        pair = "0x" + pair_result[-40:]
        token0_result = await rpc_call(
            rpc, "eth_call", [{"to": pair, "data": "0x0dfe1681"}, block_tag]
        )
        token0 = ("0x" + token0_result[-40:]).lower()
        reserves = await rpc_call(
            rpc, "eth_call", [{"to": pair, "data": "0x0902f1ac"}, block_tag]
        )
        reserve0, reserve1 = decode_uint(reserves, 0), decode_uint(reserves, 1)
        pools.append(CyclePool(
            chain=chain, protocol=protocol, family="v2", address=pair.lower(),
            token0=token0, token1=(usdc if token0 == weth else weth),
            fee=30, fee_unit="bps", reserve0_raw=reserve0, reserve1_raw=reserve1,
        ))

    for protocol, factory, quoter, fee_tiers in cfg["v3"]:
        for fee in fee_tiers:
            data = (
                "0x1698ee82" + word_address(token_a) + word_address(token_b)
                + hex(fee)[2:].rjust(64, "0")
            )
            pool_result = await rpc_call(
                rpc, "eth_call", [{"to": factory, "data": data}, block_tag]
            )
            if is_zero_address(pool_result):
                continue
            pool_address = "0x" + pool_result[-40:]
            pools.append(CyclePool(
                chain=chain, protocol=protocol, family="v3",
                address=pool_address.lower(), token0=token_a, token1=token_b,
                fee=fee, fee_unit="ppm", quoter_address=quoter,
            ))
    return pools


async def run_chain(chain: str, cfg: dict) -> dict:
    rpc_url = os.getenv(f"EVM_{chain.upper()}_RPC", DEFAULT_RPCS[chain])
    rpc = EVMRPC(rpc_url, timeout=25)
    result: dict = {
        "chain": chain,
        "rpc_host": urlparse(rpc_url).hostname,
        "trading_enabled": False,
    }
    try:
        chain_id = int(await rpc_call(rpc, "eth_chainId", []), 16)
        if chain_id != cfg["chain_id"]:
            raise RuntimeError(f"chain ID mismatch: expected {cfg['chain_id']}, got {chain_id}")
        block = int(await rpc_call(rpc, "eth_blockNumber", []), 16)
        pools = await discover_pools(chain, cfg, rpc, block)
        result.update({
            "chain_id": chain_id,
            "block_number": block,
            "snapshot_block_tag": hex(block),
            "pool_count": len(pools),
            "pools": [
                {"protocol": p.protocol, "family": p.family, "pool": p.address,
                 "fee": p.fee, "fee_unit": p.fee_unit}
                for p in pools
            ],
        })
        if len(pools) < 2:
            result.update({"status": "INSUFFICIENT_POOLS", "cycles": [], "errors": []})
            return result

        pinned_rpc = PinnedBlockRPC(rpc, block)
        quoter_cache = {
            address.lower(): UniswapV3QuoterV2(pinned_rpc, address)
            for address in {p.quoter_address for p in pools if p.quoter_address}
        }

        async def quote_exact_input(pool: CyclePool, token_in: str, amount_in: int) -> int:
            token_in = token_in.lower()
            if token_in not in (pool.token0, pool.token1):
                raise ValueError("input token is not part of pool")
            if pool.family == "v2":
                if token_in == pool.token0:
                    reserve_in, reserve_out = pool.reserve0_raw, pool.reserve1_raw
                else:
                    reserve_in, reserve_out = pool.reserve1_raw, pool.reserve0_raw
                return v2_amount_out(
                    amount_in, int(reserve_in or 0), int(reserve_out or 0), Decimal(pool.fee)
                )
            if pool.family == "v3":
                token_out = pool.token1 if token_in == pool.token0 else pool.token0
                quoter = quoter_cache[pool.quoter_address.lower()]
                return await quoter.quote_exact_input(
                    token_in, token_out, amount_in, pool.fee
                )
            raise ValueError(f"unsupported pool family: {pool.family}")

        cycles, errors = await evaluate_two_pool_cycles(
            pools,
            [
                (cfg["weth"], START_WETH_RAW),
                (cfg["usdc"], START_USDC_RAW),
            ],
            quote_exact_input,
        )
        start_decimals = {cfg["weth"].lower(): 18, cfg["usdc"].lower(): 6}
        for cycle in cycles:
            start_token = cycle["start_token"]
            decimals = start_decimals[start_token]
            for raw_key, human_key in (
                ("amount_in_raw", "amount_in"),
                ("amount_out_raw", "amount_out"),
                ("gross_delta_raw", "gross_delta"),
            ):
                raw_value = int(cycle[raw_key])
                cycle[human_key] = str(raw_to_human(raw_value, decimals))
        positive = [item for item in cycles if item["gross_positive_before_gas"]]
        result.update({
            "status": "QUOTED" if cycles else "NO_ROUND_TRIPS",
            "round_trips_tested": len(cycles),
            "gross_positive_before_gas": len(positive),
            "errors": errors,
            "top_round_trips": cycles[:20],
            "warning": (
                "Gross two-pool quote only. Gas, MEV, execution latency, state drift, "
                "and atomic execution are not included. Positive gross deltas are not "
                "confirmed net-profit opportunities."
            ),
        })
    except Exception as exc:
        result.update({
            "status": "RPC_OR_QUOTE_ERROR",
            "error": f"{type(exc).__name__}: {str(exc)[:220]}",
            "cycles": [],
        })
    finally:
        await rpc.close()
    return result


async def main() -> int:
    load_local_env()
    results = []
    # Run chains sequentially to be gentle with shared public RPC endpoints.
    for chain, cfg in NETWORKS.items():
        results.append(await run_chain(chain, cfg))
    report = {
        "mode": "read_only_pinned_block_two_pool_round_trip",
        "trading_enabled": False,
        "directions": ["WETH->USDC->WETH", "USDC->WETH->USDC"],
        "start_amounts": {"WETH": "0.01", "USDC": "15"},
        "results": results,
    }
    print(json.dumps(report, indent=2))
    return 0 if any(item.get("round_trips_tested", 0) > 0 for item in results) else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

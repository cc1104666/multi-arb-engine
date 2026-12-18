from __future__ import annotations

from decimal import Decimal
from typing import Protocol

from dex.adapters.evm_factory import EVMRPC
from dex.adapters.v3_quoter import UniswapV3QuoterV2
from dex.arbitrage.math import v2_amount_out
from dex.arbitrage.models import Pool


class QuoteProvider(Protocol):
    async def quote(self, pool: Pool, token_in: str, amount_in_raw: int) -> int: ...


class EVMQuoteProvider:
    """V2 quotes are calculated from reserves; V3 quotes use on-chain QuoterV2 eth_call."""

    def __init__(self, rpc: EVMRPC, quoter_addresses: dict[str, str] | None = None):
        self.rpc = rpc
        # Each DEX factory needs its own quoter deployment, even on the same chain.
        self.v3_quoters = {
            protocol: UniswapV3QuoterV2(rpc, address)
            for protocol, address in (quoter_addresses or {}).items()
            if address
        }

    async def quote(self, pool: Pool, token_in: str, amount_in_raw: int) -> int:
        token_in = token_in.lower()
        if pool.family == "constant_product_v2":
            zero_for_one = token_in == pool.token0.lower()
            if not zero_for_one and token_in != pool.token1.lower():
                raise ValueError("input token is not part of pool")
            reserve_in = int(pool.state["reserve0_raw"] if zero_for_one else pool.state["reserve1_raw"])
            reserve_out = int(pool.state["reserve1_raw"] if zero_for_one else pool.state["reserve0_raw"])
            return v2_amount_out(amount_in_raw, reserve_in, reserve_out, pool.fee_bps)
        if pool.family == "concentrated_v3":
            quoter = self.v3_quoters.get(pool.protocol)
            if quoter is None:
                raise RuntimeError(f"V3 QuoterV2 is not configured for protocol {pool.protocol}")
            token_out = pool.other(token_in)
            if token_out is None:
                raise ValueError("input token is not part of pool")
            fee_ppm = int(pool.fee_bps * Decimal(100))
            return await quoter.quote_exact_input(token_in, token_out, amount_in_raw, fee_ppm)
        raise ValueError(f"unsupported pool family: {pool.family}")
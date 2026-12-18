from __future__ import annotations

import json
from decimal import Decimal, localcontext
from typing import Any, TYPE_CHECKING

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

if TYPE_CHECKING:
    from chains.evm.registry import EVMNetwork
from dex.adapters.evm_factory import EVMFactoryAdapter, EVMRPC
from dex.config import ProtocolDeployment
from dex.pricing import ChainlinkPriceOracle

Q96 = Decimal(2) ** 96


def _decimal(raw: str | int, decimals: int) -> Decimal:
    return Decimal(str(raw)) / (Decimal(10) ** decimals)


def _pool_metrics(state: dict[str, Any], family: str, decimals0: int, decimals1: int,
                  price0: Decimal | None, price1: Decimal | None) -> dict[str, Any]:
    with localcontext() as ctx:
        ctx.prec = 60
        if family == "constant_product_v2":
            amount0 = _decimal(state["reserve0_raw"], decimals0)
            amount1 = _decimal(state["reserve1_raw"], decimals1)
            spot = (amount1 / amount0) if amount0 else None
            price0_from_pool = (price1 * spot) if price1 is not None and spot is not None else None
            price1_from_pool = (price0 / spot) if price0 is not None and spot else None
            p0 = price0 if price0 is not None else price0_from_pool
            p1 = price1 if price1 is not None else price1_from_pool
            tvl = (amount0 * p0 + amount1 * p1) if p0 is not None and p1 is not None else None
            return {
                "spot_price_token1_per_token0": str(spot) if spot is not None else None,
                "reserve0": str(amount0), "reserve1": str(amount1),
                "token0_usd": str(p0) if p0 is not None else None,
                "token1_usd": str(p1) if p1 is not None else None,
                "tvl_usd_estimate": str(tvl) if tvl is not None else None,
                "active_liquidity_usd_estimate": None,
                "valuation_status": "PRICED" if tvl is not None else "MISSING_ORACLE_PRICE",
            }
        if family == "concentrated_v3":
            sqrt_x96 = Decimal(state["sqrt_price_x96"])
            raw_ratio = (sqrt_x96 / Q96) ** 2
            spot = raw_ratio * (Decimal(10) ** (decimals0 - decimals1))
            # L/sqrt(P) and L*sqrt(P) are virtual active-range quantities.
            # They are NOT total pool TVL; tick-range liquidity is required for that.
            liquidity = Decimal(state["liquidity_raw"])
            sqrt_raw = sqrt_x96 / Q96
            amount0_virtual = liquidity / sqrt_raw / (Decimal(10) ** decimals0)
            amount1_virtual = liquidity * sqrt_raw / (Decimal(10) ** decimals1)
            p0 = price0 if price0 is not None else (price1 * spot if price1 is not None else None)
            p1 = price1 if price1 is not None else (price0 / spot if price0 is not None and spot else None)
            active = (amount0_virtual * p0 + amount1_virtual * p1) if p0 is not None and p1 is not None else None
            return {
                "spot_price_token1_per_token0": str(spot),
                "sqrt_price_x96": str(sqrt_x96), "tick": state["tick"],
                "liquidity_raw": str(liquidity),
                "active_amount0_virtual": str(amount0_virtual),
                "active_amount1_virtual": str(amount1_virtual),
                "token0_usd": str(p0) if p0 is not None else None,
                "token1_usd": str(p1) if p1 is not None else None,
                "tvl_usd_estimate": None,
                "active_liquidity_usd_estimate": str(active) if active is not None else None,
                "valuation_status": "ACTIVE_RANGE_ESTIMATE" if active is not None else "MISSING_ORACLE_PRICE",
            }
    raise ValueError(f"unsupported pool family {family}")


class LiquidityMonitor:
    def __init__(self, networks: dict[str, EVMNetwork], protocols: list[ProtocolDeployment],
                 oracle: ChainlinkPriceOracle):
        self.networks, self.protocols, self.oracle = networks, protocols, oracle
        self.protocol_map = {(p.chain, p.name): p for p in protocols}

    async def refresh(self, session: AsyncSession, chain_filter: str | None = None,
                      limit: int = 250) -> dict[str, Any]:
        if not 1 <= limit <= 2000:
            raise ValueError("limit must be 1..2000")
        sql = """SELECT p.chain_key, p.protocol, p.pool_address,
                         p.token0_address, p.token1_address,
                         t0.decimals AS decimals0, t1.decimals AS decimals1
                  FROM dex_pools p
                  LEFT JOIN dex_tokens t0 ON t0.id=p.token0_id
                  LEFT JOIN dex_tokens t1 ON t1.id=p.token1_id
                  WHERE p.discovery_status='DISCOVERED'"""
        params: dict[str, Any] = {"limit": limit}
        if chain_filter:
            sql += " AND p.chain_key=:chain"
            params["chain"] = chain_filter
        sql += " ORDER BY p.state_updated_at NULLS FIRST LIMIT :limit"
        rows = (await session.execute(text(sql), params)).fetchall()
        rpcs: dict[str, EVMRPC] = {}
        result: dict[str, Any] = {"scanned": len(rows), "updated": 0, "errors": [],
                                  "priced": 0, "unpriced": 0}
        try:
            for row in rows:
                network = self.networks.get(row.chain_key)
                protocol = self.protocol_map.get((row.chain_key, row.protocol))
                if not network or not network.rpc_url or not protocol:
                    result["errors"].append({"pool": row.pool_address, "error": "RPC_OR_PROTOCOL_UNAVAILABLE"})
                    continue
                if row.decimals0 is None or row.decimals1 is None:
                    result["errors"].append({"pool": row.pool_address, "error": "TOKEN_DECIMALS_MISSING"})
                    continue
                if row.chain_key not in rpcs:
                    rpcs[row.chain_key] = EVMRPC(network.rpc_url)
                rpc = rpcs[row.chain_key]
                try:
                    adapter = EVMFactoryAdapter(rpc, row.chain_key)
                    state = await adapter.pool_state(row.pool_address, protocol.family)
                    price0, price1 = await __import__("asyncio").gather(
                        self.oracle.get_usd_price(row.chain_key, row.token0_address, rpc),
                        self.oracle.get_usd_price(row.chain_key, row.token1_address, rpc),
                    )
                    metrics = _pool_metrics(state, protocol.family, int(row.decimals0),
                                            int(row.decimals1), price0, price1)
                    block = await rpc.block_number()
                    snapshot = {**state, **metrics, "block_number": block}
                    await session.execute(text("""UPDATE dex_pools
                        SET pool_state=CAST(:state AS jsonb),
                            liquidity_usd=CASE WHEN :tvl IS NOT NULL THEN CAST(:tvl AS NUMERIC) ELSE NULL END,
                            state_updated_at=NOW(), last_state_block=:block
                        WHERE chain_key=:chain AND pool_address=:pool"""), {
                        "state": json.dumps(snapshot), "tvl": metrics.get("tvl_usd_estimate"),
                        "block": block, "chain": row.chain_key, "pool": row.pool_address,
                    })
                    await session.execute(text("""INSERT INTO dex_pool_metrics
                        (chain_key, protocol, pool_address, block_number, spot_price,
                         token0_usd, token1_usd, tvl_usd_estimate,
                         active_liquidity_usd_estimate, valuation_status, metrics)
                        VALUES (:chain,:protocol,:pool,:block,:spot,:p0,:p1,:tvl,:active,:status,CAST(:metrics AS jsonb))"""), {
                        "chain": row.chain_key, "protocol": row.protocol, "pool": row.pool_address,
                        "block": block, "spot": metrics.get("spot_price_token1_per_token0"),
                        "p0": metrics.get("token0_usd"), "p1": metrics.get("token1_usd"),
                        "tvl": metrics.get("tvl_usd_estimate"),
                        "active": metrics.get("active_liquidity_usd_estimate"),
                        "status": metrics["valuation_status"], "metrics": json.dumps(snapshot),
                    })
                    result["updated"] += 1
                    result["priced" if metrics["valuation_status"] != "MISSING_ORACLE_PRICE" else "unpriced"] += 1
                except Exception as exc:
                    result["errors"].append({"chain": row.chain_key, "pool": row.pool_address,
                                             "error": f"{type(exc).__name__}: {str(exc)[:180]}"})
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            for rpc in rpcs.values():
                await rpc.close()
        return result
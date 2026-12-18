from __future__ import annotations

from datetime import datetime, timezone
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from chains.evm.registry import EVMNetwork
from dex.adapters.evm_factory import EVMRPC
from dex.arbitrage.models import Pool
from dex.arbitrage.quotes import EVMQuoteProvider
from dex.arbitrage.scanner import DexArbitrageScanner


class DexArbitrageService:
    def __init__(self, networks: dict[str, EVMNetwork]):
        self.networks = networks
        self.quoters = self._load_yaml("config/dex_quoters.yaml").get("quoters", {})
        self.gas_tokens = self._load_yaml("config/gas_tokens.yaml").get("gas_tokens", {})
        self.scan_config = self._load_yaml("config/scanner.yaml")

    @staticmethod
    def _load_yaml(path: str) -> dict[str, Any]:
        file = Path(path)
        return yaml.safe_load(file.read_text()) if file.exists() else {}

    async def scan(
        self,
        session: AsyncSession,
        *,
        chain_filter: str | None = None,
        min_tvl_usd: Decimal = Decimal("25000"),
        min_profit_usd: Decimal = Decimal("0.50"),
        max_state_age_seconds: int = 90,
        sizes_usd: tuple[Decimal, ...] | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        query = text("""
            SELECT p.chain_key, p.protocol, p.pool_address, p.token0_address,
                   p.token1_address, p.fee_bps, p.pool_state, p.state_updated_at,
                   t0.decimals AS decimals0, t1.decimals AS decimals1,
                   COALESCE(m.tvl_usd_estimate, m.active_liquidity_usd_estimate, p.liquidity_usd) AS liquidity_proxy_usd,
                   m.token0_usd, m.token1_usd,
                   CASE WHEN m.active_liquidity_usd_estimate IS NOT NULL
                          AND m.tvl_usd_estimate IS NULL THEN 'V3_ACTIVE_RANGE_PROXY'
                        WHEN m.tvl_usd_estimate IS NOT NULL THEN 'TVL_ESTIMATE'
                        ELSE 'UNKNOWN' END AS liquidity_basis
            FROM dex_pools p
            JOIN dex_tokens t0 ON t0.id=p.token0_id
            JOIN dex_tokens t1 ON t1.id=p.token1_id
            LEFT JOIN LATERAL (
                SELECT token0_usd, token1_usd, tvl_usd_estimate,
                       active_liquidity_usd_estimate
                FROM dex_pool_metrics m0
                WHERE m0.chain_key=p.chain_key AND m0.pool_address=p.pool_address
                ORDER BY recorded_at DESC LIMIT 1
            ) m ON TRUE
            WHERE p.enabled=TRUE AND p.pool_state IS NOT NULL
              AND p.state_updated_at IS NOT NULL
              AND t0.decimals IS NOT NULL AND t1.decimals IS NOT NULL
              AND m.token0_usd IS NOT NULL AND m.token1_usd IS NOT NULL
        """)
        rows = (await session.execute(query)).fetchall()
        pools_by_chain: dict[str, list[Pool]] = {}
        liquidity_basis_counts: dict[str, int] = {}
        for row in rows:
            if chain_filter and row.chain_key != chain_filter:
                continue
            if row.liquidity_proxy_usd is None:
                continue
            family = "constant_product_v2" if row.pool_state.get("reserve0_raw") is not None else "concentrated_v3"
            pool = Pool(
                chain=row.chain_key, protocol=row.protocol, address=row.pool_address,
                family=family, token0=row.token0_address.lower(), token1=row.token1_address.lower(),
                decimals0=int(row.decimals0), decimals1=int(row.decimals1),
                fee_bps=Decimal(str(row.fee_bps if row.fee_bps is not None else 30)),
                tvl_usd=Decimal(str(row.liquidity_proxy_usd)),
                token0_usd=Decimal(str(row.token0_usd)), token1_usd=Decimal(str(row.token1_usd)),
                state=dict(row.pool_state), state_updated_at=row.state_updated_at,
            )
            pools_by_chain.setdefault(row.chain_key, []).append(pool)
            liquidity_basis_counts[row.liquidity_basis] = liquidity_basis_counts.get(row.liquidity_basis, 0) + 1

        results: list[dict[str, Any]] = []
        summaries: dict[str, Any] = {}
        for chain, pools in pools_by_chain.items():
            network = self.networks.get(chain)
            if not network or not network.rpc_url:
                summaries[chain] = {"status": "skipped", "reason": "RPC_NOT_CONFIGURED"}
                continue
            rpc = EVMRPC(network.rpc_url)
            try:
                gas_price_wei = int(await rpc.call("eth_gasPrice", []), 16)
                gas_token = str(self.gas_tokens.get(chain, "")).lower()
                native_usd = None
                for pool in pools:
                    if gas_token == pool.token0:
                        native_usd = pool.token0_usd
                        break
                    if gas_token == pool.token1:
                        native_usd = pool.token1_usd
                        break
                if native_usd is None or native_usd <= 0:
                    summaries[chain] = {"status": "skipped", "reason": "GAS_TOKEN_USD_PRICE_UNAVAILABLE"}
                    continue
                chain_quoters = self.quoters.get(chain, {})
                if not isinstance(chain_quoters, dict):
                    chain_quoters = {}
                pools = [
                    p for p in pools
                    if p.family != "concentrated_v3" or p.protocol in chain_quoters
                ]
                if not pools:
                    summaries[chain] = {"status": "skipped", "reason": "NO_SUPPORTED_POOLS_OR_PROTOCOL_QUOTER"}
                    continue
                provider = EVMQuoteProvider(rpc, quoter_addresses=chain_quoters)
                # Conservative planning estimate only. Actual gas must be measured by transaction simulation.
                max_hops = int(self.scan_config.get("max_hops", 3))
                gas_units = 110_000 + 120_000 * max_hops
                gas_cost_usd = Decimal(gas_price_wei) / Decimal(10**18) * native_usd * gas_units
                scanner = DexArbitrageScanner(
                    provider, min_tvl_usd=min_tvl_usd,
                    max_state_age_seconds=max_state_age_seconds,
                    candidate_sizes_usd=sizes_usd or tuple(Decimal(str(x)) for x in self.scan_config.get("candidate_sizes_usd", ["100", "250", "500", "1000"])),
                    min_net_profit_usd=min_profit_usd,
                    gas_cost_usd=gas_cost_usd,
                    extra_cost_bps=Decimal(str(self.scan_config.get("extra_cost_bps", "2"))),
                    max_hops=max_hops,
                    max_routes=int(self.scan_config.get("max_routes_per_chain", 500)),
                )
                opportunities, summary = await scanner.scan(pools)
                results.extend(item.as_dict() for item in opportunities)
                summaries[chain] = {
                    **summary,
                    "gas_price_wei": str(gas_price_wei),
                    "gas_units_estimate": gas_units,
                    "gas_cost_usd_estimate": str(gas_cost_usd),
                    "v3_quoter_protocols": sorted(chain_quoters.keys()),
                }
            except Exception as exc:
                summaries[chain] = {"status": "error", "error": f"{type(exc).__name__}: {str(exc)[:180]}"}
            finally:
                await rpc.close()
        results.sort(key=lambda item: Decimal(item["net_profit_usd"]), reverse=True)
        for item in results:
            await session.execute(text("""
                INSERT INTO dex_arbitrage_opportunities
                (chain_key, token_address, amount_in_usd, gross_profit_usd,
                 gas_cost_usd, other_cost_usd, net_profit_usd, roi, route, observed_at)
                VALUES (:chain, :token, :amount, :gross, :gas, :other, :net, :roi,
                        CAST(:route AS jsonb), :observed)
            """), {
                "chain": item["chain"], "token": item["token"],
                "amount": item["amount_in_usd"], "gross": item["gross_profit_usd"],
                "gas": item["gas_cost_usd"], "other": item["other_cost_usd"],
                "net": item["net_profit_usd"], "roi": item["roi"],
                "route": json.dumps(item["route"]), "observed": datetime.fromisoformat(item["observed_at"]),
            })
        if results:
            await session.commit()
        return {
            "mode": "read_only_scan",
            "trading_enabled": False,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "pool_rows_loaded": len(rows),
            "liquidity_basis_counts": liquidity_basis_counts,
            "chains": summaries,
            "opportunities": results[:limit],
            "limitations": [
                "V2 quotes use stored reserve snapshots and are not atomic execution simulations.",
                "V3 quotes require a verified protocol-specific QuoterV2 address; unsupported V3 pools are skipped.",
                "Gas is a conservative estimate; final gas and MEV costs require transaction simulation.",
                "Only enabled pools with fresh state and trusted USD prices are considered.",
                "No transaction is signed, submitted, or executed.",
            ],
        }
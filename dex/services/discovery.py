from __future__ import annotations

from typing import Any
import json

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from chains.evm.registry import EVMNetwork
from dex.adapters.evm_factory import EVMFactoryAdapter, EVMRPC
from dex.config import ProtocolDeployment


class PoolDiscoveryService:
    def __init__(self, networks: dict[str, EVMNetwork], protocols: list[ProtocolDeployment]):
        self.networks = networks
        self.protocols = protocols

    async def discover(self, session: AsyncSession, chain_filter: str | None = None) -> dict[str, Any]:
        summary: dict[str, Any] = {"scanned": 0, "inserted": 0, "skipped": [], "errors": []}
        metadata_cache: dict[tuple[str, str], dict[str, Any]] = {}
        for protocol in self.protocols:
            if not protocol.enabled or protocol.family not in {
                "constant_product_v2", "concentrated_v3"
            }:
                continue
            if chain_filter and protocol.chain != chain_filter:
                continue
            network = self.networks.get(protocol.chain)
            if not network or not network.rpc_url:
                summary["skipped"].append({"protocol": protocol.name, "reason": "RPC not configured"})
                continue
            rpc = EVMRPC(network.rpc_url)
            try:
                adapter = EVMFactoryAdapter(rpc, protocol.chain)
                expected_chain_ids = {"ethereum": 1, "arbitrum": 42161, "base": 8453, "bnb": 56, "optimism": 10}
                actual_chain_id = await rpc.chain_id()
                if actual_chain_id != expected_chain_ids[protocol.chain]:
                    raise ValueError(f"RPC chain ID mismatch: expected {expected_chain_ids[protocol.chain]}, got {actual_chain_id}")
                await adapter.verify_factory(protocol.factory or "")
                latest = await rpc.block_number()
                safe_head = max(0, latest - protocol.confirmations)
                cursor = await session.execute(text("""
                    SELECT last_scanned_block FROM dex_pool_scan_cursors
                    WHERE chain_key=:chain AND protocol=:protocol
                """), {"chain": protocol.chain, "protocol": protocol.name})
                row = cursor.first()
                if row:
                    start = int(row[0]) + 1
                elif protocol.start_block is not None:
                    start = protocol.start_block
                else:
                    # Safe bootstrap default: start at current head. Historical indexing
                    # is explicitly configured to avoid unbounded public-RPC log scans.
                    start = safe_head
                if start > safe_head:
                    summary["skipped"].append({"protocol": protocol.name, "reason": "already at chain head"})
                    continue
                # Bound each worker pass so a configured historical backfill cannot
                # monopolize the API or a shared RPC provider. The cursor advances
                # only after this range is committed.
                scan_end = min(safe_head, start + 1499)
                pools = await adapter.discover_range(
                    protocol=protocol.name, family=protocol.family,
                    factory=protocol.factory or "", start_block=start, end_block=scan_end,
                )
                for pool in pools:
                    token0, token1 = await self._upsert_tokens(
                        session, adapter, pool, metadata_cache
                    )
                    await session.execute(text("""
                        INSERT INTO dex_pools (
                            chain_key, protocol, pool_address, token0_address,
                            token1_address, fee_bps, enabled, last_scanned_at,
                            factory_address, created_block, creation_tx_hash,
                            token0_id, token1_id, discovery_status
                        ) VALUES (
                            :chain, :protocol, :pool, :token0, :token1,
                            :fee, FALSE, NOW(), :factory, :block, :tx,
                            :token0_id, :token1_id, 'DISCOVERED'
                        ) ON CONFLICT (chain_key, pool_address) DO UPDATE SET
                            protocol=EXCLUDED.protocol,
                            token0_id=EXCLUDED.token0_id,
                            token1_id=EXCLUDED.token1_id,
                            fee_bps=EXCLUDED.fee_bps,
                            factory_address=EXCLUDED.factory_address,
                            created_block=EXCLUDED.created_block,
                            creation_tx_hash=EXCLUDED.creation_tx_hash
                    """), {
                        "chain": pool.chain, "protocol": pool.protocol,
                        "pool": pool.pool_address, "token0": pool.token0_address,
                        "token1": pool.token1_address,
                        "fee": (pool.fee / 100 if pool.fee is not None else None),
                        "factory": pool.factory, "block": pool.block_number,
                        "tx": pool.tx_hash, "token0_id": token0, "token1_id": token1,
                    })
                    summary["inserted"] += 1
                await session.execute(text("""
                    INSERT INTO dex_pool_scan_cursors(chain_key, protocol, last_scanned_block)
                    VALUES (:chain, :protocol, :block)
                    ON CONFLICT (chain_key, protocol) DO UPDATE SET
                      last_scanned_block=EXCLUDED.last_scanned_block,
                      updated_at=NOW()
                """), {"chain": protocol.chain, "protocol": protocol.name, "block": scan_end})
                summary["scanned"] += 1
                summary.setdefault("blocks", []).append({"chain": protocol.chain,
                    "protocol": protocol.name, "from": start, "to": scan_end,
                    "safe_head": safe_head, "head": latest,
                    "caught_up": scan_end >= safe_head})
                await session.commit()
            except Exception as exc:
                await session.rollback()
                summary["errors"].append({
                    "chain": protocol.chain, "protocol": protocol.name,
                    "error": f"{type(exc).__name__}: {str(exc)[:240]}",
                })
            finally:
                await rpc.close()
        return summary

    async def refresh_states(
        self, session: AsyncSession, chain_filter: str | None = None, limit: int = 100
    ) -> dict[str, Any]:
        query = "SELECT chain_key, protocol, pool_address FROM dex_pools WHERE 1=1"
        params: dict[str, Any] = {"limit": limit}
        if chain_filter:
            query += " AND chain_key=:chain"
            params["chain"] = chain_filter
        query += " ORDER BY state_updated_at NULLS FIRST LIMIT :limit"
        rows = (await session.execute(text(query), params)).fetchall()
        protocols = {(p.chain, p.name): p for p in self.protocols}
        rpcs: dict[str, EVMRPC] = {}
        result = {"updated": 0, "errors": []}
        try:
            for row in rows:
                protocol = protocols.get((row.chain_key, row.protocol))
                network = self.networks.get(row.chain_key)
                if not protocol or not network or not network.rpc_url:
                    continue
                if row.chain_key not in rpcs:
                    rpcs[row.chain_key] = EVMRPC(network.rpc_url)
                rpc = rpcs[row.chain_key]
                adapter = EVMFactoryAdapter(rpc, row.chain_key)
                try:
                    state = await adapter.pool_state(row.pool_address, protocol.family)
                    block = await rpc.block_number()
                    await session.execute(text("""
                        UPDATE dex_pools SET pool_state=CAST(:state AS jsonb),
                          state_updated_at=NOW(), last_state_block=:block
                        WHERE chain_key=:chain AND pool_address=:pool
                    """), {"state": json.dumps(state), "block": block,
                          "chain": row.chain_key, "pool": row.pool_address})
                    result["updated"] += 1
                except Exception as exc:
                    result["errors"].append({"chain": row.chain_key,
                        "pool": row.pool_address, "error": type(exc).__name__})
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            for rpc in rpcs.values():
                await rpc.close()
        return result

    async def _upsert_tokens(
        self, session: AsyncSession, adapter: EVMFactoryAdapter, pool: Any,
        metadata_cache: dict[tuple[str, str], dict[str, Any]],
    ) -> tuple[int, int]:
        ids: list[int] = []
        for address in (pool.token0_address, pool.token1_address):
            cache_key = (pool.chain, address)
            if cache_key not in metadata_cache:
                metadata_cache[cache_key] = await adapter.token_metadata(address)
            metadata = metadata_cache[cache_key]
            result = await session.execute(text("""
                INSERT INTO dex_tokens(chain_key, address, symbol, name, decimals, metadata_valid)
                VALUES (:chain, :address, :symbol, :name, :decimals, :metadata_valid)
                ON CONFLICT (chain_key, address) DO UPDATE SET
                  symbol=COALESCE(EXCLUDED.symbol, dex_tokens.symbol),
                  name=COALESCE(EXCLUDED.name, dex_tokens.name),
                  decimals=COALESCE(EXCLUDED.decimals, dex_tokens.decimals),
                  metadata_valid=(dex_tokens.metadata_valid OR EXCLUDED.metadata_valid)
                RETURNING id
            """), {"chain": pool.chain, **metadata})
            ids.append(int(result.scalar_one()))
        return ids[0], ids[1]
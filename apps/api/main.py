from contextlib import asynccontextmanager
from fastapi import FastAPI, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text
from core.config.settings import settings
from core.logging import configure_logging
from infrastructure.db import get_session, engine
from infrastructure.redis import redis_client
from infrastructure.nats import connect_nats, nats_client
from infrastructure.schema import initialize_schema
from exchanges.binance.client import BinancePublicClient
from exchanges.binance.symbol_sync import sync_market_symbols
from chains.evm.registry import EVMRegistry, EVMNetwork
from chains.solana.health import solana_health
from dex.config import load_dex_config
from dex.services.discovery import PoolDiscoveryService
from dex.pricing import ChainlinkPriceOracle
from dex.services.liquidity_monitor import LiquidityMonitor
from dex.arbitrage.service import DexArbitrageService
from decimal import Decimal

configure_logging(settings.log_level)


def evm_registry() -> EVMRegistry:
    return EVMRegistry([
        EVMNetwork("ethereum", 1, settings.evm_ethereum_rpc),
        EVMNetwork("arbitrum", 42161, settings.evm_arbitrum_rpc),
        EVMNetwork("base", 8453, settings.evm_base_rpc),
        EVMNetwork("bnb", 56, settings.evm_bnb_rpc),
        EVMNetwork("optimism", 10, settings.evm_optimism_rpc),
    ])


@asynccontextmanager
async def lifespan(app: FastAPI):
    await initialize_schema()
    try:
        await redis_client.ping()
    except Exception:
        pass
    try:
        await connect_nats()
    except Exception:
        pass
    app.state.binance = BinancePublicClient(
        settings.binance_spot_rest, settings.binance_futures_rest,
        settings.binance_delivery_rest,
    )
    yield
    await app.state.binance.close()
    try:
        await nats_client.drain()
    except Exception:
        pass
    await redis_client.aclose()
    await engine.dispose()


app = FastAPI(title="Multi-Arb Engine API", version="0.4.0", lifespan=lifespan)


@app.get("/health")
async def health():
    return {"status": "ok", "mode": "read_only", "trading_enabled": False}


@app.get("/api/v1/system/status")
async def system_status():
    checks = {}
    try:
        checks["redis"] = bool(await redis_client.ping())
    except Exception:
        checks["redis"] = False
    try:
        checks["nats"] = nats_client.is_connected
    except Exception:
        checks["nats"] = False
    return {"environment": settings.app_env, "checks": checks,
            "trading_enabled": False, "market_data_enabled": settings.market_data_enabled}


@app.post("/api/v1/market/symbols/sync")
async def sync_symbols(session: AsyncSession = Depends(get_session)):
    try:
        counts = await sync_market_symbols(app.state.binance, session)
        return {"status": "synced", "counts": counts}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Binance sync failed: {type(exc).__name__}") from exc


@app.get("/api/v1/market/symbols")
async def list_symbols(
    market_type: str | None = None, limit: int = 500, offset: int = 0,
    session: AsyncSession = Depends(get_session),
):
    if not 1 <= limit <= 2000 or offset < 0:
        raise HTTPException(status_code=400, detail="limit must be 1..2000 and offset >= 0")
    query = "SELECT exchange, symbol, base_asset, quote_asset, market_type, status, enabled FROM trading_symbols"
    params = {"limit": limit, "offset": offset}
    if market_type:
        query += " WHERE market_type = :market_type"
        params["market_type"] = market_type.upper()
    query += " ORDER BY market_type, symbol LIMIT :limit OFFSET :offset"
    result = await session.execute(text(query), params)
    return {"limit": limit, "offset": offset,
            "items": [dict(row._mapping) for row in result.fetchall()]}


@app.get("/api/v1/chains/health")
async def chains_health():
    evm = await evm_registry().health()
    sol = await solana_health(settings.solana_rpc)
    return {"evm": evm, "solana": sol}


@app.get("/api/v1/dex/protocols")
async def dex_protocols():
    config = load_dex_config()
    return [item.model_dump() for item in config.protocols]


@app.post("/api/v1/dex/pools/discover")
async def discover_dex_pools(
    chain: str | None = None, session: AsyncSession = Depends(get_session)
):
    config = load_dex_config()
    networks = evm_registry().networks
    service = PoolDiscoveryService(networks, config.protocols)
    result = await service.discover(session, chain_filter=chain)
    return result


@app.get("/api/v1/dex/pools")
async def list_dex_pools(
    chain: str | None = None, protocol: str | None = None,
    limit: int = 500, offset: int = 0, session: AsyncSession = Depends(get_session),
):
    if not 1 <= limit <= 2000 or offset < 0:
        raise HTTPException(status_code=400, detail="limit must be 1..2000 and offset >= 0")
    query = """SELECT p.chain_key, p.protocol, p.pool_address,
      p.token0_address, t0.symbol AS token0_symbol, p.token1_address,
      t1.symbol AS token1_symbol, p.fee_bps, p.created_block,
      p.discovery_status, p.pool_state, p.state_updated_at, p.last_state_block, p.enabled
      FROM dex_pools p
      LEFT JOIN dex_tokens t0 ON t0.id=p.token0_id
      LEFT JOIN dex_tokens t1 ON t1.id=p.token1_id
      WHERE 1=1"""
    params: dict[str, object] = {"limit": limit, "offset": offset}
    if chain:
        query += " AND p.chain_key=:chain"
        params["chain"] = chain
    if protocol:
        query += " AND p.protocol=:protocol"
        params["protocol"] = protocol
    query += " ORDER BY p.created_block DESC NULLS LAST LIMIT :limit OFFSET :offset"
    result = await session.execute(text(query), params)
    return {"limit": limit, "offset": offset,
            "items": [dict(row._mapping) for row in result.fetchall()]}


@app.get("/api/v1/dex/pools/stats")
async def dex_pool_stats(session: AsyncSession = Depends(get_session)):
    result = await session.execute(text("""
      SELECT chain_key, protocol, COUNT(*) AS pool_count,
        COUNT(*) FILTER (WHERE enabled) AS enabled_count
      FROM dex_pools GROUP BY chain_key, protocol
      ORDER BY chain_key, protocol
    """))
    return [dict(row._mapping) for row in result.fetchall()]


@app.post("/api/v1/dex/pools/refresh")
async def refresh_dex_pool_states(
    chain: str | None = None, limit: int = 100,
    session: AsyncSession = Depends(get_session),
):
    if not 1 <= limit <= 1000:
        raise HTTPException(status_code=400, detail="limit must be 1..1000")
    service = PoolDiscoveryService(evm_registry().networks, load_dex_config().protocols)
    return await service.refresh_states(session, chain_filter=chain, limit=limit)


@app.post("/api/v1/dex/pools/monitor")
async def monitor_dex_pool_liquidity(
    chain: str | None = None, limit: int = 250,
    session: AsyncSession = Depends(get_session),
):
    if not 1 <= limit <= 2000:
        raise HTTPException(status_code=400, detail="limit must be 1..2000")
    config = load_dex_config()
    monitor = LiquidityMonitor(evm_registry().networks, config.protocols,
                               ChainlinkPriceOracle.from_yaml())
    try:
        return await monitor.refresh(session, chain_filter=chain, limit=limit)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"DEX monitoring failed: {type(exc).__name__}") from exc


@app.get("/api/v1/dex/pools/metrics")
async def list_dex_pool_metrics(
    chain: str | None = None, min_tvl_usd: float | None = None,
    limit: int = 500, offset: int = 0,
    session: AsyncSession = Depends(get_session),
):
    if not 1 <= limit <= 2000 or offset < 0:
        raise HTTPException(status_code=400, detail="limit must be 1..2000 and offset >= 0")
    query = """SELECT chain_key, protocol, pool_address, block_number, spot_price,
      token0_usd, token1_usd, tvl_usd_estimate, active_liquidity_usd_estimate,
      valuation_status, recorded_at FROM dex_pool_metrics WHERE 1=1"""
    params: dict[str, object] = {"limit": limit, "offset": offset}
    if chain:
        query += " AND chain_key=:chain"
        params["chain"] = chain
    if min_tvl_usd is not None:
        query += " AND tvl_usd_estimate >= :min_tvl"
        params["min_tvl"] = min_tvl_usd
    query += " ORDER BY recorded_at DESC LIMIT :limit OFFSET :offset"
    rows = (await session.execute(text(query), params)).fetchall()
    return {"limit": limit, "offset": offset,
            "items": [dict(row._mapping) for row in rows]}


@app.post("/api/v1/dex/arbitrage/scan")
async def scan_dex_arbitrage(
    chain: str | None = None,
    min_tvl_usd: Decimal = Decimal("25000"),
    min_profit_usd: Decimal = Decimal("0.50"),
    max_state_age_seconds: int = 90,
    limit: int = 100,
    session: AsyncSession = Depends(get_session),
):
    if min_tvl_usd < 0 or min_profit_usd < 0:
        raise HTTPException(status_code=400, detail="profit and liquidity thresholds must be non-negative")
    if not 5 <= max_state_age_seconds <= 3600 or not 1 <= limit <= 500:
        raise HTTPException(status_code=400, detail="invalid freshness or result limit")
    service = DexArbitrageService(evm_registry().networks)
    try:
        return await service.scan(
            session, chain_filter=chain, min_tvl_usd=min_tvl_usd,
            min_profit_usd=min_profit_usd,
            max_state_age_seconds=max_state_age_seconds, limit=limit,
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"DEX arbitrage scan failed: {type(exc).__name__}") from exc


@app.get("/api/v1/dex/arbitrage/opportunities")
async def list_dex_arbitrage_opportunities(
    chain: str | None = None, limit: int = 100,
    session: AsyncSession = Depends(get_session),
):
    if not 1 <= limit <= 1000:
        raise HTTPException(status_code=400, detail="limit must be 1..1000")
    query = "SELECT id, chain_key, token_address, amount_in_usd, gross_profit_usd, gas_cost_usd, other_cost_usd, net_profit_usd, roi, route, observed_at FROM dex_arbitrage_opportunities"
    params: dict[str, object] = {"limit": limit}
    if chain:
        query += " WHERE chain_key=:chain"
        params["chain"] = chain
    query += " ORDER BY observed_at DESC LIMIT :limit"
    rows = (await session.execute(text(query), params)).fetchall()
    return {"items": [dict(row._mapping) for row in rows], "limit": limit}
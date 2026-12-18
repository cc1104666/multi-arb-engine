import asyncio
import logging

from core.config.settings import settings
from core.logging import configure_logging
from database.repositories import __init__  # noqa: F401
from dex.config import load_dex_config
from dex.services.discovery import PoolDiscoveryService
from chains.evm.registry import EVMNetwork
from infrastructure.db import SessionLocal, engine

logger = logging.getLogger(__name__)


def networks():
    return {
        "ethereum": EVMNetwork("ethereum", 1, settings.evm_ethereum_rpc),
        "arbitrum": EVMNetwork("arbitrum", 42161, settings.evm_arbitrum_rpc),
        "base": EVMNetwork("base", 8453, settings.evm_base_rpc),
        "bnb": EVMNetwork("bnb", 56, settings.evm_bnb_rpc),
        "optimism": EVMNetwork("optimism", 10, settings.evm_optimism_rpc),
    }


async def main():
    configure_logging(settings.log_level)
    service = PoolDiscoveryService(networks(), load_dex_config().protocols)
    try:
        while True:
            async with SessionLocal() as session:
                result = await service.discover(session)
                states = await service.refresh_states(session, limit=100)
                logger.info("DEX discovery result: %s; state refresh: %s", result, states)
            await asyncio.sleep(15)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
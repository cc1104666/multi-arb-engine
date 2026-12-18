import asyncio

from core.config.settings import settings
from chains.evm.registry import EVMNetwork
from dex.config import load_dex_config
from dex.pricing import ChainlinkPriceOracle
from dex.services.liquidity_monitor import LiquidityMonitor
from infrastructure.db import SessionLocal


def networks():
    return {
        "ethereum": EVMNetwork("ethereum", 1, settings.evm_ethereum_rpc),
        "arbitrum": EVMNetwork("arbitrum", 42161, settings.evm_arbitrum_rpc),
        "base": EVMNetwork("base", 8453, settings.evm_base_rpc),
        "bnb": EVMNetwork("bnb", 56, settings.evm_bnb_rpc),
        "optimism": EVMNetwork("optimism", 10, settings.evm_optimism_rpc),
    }


async def main():
    config = load_dex_config()
    monitor = LiquidityMonitor(networks(), config.protocols,
                               ChainlinkPriceOracle.from_yaml())
    while True:
        async with SessionLocal() as session:
            result = await monitor.refresh(session, limit=250)
            print(result, flush=True)
        await asyncio.sleep(20)


if __name__ == "__main__":
    asyncio.run(main())
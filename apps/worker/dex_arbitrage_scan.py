from __future__ import annotations

import asyncio
import logging

from apps.api.main import evm_registry
from core.config.settings import settings
from dex.arbitrage.service import DexArbitrageService
from infrastructure.db import SessionLocal, engine

logging.basicConfig(level=settings.log_level)
log = logging.getLogger("dex-arbitrage-scan")


async def main() -> None:
    service = DexArbitrageService(evm_registry().networks)
    interval = int(service.scan_config.get("scan_interval_seconds", 15))
    try:
        while True:
            try:
                async with SessionLocal() as session:
                    result = await service.scan(session)
                    log.info("DEX scan summary: %s", result.get("chains", {}))
            except Exception:
                log.exception("DEX scan cycle failed")
            await asyncio.sleep(max(5, interval))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
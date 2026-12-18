"""Public Binance bookTicker streams for Spot, USD-M and Delivery markets.

Run after the API has initialized the schema and synchronized symbols:
    python -m apps.worker.market_stream

This worker is read-only. It never places orders or accesses private credentials.
"""
import asyncio
import json
import logging
from collections.abc import Iterable

import websockets
from sqlalchemy import text

from core.config.settings import settings
from infrastructure.db import SessionLocal
from infrastructure.nats import connect_nats, nats_client
from infrastructure.redis import redis_client

logging.basicConfig(level=settings.log_level)
log = logging.getLogger(__name__)

MARKETS = {
    "SPOT": settings.binance_spot_ws,
    "USDM": settings.binance_futures_ws,
    "DELIVERY": settings.binance_delivery_ws,
}


def chunks(items: list[str], size: int = 100) -> Iterable[list[str]]:
    for index in range(0, len(items), size):
        yield items[index:index + size]


async def load_symbols(market_type: str) -> list[str]:
    async with SessionLocal() as session:
        result = await session.execute(
            text("SELECT symbol FROM trading_symbols WHERE market_type=:market "
                 "AND enabled=true ORDER BY symbol"),
            {"market": market_type},
        )
        return [row[0].lower() for row in result.fetchall()]


async def consume_shard(market_type: str, symbols: list[str]) -> None:
    stream_names = "/".join(f"{symbol}@bookTicker" for symbol in symbols)
    url = f"{MARKETS[market_type]}?streams={stream_names}"
    while True:
        try:
            async with websockets.connect(
                url, ping_interval=20, ping_timeout=20, close_timeout=5,
                max_size=2**20,
            ) as ws:
                log.info("Connected Binance %s stream shard (%d symbols)", market_type, len(symbols))
                async for message in ws:
                    envelope = json.loads(message)
                    data = envelope.get("data", envelope)
                    symbol = data.get("s")
                    if not symbol:
                        continue
                    event = {
                        "venue": "BINANCE", "market_type": market_type,
                        "symbol": symbol, "event_type": "bookTicker",
                        "bid_price": data.get("b"), "bid_qty": data.get("B"),
                        "ask_price": data.get("a"), "ask_qty": data.get("A"),
                        "event_time": data.get("E"),
                    }
                    payload = json.dumps(event, separators=(",", ":"))
                    await redis_client.set(
                        f"market:binance:{market_type.lower()}:{symbol}", payload, ex=30
                    )
                    await nats_client.publish(
                        f"market.binance.{market_type.lower()}.bookticker", payload.encode()
                    )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("Binance %s shard disconnected (%s); reconnecting", market_type,
                        type(exc).__name__)
            await asyncio.sleep(3)


async def run() -> None:
    if not settings.market_data_enabled:
        raise SystemExit("MARKET_DATA_ENABLED=false; set it to true before starting the stream worker")
    await connect_nats()
    tasks = []
    for market_type in MARKETS:
        symbols = await load_symbols(market_type)
        for shard in chunks(symbols, 100):
            tasks.append(asyncio.create_task(consume_shard(market_type, shard)))
        log.info("Loaded %d %s symbols", len(symbols), market_type)
    if not tasks:
        raise RuntimeError("No enabled symbols. Call /api/v1/market/symbols/sync first.")
    await asyncio.gather(*tasks)


if __name__ == "__main__":
    asyncio.run(run())
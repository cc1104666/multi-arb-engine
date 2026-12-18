from typing import Any
import httpx
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type


class BinancePublicClient:
    """Read-only public Binance REST client; deliberately has no signing/order methods."""
    def __init__(self, spot_url: str, futures_url: str, delivery_url: str, timeout: float = 10.0):
        self.urls = {"spot": spot_url, "usdm": futures_url, "delivery": delivery_url}
        self.client = httpx.AsyncClient(timeout=timeout, headers={"User-Agent": "multi-arb-engine/0.1"})

    async def close(self) -> None:
        await self.client.aclose()

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=1, max=5),
           retry=retry_if_exception_type((httpx.TimeoutException, httpx.NetworkError)))
    async def get(self, market: str, path: str, params: dict[str, Any] | None = None) -> dict:
        response = await self.client.get(self.urls[market] + path, params=params)
        response.raise_for_status()
        return response.json()

    async def exchange_info(self, market: str) -> dict:
        paths = {"spot": "/api/v3/exchangeInfo", "usdm": "/fapi/v1/exchangeInfo",
                 "delivery": "/dapi/v1/exchangeInfo"}
        return await self.get(market, paths[market])

    async def depth(self, market: str, symbol: str, limit: int = 100) -> dict:
        paths = {"spot": "/api/v3/depth", "usdm": "/fapi/v1/depth", "delivery": "/dapi/v1/depth"}
        return await self.get(market, paths[market], {"symbol": symbol, "limit": limit})
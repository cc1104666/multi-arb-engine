from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, localcontext
from pathlib import Path
from typing import Any

import yaml

from dex.adapters.evm_factory import EVMRPC

LATEST_ROUND_DATA = "0xfeaf968c"  # latestRoundData()
DECIMALS = "0x313ce567"


@dataclass(frozen=True)
class PriceFeed:
    chain: str
    token: str
    feed: str
    quote: str = "USD"
    max_age_seconds: int = 3600


class ChainlinkPriceOracle:
    """Read-only Chainlink aggregator adapter. Unconfigured prices stay unknown."""

    def __init__(self, feeds: list[PriceFeed]):
        self.feeds = {(f.chain, f.token.lower()): f for f in feeds}
        self._cache: dict[tuple[str, str], dict[str, Any]] = {}

    @classmethod
    def from_yaml(cls, path: str = "config/price_feeds.yaml") -> "ChainlinkPriceOracle":
        data = yaml.safe_load(Path(path).read_text()) or {}
        return cls([PriceFeed(**item) for item in data.get("feeds", [])])

    async def get_usd_price(self, chain: str, token: str, rpc: EVMRPC) -> Decimal | None:
        key = (chain, token.lower())
        feed = self.feeds.get(key)
        if not feed:
            return None
        decimals_raw, round_raw = await __import__("asyncio").gather(
            rpc.eth_call(feed.feed, DECIMALS),
            rpc.eth_call(feed.feed, LATEST_ROUND_DATA),
        )
        feed_decimals = int(decimals_raw, 16)
        raw = round_raw[2:]
        if len(raw) < 5 * 64:
            raise ValueError("invalid Chainlink latestRoundData response")
        answer_raw = int(raw[64:128], 16)
        answer = answer_raw - (1 << 256) if answer_raw >= (1 << 255) else answer_raw
        updated_at = int(raw[3 * 64:4 * 64], 16)
        answered_in_round = int(raw[4 * 64:5 * 64], 16)
        if answer <= 0 or updated_at <= 0 or answered_in_round == 0:
            return None
        import time
        if time.time() - updated_at > feed.max_age_seconds:
            return None
        with localcontext() as ctx:
            ctx.prec = 50
            return Decimal(answer) / (Decimal(10) ** feed_decimals)
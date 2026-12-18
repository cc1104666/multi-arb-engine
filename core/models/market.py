from datetime import datetime, timezone
from decimal import Decimal
from pydantic import BaseModel, ConfigDict, Field


class MarketEvent(BaseModel):
    model_config = ConfigDict(extra="allow")
    venue: str
    market_type: str
    symbol: str
    event_type: str
    event_time: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    bid_price: Decimal | None = None
    bid_qty: Decimal | None = None
    ask_price: Decimal | None = None
    ask_qty: Decimal | None = None
    last_price: Decimal | None = None
    raw: dict = Field(default_factory=dict)
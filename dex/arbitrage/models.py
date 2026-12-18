from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from datetime import datetime


@dataclass(frozen=True)
class Pool:
    chain: str
    protocol: str
    address: str
    family: str
    token0: str
    token1: str
    decimals0: int
    decimals1: int
    fee_bps: Decimal
    tvl_usd: Decimal
    token0_usd: Decimal
    token1_usd: Decimal
    state: dict
    state_updated_at: datetime | None = None

    def other(self, token: str) -> str | None:
        token = token.lower()
        if token == self.token0.lower():
            return self.token1.lower()
        if token == self.token1.lower():
            return self.token0.lower()
        return None


@dataclass(frozen=True)
class Hop:
    pool: Pool
    token_in: str
    token_out: str


@dataclass(frozen=True)
class Opportunity:
    chain: str
    token: str
    amount_in: Decimal
    amount_in_usd: Decimal
    amount_out: Decimal
    gross_profit_usd: Decimal
    gas_cost_usd: Decimal
    other_cost_usd: Decimal
    net_profit_usd: Decimal
    roi: Decimal
    route: tuple[Hop, ...]
    observed_at: datetime

    def as_dict(self) -> dict:
        return {
            "chain": self.chain,
            "token": self.token,
            "amount_in": str(self.amount_in),
            "amount_in_usd": str(self.amount_in_usd),
            "amount_out": str(self.amount_out),
            "gross_profit_usd": str(self.gross_profit_usd),
            "gas_cost_usd": str(self.gas_cost_usd),
            "other_cost_usd": str(self.other_cost_usd),
            "net_profit_usd": str(self.net_profit_usd),
            "roi": str(self.roi),
            "route": [{
                "protocol": h.pool.protocol,
                "pool": h.pool.address,
                "token_in": h.token_in,
                "token_out": h.token_out,
                "fee_bps": str(h.pool.fee_bps),
            } for h in self.route],
            "observed_at": self.observed_at.isoformat(),
        }
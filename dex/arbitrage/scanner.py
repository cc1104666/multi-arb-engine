from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone, timedelta
from decimal import Decimal, localcontext
from itertools import product
from typing import Iterable

from dex.arbitrage.models import Hop, Opportunity, Pool
from dex.arbitrage.quotes import QuoteProvider
from dex.arbitrage.math import human_to_raw, raw_to_human


class DexArbitrageScanner:
    """Find same-chain 2- and 3-pool cycles and evaluate exact-input routes."""

    def __init__(
        self,
        quote_provider: QuoteProvider,
        *,
        min_tvl_usd: Decimal = Decimal("25000"),
        max_state_age_seconds: int = 90,
        candidate_sizes_usd: tuple[Decimal, ...] = (
            Decimal("100"), Decimal("250"), Decimal("500"), Decimal("1000")
        ),
        min_net_profit_usd: Decimal = Decimal("0.50"),
        gas_cost_usd: Decimal = Decimal("0"),
        extra_cost_bps: Decimal = Decimal("0"),
        max_hops: int = 3,
        max_routes: int = 500,
    ):
        if max_hops not in (2, 3):
            raise ValueError("max_hops must be 2 or 3")
        self.quotes = quote_provider
        self.min_tvl_usd = min_tvl_usd
        self.max_state_age_seconds = max_state_age_seconds
        self.candidate_sizes_usd = candidate_sizes_usd
        self.min_net_profit_usd = min_net_profit_usd
        self.gas_cost_usd = gas_cost_usd
        self.extra_cost_bps = extra_cost_bps
        self.max_hops = max_hops
        self.max_routes = max_routes

    def _fresh_and_liquid(self, pool: Pool, now: datetime) -> bool:
        if pool.tvl_usd < self.min_tvl_usd:
            return False
        if pool.state_updated_at is None:
            return False
        age = (now - pool.state_updated_at).total_seconds()
        if age < -5 or age > self.max_state_age_seconds:
            return False
        if pool.family == "constant_product_v2":
            return int(pool.state.get("reserve0_raw", 0)) > 0 and int(pool.state.get("reserve1_raw", 0)) > 0
        if pool.family == "concentrated_v3":
            return int(pool.state.get("liquidity_raw", 0)) > 0 and int(pool.state.get("sqrt_price_x96", 0)) > 0
        return False

    def _cycles(self, pools: list[Pool]) -> list[tuple[Hop, ...]]:
        adjacency: dict[str, list[tuple[Pool, str]]] = defaultdict(list)
        for pool in pools:
            a, b = pool.token0.lower(), pool.token1.lower()
            adjacency[a].append((pool, b))
            adjacency[b].append((pool, a))

        cycles: dict[tuple[str, ...], tuple[Hop, ...]] = {}
        for start in adjacency:
            def walk(current: str, hops: list[Hop], used_pools: set[str]) -> None:
                if len(hops) >= self.max_hops or len(cycles) >= self.max_routes:
                    return
                for pool, nxt in adjacency[current]:
                    if len(cycles) >= self.max_routes:
                        return
                    if pool.address.lower() in used_pools:
                        continue
                    new_hops = hops + [Hop(pool, current, nxt)]
                    if nxt == start and len(new_hops) >= 2:
                        key = tuple(h.pool.address.lower() + ":" + h.token_in for h in new_hops)
                        reverse_key = tuple(reversed(key))
                        cycles[key] = tuple(new_hops)
                    elif nxt != start:
                        walk(nxt, new_hops, used_pools | {pool.address.lower()})
            walk(start, [], set())
        # Remove exact duplicates and cap combinatorial growth.
        return list(cycles.values())[: self.max_routes]

    async def scan(self, pools: Iterable[Pool]) -> tuple[list[Opportunity], dict]:
        now = datetime.now(timezone.utc)
        all_pools = list(pools)
        eligible = [p for p in all_pools if self._fresh_and_liquid(p, now)]
        by_chain: dict[str, list[Pool]] = defaultdict(list)
        for pool in eligible:
            by_chain[pool.chain].append(pool)

        opportunities: list[Opportunity] = []
        errors: list[dict] = []
        routes_checked = 0
        for chain, chain_pools in by_chain.items():
            for route in self._cycles(chain_pools):
                routes_checked += 1
                first_pool = route[0].pool
                start_token = route[0].token_in
                decimals = first_pool.decimals0 if start_token == first_pool.token0.lower() else first_pool.decimals1
                token_usd = first_pool.token0_usd if start_token == first_pool.token0.lower() else first_pool.token1_usd
                if token_usd <= 0:
                    continue
                for size_usd in self.candidate_sizes_usd:
                    amount_human = size_usd / token_usd
                    amount_raw = human_to_raw(amount_human, decimals)
                    if amount_raw <= 0:
                        continue
                    current_raw = amount_raw
                    try:
                        for hop in route:
                            current_raw = await self.quotes.quote(hop.pool, hop.token_in, current_raw)
                            if current_raw <= 0:
                                break
                        if current_raw <= 0:
                            continue
                        amount_out = raw_to_human(current_raw, decimals)
                        with localcontext() as ctx:
                            ctx.prec = 60
                            gross = (amount_out - amount_human) * token_usd
                            extra = size_usd * self.extra_cost_bps / Decimal(10_000)
                            net = gross - self.gas_cost_usd - extra
                            if net < self.min_net_profit_usd:
                                continue
                            opportunities.append(Opportunity(
                                chain=chain,
                                token=start_token,
                                amount_in=amount_human,
                                amount_in_usd=size_usd,
                                amount_out=amount_out,
                                gross_profit_usd=gross,
                                gas_cost_usd=self.gas_cost_usd,
                                other_cost_usd=extra,
                                net_profit_usd=net,
                                roi=(net / size_usd) if size_usd else Decimal(0),
                                route=route,
                                observed_at=now,
                            ))
                    except Exception as exc:
                        errors.append({"chain": chain, "route": [h.pool.address for h in route],
                                       "error": f"{type(exc).__name__}: {str(exc)[:160]}"})
        opportunities.sort(key=lambda x: x.net_profit_usd, reverse=True)
        return opportunities, {
            "pools_seen": len(all_pools),
            "pools_eligible": len(eligible),
            "routes_checked": routes_checked,
            "opportunities": len(opportunities),
            "errors": errors[:100],
            "mode": "read_only_scan",
        }
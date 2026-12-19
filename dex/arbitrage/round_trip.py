from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, localcontext
from typing import Awaitable, Callable, Iterable


@dataclass(frozen=True)
class CyclePool:
    """A pool for one same-chain token pair. Addresses are normalized lowercase."""

    chain: str
    protocol: str
    family: str
    address: str
    token0: str
    token1: str
    fee: int
    fee_unit: str
    quoter_address: str | None = None
    reserve0_raw: int | None = None
    reserve1_raw: int | None = None


QuoteFunction = Callable[[CyclePool, str, int], Awaitable[int]]


async def evaluate_two_pool_cycles(
    pools: Iterable[CyclePool],
    start_amounts: Iterable[tuple[str, int]],
    quote_exact_input: QuoteFunction,
) -> tuple[list[dict], list[dict]]:
    """Evaluate both token directions across distinct pools on a two-pool cycle.

    All quote results are gross of gas. The caller is responsible for pinning all
    on-chain reads to a common block and for selecting pools for one token pair.
    """
    pool_list = list(pools)
    if not pool_list:
        return [], []

    chains = {pool.chain for pool in pool_list}
    if len(chains) != 1:
        raise ValueError("two-pool cycle evaluation cannot mix chains")

    token_pairs = {
        frozenset((pool.token0.lower(), pool.token1.lower()))
        for pool in pool_list
    }
    if len(token_pairs) != 1:
        raise ValueError("all pools must contain the same two tokens")

    token0, token1 = tuple(next(iter(token_pairs)))
    pool_addresses = [pool.address.lower() for pool in pool_list]
    if len(set(pool_addresses)) != len(pool_addresses):
        raise ValueError("pool addresses must be unique")

    cycles: list[dict] = []
    errors: list[dict] = []
    chain = next(iter(chains))

    for start_token, amount_in in start_amounts:
        start_token = start_token.lower()
        if amount_in <= 0:
            raise ValueError("start amounts must be positive")
        if start_token not in (token0, token1):
            raise ValueError("start token is not in the configured pool pair")
        intermediate_token = token1 if start_token == token0 else token0

        for first_pool in pool_list:
            try:
                intermediate_amount = await quote_exact_input(first_pool, start_token, amount_in)
                if intermediate_amount <= 0:
                    continue
            except Exception as exc:
                errors.append({
                    "chain": chain,
                    "direction": f"{start_token}->{intermediate_token}",
                    "protocol": first_pool.protocol,
                    "pool": first_pool.address,
                    "leg": 1,
                    "error": f"{type(exc).__name__}: {str(exc)[:180]}",
                })
                continue

            for second_pool in pool_list:
                if second_pool.address.lower() == first_pool.address.lower():
                    continue
                try:
                    amount_out = await quote_exact_input(
                        second_pool, intermediate_token, intermediate_amount
                    )
                    if amount_out <= 0:
                        continue
                    delta = amount_out - amount_in
                    with localcontext() as ctx:
                        ctx.prec = 60
                        return_bps = Decimal(delta) * Decimal(10_000) / Decimal(amount_in)
                    cycles.append({
                        "chain": chain,
                        "direction": f"{start_token}->{intermediate_token}->{start_token}",
                        "start_token": start_token,
                        "intermediate_token": intermediate_token,
                        "amount_in_raw": str(amount_in),
                        "intermediate_amount_raw": str(intermediate_amount),
                        "amount_out_raw": str(amount_out),
                        "gross_delta_raw": str(delta),
                        "gross_return_bps": str(return_bps),
                        "gross_positive_before_gas": delta > 0,
                        "buy_protocol": first_pool.protocol,
                        "buy_pool": first_pool.address,
                        "buy_family": first_pool.family,
                        "buy_fee": first_pool.fee,
                        "sell_protocol": second_pool.protocol,
                        "sell_pool": second_pool.address,
                        "sell_family": second_pool.family,
                        "sell_fee": second_pool.fee,
                    })
                except Exception as exc:
                    errors.append({
                        "chain": chain,
                        "direction": f"{start_token}->{intermediate_token}",
                        "protocol": second_pool.protocol,
                        "pool": second_pool.address,
                        "leg": 2,
                        "after_pool": first_pool.address,
                        "error": f"{type(exc).__name__}: {str(exc)[:180]}",
                    })

    cycles.sort(key=lambda item: Decimal(item["gross_return_bps"]), reverse=True)
    return cycles, errors

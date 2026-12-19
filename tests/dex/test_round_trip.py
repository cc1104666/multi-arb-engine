from decimal import Decimal

import pytest

from dex.arbitrage.round_trip import CyclePool, evaluate_two_pool_cycles


WETH = "0x" + "1" * 40
USDC = "0x" + "2" * 40


def make_pool(address: str, protocol: str, chain: str = "ethereum") -> CyclePool:
    return CyclePool(
        chain=chain,
        protocol=protocol,
        family="v3",
        address="0x" + address * 40,
        token0=WETH,
        token1=USDC,
        fee=500,
        fee_unit="ppm",
    )


@pytest.mark.asyncio
async def test_evaluates_both_round_trip_directions_and_distinct_pools():
    pool_a = make_pool("a", "uniswap_v3")
    pool_b = make_pool("b", "pancakeswap_v3")

    async def quote(pool, token_in, amount_in):
        if pool.address == pool_a.address:
            multiplier = 1050 if token_in == WETH else 950
        else:
            multiplier = 1100 if token_in == WETH else 960
        return amount_in * multiplier // 1000

    cycles, errors = await evaluate_two_pool_cycles(
        [pool_a, pool_b],
        [(WETH, 100_000), (USDC, 100_000)],
        quote,
    )

    assert errors == []
    assert len(cycles) == 4
    assert {item["direction"] for item in cycles} == {
        f"{WETH}->{USDC}->{WETH}",
        f"{USDC}->{WETH}->{USDC}",
    }
    assert all(item["buy_pool"] != item["sell_pool"] for item in cycles)
    assert all(item["gross_positive_before_gas"] for item in cycles)
    assert all(Decimal(item["gross_return_bps"]) > 0 for item in cycles)


@pytest.mark.asyncio
async def test_one_pool_cannot_form_a_two_pool_cycle():
    pool = make_pool("a", "uniswap_v3")

    async def quote(_pool, _token_in, amount_in):
        return amount_in

    cycles, errors = await evaluate_two_pool_cycles([pool], [(WETH, 100)], quote)
    assert cycles == []
    assert errors == []


@pytest.mark.asyncio
async def test_rejects_pools_from_different_chains():
    pool_a = make_pool("a", "uniswap_v3", "ethereum")
    pool_b = make_pool("b", "uniswap_v3", "base")

    async def quote(_pool, _token_in, amount_in):
        return amount_in

    with pytest.raises(ValueError, match="cannot mix chains"):
        await evaluate_two_pool_cycles([pool_a, pool_b], [(WETH, 100)], quote)


@pytest.mark.asyncio
async def test_rejects_pools_that_do_not_share_the_same_token_pair():
    pool_a = make_pool("a", "uniswap_v3")
    pool_b = CyclePool(
        chain="ethereum",
        protocol="other",
        family="v3",
        address="0x" + "b" * 40,
        token0=WETH,
        token1="0x" + "3" * 40,
        fee=500,
        fee_unit="ppm",
    )

    async def quote(_pool, _token_in, amount_in):
        return amount_in

    with pytest.raises(ValueError, match="same two tokens"):
        await evaluate_two_pool_cycles([pool_a, pool_b], [(WETH, 100)], quote)


@pytest.mark.asyncio
async def test_quote_failures_are_recorded_and_do_not_crash_whole_scan():
    pool_a = make_pool("a", "uniswap_v3")
    pool_b = make_pool("b", "pancakeswap_v3")

    async def quote(pool, token_in, amount_in):
        if pool.address == pool_a.address:
            raise RuntimeError("mock RPC failure")
        return amount_in

    cycles, errors = await evaluate_two_pool_cycles([pool_a, pool_b], [(WETH, 100)], quote)
    assert len(errors) >= 1
    assert {item["leg"] for item in errors} == {1, 2}
    assert cycles == []

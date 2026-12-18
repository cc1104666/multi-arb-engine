from datetime import datetime, timezone
from decimal import Decimal

import pytest

from dex.arbitrage.models import Pool
from dex.arbitrage.scanner import DexArbitrageScanner


class ProfitableQuoteProvider:
    async def quote(self, pool, token_in, amount_in_raw):
        # Test fixture: each leg returns 2% more units, solely to test route evaluation.
        return amount_in_raw * 102 // 100


@pytest.mark.asyncio
async def test_scanner_finds_fresh_same_chain_two_pool_cycle():
    now = datetime.now(timezone.utc)
    common = dict(
        chain="arbitrum", family="constant_product_v2", decimals0=6,
        decimals1=6, fee_bps=Decimal("30"), tvl_usd=Decimal("100000"),
        token0_usd=Decimal("1"), token1_usd=Decimal("1"),
        state={"reserve0_raw": "1000000000", "reserve1_raw": "1000000000"},
        state_updated_at=now,
    )
    pools = [
        Pool(protocol="dex_a", address="0xpoola", token0="0xtokena", token1="0xtokenb", **common),
        Pool(protocol="dex_b", address="0xpoolb", token0="0xtokena", token1="0xtokenb", **common),
    ]
    scanner = DexArbitrageScanner(
        ProfitableQuoteProvider(), min_tvl_usd=Decimal("1000"),
        min_net_profit_usd=Decimal("0.1"), gas_cost_usd=Decimal("0"),
        candidate_sizes_usd=(Decimal("100"),), max_hops=2,
    )
    opportunities, summary = await scanner.scan(pools)
    assert summary["pools_eligible"] == 2
    assert opportunities
    assert opportunities[0].net_profit_usd > 0
    assert len(opportunities[0].route) == 2


@pytest.mark.asyncio
async def test_scanner_rejects_stale_pool_state():
    stale = datetime.now(timezone.utc).replace(year=datetime.now(timezone.utc).year - 1)
    pool = Pool(
        chain="base", protocol="dex", address="0xpool", family="constant_product_v2",
        token0="0xa", token1="0xb", decimals0=6, decimals1=6,
        fee_bps=Decimal("30"), tvl_usd=Decimal("100000"),
        token0_usd=Decimal("1"), token1_usd=Decimal("1"),
        state={"reserve0_raw": "1000000", "reserve1_raw": "1000000"},
        state_updated_at=stale,
    )
    scanner = DexArbitrageScanner(ProfitableQuoteProvider())
    opportunities, summary = await scanner.scan([pool])
    assert summary["pools_eligible"] == 0
    assert opportunities == []
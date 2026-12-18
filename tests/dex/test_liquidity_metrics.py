from decimal import Decimal

from dex.services.liquidity_monitor import _pool_metrics


def test_v2_reserve_price_and_usd_tvl():
    state = {"reserve0_raw": "100000000", "reserve1_raw": "20000000000", "block_timestamp_last": 1}
    result = _pool_metrics(state, "constant_product_v2", 6, 8,
                           Decimal("1"), Decimal("1"))
    assert Decimal(result["spot_price_token1_per_token0"]) == Decimal("2")
    assert Decimal(result["tvl_usd_estimate"]) == Decimal("300")
    assert result["valuation_status"] == "PRICED"


def test_v2_missing_oracle_does_not_assume_stablecoin_peg():
    state = {"reserve0_raw": "1000000", "reserve1_raw": "200000000", "block_timestamp_last": 1}
    result = _pool_metrics(state, "constant_product_v2", 6, 8, None, None)
    assert result["tvl_usd_estimate"] is None
    assert result["valuation_status"] == "MISSING_ORACLE_PRICE"


def test_v3_reports_active_range_estimate_not_total_tvl():
    state = {"liquidity_raw": "1000000000000", "sqrt_price_x96": str(2**96), "tick": 0}
    result = _pool_metrics(state, "concentrated_v3", 18, 18,
                           Decimal("1"), Decimal("1"))
    assert result["tvl_usd_estimate"] is None
    assert result["active_liquidity_usd_estimate"] is not None
    assert result["valuation_status"] == "ACTIVE_RANGE_ESTIMATE"